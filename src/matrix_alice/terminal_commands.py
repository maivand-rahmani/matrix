"""Argument parsing and output for the live, local CLI commands."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
from collections import deque

from . import update_commands
from .config import load_settings
from .integrations.http.terminal import request
from .services.control.catalog import OPERATIONS, TEXT_COMMANDS
from .services.miniapp.screens import SCREENS


def _options(parser, *, inherited=False):
    default_json = argparse.SUPPRESS if inherited else False
    default_port = argparse.SUPPRESS if inherited else None
    parser.add_argument("--json", action="store_true", default=default_json, help="emit a JSON object")
    parser.add_argument("--port", type=int, default=default_port, help="override the server's PORT")


def register(sub):
    update_commands.register(sub)

    control = sub.add_parser("control", help="run a live Matrix owner operation")
    _options(control)
    control.set_defaults(terminal_handler=_control)
    areas = control.add_subparsers(dest="area", required=True)
    for area, actions in OPERATIONS.items():
        category = areas.add_parser(area)
        commands = category.add_subparsers(dest="action", required=True)
        for action in actions:
            command = commands.add_parser(action)
            _options(command, inherited=True)
            command.add_argument("fields", metavar="KEY=VALUE", nargs="*")
            command.add_argument(
                "--input-json", metavar="OBJECT",
                help="JSON object, or - to read the object from stdin",
            )

    classic = sub.add_parser("command", help="run an existing Matrix text command")
    _options(classic)
    classic.add_argument("name", choices=TEXT_COMMANDS)
    classic.add_argument("words", nargs=argparse.REMAINDER)
    classic.set_defaults(terminal_handler=_classic)

    screen = sub.add_parser("screen", help="read a Matrix dashboard from the terminal")
    _options(screen)
    screen.add_argument("name", choices=SCREENS)
    screen.set_defaults(terminal_handler=_screen)

    chat = sub.add_parser("chat", help="send a message to the running Matrix agent")
    _options(chat)
    chat.add_argument("text", nargs="?", help="message text, or - to read from stdin")
    chat_action = chat.add_mutually_exclusive_group()
    chat_action.add_argument("--cancel", action="store_true", help="cancel the current agent turn")
    chat_action.add_argument("--new", action="store_true", help="start a fresh conversation")
    chat.set_defaults(terminal_handler=_chat)

    publish = sub.add_parser("publish", help="publish an event to the running agent")
    _options(publish)
    publish.add_argument("type")
    publish.add_argument("--subject", default="")
    publish.add_argument("--key", default="", help="idempotency key")
    publish.add_argument("--payload", default="{}", help="JSON object, or - for stdin")
    publish.set_defaults(terminal_handler=_publish)

    logs = sub.add_parser("logs", help="tail local Matrix application logs")
    logs.add_argument("--file", help="override MATRIX_LOG_PATH")
    logs.add_argument("--lines", type=int, default=40)
    logs.add_argument("--follow", action="store_true")
    logs.set_defaults(terminal_handler=_logs)

    runtime = sub.add_parser("runtime", help="start, inspect, or stop the local server")
    actions = runtime.add_subparsers(dest="runtime_action", required=True)
    start = actions.add_parser("start", help="run the server in the foreground")
    start.add_argument("--port", type=int, help="override the server's PORT")
    start.add_argument("--host", help="override the bind address")
    start.add_argument("--log-file", help="append application logs to this file")
    start.set_defaults(terminal_handler=_start)
    for action in ("status", "stop"):
        command = actions.add_parser(action)
        _options(command)
        command.set_defaults(terminal_handler=_runtime_call)


def _json_object(raw: str) -> dict:
    try:
        value = json.loads(sys.stdin.read() if raw == "-" else raw)
    except ValueError as exc:
        raise ValueError("expected a JSON object") from exc
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _control(args):
    payload = _json_object(args.input_json) if args.input_json is not None else {}
    for item in args.fields:
        key, sep, value = item.partition("=")
        if not sep or not key or key in payload:
            raise ValueError("use a unique KEY=VALUE for each field")
        payload[key] = value
    return _call(args, f"{args.area}.{args.action}", payload)


def _classic(args):
    return _call(args, "command", {"name": args.name, "words": args.words})


def _screen(args):
    return _call(args, "screen", {"name": args.name})


def _chat(args):
    if args.cancel or args.new:
        if args.text is not None:
            raise ValueError("use message text, --cancel, or --new")
        return _call(args, "chat.cancel" if args.cancel else "chat.new", {})
    if args.text is None:
        raise ValueError("enter a message, - for stdin, --cancel, or --new")
    return _call(args, "chat", {"text": sys.stdin.read() if args.text == "-" else args.text})


def _publish(args):
    return _call(args, "events.publish", {
        "type": args.type, "subject": args.subject, "key": args.key,
        "payload": _json_object(args.payload),
    })


def _runtime_call(args):
    return _call(args, f"runtime.{args.runtime_action}", {})


def _start(args):
    from contextlib import redirect_stdout

    from .bootstrap import run_server

    settings = load_settings()
    overrides = {
        key: value for key, value in (("host", args.host), ("port", args.port))
        if value is not None
    }
    settings = settings.with_overrides(**overrides)
    try:
        if args.log_file:
            fd = os.open(args.log_file, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8", buffering=1) as output:
                with redirect_stdout(output):
                    run_server(settings)
        else:
            run_server(settings)
    except KeyboardInterrupt:
        return 130
    return 0


def _logs(args):
    if args.lines < 0:
        raise ValueError("--lines must be zero or more")
    path = args.file or load_settings().matrix_log_path
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in deque(stream, maxlen=args.lines):
                print(line, end="")
            if args.follow:
                while True:
                    line = stream.readline()
                    if line:
                        print(line, end="", flush=True)
                    else:
                        time.sleep(0.25)
    except KeyboardInterrupt:
        return 130
    return 0


def _call(args, verb, payload):
    try:
        settings = load_settings()
        port = args.port if args.port is not None else settings.port
        token = settings.cli_token
        if not token:
            raise ValueError("set MATRIX_CLI_TOKEN to the token configured on the local server")
        status, result = request(port, token, verb, payload)
    except (OSError, http.client.HTTPException):
        status, result = 503, {"error": "could not reach the local Matrix server"}
    ok = 200 <= status < 300
    invite_server = getattr(args, "invite", None)
    if ok and verb == "nodes.pair" and invite_server:
        from .node.connect import invitation

        result["invitation"] = invitation(invite_server, result["code"], args.ssh or "")
        if not args.json:
            print(result["invitation"])
            return 0
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif not ok:
        print(result.get("text") or result.get("error") or result.get("say"), file=sys.stderr)
    elif verb == "command":
        if result.get("text"):
            print(result["text"])
        for file in result.get("files", []):
            print(file["text"], end="")
    elif verb == "chat":
        print(result["text"])
        if result.get("needs_confirmation"):
            print("Confirmation required. Respond with another chat message.", file=sys.stderr)
    elif set(result) <= {"ok", "say"}:
        print(result.get("say", "ok"))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def run(args) -> int:
    try:
        return args.terminal_handler(args)
    except (OSError, ValueError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


def register_node(sub):
    for action, fields in {
        "list": (), "pair": (), "approve": ("name",), "remove": ("name",),
        "jobs": (), "cancel": ("id",), "grant": ("name", "capability"),
        "revoke": ("name", "capability"),
    }.items():
        command = sub.add_parser(action, help=f"{action} on the main Matrix server")
        _options(command)
        if action == "pair":
            command.add_argument("--invite", metavar="SERVER_URL", help="print a copyable node invitation")
            command.add_argument("--ssh", metavar="USER@HOST", help="offer an optional SSH destination in the invitation")
        for field in fields:
            command.add_argument(field)
        command.set_defaults(terminal_handler=_node_control, node_fields=fields)


def _node_control(args):
    if args.node_action == "pair":
        from .node.connect import server_address, validate_destination

        if args.ssh and not args.invite:
            raise ValueError("--ssh requires --invite SERVER_URL")
        if args.invite:
            server_address(args.invite)
        validate_destination(args.ssh or "")
    action = {"grant": "allow", "revoke": "deny"}.get(args.node_action, args.node_action)
    return _call(args, f"nodes.{action}", {
        field: getattr(args, field) for field in args.node_fields
    })
