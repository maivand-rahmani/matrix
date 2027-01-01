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
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from ..core.nodes import (
    COMMAND_PREFIX,
    FILES_READ,
    FILES_WRITE,
    MAX_ARTIFACT_BYTES,
    MAX_RESULT_CHARS,
    OPENCODE,
    READ_ONLY,
    SHELL,
    SYSTEM_INFO,
    private_address,
    valid_capability,
)

POLL_SEC = 5.0
MAX_BACKOFF_SEC = 120.0
MAX_PARALLEL = 2
MAX_TEXT_BYTES = 100_000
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
            folder = self.allow.get("opencode_dir") or str(Path.home())
            return self._process(["opencode", "run", task], folder, timeout, cancelled)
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

    def step(self) -> str:
        """One heartbeat. Returns the device's status on the server."""
        config = self.load()
        server, token = config["server"], config["token"]
        allow = {**DEFAULT_ALLOW, **(config.get("allow") or {})}
        for number, result in sorted(self._unsent().items()):
            self.send(server, "/node/v1/result", token, {"job": number, **result})
            (self.folder / "outbox" / f"{number}.json").unlink(missing_ok=True)
        # A job is written to the outbox before it leaves ``running``, so reading
        # in this order never loses sight of one.
        with self._lock:
            running = set(self.running)
        running = sorted(running | set(self._unsent()))
        answer = self.send(server, "/node/v1/poll", token, {
            "capabilities": offered(allow), "info": system_info(), "running": running,
        })
        with self._lock:
            for number in answer.get("cancel") or []:
                if number in self.running:
                    self.running[number].set()
        for job in answer.get("jobs") or []:
            self._start(job, allow)
        return str(answer.get("status") or "")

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

    def run(self, stop: threading.Event | None = None) -> None:
        if not self.load().get("token"):
            raise SystemExit("not joined yet: run `node join` first")
        stop = stop or threading.Event()
        wait, status = POLL_SEC, ""
        while not stop.is_set():
            try:
                new = self.step()
                wait = POLL_SEC
                if new != status:
                    status = new
                    self.log(f"status: {status}")
            except Exception as exc:  # keep trying: the server may be restarting
                self.log(f"server unreachable: {exc}")
                wait = min(MAX_BACKOFF_SEC, wait * 2)
            stop.wait(wait)
