"""The server side of Matrix Nodes.

A device connects outwards and asks for work. It gets a token only for a code
the user created, does nothing until the user approves it, and then only what
the user allowed here and the device allows in its own settings.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
import time
from pathlib import Path

from ...core.nodes import (
    APPROVED,
    JOB_CANCELLED,
    JOB_DONE,
    JOB_FAILED,
    JOB_LOST,
    JOB_QUEUED,
    JOB_SENT,
    MAX_ARTIFACT_BYTES,
    MAX_RESULT_CHARS,
    ONLINE_SEC,
    OPEN_JOBS,
    PENDING,
    READ_ONLY,
    REVOKED,
    SYSTEM_INFO,
    valid_capability,
    valid_name,
)
from ...observability import log

PAIRING_SEC = 600.0
MAX_NODES = 20
MAX_QUEUED = 20
RESEND_GRACE_SEC = 30.0
LOST_AFTER_SEC = 900.0
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class NodeError(ValueError):
    """Said to the user as it is."""


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class NodeService:
    def __init__(self, store, *, artifacts_dir="", publish=None, clock=time.time,
                 job_minutes=lambda: 60):
        self.store = store
        self.artifacts = Path(artifacts_dir) if artifacts_dir else None
        # publish(type, subject, payload, **options), set by the composition root.
        self.publish = publish or (lambda *args, **options: 0)
        self.clock = clock
        self.job_minutes = job_minutes

    # -- pairing ------------------------------------------------------------

    def create_pairing(self) -> str:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
        self.store.add_pairing(_hash(code), self.clock() + PAIRING_SEC)
        return code

    def register(self, code: str, name: str, platform: str, capabilities) -> str:
        """Called by the device. Returns its token; it still waits for approval."""
        if not valid_name(name):
            raise NodeError("Имя устройства: до 40 букв, цифр, точек и дефисов.")
        if len(self.store.nodes()) >= MAX_NODES:
            raise NodeError("Слишком много устройств, удалите лишние.")
        if self.store.by_name(name) is not None:
            raise NodeError("Устройство с таким именем уже есть.")
        if not self.store.take_pairing(_hash(str(code or "").strip().upper()), self.clock()):
            raise NodeError("Код не подходит или устарел.")
        token = secrets.token_urlsafe(32)
        offered = [c for c in capabilities or [] if valid_capability(str(c))][:40]
        self.store.add_node(name, _hash(token), str(platform or "")[:80], offered)
        node = self.store.by_name(name)
        self.publish(
            "node.pairing", f"Устройство «{name}» ({node.platform}) просит подключиться",
            {"node": name, "id": node.id, "offers": offered},
            key=f"node-pairing:{name}:{int(self.clock())}", source="nodes",
        )
        return token

    def authenticate(self, token: str):
        if not token:
            return None
        node = self.store.by_token(_hash(token))
        return node if node and node.status != REVOKED else None

    # -- the user's side ----------------------------------------------------

    def get(self, name):
        """By name, or by ``#number`` as buttons carry it."""
        text = str(name or "")
        if text.startswith("#") and text[1:].isdigit():
            node = self.store.node(int(text[1:]))
        else:
            node = self.store.by_name(text)
        if node is None:
            raise NodeError(f"Нет устройства «{name}».")
        return node

    def approve(self, name) -> list:
        """Accept a device together with what its own settings offer now."""
        node = self.get(name)
        if node.status != PENDING:
            raise NodeError("Это устройство уже подтверждено.")
        granted = node.capabilities or [SYSTEM_INFO]
        self.store.update_node(node.id, status=APPROVED, allowed=granted)
        return granted

    def allow(self, name, capability: str, allowed: bool = True) -> list:
        node = self.get(name)
        if not valid_capability(capability):
            raise NodeError(f"Нет такого действия: {capability}.")
        granted = [c for c in node.allowed if c != capability]
        if allowed:
            granted.append(capability)
        self.store.update_node(node.id, allowed=granted)
        if not allowed:
            for job in self.store.jobs(OPEN_JOBS, node.id):
                if job.capability == capability:
                    self.cancel(job.id)
        return granted

    def remove(self, name) -> None:
        node = self.get(name)
        for job in self.store.jobs(OPEN_JOBS, node.id):
            self._close(job, JOB_CANCELLED, "устройство удалено")
        self.store.delete_node(node.id)

    def online(self, node) -> bool:
        return self.clock() - node.last_seen < ONLINE_SEC

    def nodes(self) -> list:
        return self.store.nodes()

    def describe(self) -> list[dict]:
        return [
            {"name": n.name, "state": "online" if self.online(n) else "offline",
             "allowed": n.usable(), "platform": n.platform}
            for n in self.store.nodes()
            if n.status == APPROVED
        ]

    # -- jobs ---------------------------------------------------------------

    def choose(self, capability: str, node: str = ""):
        """The device for a job: the named one, else an online and idle one."""
        if node:
            chosen = self.get(node)
            if chosen.status != APPROVED or capability not in chosen.usable():
                raise NodeError(f"Устройству «{node}» не разрешено: {capability}.")
            return chosen
        able = [n for n in self.store.nodes() if n.status == APPROVED and capability in n.usable()]
        if not able:
            raise NodeError(f"Нет устройства, которому разрешено: {capability}.")
        return min(able, key=lambda n: (not self.online(n), len(self.store.jobs(OPEN_JOBS, n.id)), n.name))

    def submit(self, capability: str, args: dict, *, node: str = "", user_id: str = "",
               expected: bool = False, announce: bool = True) -> int:
        """Queue a job. An offline device takes it when it comes back."""
        chosen = self.choose(capability, node)
        if len(self.store.jobs(OPEN_JOBS, chosen.id)) >= MAX_QUEUED:
            raise NodeError(f"У «{chosen.name}» слишком много незавершённых заданий.")
        return self.store.add_job(chosen.id, capability, args, user_id, expected, announce)

    def announce(self, job_id) -> bool:
        """Nobody waits any more: tell the result in the chat. False when it ended."""
        return self.store.update_job(job_id, only_status=OPEN_JOBS, announce=True)

    def cancel(self, job_id) -> bool:
        job = self.store.job(job_id)
        if job is None or job.status not in OPEN_JOBS:
            return False
        if job.status == JOB_QUEUED:
            return self._close(job, JOB_CANCELLED, "отменено")
        return self.store.update_job(job.id, cancel=True)  # the device stops it

    def _close(self, job, status: str, result: str, artifact: str = "") -> bool:
        if not self.store.update_job(
            job.id, only_status=OPEN_JOBS, status=status, result=result[:MAX_RESULT_CHARS],
            artifact=artifact, finished_at=self.clock(),
        ):
            return False
        node = self.store.node(job.node_id)
        name = node.name if node else "?"
        self.publish(
            "node.job.finished",
            f"{name}: задание №{job.id} ({job.capability}) — {status}",
            {"job": job.id, "ok": status == JOB_DONE, "result": result[:6000],
             "artifact": artifact, "node": name, "expected": job.expected},
            key=f"node-job:{job.id}", source="nodes", user_id=job.user_id, untrusted=True,
        )
        return True

    # -- what the device sends ----------------------------------------------

    def poll(self, node, *, capabilities=None, info=None, running=()) -> dict:
        """A heartbeat: answer with new jobs and the ones to stop."""
        now = self.clock()
        changes = {"last_seen": now}
        new = []
        if capabilities is not None:
            changes["capabilities"] = [c for c in capabilities if valid_capability(str(c))][:40]
            if node.status == APPROVED:
                new = [c for c in changes["capabilities"]
                       if c not in node.capabilities and c not in node.allowed]
        if isinstance(info, dict):
            changes["info"] = {str(k)[:40]: str(v)[:200] for k, v in list(info.items())[:20]}
        came_back = node.status == APPROVED and not node.online
        if node.status == APPROVED:
            changes["online"] = True
        self.store.update_node(node.id, **changes)
        if node.status != APPROVED:
            return {"status": node.status, "jobs": [], "cancel": []}
        if came_back:
            self.publish(
                "node.online", f"{node.name}", {"node": node.name},
                key=f"node-online:{node.name}:{int(now)}", source="nodes",
            )
        for capability in new:
            # Switched on at the device later: the user still confirms it here.
            self.publish(
                "node.offer", f"На «{node.name}» включено новое действие: {capability}",
                {"node": node.name, "id": node.id, "capability": capability},
                key=f"node-offer:{node.id}:{capability}:{int(now)}", source="nodes",
            )
        node = self.store.node(node.id)
        have = {int(i) for i in running or () if str(i).isdigit()}
        jobs, cancel = [], []
        for job in self.store.jobs(OPEN_JOBS, node.id):
            if job.status == JOB_SENT:
                if job.id in have:
                    if job.cancel:
                        cancel.append(job.id)
                    continue
                if now - job.sent_at < RESEND_GRACE_SEC:
                    continue
                if job.cancel:
                    self._close(job, JOB_CANCELLED, "отменено")
                    continue
                if job.capability not in READ_ONLY:
                    # It may have run already: never repeat a change unasked.
                    self._close(job, JOB_LOST, "устройство потеряло задание, повторять сама не буду")
                    continue
            if job.capability not in node.usable():
                self._close(job, JOB_FAILED, "действие больше не разрешено")
                continue
            self.store.update_job(job.id, status=JOB_SENT, sent_at=now)
            jobs.append({"id": job.id, "capability": job.capability, "args": job.args,
                         "timeout": int(self.job_minutes()) * 60})
        return {"status": APPROVED, "jobs": jobs, "cancel": cancel}

    def result(self, node, job_id, ok: bool, result: str = "", artifact: dict | None = None) -> bool:
        job = self.store.job(job_id)
        if job is None or job.node_id != node.id or node.status != APPROVED:
            return False
        stored = ""
        if artifact:
            try:
                stored = self._keep(job.id, artifact)
            except (NodeError, OSError) as exc:
                log("artifact not kept", job.id, str(exc)[:120])
                result = f"{result}\n(файл не принят: {exc})".strip()
        status = JOB_DONE if ok else JOB_FAILED
        if job.cancel and not ok:
            status = JOB_CANCELLED
        self._close(job, status, str(result or ""), stored)
        return True

    def _keep(self, job_id: int, artifact: dict) -> str:
        if self.artifacts is None:
            raise NodeError("нет папки для файлов")
        name = Path(str(artifact.get("name") or "file").replace("\\", "/")).name
        name = "".join(ch for ch in name if ch.isalnum() or ch in "._- ")[:80].strip(". ") or "file"
        try:
            content = base64.b64decode(str(artifact.get("data") or ""), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise NodeError("файл повреждён") from exc
        if len(content) > MAX_ARTIFACT_BYTES:
            raise NodeError("файл слишком большой")
        folder = self.artifacts / str(int(job_id))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
        return str(folder / name)

    # -- housekeeping -------------------------------------------------------

    def sweep(self) -> None:
        """Announce devices that went quiet and give up on jobs that never ended."""
        now = self.clock()
        for node in self.store.nodes():
            if node.online and not self.online(node):
                self.store.update_node(node.id, online=False)
                self.publish(
                    "node.offline", f"{node.name}", {"node": node.name},
                    key=f"node-offline:{node.name}:{int(now)}", source="nodes",
                )
            for job in self.store.jobs((JOB_SENT,), node.id):
                too_long = now - job.sent_at > int(self.job_minutes()) * 60 + LOST_AFTER_SEC
                gone = now - node.last_seen > LOST_AFTER_SEC
                if too_long or gone:
                    self._close(job, JOB_LOST, "связь с устройством потеряна")
