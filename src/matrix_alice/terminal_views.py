"""What the local server answers, laid out for a person.

The server speaks JSON; `--json` passes it through untouched. Everything here is
for the other case. An answer this module does not know is still listed field by
field, so nothing the server sends is ever hidden or dumped as raw JSON.
"""

from __future__ import annotations

from .terminal_ui import Style, line

# What a refusal code means and, when there is one, what to do about it.
REFUSALS = {
    "off": ("that part of Matrix is switched off on the server", "matrix doctor"),
    "bad_value": ("one of the values is not accepted", "check the field values with --help"),
    "stale": ("this changed since you last looked", "read it again, then retry"),
    "gone": ("nothing with that id or name", "list the current ones first"),
    "bad_request": ("the server did not understand the request", "check the fields with --help"),
    "empty": ("a required value is missing", "check the fields with --help"),
    "past": ("that time is already in the past", ""),
    "watch_busy": ("a check is already running", "try again in a moment"),
    "unavailable": ("that is not available on this server", ""),
    "speaker_off": ("the speaker is not connected", "matrix login"),
    "speaker_failed": ("the speaker did not accept it", ""),
    "no_time": ("no time found in that text", "say when, or pass at=..."),
    "no_event": ("no event found in that text", ""),
    "no_city": ("that city was not found", ""),
    "failed": ("the operation failed", "matrix logs"),
    "ext_changed": ("the extension changed since it was shown", "matrix ext show ID"),
    "unknown_command": ("the server does not know that command", "matrix command --help"),
    "unknown_screen": ("the server does not know that screen", "matrix screen --help"),
    "unknown_action": ("the server does not know that operation", "matrix control --help"),
    "telegram_profile_required": (
        "this needs a linked Telegram profile",
        "matrix control profile link code=CODE",
    ),
}
_SAID = {
    "added": "Added",
    "saved": "Saved",
    "goal_added": "Goal added",
    "snoozed": "Snoozed",
    "stopping": "Stopping",
    "speaker_sent": "Sent to the speaker",
    "remembered": "Remembered",
    "new_chat": "Started a new conversation",
    "sent": "Sent",
    "checking": "Checking",
    "ok": "Done",
}
_STATES = {
    "ok": ("ok", "done", "active", "online", "approved", "enabled", "running", "ready"),
    "bad": ("failed", "error", "broken", "blocked", "lost"),
    "warn": ("pending", "waiting", "queued", "paused", "unresolved", "cancelled"),
    "off": ("disabled", "off", "offline", "dropped", "dismissed"),
}
_LABELS = {"id": "ID", "cost_usd": "cost $", "ru": "RU", "en": "EN"}


def refusal(result: dict) -> tuple[str, str]:
    """The message and the hint for an answer that was not a success."""
    for key in ("text", "error", "say", "code"):
        value = result.get(key)
        if value:
            value = str(value)
            if value in REFUSALS:
                return REFUSALS[value]
            return value, ""
    return "the server refused the request", "matrix logs"


def render(verb: str, payload: dict, result: dict, ui: Style) -> list[str]:
    """Lines for a successful answer."""
    view = _VERBS.get(verb)
    if verb == "screen":
        view = _SCREENS.get(payload.get("name"))
    if view is not None:
        return view(result, ui)
    return _generic(result, ui)


# -- small pieces ---------------------------------------------------------


def _done(ui: Style, text: str) -> list[str]:
    return [f"{ui.mark('ok')} {text}"]


def _section(ui: Style, title: str, lines: list[str], note: str = "") -> list[str]:
    return ["", ui.heading(title, note), *lines] if lines else []


def _empty(ui: Style, text: str) -> list[str]:
    return [f"  {ui.dim(text)}"]


def _state(value) -> str:
    value = str(value or "").lower()
    for mark, names in _STATES.items():
        if value in names:
            return mark
    return "off"


def _status(ui: Style, value) -> tuple[str, str]:
    """A table cell for a status word, coloured by what it means."""
    color = {"ok": "green", "bad": "red", "warn": "yellow", "off": "dim"}[_state(value)]
    return (str(value or "-"), color)


def _label(key) -> str:
    key = str(key)
    return _LABELS.get(key, key.replace("_", " "))


def _scalar(value) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return "-"
    if value is True:
        return "yes"
    if value is False:
        return "no"
    if isinstance(value, float):
        return f"{value:g}"
    return line(value)


def _flat(value) -> str:
    """Any value on one line."""
    if isinstance(value, dict):
        return ", ".join(f"{_label(k)}: {_flat(v)}" for k, v in value.items()) or "-"
    if isinstance(value, (list, tuple)):
        return ", ".join(_flat(item) for item in value) or "-"
    return _scalar(value)


def _pairs(ui: Style, values: dict, indent: int = 2) -> list[str]:
    rows = [((_label(key), "dim"), _flat(value)) for key, value in values.items()]
    return ui.table(rows, indent=indent)


def _records(ui: Style, rows: list[dict], columns=(), indent: int = 2) -> list[str]:
    """A list of similar objects as one table."""
    columns = columns or list(dict.fromkeys(key for row in rows for key in row))
    body = []
    for row in rows:
        body.append([
            _status(ui, row.get(key)) if key == "status" else _flat(row.get(key))
            for key in columns
        ])
    return ui.table(body, headers=[_label(key) for key in columns], indent=indent)


def _generic(result: dict, ui: Style) -> list[str]:
    values = {key: value for key, value in result.items() if key != "ok"}
    lines = []
    said = values.pop("say", None)
    if said is not None:
        text = _SAID.get(str(said), line(said))
        if "id" in values:
            text += f" (#{_scalar(values.pop('id'))})"
        lines += _done(ui, text)
    for key in ("result", "text"):
        if isinstance(values.get(key), str):
            lines += ui.wrap(values.pop(key), indent=0)
    return lines + _tree(values, ui, 0) or _done(ui, "Done")


def _tree(values: dict, ui: Style, depth: int) -> list[str]:
    indent = 2 * depth
    plain, lines = {}, []
    for key, value in values.items():
        nested = isinstance(value, dict) and value
        records = isinstance(value, list) and value and all(isinstance(v, dict) for v in value)
        if not nested and not records:
            plain[key] = value
    if plain:
        lines += _pairs(ui, plain, indent)
    for key, value in values.items():
        if key in plain:
            continue
        lines.append(" " * indent + ui.bold(_label(key).capitalize()))
        if isinstance(value, dict):
            lines += _tree(value, ui, depth + 1)
        else:
            lines += _records(ui, value, indent=indent + 2)
    return lines


# -- verbs -----------------------------------------------------------------


def _runtime_status(result: dict, ui: Style) -> list[str]:
    version = line(result.get("version"))
    note = ui.dim(f" · version {version}") if version else ""
    return [f"{ui.mark('on')} Matrix is {line(result.get('status') or 'running')}{note}"]


def _runtime_stop(result: dict, ui: Style) -> list[str]:
    return _done(ui, "Matrix is stopping")


def _chat_cancel(result: dict, ui: Style) -> list[str]:
    if result.get("cancelled"):
        return _done(ui, "Cancelled the current turn")
    return [f"{ui.mark('off')} Nothing was running"]


def _chat_new(result: dict, ui: Style) -> list[str]:
    return _done(ui, "Started a new conversation")


def _published(result: dict, ui: Style) -> list[str]:
    number = _scalar(result.get("id"))
    if result.get("duplicate"):
        return [f"{ui.mark('off')} Already published as event #{number}"]
    return _done(ui, f"Event #{number} accepted")


def _node_rows(ui: Style, nodes: list[dict]) -> list[str]:
    rows = [
        (
            ui.mark("on" if node.get("online") else "off"),
            line(node.get("name")),
            "online" if node.get("online") else "offline",
            _status(ui, node.get("status")),
            line(node.get("platform")) or "-",
            _flat(node.get("allowed")),
        )
        for node in nodes
    ]
    return ui.table(rows, headers=("", "name", "link", "status", "platform", "allowed"))


def _nodes_list(result: dict, ui: Style) -> list[str]:
    nodes = result.get("nodes") or []
    if not nodes:
        return [ui.heading("Devices"), *_empty(ui, "None yet. Add one: matrix node pair")]
    lines = [ui.heading("Devices", str(len(nodes))), *_node_rows(ui, nodes)]
    waiting = [node for node in nodes if str(node.get("status")) == "pending"]
    for node in waiting:
        # Approving grants what the device offers, so say what that is.
        offered = _flat(node.get("offered") or ["system.info"])
        lines += ui.wrap(f"{line(node.get('name'))} asks for: {offered}")
        lines.append(ui.dim(f"  To approve: matrix node approve {line(node.get('name'))}"))
    return lines


def _nodes_jobs(result: dict, ui: Style) -> list[str]:
    jobs = result.get("jobs") or []
    if not jobs:
        return [ui.heading("Device jobs"), *_empty(ui, "None")]
    return [
        ui.heading("Device jobs", str(len(jobs))),
        *_records(ui, jobs, ("id", "node", "capability", "status", "result")),
    ]


def _nodes_pair(result: dict, ui: Style) -> list[str]:
    return [
        ui.heading("Pairing code"),
        f"  {ui.paint(line(result.get('code')), 'bold', 'cyan')}",
        "",
        "On the other computer run `matrix node connect`, then give it this code",
        "and the address of this server.",
        ui.dim("One line with both: matrix node pair --invite https://YOUR-SERVER"),
    ]


def _nodes_approve(result: dict, ui: Style) -> list[str]:
    return _done(ui, "Approved") + _pairs(ui, {"granted": result.get("granted")})


def _nodes_allow(result: dict, ui: Style) -> list[str]:
    return _done(ui, "Saved") + _pairs(ui, {"allowed": result.get("allowed")})


# -- screens ---------------------------------------------------------------


def _weather_line(weather: dict | None) -> str:
    if not weather:
        return ""
    parts = [line(weather.get("city"))]
    if weather.get("temp") is not None:
        parts.append(f"{_scalar(weather['temp'])}°")
    parts.append(line(weather.get("words") or weather.get("sky")))
    return " ".join(part for part in parts if part)


_ATTENTION = {
    "approvals": ("approvals waiting", "matrix screen plan"),
    "questions": ("questions waiting", "matrix screen plan"),
    "jobs": ("failed jobs", "matrix screen work"),
    "server": ("server problems", "matrix screen server"),
    "speaker": ("the speaker needs signing in again", "matrix login"),
}


def _today(result: dict, ui: Style) -> list[str]:
    title = " ".join(
        part for part in (line(result.get("date")), line(result.get("time"))) if part
    )
    lines = [ui.heading(title or "Today", _weather_line(result.get("weather")))]
    attention = []
    for item in result.get("attention") or []:
        text, command = _ATTENTION.get(item.get("kind"), (line(item.get("kind")), ""))
        if item.get("count") is not None:
            text = f"{_scalar(item['count'])} {text}"
        if item.get("problems"):
            text += f": {_flat(item['problems'])}"
        attention.append((ui.mark("warn"), text, (command, "dim")))
    lines += _section(ui, "Needs you", ui.table(attention))
    tasks = [((f"#{_scalar(t.get('id'))}", "dim"), t.get("text")) for t in result.get("tasks") or []]
    counts = f"{result.get('open', len(tasks))} open · {result.get('done', 0)} done today"
    lines += _section(ui, "Tasks", ui.table(tasks) or _empty(ui, "Nothing open"), counts)
    timeline = [
        (line(row.get("time")), row.get("title"), (line(row.get("kind")), "dim"))
        for row in result.get("timeline") or []
    ]
    later = ui.table(timeline) or _empty(ui, "Nothing planned")
    if result.get("calendar_failed"):
        later.append(f"  {ui.mark('warn')} the calendar could not be read")
    return lines + _section(ui, "Schedule", later)


def _titled(ui: Style, items: list[dict], mark: str) -> list[tuple]:
    return [
        (ui.mark(mark), (f"#{_scalar(i.get('id'))}", "dim"), i.get("title"),
         (line(i.get("status")), "dim"))
        for i in items
    ]


def _approval(ui: Style, step: dict) -> list[str]:
    """Everything needed to decide: this is what gets approved."""
    number = ui.bold(f"step {_scalar(step.get('id'))}")
    lines = [f"  {ui.mark('warn')} {number}  approve? {line(step.get('title'))}"]
    if step.get("goal"):
        lines.append(ui.dim(f"    goal: {line(step['goal'])}"))
    if step.get("destructive"):
        warning = "DESTRUCTIVE: it deletes, stops, publishes, sends or spends money"
        lines.append("    " + ui.paint(warning, "red", "bold"))
    if step.get("what"):
        lines += ui.wrap(step["what"], indent=4)
    return lines


def _plan(result: dict, ui: Style) -> list[str]:
    def tasks(items, mark):
        return [
            (ui.mark(mark), (f"#{_scalar(t.get('id'))}", "dim"), t.get("text")) for t in items
        ]

    open_ = result.get("tasks") or []
    lines = [ui.heading("Tasks", f"{len(open_)} open")]
    lines += ui.table(tasks(open_, "off") + tasks(result.get("done") or [], "ok")) or _empty(
        ui, "None"
    )
    reminders = [
        ((f"#{_scalar(r.get('id'))}", "dim"), line(r.get("when")), r.get("text"),
         (line(r.get("repeat")), "dim"))
        for r in result.get("reminders") or []
    ]
    lines += _section(ui, "Reminders", ui.table(reminders) or _empty(ui, "None"))

    goals = result.get("goals")
    if goals is not None:
        rows = [
            ((f"#{_scalar(g.get('id'))}", "dim"), f"{_scalar(g.get('done'))}/{_scalar(g.get('total'))}",
             _status(ui, g.get("status")), g.get("title"))
            for g in goals.get("items") or []
        ]
        lines += _section(ui, "Goals", ui.table(rows) or _empty(ui, "None"))
        waiting = [row for a in goals.get("approvals") or [] for row in _approval(ui, a)]
        waiting += ui.table([
            (ui.mark("warn"), (f"step {_scalar(q.get('id'))}", "bold"), "answer:", q.get("question"))
            for q in goals.get("questions") or []
        ])
        if waiting:
            lines += _section(ui, "Waiting for you", waiting)
            lines.append(ui.dim("  matrix goals ok STEP · matrix goals no STEP · matrix goals answer STEP TEXT"))

    work = result.get("work") or {}
    jobs = (
        _titled(ui, work.get("running") or [], "on")
        + _titled(ui, work.get("unresolved") or [], "warn")
        + _titled(ui, work.get("failed") or [], "bad")
    )
    for job in work.get("done") or []:
        jobs += _titled(ui, [job], "ok" if job.get("ok") else "off")
    lines += _section(ui, "Jobs", ui.table(jobs))
    sessions = [(s.get("title"),) for s in work.get("sessions") or []]
    return lines + _section(ui, "Sessions", ui.table(sessions))


def _gauges(result: dict, ui: Style) -> list[str]:
    if not result.get("known", True):
        return _empty(ui, "No health data yet")
    problems = result.get("problems") or []
    rows = []
    for label, key, name, suffix in (
        ("Disk", "disk", "disk", "% used"),
        ("Memory", "memory", "memory", "% used"),
        ("Failed services", "failed_units", "units", ""),
        ("Certificate", "cert", "cert", " days left"),
    ):
        value = result.get(key)
        if value is None:
            rows.append((ui.mark("off"), label, ("unknown", "dim")))
            continue
        bad = name in problems
        shown = f"{_flat(value) if value != [] else 0}{suffix}"
        rows.append((ui.mark("bad" if bad else "ok"), label, (shown, "red" if bad else "")))
    lines = ui.table(rows)
    footer = []
    if result.get("load") is not None:
        load = result["load"]
        footer.append(f"load {load:.2f}" if isinstance(load, float) else f"load {_scalar(load)}")
    if result.get("uptime"):
        footer.append(f"up {line(result['uptime'])}")
    if footer:
        lines.append("  " + ui.dim(" · ".join(footer)))
    return lines


def _watch_lines(watch: dict, ui: Style) -> list[str]:
    if not watch.get("available"):
        return _empty(ui, "Off")
    state = "paused" if watch.get("paused") else "watching"
    last = f", last check {line(watch['last'])}" if watch.get("last") else ""
    mark = ui.mark("warn" if watch.get("paused") else "on")
    lines = [f"  {mark} {state}{ui.dim(last)}"]
    lines += [f"  {ui.mark('bad')} {line(text)}" for text in watch.get("problems") or []]
    return lines


def _server(result: dict, ui: Style) -> list[str]:
    return [
        ui.heading("Server"),
        *_gauges(result, ui),
        *_section(ui, "Watchdog", _watch_lines(result.get("watch") or {}, ui)),
    ]


def _usage(usage: dict, ui: Style) -> list[str]:
    rows = [
        (
            line(row.get("model")),
            line(row.get("role")),
            _scalar(row.get("calls")),
            (_scalar(row.get("errors")), "red" if row.get("errors") else "dim"),
            f"{row.get('input_tokens', 0):,}",
            f"{row.get('output_tokens', 0):,}",
            f"{'~' if row.get('estimated') else ''}${float(row.get('cost_usd') or 0):.4f}",
        )
        for row in usage.get("rows") or []
    ]
    if not rows:
        return _empty(ui, "No model calls yet")
    return ui.table(
        rows, headers=("model", "role", "calls", "errors", "tokens in", "tokens out", "cost")
    )


def _system(result: dict, ui: Style) -> list[str]:
    health = result.get("health") or {}
    lines = [ui.heading("Server"), *_gauges(health, ui)]
    lines += _section(ui, "Watchdog", _watch_lines(health.get("watch") or {}, ui))
    usage = result.get("usage") or {}
    lines += _section(ui, "Model usage", _usage(usage, ui), f"last {usage.get('days', 7)} days")

    nodes = result.get("nodes") or {}
    if nodes.get("available"):
        items = nodes.get("items") or []
        lines += _section(ui, "Devices", _node_rows(ui, items) if items else _empty(ui, "None"))
    extensions = result.get("extensions") or {}
    if extensions.get("available"):
        rows = [
            (line(e.get("id")), line(e.get("version")), _status(ui, e.get("status")), e.get("problem"))
            for e in extensions.get("items") or []
        ]
        lines += _section(ui, "Extensions", ui.table(rows) or _empty(ui, "None"))
    events = [
        ((line(e.get("when")), "dim"), line(e.get("type")), _status(ui, e.get("status")),
         e.get("subject") or e.get("outcome"))
        for e in (result.get("events") or [])[:10]
    ]
    lines += _section(ui, "Events", ui.table(events))
    audit = [
        ((line(a.get("when")), "dim"), line(a.get("action")), line(a.get("decision")), a.get("summary"))
        for a in (result.get("audit") or [])[:10]
    ]
    return lines + _section(ui, "Audit", ui.table(audit))


def _agents(result: dict, ui: Style) -> list[str]:
    lines = []
    roles = [
        (
            ui.mark("ok" if role.get("ready") else "bad"),
            line(role.get("role")),
            line(role.get("model")) or "-",
            line(role.get("effort")) or "-",
            (_flat(role.get("fallback")), "dim"),
        )
        for role in result.get("roles") or []
    ]
    lines += [ui.heading("Roles")]
    lines += ui.table(roles, headers=("", "role", "model", "effort", "fallback")) or _empty(
        ui, "Not available"
    )
    providers = [
        (
            ui.mark("off" if not p.get("enabled") else "ok" if p.get("ready") else "bad"),
            line(p.get("id")),
            line(p.get("kind")),
            line(p.get("billing")),
            "key saved" if p.get("has_key") else "no key needed" if p.get("ready") else "no key",
        )
        for p in result.get("providers") or []
    ]
    lines += _section(
        ui, "Providers", ui.table(providers),
        "paid fallback on" if result.get("paid_fallback") else "paid fallback off",
    )
    autonomy = result.get("autonomy") or {}
    limits = [
        ((line(limit.get("name")), "dim"), _scalar(limit.get("value")),
         ("changed" if limit.get("changed") else "", "yellow"))
        for limit in result.get("limits") or []
    ]
    settings = ui.table([
        (("autonomy", "dim"), line(autonomy.get("level")) or "-"),
        (("executor", "dim"), line(result.get("executor")) or "-"),
    ])
    lines += _section(ui, "Behaviour", settings)
    lines += _section(ui, "Limits", ui.table(limits))
    opencode = result.get("opencode") or {}
    if opencode.get("available"):
        agents = [
            (line(a.get("name") or a.get("id")), (line(a.get("mode")), "dim"), a.get("description"))
            for a in opencode.get("agents") or []
        ]
        lines += _section(
            ui, "OpenCode agents", ui.table(agents), f"{len(opencode.get('models') or [])} models"
        )
    lines += ["", ui.dim("Models: matrix models · everything here as JSON: --json")]
    return lines


def _memory(result: dict, ui: Style) -> list[str]:
    if not result.get("available", True):
        return [ui.heading("Memory"), *_empty(ui, "Memory is off")]
    facts = [
        ((f"#{_scalar(f.get('id'))}", "dim"), (line(f.get("kind")), "dim"), f.get("text"))
        for f in result.get("facts") or []
    ]
    return [ui.heading("Memory", str(len(facts))), *(ui.table(facts) or _empty(ui, "Nothing yet"))]


def _weather(result: dict, ui: Style) -> list[str]:
    weather = result.get("weather")
    if not weather:
        reason = "No forecast right now" if result.get("available") else "Weather is off"
        return [ui.heading("Weather", line(result.get("city"))), *_empty(ui, reason)]
    lines = [ui.heading(_weather_line(weather))]
    lines += _pairs(ui, {
        key: weather.get(key)
        for key in ("feels", "high", "low", "humidity", "wind", "sunrise", "sunset")
        if weather.get(key) not in (None, "")
    })
    days = [
        (line(day.get("date")), f"{_scalar(day.get('high'))}° / {_scalar(day.get('low'))}°",
         day.get("words") or day.get("sky"))
        for day in weather.get("days") or []
    ]
    return lines + _section(ui, "Next days", ui.table(days))


# -- commands that run here, without the server ----------------------------


def _milliseconds(value) -> str:
    value = float(value or 0)
    return f"{value / 1000:.1f} s" if value >= 1000 else f"{value:.0f} ms"


def stats(summary: dict, days: int, ui: Style) -> list[str]:
    errors = summary.get("errors") or 0
    total = ui.table([
        (("requests", "dim"), _scalar(summary.get("total", 0))),
        (("errors", "dim"), (_scalar(errors), "red" if errors else "")),
    ])
    lines = [ui.heading("Requests", "last day" if days == 1 else f"last {days} days"), *total]
    for title, key in (("By path", "by_path"), ("By tier", "by_tier"), ("By model", "by_model")):
        rows = [
            (
                line(name) or "-",
                _scalar(row.get("count")),
                (_scalar(row.get("errors")), "red" if row.get("errors") else "dim"),
                _milliseconds(row.get("avg_ms")),
                _milliseconds(row.get("p50_ms")),
                _milliseconds(row.get("p95_ms")),
            )
            for name, row in (summary.get(key) or {}).items()
        ]
        if rows:
            headers = ("name", "requests", "errors", "average", "median", "p95")
            lines += _section(ui, title, ui.table(rows, headers=headers))
    return lines


def update(result: dict, ui: Style) -> list[str]:
    current = line(result.get("current"))[:12] or "unknown"
    upstream = line(result.get("upstream"))[:12]
    status = result.get("status")
    if status == "current":
        return _done(ui, f"Matrix is up to date ({current})")
    if status == "updated":
        return [*_done(ui, f"Updated to {current}"), ui.dim("  Restart the server to use it.")]
    versions = ui.table([(("installed", "dim"), current), (("latest", "dim"), upstream)])
    if status == "local_ahead":
        return [
            f"{ui.mark('warn')} Merged, but this checkout is ahead of the upstream",
            *versions,
        ]
    return [
        f"{ui.mark('warn')} An update is available",
        *versions,
        ui.dim("  Install it: run the same command again with --apply"),
    ]


def doctor(rows: list[tuple[str, str, str]], ui: Style) -> list[str]:
    groups = (
        ("missing", "bad", "To fix", "to fix"),
        ("ok", "ok", "Ready", "ready"),
        ("off", "off", "Off (optional)", "off"),
    )
    found = [[row for row in rows if row[0] == group[0]] for group in groups]
    # One table for all groups, so the columns line up from top to bottom.
    table = ui.table([
        (ui.mark(mark), part, (hint, "dim"))
        for (_, mark, _, _), group in zip(groups, found)
        for _, part, hint in group
    ])
    lines, summary = [], []
    for (_, _, title, short), group in zip(groups, found):
        if group:
            lines += _section(ui, title, table[: len(group)])
            table = table[len(group):]
            summary.append(f"{len(group)} {short}")
    return [*lines[1:], "", " · ".join(summary)]


_VERBS = {
    "runtime.status": _runtime_status,
    "runtime.stop": _runtime_stop,
    "chat.cancel": _chat_cancel,
    "chat.new": _chat_new,
    "events.publish": _published,
    "nodes.list": _nodes_list,
    "nodes.jobs": _nodes_jobs,
    "nodes.pair": _nodes_pair,
    "nodes.approve": _nodes_approve,
    "nodes.allow": _nodes_allow,
    "nodes.deny": _nodes_allow,
}
_SCREENS = {
    "today": _today,
    "plan": _plan,
    "work": _plan,
    "server": _server,
    "system": _system,
    "agents": _agents,
    "memory": _memory,
    "weather": _weather,
}
