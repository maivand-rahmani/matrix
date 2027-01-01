"""Edit the CLI's dotenv file without printing its values."""

from __future__ import annotations

import getpass
import re
import sys
from pathlib import Path

_KEY = re.compile(r"[A-Z][A-Z0-9_]*")


def read(path) -> dict:
    from dotenv import dotenv_values

    with Path(path).open(encoding="utf-8") as stream:
        return dict(dotenv_values(stream=stream, interpolate=False))


def register(sub):
    config = sub.add_parser("config", help="manage settings in the dotenv file")
    actions = config.add_subparsers(dest="config_action", required=True, metavar="<action>")
    actions.add_parser("list", help="list configured variable names")
    set_value = actions.add_parser("set", help="set a value without echoing it")
    set_value.add_argument("key")
    set_value.add_argument("--stdin", action="store_true", help="read the value from stdin")
    unset = actions.add_parser("unset", help="remove a configured variable")
    unset.add_argument("key")
    config.set_defaults(terminal_handler=run)


def run(args) -> int:
    from dotenv import set_key, unset_key

    path = Path(args.env_file or ".env")
    values = read(path)
    if args.config_action == "list":
        for key in sorted(values):
            print(key)
        return 0
    if not _KEY.fullmatch(args.key):
        raise ValueError("use an uppercase environment variable name")
    if args.config_action == "unset":
        if args.key in values:
            unset_key(str(path), args.key)
        return 0
    if args.stdin:
        value = sys.stdin.read().rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise ValueError("use --stdin when running without a terminal")
        value = getpass.getpass(f"{args.key} (hidden): ")
    if "\0" in value or "\n" in value or "\r" in value:
        raise ValueError("a setting must fit on one line")
    set_key(str(path), args.key, value)
    return 0
