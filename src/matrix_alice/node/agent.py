"""Connect a device to Matrix and run only what its own settings allow.

    python3 -m matrix_alice node join --server http://server:8080 --code CODE
    python3 -m matrix_alice node run

The settings live in ``~/.matrix-node/config.json``. A new device offers only
information about itself; shell, files and programs are switched on there, by
hand, on that device.
"""

from __future__ import annotations

import base64
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..core.nodes import (
    COMMAND_PREFIX,
    FILES_READ,
    FILES_WRITE,
    MAX_ARTIFACT_BYTES,
    MAX_RESULT_CHARS,
    NODE_PROTOCOL,
    OPENCODE,
    READ_ONLY,
    SHELL,
    SYSTEM_INFO,
    private_address,
    valid_capability,
)

POLL_SEC = 5.0
POLL_WAIT_SEC = 20.0
MAX_BACKOFF_SEC = 120.0
MAX_PARALLEL = 2
MAX_TEXT_BYTES = 100_000
MAX_DIR_ENTRIES = 200
REMEMBERED_JOBS = 500

DEFAULT_ALLOW = {
    "shell": False,
    "opencode": False,
    "opencode_dir": "",
    "read_folders": [],
    "write_folders": [],
    "commands": {},
}


def default_dir() -> Path:
    return Path(os.environ.get("MATRIX_NODE_DIR") or Path.home() / ".matrix-node")


def safe_server(url: str, resolve=socket.getaddrinfo) -> str:
    """The server address, refusing plain HTTP over the public internet."""
    url = str(url or "").strip().rstrip("/")
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme == "https" and host:
        return url
    if parts.scheme != "http" or not host:
        raise ValueError("server must look like https://host or http://host:port")
    if host == "localhost" or host.endswith(".ts.net"):
        return url
    try:
        addresses = {item[4][0] for item in resolve(host, None)}
    except OSError as exc:
        raise ValueError(f"cannot find {host}") from exc
    if not all(private_address(a) for a in addresses):
        raise ValueError("plain http is only for the home network or Tailscale; use https")
    return url


def offered(allow: dict) -> list[str]:
    found = [SYSTEM_INFO]
    if allow.get("read_folders"):
        found.append(FILES_READ)
    if allow.get("write_folders"):
        found.append(FILES_WRITE)
    if allow.get("shell") is True:
        found.append(SHELL)
    if allow.get("opencode") is True:
        found.append(OPENCODE)
    found += [COMMAND_PREFIX + name for name in (allow.get("commands") or {})]
    return found


def system_info() -> dict:
    usage = shutil.disk_usage(Path.home())
    info = {
        "system": f"{platform.system()} {platform.release()} {platform.machine()}",
        "cpus": str(os.cpu_count() or "?"),
        "disk_free_gb": f"{usage.free / 1e9:.1f} of {usage.total / 1e9:.1f}",
        "python": platform.python_version(),
    }
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.free", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""
        if out:
            info["gpu"] = out.replace("\n", "; ")
    return info


def node_info(allow: dict) -> dict:
    """Information sent with every poll, including the node protocol marker."""
    info = system_info()
    info["protocol"] = str(NODE_PROTOCOL)
    info["opencode_dir"] = str(allow.get("opencode_dir") or Path.home())
    return info


def _resolve_dir(allow: dict, raw) -> Path:
    if raw is not None and not isinstance(raw, str):
        raise ValueError("folder path must be text")
    text = "" if raw is None else raw.strip()
    if not text:
        text = str(allow.get("opencode_dir") or Path.home())
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("give a full path")
    return Path(os.path.abspath(str(path)))


def directory_preview(allow: dict, raw) -> dict:
    """Subdirectories of ``raw`` (or nearest existing parent + suggestions)."""
    requested = _resolve_dir(allow, raw)
    exists = requested.is_dir()
    base = requested
    missing = []
    if not exists:
        while not base.is_dir():
            parent = base.parent
            if parent == base:
                break
            missing.insert(0, base.name)
            base = parent
        if not base.is_dir():
            raise ValueError("folder does not exist")
    prefix = missing[0] if missing else ""
    entries = []
    suggestions = []
    try:
        children = sorted(
            base.iterdir(), key=lambda item: (item.name.casefold(), item.name)
        )
    except OSError as exc:
        raise ValueError("cannot read folder") from exc
    for child in children:
        try:
            if not child.is_dir():
                continue
        except OSError:
            continue
        item = {"name": child.name, "path": str(child)}
        if len(entries) < MAX_DIR_ENTRIES:
            entries.append(item)
        if (
            not exists
            and len(suggestions) < MAX_DIR_ENTRIES
            and child.name.casefold().startswith(prefix.casefold())
        ):
            suggestions.append(item)
    return {
        "path": str(requested),
        "exists": bool(exists),
        "directory": str(base),
        "entries": entries,
        "suggestions": suggestions,
    }


def _option_text(value, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"invalid {label}")
    text = value.strip()
    if not text:
        return ""
    if (
        len(text) > 200
        or text.startswith("-")
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)
    ):
        raise ValueError(f"invalid {label}")
    return text


def inside(path: str, folders: list) -> Path:
    """The resolved path, only if it lies within one of the allowed folders."""
    target = Path(str(path or "").strip()).expanduser()
    if not target.is_absolute():
        raise PermissionError("give a full path")
    target = target.resolve()
    for folder in folders or []:
        root = Path(folder).expanduser().resolve()
        if target == root or root in target.parents:
            return target
    raise PermissionError("this path is not in the allowed folders")


class Runner:
    """Run one job under the device's own rules."""

    def __init__(self, allow: dict):
        self.allow = allow

    def run(self, capability: str, args: dict, *, timeout: float, cancelled: threading.Event):
        """``(ok, text, artifact or None)``"""
        if capability not in offered(self.allow):
            return False, "this device does not allow that", None
        task = str(args.get("task") or "")
        if capability == SYSTEM_INFO:
            return True, "\n".join(f"{k}: {v}" for k, v in system_info().items()), None
        if capability == FILES_READ:
            return self._read(inside(task, self.allow.get("read_folders")))
        if capability == FILES_WRITE:
            return self._write(inside(task, self.allow.get("write_folders")), args)
        if capability == SHELL:
            return self._process(task, None, timeout, cancelled, shell=True)
        if capability == OPENCODE:
            action = str(args.get("action") or "run")
            if action == "list":
                try:
                    preview = directory_preview(self.allow, args.get("path"))
                except Exception as exc:
                    return False, str(exc) or type(exc).__name__, None
                return True, json.dumps(preview, ensure_ascii=False), None
            if action != "run":
                return False, "unknown opencode action", None
            try:
                folder = _resolve_dir(self.allow, args.get("directory"))
                if not folder.is_dir():
                    return False, "working directory does not exist", None
                command = ["opencode", "run"]
                model = _option_text(args.get("model"), "model")
                variant = _option_text(args.get("variant"), "variant")
                if "#" in variant:
                    raise ValueError("invalid variant")
                if model:
                    model_ref = model
                    if variant and "#" not in model:
                        model_ref = f"{model}#{variant}"
                    command.extend(["--model", model_ref])
                elif variant:
                    return False, "variant requires a model", None
                agent = _option_text(args.get("agent"), "agent")
                if agent:
                    command.extend(["--agent", agent])
                if task.startswith("-"):
                    command.append("--")
                command.append(task)
            except Exception as exc:
                return False, str(exc) or type(exc).__name__, None
            return self._process(command, str(folder), timeout, cancelled)
        command = (self.allow.get("commands") or {})[capability[len(COMMAND_PREFIX):]]
        return self._process(command, None, timeout, cancelled, shell=True)

    @staticmethod
    def _read(path: Path):
        if path.is_dir():
            names = sorted(p.name + ("/" if p.is_dir() else "") for p in path.iterdir())
            return True, "\n".join(names[:500]) or "(empty)", None
        size = path.stat().st_size
        if size > MAX_ARTIFACT_BYTES:
            return False, f"file is too large: {size} bytes", None
        content = path.read_bytes()
        if size <= MAX_TEXT_BYTES and b"\0" not in content:
            return True, content.decode("utf-8", errors="replace"), None
        artifact = {"name": path.name, "data": base64.b64encode(content).decode()}
        return True, f"file sent: {path.name}, {size} bytes", artifact

    @staticmethod
    def _write(path: Path, args: dict):
        content = args.get("content")
        if not isinstance(content, str):
            return False, "no content to write", None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return True, f"written: {path}", None

    @staticmethod
    def _process(command, folder, timeout, cancelled, *, shell=False):
        options = {"cwd": folder, "shell": shell, "stdin": subprocess.DEVNULL,
                   "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True,
                   "errors": "replace"}
        if os.name == "posix":
            options["start_new_session"] = True
        process = subprocess.Popen(command, **options)

        def stop():
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                   capture_output=True)
            except (OSError, ProcessLookupError):
                pass

        deadline = time.monotonic() + timeout
        reason = ""
        while True:
            try:
                output, _ = process.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cancelled.is_set() or time.monotonic() > deadline:
                    reason = "cancelled" if cancelled.is_set() else "time is up"
                    stop()
                    output, _ = process.communicate()
                    break
        output = (output or "").strip()[-MAX_RESULT_CHARS + 200:]
        if reason:
            return False, f"{reason}\n{output}".strip(), None
        ok = process.returncode == 0
        return ok, output if ok else f"exit code {process.returncode}\n{output}".strip(), None


class Agent:
    def __init__(self, folder: Path | None = None, *, send=None, log=print):
        self.folder = Path(folder or default_dir())
        self.log = log
        self.send = send or self._send
        self.running: dict[int, threading.Event] = {}
        self._lock = threading.Lock()
        self._deliver_lock = threading.Lock()
        self._slots = threading.Semaphore(MAX_PARALLEL)

    # -- files ------------------------------------------------------------

    def load(self) -> dict:
        try:
            return json.loads((self.folder / "config.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _write_json(self, name: str, data) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            self.folder.chmod(0o700)
        path = self.folder / name
        temporary = path.with_suffix(".tmp")
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                       encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, path)

    def main_ssh(self) -> str:
        path = self.folder / "control.json"
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return ""
        if not isinstance(settings, dict) or not isinstance(settings.get("ssh", ""), str):
            raise ValueError(f"invalid SSH configuration in {path}")
        return settings.get("ssh", "")

    def set_main_ssh(self, destination: str) -> None:
        from .control import validate_destination

        self._write_json("control.json", {"ssh": validate_destination(destination)})

    def _done(self) -> list:
        try:
            return json.loads((self.folder / "done.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return []

    def _unsent(self) -> dict:
        found = {}
        for path in (self.folder / "outbox").glob("*.json"):
            try:
                found[int(path.stem)] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return found

    # -- the network ------------------------------------------------------

    def _send(self, server: str, path: str, token: str, body: dict) -> dict:
        # Only the worker talks HTTP; owner commands must not pay for it.
        import urllib.error
        import urllib.request

        headers = {"Content-Type": "application/json", "User-Agent": "matrix-node/1"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            server + path, data=json.dumps(body).encode(), headers=headers, method="POST"
        )
        handlers = []
        if urlsplit(server).scheme == "http":  # a private address: no proxy
            handlers.append(urllib.request.ProxyHandler({}))
        try:
            with urllib.request.build_opener(*handlers).open(request, timeout=30) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read()).get("error")
            except ValueError:
                message = ""
            raise RuntimeError(f"HTTP {exc.code}: {message or exc.reason}") from exc

    # -- what this device allows -------------------------------------------

    def allow(self, what: str, value: str = "", *, on: bool = True) -> list:
        """Switch one permission of this device on or off; returns what it offers."""
        config = self.load()
        allow = {**DEFAULT_ALLOW, **(config.get("allow") or {})}
        if what in ("shell", "opencode"):
            allow[what] = on
        elif what in ("read", "write"):
            key = f"{what}_folders"
            folders = [f for f in allow[key] if f != value]
            if on:
                if not value:
                    raise ValueError("name the folder")
                folders.append(str(Path(value).expanduser().resolve()))
            elif value:
                folders = [f for f in folders if f != str(Path(value).expanduser().resolve())]
            else:
                folders = []
            allow[key] = folders
        elif what == "command":
            name, _, command = value.partition("=")
            commands = dict(allow["commands"])
            commands.pop(name, None)
            if on:
                if not valid_capability(COMMAND_PREFIX + name) or not command:
                    raise ValueError("use NAME=command, the name up to 30 letters and digits")
                commands[name] = command
            allow["commands"] = commands
        else:
            raise ValueError("one of: shell, opencode, read, write, command")
        self._write_json("config.json", {**config, "allow": allow})
        return offered(allow)

    # -- commands ---------------------------------------------------------

    def join(self, server: str, code: str, name: str = "") -> str:
        server = safe_server(server)
        config = self.load()
        allow = {**DEFAULT_ALLOW, **(config.get("allow") or {})}
        name = name or socket.gethostname().split(".")[0][:40]
        answer = self.send(server, "/node/v1/register", "", {
            "code": code, "name": name,
            "platform": f"{platform.system()} {platform.machine()}",
            "capabilities": offered(allow),
        })
        self._write_json("config.json", {"server": server, "name": name,
                                          "token": answer["token"], "allow": allow})
        return name

    def _flush_outbox(
        self, server=None, token=None, number=None, *, raise_errors=True
    ) -> bool:
        if server is None or token is None:
            config = self.load()
            server, token = config["server"], config["token"]
        with self._deliver_lock:
            pending = self._unsent()
            if number is not None:
                selected = (
                    {number: pending[number]} if number in pending else {}
                )
            else:
                selected = pending
            for item_number, result in sorted(selected.items()):
                try:
                    self.send(
                        server,
                        "/node/v1/result",
                        token,
                        {"job": item_number, **result},
                    )
                except Exception:
                    if raise_errors:
                        raise
                    return False
                (self.folder / "outbox" / f"{item_number}.json").unlink(
                    missing_ok=True
                )
        return True

    def _step(self, *, wait: float = 0.0) -> dict:
        config = self.load()
        server, token = config["server"], config["token"]
        allow = {**DEFAULT_ALLOW, **(config.get("allow") or {})}
        self._flush_outbox(server, token, raise_errors=True)
        # A job is written to the outbox before it leaves ``running``, so reading
        # in this order never loses sight of one.
        with self._lock:
            running = set(self.running)
        running = sorted(running | set(self._unsent()))
        body = {
            "capabilities": offered(allow),
            "info": node_info(allow),
            "running": running,
        }
        if wait > 0:
            body["wait"] = float(wait)
        answer = self.send(server, "/node/v1/poll", token, body)
        if not isinstance(answer, dict):
            answer = {}
        with self._lock:
            for number in answer.get("cancel") or []:
                if number in self.running:
                    self.running[number].set()
        for job in answer.get("jobs") or []:
            self._start(job, allow)
        return answer

    def step(self) -> str:
        """One heartbeat. Returns the device's status on the server."""
        return str(self._step().get("status") or "")

    def _start(self, job: dict, allow: dict) -> None:
        number = int(job["id"])
        with self._lock:
            if number in self.running or number in self._unsent():
                return
            if number in self._done() and job.get("capability") not in READ_ONLY:
                return  # a change is never run twice
            cancelled = self.running[number] = threading.Event()
        # Noted before it runs: after a crash it is reported lost, not repeated.
        self._write_json("done.json", (self._done() + [number])[-REMEMBERED_JOBS:])
        threading.Thread(
            target=self._work, args=(job, allow, cancelled), name=f"job-{number}", daemon=True
        ).start()

    def _work(self, job: dict, allow: dict, cancelled: threading.Event) -> None:
        number = int(job["id"])
        with self._slots:
            self.log(f"job {number}: {job.get('capability')}")
            try:
                if cancelled.is_set():
                    ok, text, artifact = False, "cancelled", None
                else:
                    ok, text, artifact = Runner(allow).run(
                        str(job.get("capability")), job.get("args") or {},
                        timeout=float(job.get("timeout") or 3600), cancelled=cancelled,
                    )
            except Exception as exc:
                ok, text, artifact = False, f"{type(exc).__name__}: {exc}", None
        (self.folder / "outbox").mkdir(parents=True, exist_ok=True)
        self._write_json(f"outbox/{number}.json",
                         {"ok": ok, "result": text[:MAX_RESULT_CHARS], "artifact": artifact})
        with self._lock:
            self.running.pop(number, None)
        # Deliver at once instead of waiting for the next heartbeat; the
        # outbox file stays behind if this fails and the next poll retries.
        try:
            self._flush_outbox(number=number, raise_errors=False)
        except Exception:
            pass

    def run(self, stop: threading.Event | None = None) -> None:
        if not self.load().get("token"):
            raise SystemExit("not joined yet: run `matrix node connect`")
        stop = stop or threading.Event()
        wait, status = POLL_SEC, ""
        while not stop.is_set():
            try:
                answer = self._step(wait=POLL_WAIT_SEC)
                new = str(answer.get("status") or "")
                wait = POLL_SEC
                if new != status:
                    status = new
                    self.log(f"status: {status}")
                if (
                    answer.get("long_poll")
                    or answer.get("jobs")
                    or answer.get("cancel")
                ):
                    wait = 0.0
            except Exception as exc:  # keep trying: the server may be restarting
                self.log(f"server unreachable: {exc}")
                wait = min(MAX_BACKOFF_SEC, wait * 2)
            if wait:
                stop.wait(wait)
