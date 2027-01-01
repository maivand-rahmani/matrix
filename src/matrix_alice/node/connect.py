"""Interactive device enrollment and copyable, single-use invitations."""

from __future__ import annotations

import os
import re
import sys
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from .agent import Agent
from .control import validate_destination

_CODE = re.compile(r"[A-Z0-9]{10}")


def server_address(value: str) -> str:
    value = value.strip().rstrip("/")
    parts = urlsplit(value)
    if (
        parts.scheme not in ("http", "https") or not parts.hostname
        or parts.username is not None or parts.query or parts.fragment
        or any(char.isspace() or char == "\\" for char in value)
    ):
        raise ValueError("enter the Matrix address, such as https://matrix.example.com")
    _ = parts.port  # Check malformed or out-of-range ports before creating a code.
    return urlunsplit(parts).rstrip("/")


def invitation(server: str, code: str, ssh: str = "") -> str:
    fields = {"matrix-node": code}
    if ssh:
        fields["ssh"] = validate_destination(ssh)
    return f"{server_address(server)}#{urlencode(fields)}"


def _read_invitation(value: str) -> tuple[str, str, str]:
    value = value.strip()
    code = value.upper()
    if _CODE.fullmatch(code):
        return "", code, ""
    parts = urlsplit(value)
    fields = parse_qs(parts.fragment, keep_blank_values=True, max_num_fields=2)
    if set(fields) - {"matrix-node", "ssh"} or any(len(values) != 1 for values in fields.values()):
        raise ValueError("paste a Matrix invitation or a 10-character pairing code")
    code = fields.get("matrix-node", [""])[0].upper()
    if not _CODE.fullmatch(code):
        raise ValueError("paste a Matrix invitation or a 10-character pairing code")
    server = server_address(urlunsplit(parts._replace(fragment="")))
    return server, code, validate_destination(fields.get("ssh", [""])[0])


def _text(ru: str, en: str) -> str:
    language = os.environ.get("MATRIX_LANG") or os.environ.get("LC_ALL") or os.environ.get("LANG", "")
    return ru if language.lower().startswith("ru") else en


def connect(agent: Agent, *, join_only: bool = False, name: str = "") -> int:
    config = agent.load()
    if config.get("token") and config.get("server"):
        device = config.get("name") or ""
        server = config["server"]
        print(_text(f"Узел {device} уже зарегистрирован на {server}.",
                    f"Node {device} is already registered with {server}."))
    else:
        if os.environ.get("MATRIX_NONINTERACTIVE") or not sys.stdin.isatty():
            raise ValueError("open a terminal for `matrix node connect`, or use `matrix node join --server URL --code CODE`")
        print(_text(
            "Подключение узла Matrix\n"
            "На основном Matrix выполните `matrix node pair`, чтобы получить код, "
            "или `matrix node pair --invite https://ВАШ-СЕРВЕР`, чтобы получить приглашение.\n"
            "После регистрации подтвердите узел на основном Matrix.",
            "Connect this device to Matrix\n"
            "On your main Matrix, run `matrix node pair` for a code or "
            "`matrix node pair --invite https://YOUR-MATRIX-SERVER` for a one-paste invitation.\n"
            "Approve this device on the main server after registration.",
        ))
        while True:
            try:
                server, code, ssh = _read_invitation(input(_text(
                    "Приглашение или код подключения: ", "Invitation or pairing code: ",
                )))
                if not server:
                    server = server_address(input(_text("Адрес основного Matrix: ", "Main Matrix address: ")))
                device = agent.join(server, code, name)
            except (OSError, RuntimeError, ValueError) as exc:
                print(_text(f"Не удалось подключиться: {exc}", f"Could not connect: {exc}"), file=sys.stderr)
                continue
            print(_text(
                f"Подтвердите узел на основном Matrix: matrix node approve {device}",
                f"Approve this device on the main Matrix: matrix node approve {device}",
            ), flush=True)
            if ssh and not agent.main_ssh():
                accept = input(_text(f"Направлять команды управления через SSH на {ssh}? [д/Н]: ",
                                     f"Send owner commands through SSH to {ssh}? [y/N]: "))
                if accept.strip().lower() in {"y", "yes", "д", "да"}:
                    agent.set_main_ssh(ssh)
            if not agent.main_ssh():
                print(_text(
                    "Для управления основным сервером с этого узла: matrix node main USER@HOST",
                    "To manage the main server from this device: matrix node main USER@HOST",
                ))
            break
    if not join_only:
        print(_text("Узел запущен. Для остановки нажмите Ctrl+C.",
                    "Starting the Matrix node. Press Ctrl+C to stop."), flush=True)
        agent.run()
    return 0
