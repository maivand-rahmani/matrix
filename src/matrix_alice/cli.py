"""Command-line entry point for Matrix setup, administration, and runtime control."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import sys

from . import (
    __version__, config_commands, installation, shortcuts, terminal_commands, terminal_help,
    terminal_views,
)
from .integrations.yandex import DEFAULT_OUT, DEFAULT_QR
from .terminal_ui import Style, clean, line, problem


# The same actions as the Telegram commands; "help" lists them all.
MANAGEMENT = {
    "goals": "long goals: list, add, show, pause, answer",
    "models": "which model serves which process",
    "providers": "model providers and their keys",
    "autonomy": "how much Matrix does on its own",
    "alwayson": "voice availability preference and observed state",
    "limits": "daily limits of background work",
    "executor": "who does the long server steps",
    "nodes": "your other computers",
    "ext": "extensions",
    "memory": "what Matrix remembers",
    "events": "recent events and watched repositories",
    "usage": "model calls, tokens and money",
    "status": "the current state",
    "history": "what was changed and when",
    "help": "all management commands",
}


def load_settings():
    from .config import load_settings as load

    return load()


def _run_manage(area: str, words: list) -> int:
    if any(word in ("-h", "--help") for word in words):
        print(terminal_help.area_help(terminal_help.program_name(), area))
        return 0
    from .control_setup import open_console

    console, db = open_console(load_settings())
    try:
        # Keys are typed here, hidden, and never go through a chat.
        if area == "providers" and words[:1] == ["key"] and len(words) == 2:
            provider = console.hub.providers().get(words[1])
            if provider is None or not provider.secret:
                problem("no such provider, or it needs no key",
                        f"{terminal_help.program_name()} providers list")
                return 1
            return _store_secret(lambda value: console.secrets.set(provider.secret, value))
        if area == "ext" and words[:1] == ["secret"] and len(words) == 3:
            return _store_secret(
                lambda value: console.extensions.set_secret(words[1], words[2], value)
            )
        if area == "events" and words[:1] == ["token"]:
            return _store_secret(lambda value: console.secrets.set("github", value))
        reply = console.run(words if area == "help" and words else [area, *words])
        _print_reply(reply.text)
        if not reply.ok and area != "help":
            print(f"  try: {terminal_help.program_name()} {area} --help", file=sys.stderr)
        return 0 if reply.ok else 1
    finally:
        db.close()


def _print_reply(text: str) -> None:
    """A console answer; on a terminal its marks and headings stand out."""
    style = Style()
    for row in clean(text).split("\n"):
        head, rest = row[:1], row[1:]
        if head in ("✓", "✗"):
            row = style.paint(head, "green" if head == "✓" else "red") + rest
        elif row.endswith(":") and not row.startswith(" "):
            row = style.bold(row)
        print(row)


def _store_secret(save) -> int:
    value = getpass.getpass("key (hidden): ").strip()
    if not value:
        print("nothing entered, nothing changed")
        return 1
    try:
        save(value)
    except ValueError as exc:
        print(f"not saved: {clean(str(exc))}")
        return 1
    print("saved")
    return 0


def build_parser() -> argparse.ArgumentParser:
    prog = terminal_help.program_name()
    parser = terminal_help.RootParser(prog=prog)
    parser.add_argument("--env-file", help="load settings from this dotenv file before running")
    parser.add_argument("--local", action="store_true", help="run locally even on a paired node")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", parser_class=terminal_help.Parser)

    serve = sub.add_parser("serve", help="run the webhook server")
    serve.add_argument("--host", default=None, help="bind host (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=None, help="bind port (default 8080)")

    yandex = sub.add_parser("yandex", help="direct Yandex Station tools")
    yandex.set_defaults(station=None)
    yandex_sub = yandex.add_subparsers(dest="yandex_action", metavar="<action>")
    yandex.set_defaults(yandex_action="devices")
    devices = yandex_sub.add_parser("devices", help="list Yandex devices")
    devices.add_argument("--station", default=None)
    command = yandex_sub.add_parser("command", help="send a text command to Alice")
    command.add_argument("text", nargs="+")
    command.add_argument("--station", default=None)
    say = yandex_sub.add_parser("say", help="make the station speak text")
    say.add_argument("text", nargs="+")
    say.add_argument("--station", default=None)
    test_speech = yandex_sub.add_parser(
        "test-speech", help="check whether the station cuts long phrases"
    )
    test_speech.add_argument("--station", default=None)

    login = sub.add_parser("login", help="one-time QR login for a Yandex x-token")
    login.add_argument("--out", help="where to save the x-token (defaults to YANDEX_X_TOKEN_PATH if set)")
    login.add_argument("--qr", default=DEFAULT_QR, help="where to save the QR image")
    login.add_argument("--no-open", action="store_true", help="do not open the QR image")

    stats = sub.add_parser("stats", help="print request metrics summary")
    stats.add_argument("window", nargs="?", type=int, metavar="DAYS",
                       help="window in days (default 7)")
    stats.add_argument("--days", type=int, default=7, help=argparse.SUPPRESS)
    stats.add_argument("--json", action="store_true", help="emit a JSON object")

    init = sub.add_parser("init", help="create .env and your workspace files")
    init.add_argument("folder", nargs="?", default=".")
    init.add_argument("--native", action="store_true", help="configure a native, headless install")

    onboard = sub.add_parser("onboard", help="initialize a native, headless installation")
    onboard.add_argument("folder", nargs="?", default=".")
    onboard.set_defaults(native=True)

    sub.add_parser("doctor", help="check the settings and what is reachable")

    for name, about in MANAGEMENT.items():
        area = sub.add_parser(
            name, help=about, usage=f"{prog} {name} [words ...]",
            description=about[:1].upper() + about[1:] + ".",
            epilog=terminal_help.area_help(prog, name),
        )
        area.add_argument("words", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)

    node = sub.add_parser("node", help="run a Matrix Node or manage paired devices")
    node.set_defaults(json=False)
    node_sub = node.add_subparsers(dest="node_action", metavar="<action>")
    node.set_defaults(node_action="status")
    connect = node_sub.add_parser("connect", help="guided pairing and foreground start")
    connect.add_argument("--name", default="", help="name for this device (default: host name)")
    connect.add_argument("--join-only", action="store_true", help="pair without starting the worker")
    start = node_sub.add_parser(
        "start", help="secondary mode: pair with your main Matrix and wait for its jobs"
    )
    join = node_sub.add_parser("join", help="only register with your main Matrix")
    for command, required in ((start, False), (join, True)):
        command.add_argument("--server", required=required,
                             help="https://host or http://tailscale-host:8080")
        command.add_argument("--code", required=required, help="one-time code from `nodes pair`")
        command.add_argument("--name", default="", help="device name (default: host name)")
        command.add_argument("--allow-shell", action="store_true",
                             help="let the main Matrix run any command here")
        command.add_argument("--allow-opencode", action="store_true", help="let it use OpenCode here")
        command.add_argument("--read", action="append", default=[], metavar="FOLDER",
                             help="folder it may read")
        command.add_argument("--write", action="append", default=[], metavar="FOLDER",
                             help="folder it may write to")
    run = node_sub.add_parser("run", help="wait for jobs")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--background", action="store_true",
                      help="run the node as a background user service and return")
    mode.add_argument("--stop", action="store_true",
                      help="stop the background user service")
    for word in ("allow", "deny"):
        change = node_sub.add_parser(word, help=f"{word} something on this device")
        change.add_argument("what", choices=("shell", "opencode", "read", "write", "command"))
        change.add_argument("value", nargs="?", default="", help="folder, or NAME=command")
    status = node_sub.add_parser("status", help="show the server and what this device allows")
    status.add_argument("--json", action="store_true", help="emit a JSON object")

    main = node_sub.add_parser("main", help="configure owner commands over SSH to the main Matrix")
    main_choice = main.add_mutually_exclusive_group()
    main_choice.add_argument("destination", nargs="?", help="SSH host alias or user@host")
    main_choice.add_argument("--clear", action="store_true", help="remove the SSH destination")

    terminal_commands.register_node(node_sub)
    terminal_commands.register(sub)
    config_commands.register(sub)

    return parser


def _run_init(args) -> int:
    from .setup_commands import init_project

    created = init_project(args.folder, native=args.native)
    print("\n".join(f"created {path}" for path in created) or "nothing to create")
    prog = terminal_help.program_name()
    if args.native:
        print(f"Next: set a model provider, then run `{prog} --env-file PATH runtime start`.")
    else:
        print(f"Next: fill in .env and data/workspace/*.md, then run `{prog} doctor`.")
    return 0


def _run_doctor() -> int:
    from .setup_commands import MISSING, check_settings

    rows = check_settings(load_settings())
    style = Style()
    found = installation.env_file()
    if found:
        print(style.dim(f"Settings from {found}"))
    print("\n".join(terminal_views.doctor(rows, style)))
    return 1 if any(state == MISSING for state, _, _ in rows) else 0


def _run_node(args) -> int:
    from .node.agent import Agent, offered

    agent = Agent()
    try:
        if args.node_action == "connect":
            from .node.connect import connect

            try:
                return connect(agent, join_only=args.join_only, name=args.name)
            except EOFError:
                print("\nConnection cancelled.", file=sys.stderr)
                return 1
        if args.node_action == "main":
            if args.clear or args.destination:
                agent.set_main_ssh(args.destination or "")
            print(line(agent.main_ssh()) or "Main SSH destination is not configured.")
            return 0
        if args.node_action in ("allow", "deny"):
            found = agent.allow(args.what, args.value, on=args.node_action == "allow")
            print("this device offers: " + ", ".join(found))
            return 0
        if args.node_action == "status":
            config = agent.load()
            capabilities = offered(config.get("allow") or {})
            if args.json:
                print(json.dumps({"server": config.get("server"), "name": config.get("name"),
                                  "capabilities": capabilities}, ensure_ascii=False))
            else:
                style = Style()
                print("\n".join(style.table([
                    ("server", config.get("server") or ("not joined", "yellow")),
                    ("name", config.get("name") or "-"),
                    ("this device offers", ", ".join(capabilities) or "nothing"),
                ], indent=0)))
                if not config.get("server"):
                    print(style.dim(
                        f"To join your main Matrix: {terminal_help.program_name()} node connect"
                    ))
            return 0
        if args.node_action in ("start", "join"):
            for what, value in (
                *(("shell", "") for _ in [1] if args.allow_shell),
                *(("opencode", "") for _ in [1] if args.allow_opencode),
                *(("read", folder) for folder in args.read),
                *(("write", folder) for folder in args.write),
            ):
                agent.allow(what, value)
            if args.server or args.code:
                if not (args.server and args.code):
                    problem("give both --server and --code")
                    return 2
                name = agent.join(args.server, args.code, args.name)
                print(f"joined as {name}. Now approve it in your main Matrix: /nodes approve {name}")
            elif args.node_action == "start" and not agent.load().get("server") and _at_a_terminal():
                from .node.connect import connect

                return connect(agent, name=args.name)
            print("this device offers: " + ", ".join(offered(agent.load().get("allow") or {})))
            print(f"change it with `node allow` / `node deny`, or in {agent.folder / 'config.json'}")
            if args.node_action == "join":
                return 0
        if args.node_action == "run":
            if getattr(args, "stop", False):
                from .node.service import stop

                print("\n".join(stop()))
                return 0
            if getattr(args, "background", False):
                if not agent.load().get("token"):
                    raise ValueError("not joined yet: run `matrix node connect` first")
                from .node.service import start

                print("\n".join(start(agent.folder)))
                return 0
        agent.run()
    except KeyboardInterrupt:
        pass
    except (ValueError, RuntimeError, OSError) as exc:
        problem(str(exc))
        return 1
    return 0


def _build_yandex_cli(args):
    from .integrations.yandex.quasar import YandexQuasar

    settings = load_settings()
    station_id = args.station or settings.yandex_station_id
    return YandexQuasar(
        token=settings.yandex_x_token or None,
        station_id=station_id,
        session_path=settings.yandex_session_path,
        token_path=settings.yandex_x_token_path,
        phrase_limit=settings.yandex_phrase_limit,
    )


# One phrase of about 300 characters that ends in a word easy to listen for.
SPEECH_TEST = (
    "Проверка длинной фразы: "
    + ", ".join(f"это часть номер {number}" for number in range(1, 15))
    + ", конец проверки."
)


def _run_yandex(args) -> int:
    client = _build_yandex_cli(args)
    if not client.available:
        problem("Yandex x-token is not configured", f"{terminal_help.program_name()} login")
        return 2
    if args.yandex_action == "devices":
        data = client.devices()
        rows = []
        for house in data.get("households") or []:
            for device in house.get("all") or []:
                qinfo = device.get("quasar_info") or {}
                if qinfo.get("device_id") or "станц" in (device.get("name") or "").lower():
                    rows.append((
                        device.get("name") or "-", device.get("id") or "-",
                        device.get("item_type") or "-", qinfo.get("device_id") or "-",
                        ("yes", "green") if device.get("online") else ("no", "yellow"),
                    ))
        style = Style()
        headers = ("name", "id", "type", "platform id", "online")
        print("\n".join(style.table(rows, headers, indent=0)) if rows else "No stations found.")
        return 0
    if args.yandex_action == "command":
        client.send_command(" ".join(args.text))
        print("command sent")
        return 0
    if args.yandex_action == "say":
        count = client.say(" ".join(args.text))
        print(f"sent {count} phrase(s)")
        return 0
    if args.yandex_action == "test-speech":
        client.say(SPEECH_TEST, limit=len(SPEECH_TEST))
        print(
            f"Sent one phrase of {len(SPEECH_TEST)} characters.\n"
            "If the speaker said «конец проверки», set YANDEX_PHRASE_LIMIT=500 "
            "in .env.\nIf it stopped earlier, keep the default (100)."
        )
        return 0
    return 2


def _run_stats(args) -> int:
    from .integrations.storage import MetricsStore, SqliteDatabase
    from .services.metrics import MetricsService

    days = args.window if args.window is not None else args.days
    if days < 1:
        problem("the window must be at least one day",
                f"{terminal_help.program_name()} stats 7")
        return 2
    settings = load_settings()
    try:
        db = SqliteDatabase(settings.storage_path)
        try:
            metrics = MetricsService(settings, MetricsStore(db))
            summary = metrics.summary(days)
        finally:
            db.close()
    except Exception as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        else:
            problem(f"could not read the metrics: {exc}", f"{terminal_help.program_name()} doctor")
        return 1
    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print("\n".join(terminal_views.stats(summary, days, Style())))
    return 0


def main(argv=None) -> int:
    typed = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        return _main(parser, typed)
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    except BrokenPipeError:
        # The reader went away (`matrix logs | head`); nothing is wrong.
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except EOFError:
        problem("nothing was typed, so nothing was changed")
        return 1
    except Exception as exc:
        if os.environ.get("MATRIX_DEBUG") == "1" or _runs_the_server(typed):
            raise
        problem(str(exc) or type(exc).__name__, "set MATRIX_DEBUG=1 to see the details")
        return 1


def _runs_the_server(words: list) -> bool:
    """A server that crashes must keep its traceback for the logs."""
    return not words or "serve" in words or "start" in words or "run" in words


def _main(parser, typed: list) -> int:
    words = shortcuts.expand(typed, _commands(parser))
    args = parser.parse_args(words)
    if args.command is None and not words and _at_a_terminal():
        parser.print_help()
        return 0
    routed = _route_node_command(args, words, parser)
    if routed is not None:
        return routed

    previous = {}
    found = None if args.command == "config" else args.env_file or installation.env_file()
    if found:
        try:
            values = config_commands.read(found)
        except FileNotFoundError:
            problem(f"there is no settings file at {found}",
                    f"{terminal_help.program_name()} init")
            return 1
        except (OSError, ValueError, ImportError) as exc:
            # The file found by itself is a convenience; one you named is not.
            if args.env_file:
                problem(f"could not read {found}: {getattr(exc, 'strerror', None) or exc}")
                return 1
            values = {}
        previous = {
            key: value for key, value in values.items()
            if key not in os.environ and value is not None
        }
        os.environ.update(previous)
    try:
        return _dispatch(args, parser)
    finally:
        for key in previous:
            os.environ.pop(key, None)


def _commands(parser) -> set:
    return {
        name for action in parser._actions
        if isinstance(action, argparse._SubParsersAction) for name in action.choices
    }


def _at_a_terminal() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _route_node_command(args, words, parser) -> int | None:
    from .node.agent import Agent
    from .node.control import LOCAL_NODE_ACTIONS, forward

    if args.local or os.environ.get("MATRIX_CLI_LOCAL") == "1":
        return None
    if args.command == "node" and args.node_action in LOCAL_NODE_ACTIONS:
        return None
    if _stays_here(args):
        return None
    agent = Agent()
    try:
        destination = agent.main_ssh()
        if not destination and not agent.load().get("server"):
            return None
        if args.command is None:
            parser.print_help()
            return 0
        if not destination and _at_a_terminal():
            print("This computer is a node. How do you reach the main Matrix over SSH?",
                  file=sys.stderr)
            destination = input("SSH destination (user@host): ").strip()
            if destination:
                agent.set_main_ssh(destination)
        if not destination:
            problem("this computer is a node and does not know how to reach the main Matrix",
                    "matrix node main USER@HOST  (or --local for this computer)")
            return 2
        secret = (
            (args.command, tuple(getattr(args, "words", [])[:1])) in {
                ("providers", ("key",)), ("ext", ("secret",)), ("events", ("token",)),
            }
            or (args.command == "config" and args.config_action == "set" and not args.stdin)
        )
        # A conversation needs the terminal at the other end.
        talk = args.command == "chat" and not args.text and not (args.cancel or args.new)
        return forward(destination, words, tty=secret or (talk and _at_a_terminal()))
    except (OSError, ValueError, AttributeError) as exc:
        problem(str(exc))
        return 1


def _stays_here(args) -> bool:
    """Commands about this computer, which a node never sends to the main one."""
    if args.command in ("update", "init", "onboard", "serve"):
        return True
    if args.command == "runtime" and args.runtime_action == "start":
        return True
    return args.command in MANAGEMENT and any(word in ("-h", "--help") for word in args.words)


def _dispatch(args, parser) -> int:
    if hasattr(args, "terminal_handler"):
        return terminal_commands.run(args)

    if args.command in (None, "serve"):
        settings = load_settings()
        changes = {}
        if getattr(args, "host", None):
            changes["host"] = args.host
        if getattr(args, "port", None) is not None:
            changes["port"] = args.port
        if changes:
            settings = settings.with_overrides(**changes)
        return terminal_commands.serve(settings)

    if args.command in ("init", "onboard"):
        return _run_init(args)

    if args.command in MANAGEMENT:
        return _run_manage(args.command, args.words)

    if args.command == "node":
        return _run_node(args)

    if args.command == "doctor":
        return _run_doctor()

    if args.command == "stats":
        return _run_stats(args)

    if args.command == "yandex":
        return _run_yandex(args)

    if args.command == "login":
        from .integrations.yandex import login

        return login(args.out or os.environ.get("YANDEX_X_TOKEN_PATH") or DEFAULT_OUT, args.qr, args.no_open)

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
