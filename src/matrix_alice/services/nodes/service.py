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
import threading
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
    NODE_PROTOCOL,
    ONLINE_SEC,
    OPENCODE,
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
MAX_POLL_WAIT_SEC = 25.0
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
        self._condition = threading.Condition(threading.RLock())
        self._generation = 0
        # Called with the node job id after a terminal transition, outside the lock.
        self.on_job_finished = None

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

    def _changed(self) -> None:
        self._generation += 1
        self._condition.notify_all()

    def approve(self, name) -> list:
        """Accept a device together with what its own settings offer now."""
        node = self.get(name)
        if node.status != PENDING:
            raise NodeError("Это устройство уже подтверждено.")
        granted = node.capabilities or [SYSTEM_INFO]
        with self._condition:
            self.store.update_node(node.id, status=APPROVED, allowed=granted)
            self._changed()
        return granted

    def allow(self, name, capability: str, allowed: bool = True) -> list:
        node = self.get(name)
        if not valid_capability(capability):
            raise NodeError(f"Нет такого действия: {capability}.")
        granted = [c for c in node.allowed if c != capability]
        if allowed:
            granted.append(capability)
        with self._condition:
            self.store.update_node(node.id, allowed=granted)
            self._changed()
        if not allowed:
            for job in self.store.jobs(OPEN_JOBS, node.id):
                if job.capability == capability:
                    self.cancel(job.id)
        return granted

    def remove(self, name) -> None:
        node = self.get(name)
        for job in self.store.jobs(OPEN_JOBS, node.id):
            self._close(job, JOB_CANCELLED, "устройство удалено")
        with self._condition:
            self.store.delete_node(node.id)
            self._changed()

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
        with self._condition:
            if len(self.store.jobs(OPEN_JOBS, chosen.id)) >= MAX_QUEUED:
                raise NodeError(f"У «{chosen.name}» слишком много незавершённых заданий.")
            job_id = self.store.add_job(
                chosen.id, capability, args, user_id, expected, announce
            )
            self._changed()
        return job_id

    def job(self, job_id):
        """One node job by id, or None."""
        return self.store.job(job_id)

    def protocol(self, node) -> int:
        """The node agent protocol version announced in its last poll."""
        try:
            return int(str((node.info or {}).get("protocol") or "0"))
        except (TypeError, ValueError):
            return 0

    def supports_protocol(self, node) -> bool:
        return self.protocol(node) >= NODE_PROTOCOL

    def opencode_nodes(self) -> list:
        """Approved devices with OpenCode allowed and a supported agent."""
        return [
            node for node in self.store.nodes()
            if node.status == APPROVED
            and OPENCODE in node.usable()
            and self.supports_protocol(node)
        ]

    def outdated_opencode_nodes(self) -> list:
        """Approved devices with OpenCode that still run an old node agent."""
        return [
            node for node in self.store.nodes()
            if node.status == APPROVED
            and OPENCODE in node.usable()
            and not self.supports_protocol(node)
        ]

    def wait_for_job(self, job_id, timeout: float = 5.0):
        """Wait until a node job ends or the timeout passes; return the job."""
        try:
            wanted = int(job_id)
        except (TypeError, ValueError):
            return None
        deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
        while True:
            with self._condition:
                job = self.store.job(wanted)
                if job is None or job.status not in OPEN_JOBS:
                    return job
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return job
                self._condition.wait(remaining)

    def announce(self, job_id) -> bool:
        """Nobody waits any more: tell the result in the chat. False when it ended."""
        return self.store.update_job(job_id, only_status=OPEN_JOBS, announce=True)

    def cancel(self, job_id) -> bool:
        closed = None
        with self._condition:
            job = self.store.job(job_id)
            if job is None or job.status not in OPEN_JOBS:
                return False
            if job.status == JOB_QUEUED:
                if not self._mark_closed_locked(job, JOB_CANCELLED, "отменено"):
                    return False
                closed = job
                result = True
            else:
                result = self.store.update_job(job.id, cancel=True)  # the device stops it
                if result:
                    self._changed()
        if closed is not None:
            self._after_close(closed, JOB_CANCELLED, "отменено", "")
        return result

    def _mark_closed_locked(self, job, status: str, result: str, artifact: str = "") -> bool:
        if not self.store.update_job(
            job.id, only_status=OPEN_JOBS, status=status, result=result[:MAX_RESULT_CHARS],
            artifact=artifact, finished_at=self.clock(),
        ):
            return False
        self._changed()
        return True

    def _after_close(self, job, status: str, result: str, artifact: str) -> None:
        node = self.store.node(job.node_id)
        name = node.name if node else "?"
        self.publish(
            "node.job.finished",
            f"{name}: задание №{job.id} ({job.capability}) — {status}",
            {"job": job.id, "ok": status == JOB_DONE, "result": result[:6000],
             "artifact": artifact, "node": name, "expected": job.expected},
            key=f"node-job:{job.id}", source="nodes", user_id=job.user_id, untrusted=True,
        )
        callback = self.on_job_finished
        if callable(callback):
            try:
                callback(job.id)
            except Exception as exc:
                log("node job finished hook failed", job.id, type(exc).__name__)

    def _close(self, job, status: str, result: str, artifact: str = "") -> bool:
        with self._condition:
            if not self._mark_closed_locked(job, status, result, artifact):
                return False
        self._after_close(job, status, result, artifact)
        return True

    # -- what the device sends ----------------------------------------------

    def poll(self, node, *, capabilities=None, info=None, running=(), wait=0.0) -> dict:
        """A heartbeat: answer with new jobs and the ones to stop.

        A device may long-poll (``wait`` up to 25 seconds).  The request wakes
        as soon as a job is queued, a sent job is cancelled or the node's
        permissions change.
        """
        try:
            delay = float(wait or 0.0)
        except (TypeError, ValueError):
            delay = 0.0
        if delay != delay or delay <= 0:  # NaN or non-positive
            delay = 0.0
        delay = min(delay, MAX_POLL_WAIT_SEC)
        deadline = time.monotonic() + delay if delay else 0.0
        while True:
            with self._condition:
                generation = self._generation
            response = self._poll_once(
                node, capabilities=capabilities, info=info, running=running
            )
            response.setdefault("jobs", [])
            response.setdefault("cancel", [])
            if (
                delay <= 0
                or response.get("status") != APPROVED
                or response["jobs"]
                or response["cancel"]
            ):
                return response
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if delay > 0:
                    response["long_poll"] = True
                return response
            with self._condition:
                if self._generation != generation:
                    continue
                self._condition.wait(remaining)

    def _poll_once(self, node, *, capabilities=None, info=None, running=()) -> dict:
        """One heartbeat pass: update presence and collect deliverable jobs."""
        now = self.clock()
        node = self.store.node(node.id)
        if node is None:
            return {"status": REVOKED, "jobs": [], "cancel": []}
        changes = {"last_seen": now}
        new = []
        if capabilities is not None:
            changes["capabilities"] = [c for c in capabilities if valid_capability(str(c))][:40]
            if node.status == APPROVED:
                new = [c for c in changes["capabilities"]
                       if c not in node.capabilities and c not in node.allowed]
        if isinstance(info, dict):
            changes["info"] = {str(k)[:40]: str(v)[:300] for k, v in list(info.items())[:20]}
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
            with self._condition:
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
