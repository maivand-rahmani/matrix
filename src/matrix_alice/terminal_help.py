"""What `--help` says: grouped commands, examples, field names and typo hints."""

from __future__ import annotations

import argparse
import difflib
import os
import sys

from .terminal_ui import Style, problem


TITLE = "Matrix — your assistant: server, chat, background work and devices."

# Every command belongs to one group; the one-line texts come from the parsers.
GROUPS = (
    ("Start here", ("init", "onboard", "login", "config", "doctor")),
    ("Server", ("serve", "runtime", "logs", "update", "stats")),
    ("Assistant", ("chat", "screen", "goals", "memory", "events", "status", "history", "usage")),
    ("Behaviour", ("models", "providers", "autonomy", "alwayson", "limits", "executor", "ext")),
    ("Devices", ("nodes", "node", "yandex")),
    ("For scripts", ("control", "command", "publish", "help")),
)

EXAMPLES = (
    ("matrix doctor", "check the setup"),
    ("matrix screen today", "what is on today"),
    ('matrix chat "what is on my calendar?"', "talk to the assistant"),
    ("matrix task add Buy milk", "add a task"),
    ('matrix goals add "Learn Spanish | 30 min a day"', "a long goal"),
)

OPTIONS = (
    ("--env-file PATH", "load settings from this dotenv file"),
    ("--local", "run here, even on a paired node"),
    ("--version", "show the version"),
    ("-h, --help", "show this help"),
)

# The management commands take free words; these are the forms the console reads.
AREAS = {
    "goals": (
        "goals list [all]",
        "goals show N",
        'goals add "Title | description | criterion; criterion"',
        "goals pause | resume | done | cancel N",
        'goals direction N "text"',
        "goals priority N 1-3",
        "goals deadline N YYYY-MM-DD",
        "goals auto N off | observe | assist | act | default",
        'goals answer STEP "text"',
        "goals ok STEP   goals no STEP",
        "goals journal N",
    ),
    "models": (
        "models roles",
        "models providers",
        "models list PROVIDER [filter]",
        "models refresh PROVIDER",
        "models set ROLE|all PROVIDER/MODEL [effort]",
        "models effort ROLE LEVEL",
        "models fallback ROLE a,b|-",
        "models reset ROLE",
        "models paid on | off",
        "models test ROLE",
        "models price PROVIDER/MODEL INPUT OUTPUT      ($ per 1M tokens)",
    ),
    "providers": (
        "providers list",
        "providers add NAME openai|responses|anthropic URL [billing]",
        "providers enable | disable NAME",
        "providers billing NAME subscription | paid | local | free",
        "providers key NAME                            (typed here, hidden)",
    ),
    "autonomy": ("autonomy [off | observe | assist | act]",),
    "alwayson": ("alwayson [status | on | off | pause | resume]",),
    "limits": ("limits [NAME NUMBER]",),
    "executor": ("executor [opencode | node:NAME | ext:NAME]",),
    "nodes": (
        "nodes list",
        "nodes pair",
        "nodes approve | remove NAME",
        "nodes allow | deny NAME ACTION",
        "nodes run NAME ACTION [input]",
        "nodes jobs",
        "nodes cancel N",
    ),
    "ext": (
        "ext list",
        "ext show | enable | disable | check NAME",
        "ext set NAME KEY VALUE",
        "ext secret NAME KEY                           (typed here, hidden)",
    ),
    "memory": (
        "memory list",
        "memory notes",
        "memory disputed",
        "memory confirm | forget N",
    ),
    "events": (
        "events list",
        "events repos [add | remove OWNER/REPO]",
        "events token                                  (GitHub token, typed hidden)",
    ),
    "usage": ("usage [DAYS]",),
    "status": ("status",),
    "history": ("history",),
    "help": ("help",),
}

_SCOPE = "[scope=chat|channel|user]"
_AGENT_KEY = "key=agent|agent_model|direct_model"
_WHEN = "text=\"...\"  (a Russian phrase with the date and time)"

# KEY=VALUE fields of `matrix control AREA ACTION`.
FIELDS = {
    "agents.set": f"{_AGENT_KEY} value= {_SCOPE}",
    "agents.reset": f"{_AGENT_KEY} {_SCOPE}",
    "autonomy.level": "level=off|observe|assist|act",
    "autonomy.limit": "name= value=",
    "autonomy.executor": "executor=opencode|node:NAME|ext:NAME",
    "calendar.add": _WHEN,
    "calendar.delete": "id=",
    "ext.enable": "id= fingerprint=",
    "ext.disable": "id=",
    "ext.check": "id=",
    "goal.add": "text= [description=] [criteria=\"a; b\"] [priority=1-3] [deadline=YYYY-MM-DD]",
    "goal.update": (
        "id= [title=] [description=] [criteria=] [priority=1-3] [deadline=YYYY-MM-DD] "
        "[autonomy=] [direction=]"
    ),
    "goal.pause": "id=",
    "goal.resume": "id=",
    "goal.done": "id=",
    "goal.cancel": "id=",
    "job.show": "id=",
    "job.retry": "id=",
    "job.drop": "id=",
    "matrix.role.set": "role= and any of model=PROVIDER/MODEL effort= fallback= max_tokens=",
    "matrix.role.reset": "role=",
    "matrix.paid": "enabled=on|off",
    "matrix.provider.toggle": "id= enabled=on|off",
    "matrix.provider.billing": "id= billing=subscription|paid|local|free",
    "memory.add": "text=",
    "memory.delete": "id=",
    "nodes.list": "",
    "nodes.jobs": "",
    "nodes.pair": "",
    "nodes.approve": "name=",
    "nodes.remove": "name=",
    "nodes.allow": "name= capability=",
    "nodes.deny": "name= capability=",
    "nodes.cancel": "id=",
    "note.add": "text=",
    "note.edit": "id= text=",
    "note.delete": "id=",
    "notify.set": "enabled=on|off",
    "notify.quiet": "start=HH:MM end=HH:MM  (both empty to clear)",
    "pref.set": (
        "key=response_style|avoid_tech|prefer_telegram|quiet|quiet_start|quiet_end|timezone "
        "value=  (or key=quiet_hours start= end=)"
    ),
    "profile.link": "code=",
    "profile.unlink": "",
    "reminder.add": _WHEN,
    "reminder.snooze": "id=",
    "reminder.delete": "id=",
    "run.options": "",
    "run.prepare": "--input-json OBJECT",
    "run.browse": "target= path=",
    "run.confirm": "token=",
    "run.get": "id=",
    "run.retry": "id=",
    "run.cancel": "id=",
    "sessions.stop": "",
    "settings.voice": "value=off|auto|on",
    "settings.style": "value=short|normal|detailed",
    "settings.keyboard": "value=on|off",
    "settings.new": "",
    "speaker.key": "key=prev|pause|resume|next|down|up",
    "speaker.command": "text=",
    "speaker.say": "text=",
    "step.ok": "id=",
    "step.no": "id=",
    "step.skip": "id=",
    "step.answer": "id= text=",
    "task.add": "text=",
    "task.done": "id=",
    "task.reopen": "id=",
    "task.delete": "id=",
    "watch.now": "",
    "watch.pause": "",
    "watch.resume": "",
    "weather.city": "text=",
}


def program_name(argv0: str | None = None) -> str:
    """The name the person typed: `matrix`, or the long `matrix-alice`."""
    name = os.path.basename(sys.argv[0] if argv0 is None else argv0)
    return "matrix-alice" if name == "matrix-alice" else "matrix"


def _kind(dest: str) -> str:
    if dest.endswith("_action") or dest == "action":
        return "action"
    return dest if dest in ("command", "area", "name", "what") else "value"


class Parser(argparse.ArgumentParser):
    """argparse with errors that name the mistake and the way out."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        super().__init__(*args, **kwargs)

    def _check_value(self, action, value):
        if action.choices is None or value in action.choices:
            return
        choices = [str(choice) for choice in action.choices]
        message = f"unknown {_kind(action.dest)} {str(value)!r}"
        close = difflib.get_close_matches(str(value), choices, n=3, cutoff=0.6)
        if close:
            message += " — did you mean " + " or ".join(close) + "?"
        elif len(choices) <= 12:
            message += " (choose from " + ", ".join(choices) + ")"
        raise argparse.ArgumentError(None, message)

    def error(self, message):
        required = "the following arguments are required: "
        hint = f"{self.prog} --help"
        if message.startswith(required):
            # Something is missing: show what this command takes.
            self.print_help(sys.stderr)
            print(file=sys.stderr)
            message, hint = "missing " + message[len(required):], ""
        problem(message, hint)
        self.exit(2)


class RootParser(Parser):
    """The first screen: commands grouped by what you want to do."""

    def format_help(self) -> str:
        style = Style()
        about = {}
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                about.update({item.dest: item.help or "" for item in action._choices_actions})
        groups = list(GROUPS)
        grouped = {name for _, names in GROUPS for name in names}
        if set(about) - grouped:
            groups.append(("Other", tuple(name for name in about if name not in grouped)))

        lines = [TITLE, "", f"Usage: {self.prog} <command> [options]"]
        shown = [(title, [name for name in names if name in about]) for title, names in groups]
        # One table for all groups keeps the descriptions in one column.
        table = iter(style.table(
            [((name, "cyan"), about[name]) for _, names in shown for name in names]
        ))
        for title, names in shown:
            if names:
                lines += ["", style.heading(title), *(next(table) for _ in names)]
        from .shortcuts import EXAMPLES as short_forms

        lines += ["", style.heading("Short forms"), *(
            "  " + "   ".join(f"{self.prog} {form}" for form in row) for row in short_forms
        )]
        lines += ["", style.heading("Options"), *style.table(OPTIONS)]
        examples = [
            (command.replace("matrix", self.prog, 1), (note, "dim"))
            for command, note in EXAMPLES
        ]
        lines += ["", style.heading("Examples"), *style.table(examples)]
        lines += ["", f"Help for one command: {self.prog} <command> --help", ""]
        return "\n".join(lines)


def area_help(prog: str, area: str) -> str:
    return "\n".join(["Forms:", *(f"  {prog} {form}" for form in AREAS[area])])


def field_help(prog: str, verb: str) -> str:
    area, action = verb.split(".", 1)
    fields = FIELDS.get(verb)
    if fields is None:
        return "Give the fields as KEY=VALUE."
    if not fields:
        return f"This action takes no fields:\n  {prog} control {area} {action}"
    return f"Fields:\n  {fields}\n\nRun:\n  {prog} control {area} {action} KEY=VALUE ..."
