"""Every management action, the same from the command line and from Telegram.

Both read and write one database, so a change made in either place is seen by
the other and by the running agent without a restart. Keys are never accepted
or shown here: they are typed on the server.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime

from ...core.ai.roles import ROLES
from ...core.autonomy import AUTONOMY_LEVELS, LIMIT_DEFAULTS
from ...integrations.github.client import valid_repo
from ...observability import log
from ..ai.hub import NoModel
from ..config.service import ConfigError
from ..extensions import ExtensionError
from ..goals import GoalError
from ..nodes import NodeError

LEVEL_HELP = {
    "off": "в фоне ничего не делаю",
    "observe": "планирую и сообщаю, шаги не выполняю",
    "assist": "сама только читаю, остальное спрашиваю",
    "act": "сама запускаю и обычную работу; разрушительное всё равно спрашиваю",
}

HELP = """Управление Matrix:
goals: list [all] · show N · add Название | описание | критерий; критерий
  pause/resume/done/cancel N · direction N текст · priority N 1-3
  deadline N ГГГГ-ММ-ДД · auto N off|observe|assist|act|default
  answer ШАГ текст · ok ШАГ · no ШАГ · journal N
models: roles · providers · list ПРОВАЙДЕР [фильтр] · refresh ПРОВАЙДЕР
  set РОЛЬ|all провайдер/модель [effort] · effort РОЛЬ уровень
  fallback РОЛЬ a,b|- · reset РОЛЬ · paid on|off · test РОЛЬ
  price провайдер/модель ВХОД ВЫХОД ($ за 1М)
providers: list · add ИМЯ openai|responses|anthropic АДРЕС [billing]
  enable/disable ИМЯ · billing ИМЯ subscription|paid|local|free
autonomy [off|observe|assist|act] · limits [имя число]
alwayson [status|on|off|pause|resume]
executor [opencode|node:ИМЯ|ext:ИМЯ]
nodes: list · pair · approve ИМЯ · allow/deny ИМЯ действие
  remove ИМЯ · run ИМЯ действие [ввод] · jobs · cancel N
ext: list · show ИМЯ · enable ИМЯ · disable ИМЯ · check ИМЯ · set ИМЯ ключ значение
memory: list · notes · disputed · confirm N · forget N
events: list · repos [add|remove владелец/репозиторий]
usage [дней] · status · history"""


@dataclass
class Reply:
    text: str
    buttons: list = field(default_factory=list)  # rows of (label, "mx:...")
    ok: bool = True


class Console:
    def __init__(self, *, config, hub=None, secrets=None, goals=None, memory=None, nodes=None,
                 extensions=None, usage=None, audit=None, events=None, owner=lambda: "",
                 server_url="", clock=time.time):
        self.config = config
        self.hub = hub
        self.secrets = secrets
        self.goals = goals
        self.memory = memory
        self.nodes = nodes
        self.extensions = extensions
        self.usage = usage
        self.audit = audit
        self.events = events
        self.owner = owner  # () -> the owner's user id
        self.server_url = server_url
        self.clock = clock

    def run(self, words, *, user_id: str = "", actor: str = "cli") -> Reply:
        words = [str(w) for w in words if str(w) != ""]
        if not words or words[0] in ("help", "matrix"):
            if len(words) > 1:
                words = words[1:]
            else:
                return Reply(HELP)
        area, args = words[0].lower(), words[1:]
        handler = getattr(self, f"_area_{area}", None)
        if handler is None:
            return Reply(HELP, ok=False)
        try:
            return handler(args, user_id or self.owner(), actor)
        except (ConfigError, GoalError, NodeError, ExtensionError, NoModel) as exc:
            return Reply(str(exc), ok=False)
        except (IndexError, ValueError):
            return Reply("Не хватает значения или оно неверное. Справка: help", ok=False)
        except Exception as exc:
            log("console failed", area, type(exc).__name__, str(exc)[:200])
            return Reply(f"Не получилось: {type(exc).__name__}", ok=False)

    @staticmethod
    def _need(service, what: str):
        if service is None:
            raise ConfigError(f"{what} сейчас выключены.")
        return service

    def _area_alwayson(self, args, user, actor) -> Reply:
        from ..dialogue.always_on import AlwaysOnService

        service = AlwaysOnService(self.config)
        action = args[0].lower() if args else "status"
        methods = {
            "status": service.status,
            "on": lambda: service.enable(actor=actor),
            "off": lambda: service.disable(actor=actor),
            "pause": lambda: service.pause(actor=actor),
            "resume": lambda: service.resume(actor=actor),
        }
        if action not in methods or len(args) > 1:
            return Reply("alwayson [status|on|off|pause|resume]", ok=False)
        state = methods[action]()
        return Reply(
            f"Always-On: настройка {state['mode']}; сессия {state['session']}.\n"
            "Автоматическое восстановление ещё не подтверждено и не запускается."
        )

    # -- goals --------------------------------------------------------------

    def _area_goals(self, args, user, actor) -> Reply:
        goals = self._need(self.goals, "Цели")
        action, rest = (args[0].lower(), args[1:]) if args else ("list", [])
        if action.isdigit():
            action, rest = "show", args
        if action == "list":
            found = goals.list(user, closed=rest[:1] == ["all"])
            lines = [goals.line(g) for g in found]
            for goal, step in goals.questions(user):
                lines.append(f"❔ №{goal.id}, шаг {step.id}: {step.instructions[:300]}")
            buttons = [[(f"№{g.id} {g.title[:30]}", f"mx:goals:show:{g.id}")] for g in found[:8]]
            buttons += [
                [(f"✅ {s.title[:25]}", f"gl:ok:{s.id}"), ("✖️", f"gl:no:{s.id}")]
                for _g, s in goals.approvals(user)[:4]
            ]
            return Reply("\n".join(lines) or "Долгих целей нет. Добавить: goals add Название", buttons)
        if action == "add":
            parts = [p.strip() for p in " ".join(rest).split("|")]
            criteria = parts[2].split(";") if len(parts) > 2 else ()
            goal = goals.create(user, parts[0], parts[1] if len(parts) > 1 else "", criteria)
            return Reply(f"Записала цель №{goal.id}. План составлю в фоне.",
                         [[("Открыть", f"mx:goals:show:{goal.id}")]])
        if action == "answer":
            title = goals.answer(rest[0], " ".join(rest[1:]), user)
            return Reply(f"Ответ записан, продолжаю «{title}».")
        if action == "skip":
            return Reply(f"Пропускаю вопрос: {goals.skip(rest[0], user)}")
        if action in ("ok", "no"):
            title = goals.approve(rest[0], action == "ok", user)
            return Reply(f"{'Запускаю' if action == 'ok' else 'Пропускаю'}: {title}")
        number = rest[0]
        if action == "show":
            goal = goals.get(number, user)
            toggle = ("⏸ Пауза", "pause") if goal.status == "active" else ("▶️ Продолжить", "resume")
            return Reply(goals.describe(goal), [
                [(toggle[0], f"mx:goals:{toggle[1]}:{goal.id}"),
                 ("✅ Готово", f"mx:goals:done:{goal.id}")],
                [("📜 Журнал", f"mx:goals:journal:{goal.id}"),
                 ("🗑 Отменить", f"mx:goals:cancel:{goal.id}")],
            ])
        if action in ("pause", "resume", "cancel", "done"):
            goal = goals.set_status(number, "complete" if action == "done" else action, user)
            return Reply(goals.line(goal))
        if action == "journal":
            goal = goals.get(number, user)
            lines = [
                f"{datetime.fromtimestamp(j['ts']):%d.%m %H:%M} {j['kind']}: {j['text'][:200]}"
                for j in goals.journal(goal.id, 20)
            ]
            return Reply("\n".join(lines) or "Пока пусто.")
        changes = {
            "direction": {"direction": " ".join(rest[1:])},
            "priority": {"priority": rest[1] if len(rest) > 1 else ""},
            "deadline": {"deadline": rest[1] if len(rest) > 1 else ""},
            "auto": {"autonomy": "" if rest[1:2] == ["default"] else (rest[1] if len(rest) > 1 else None)},
        }.get(action)
        if changes is None or len(rest) < 2:
            return Reply(HELP, ok=False)
        return Reply(goals.line(goals.update(number, user, **changes)))

    # -- models and providers ------------------------------------------------

    def _area_models(self, args, user, actor) -> Reply:
        hub = self._need(self.hub, "Модели")
        action, rest = (args[0].lower(), args[1:]) if args else ("roles", [])
        if action == "roles":
            lines = []
            for row in hub.describe_roles():
                model = row["model"] or "по умолчанию"
                effort = f", {row['effort']}" if row["effort"] else ""
                spare = f"; запасные: {', '.join(row['fallback'])}" if row["fallback"] else ""
                mark = "✓" if row["ready"] else "✗"
                lines.append(f"{mark} {row['role']} ({row['title_ru']}): {model}{effort}{spare}")
            paid = "разрешён" if self.config.allow_paid_fallback else "запрещён"
            lines.append(f"Переход на платные модели: {paid}.")
            return Reply("\n".join(lines))
        if action == "providers":
            return self._area_providers([], user, actor)
        if action == "list":
            found = hub.catalog(rest[0]) or hub.refresh_catalog(rest[0])
            needle = rest[1].lower() if len(rest) > 1 else ""
            names = [m.id for m in found if needle in m.id.lower()]
            shown = "\n".join(names[:60])
            more = f"\n… ещё {len(names) - 60}, уточните фильтр" if len(names) > 60 else ""
            return Reply((shown + more) or "Моделей не нашлось.")
        if action == "refresh":
            return Reply(f"Моделей у {rest[0]}: {len(hub.refresh_catalog(rest[0]))}")
        if action == "set":
            role, model = rest[0], rest[1]
            effort = rest[2] if len(rest) > 2 else None
            head = model.split("/", 1)[0]
            if "/" in model and head not in hub.providers():
                raise ConfigError(f"нет провайдера «{head}»; без провайдера это OpenCode Go")
            roles = list(ROLES) if role == "all" else [role]
            for name in roles:
                self.config.set_role(name, model=model, effort=effort, actor=actor)
            ready = hub.available(roles[0])
            note = "" if ready else " Но провайдер пока не готов: проверьте ключ (models providers)."
            return Reply(f"{role}: {model}{' ' + effort if effort else ''}.{note}")
        if action == "effort":
            self.config.set_role(rest[0], effort="" if rest[1] == "-" else rest[1], actor=actor)
            return Reply(f"{rest[0]}: effort {rest[1]}")
        if action == "fallback":
            chain = [] if rest[1] == "-" else [m.strip() for m in rest[1].split(",") if m.strip()]
            self.config.set_role(rest[0], fallback=chain, actor=actor)
            return Reply(f"{rest[0]}: запасные {', '.join(chain) or 'убраны'}")
        if action == "reset":
            self.config.reset_role(rest[0], actor=actor)
            return Reply(f"{rest[0]}: по умолчанию")
        if action == "paid":
            if rest[0] not in ("on", "off"):
                raise ValueError(rest[0])
            self.config.set("models.allow_paid_fallback", rest[0] == "on", actor=actor)
            return Reply("Платные запасные модели " + ("разрешены." if rest[0] == "on" else "запрещены."))
        if action == "price":
            prices = dict(self.config.get("models.prices", {}) or {})
            prices[rest[0]] = [float(rest[1]), float(rest[2])]
            self.config.set("models.prices", prices, actor=actor)
            return Reply(f"Цена записана: {rest[0]}")
        if action == "test":
            role = rest[0] if rest else "dialogue"
            if role not in ROLES:
                raise ConfigError("роли: " + ", ".join(ROLES))
            try:
                answer = hub.complete(role, [{"role": "user", "content": "Ответь одним словом: готово"}])
            except Exception as exc:
                return Reply(f"{role}: не отвечает ({type(exc).__name__}: {str(exc)[:200]})", ok=False)
            return Reply(f"{role} отвечает через {answer.get('_by')}: {str(answer.get('content'))[:200]}")
        return Reply(HELP, ok=False)

    def _area_providers(self, args, user, actor) -> Reply:
        hub = self._need(self.hub, "Модели")
        action, rest = (args[0].lower(), args[1:]) if args else ("list", [])
        if action == "list":
            lines = []
            for row in hub.describe_providers():
                mark = "✓" if row["ready"] else "✗"
                key = "" if not row["secret"] else (", ключ есть" if row["has_key"] else ", нет ключа")
                lines.append(f"{mark} {row['id']} ({row['billing']}{key}), моделей: {row['models']}")
            lines.append("Ключ задаётся на сервере: matrix-alice providers key ИМЯ")
            lines.append("ChatGPT Plus/Pro: в OpenCode на сервере выполните /connect → OpenAI.")
            return Reply("\n".join(lines))
        if action == "add":
            fields = {"kind": rest[1], "base_url": rest[2], "billing": rest[3] if len(rest) > 3 else "paid"}
            if fields["billing"] != "local":
                fields["secret"] = rest[0]
            self.config.set_provider(rest[0], fields, actor=actor)
            key = "" if fields["billing"] == "local" else f" Ключ: matrix-alice providers key {rest[0]}"
            return Reply(f"Добавила провайдера {rest[0]}.{key}")
        if action in ("enable", "disable", "billing"):
            if rest[0] not in hub.providers():
                raise ConfigError(f"нет провайдера «{rest[0]}»")
            fields = {"billing": rest[1]} if action == "billing" else {"enabled": action == "enable"}
            self.config.set_provider(rest[0], fields, actor=actor)
            return Reply(f"{rest[0]}: готово")
        if action == "key":
            return Reply("Ключи не принимаю в чате. На сервере: matrix-alice providers key "
                         + (rest[0] if rest else "ИМЯ"), ok=False)
        return Reply(HELP, ok=False)

    # -- autonomy -------------------------------------------------------------

    def _area_autonomy(self, args, user, actor) -> Reply:
        if args:
            level = "off" if args[0] == "stop" else args[0].lower()
            self.config.set_autonomy(level, actor=actor)
        level = self.config.autonomy
        buttons = [[(name, f"mx:autonomy:{name}") for name in AUTONOMY_LEVELS]]
        return Reply(f"Автономность: {level} — {LEVEL_HELP[level]}.", buttons)

    def _area_limits(self, args, user, actor) -> Reply:
        if len(args) >= 2:
            self.config.set_limit(args[0], args[1], actor=actor)
        lines = [f"{name}: {self.config.limit(name)}" for name in LIMIT_DEFAULTS]
        lines.append("cost_usd_day 0 значит без денежного лимита.")
        return Reply("\n".join(lines))

    def _area_executor(self, args, user, actor) -> Reply:
        if args:
            kind, _, name = args[0].partition(":")
            if kind not in ("opencode", "node", "ext") or (kind != "opencode" and not name):
                raise ConfigError("opencode, node:ИМЯ или ext:ИМЯ")
            self.config.set("executor", args[0], actor=actor)
        return Reply(f"Долгие шаги на сервере выполняет: {self.config.get('executor', 'opencode')}")

    # -- devices ----------------------------------------------------------------

    def _area_nodes(self, args, user, actor) -> Reply:
        nodes = self._need(self.nodes, "Устройства")
        action, rest = (args[0].lower(), args[1:]) if args else ("list", [])
        if action == "list":
            lines = []
            for node in nodes.nodes():
                state = node.status
                if state == "approved":
                    state = "в сети" if nodes.online(node) else "не в сети"
                lines.append(f"{node.name} ({node.platform}, {state})\n"
                             f"  предлагает: {', '.join(node.capabilities) or '-'}\n"
                             f"  разрешено: {', '.join(node.usable()) or '-'}")
            return Reply("\n".join(lines) or "Устройств нет. Добавить: nodes pair",
                         [[("➕ Код для нового устройства", "mx:nodes:pair")]])
        if action == "pair":
            code = nodes.create_pairing()
            url = self.server_url or "http://АДРЕС-ОСНОВНОГО-MATRIX:8080"
            return Reply(
                "На втором компьютере (10 минут, код одноразовый):\n"
                f"python3 -m matrix_alice node start --server {url} --code {code}\n"
                "Добавьте --allow-shell, чтобы я могла выполнять там любые команды; "
                "--read ПАПКА и --write ПАПКА для файлов.\n"
                "Адрес: локальная сеть или Tailscale (например `tailscale serve --bg 8080`)."
            )
        if action == "jobs":
            names = {n.id: n.name for n in nodes.nodes()}
            lines = [
                f"№{j.id} {names.get(j.node_id, '?')} {j.capability}: {j.status} {j.result[:120]}"
                for j in nodes.store.jobs(limit=15)
            ]
            return Reply("\n".join(lines) or "Заданий не было.")
        if action == "cancel":
            done = nodes.cancel(int(rest[0]))
            return Reply("Отменяю." if done else "Такого незавершённого задания нет.", ok=done)
        if action == "approve":
            granted = nodes.approve(rest[0])
            return Reply(f"Устройство подтверждено. Разрешено: {', '.join(granted)}")
        if action in ("allow", "deny"):
            granted = nodes.allow(rest[0], ":".join(rest[1:]), action == "allow")
            return Reply(f"Разрешено: {', '.join(granted) or '-'}")
        if action == "remove":
            nodes.remove(rest[0])
            return Reply("Устройство удалено.")
        if action == "run":
            number = nodes.submit(rest[1], {"task": " ".join(rest[2:])}, node=rest[0], user_id=user)
            return Reply(f"Задание №{number} поставлено, результат: nodes jobs")
        return Reply(HELP, ok=False)

    # -- extensions ---------------------------------------------------------

    def _area_ext(self, args, user, actor) -> Reply:
        ext = self._need(self.extensions, "Расширения")
        action, rest = (args[0].lower(), args[1:]) if args else ("list", [])
        if action == "list":
            rows = ext.describe()
            words = {"on": "включено", "off": "выключено", "changed": "изменилось, включите заново",
                     "broken": "ошибка"}
            lines = [
                f"{r['id']} {r['version']}: {words[r['status']]}"
                + (f" ({r['problem']})" if r["problem"] else f" [{', '.join(r['provides'])}]")
                for r in rows
            ]
            buttons = [[(f"{r['id']}", f"mx:ext:show:{r['id']}")] for r in rows[:8]]
            return Reply("\n".join(lines) or f"Расширений нет. Папка: {ext.folder}", buttons)
        ident = rest[0]
        if action == "show":
            manifest, _ = ext.get(ident)
            status = next(r["status"] for r in ext.describe() if r["id"] == ident)
            toggle = ("Выключить", "disable") if status == "on" else ("Включить", "enable")
            return Reply(f"{manifest.name} {manifest.version}\n{manifest.description}\n\n"
                         f"{manifest.permissions()}", [[(toggle[0], f"mx:ext:{toggle[1]}:{ident}")]])
        if action == "enable":
            # The user sees what it asks for before it is switched on.
            manifest, _ = ext.get(ident)
            agreed = manifest.fingerprint()
            # The button carries what was shown, so a changed manifest asks again.
            if rest[1:] not in (["yes"], [agreed]):
                return Reply(f"{manifest.permissions()}\n\nВключить? (ext enable {ident} yes)",
                             [[("✅ Да, включить", f"mx:ext:enable:{ident}:{agreed}")]])
            ext.enable(ident, actor=actor)
            return Reply(f"{ident}: включено.")
        if action == "disable":
            ext.get(ident)
            ext.disable(ident, actor=actor)
            return Reply(f"{ident}: выключено.")
        if action == "check":
            return Reply(f"{ident}: {ext.check(ident)}")
        if action == "set":
            ext.set_setting(ident, rest[1], " ".join(rest[2:]), actor=actor)
            return Reply("Записано. Ключи так не задавайте: ext secret на сервере.")
        return Reply(HELP, ok=False)

    # -- memory ----------------------------------------------------------------

    def _area_memory(self, args, user, actor) -> Reply:
        memory = self._need(self.memory, "Память")
        action, rest = (args[0].lower(), args[1:]) if args else ("list", [])
        if action in ("confirm", "forget"):
            number = int(rest[0])
            done = memory.confirm(user, number) if action == "confirm" else memory.delete(user, number)
            return Reply(("Подтверждено." if action == "confirm" else "Забыла.") if done
                         else "Нет такой записи.", ok=bool(done))
        entries = memory.knowledge(user, ("note",) if action == "notes" else (), limit=500)
        if action == "disputed":
            entries = [e for e in entries if e.get("status") == "disputed"]
        lines = [
            f"{e['id']}. [{e['kind']}, {e['trust']}{', спорно' if e['status'] == 'disputed' else ''}] "
            f"{e['content'][:160]}"
            for e in entries[:30]
        ]
        if len(entries) > 30:
            lines.append(f"… всего {len(entries)}")
        buttons = [
            [(f"✅ {e['id']}", f"mx:memory:confirm:{e['id']}"), (f"🗑 {e['id']}", f"mx:memory:forget:{e['id']}")]
            for e in entries if e.get("status") == "disputed"
        ][:5]
        return Reply("\n".join(lines) or "Пусто.", buttons)

    # -- events, usage, status --------------------------------------------------

    def _area_events(self, args, user, actor) -> Reply:
        if args and args[0] == "repos":
            repos = list(self.config.get("events.github.repos", []) or [])
            if len(args) >= 3:
                name = args[2]
                if not valid_repo(name):
                    raise ConfigError("репозиторий в виде владелец/имя")
                repos = [r for r in repos if r != name] + ([name] if args[1] == "add" else [])
                self.config.set("events.github.repos", repos, actor=actor)
            token = self.secrets is not None and self.secrets.has("github")
            note = "" if token else "\nБез GITHUB_TOKEN видны только открытые репозитории."
            return Reply("Слежу за: " + (", ".join(repos) or "ни за чем") + note)
        events = self._need(self.events, "События")
        lines = [
            f"{datetime.fromtimestamp(e['created_at']):%d.%m %H:%M} {e['type']} [{e['status']}] "
            f"{e['subject'][:140]}"
            for e in events.recent(15)
        ]
        return Reply("\n".join(lines) or "Событий не было.")

    def _area_usage(self, args, user, actor) -> Reply:
        usage = self._need(self.usage, "Учёт")
        days = max(1, int(args[0])) if args else 1
        now = self.clock()
        since = now - now % 86400 - (days - 1) * 86400
        rows = usage.summary(since)
        lines = []
        for row in rows[:25]:
            cost = f", ${row['cost_usd']:.4f}" if row["cost_usd"] is not None else ""
            errors = f", ошибок {row['errors']}" if row["errors"] else ""
            about = "≈" if row["estimated"] else ""
            lines.append(f"{row['provider']}/{row['model']} · {row['role']}: {row['calls']}×, "
                         f"{about}{row['input_tokens']}→{row['output_tokens']} ток.{cost}{errors}")
        totals = usage.totals_since(since)
        lines.append(f"Фоновых токенов: {totals['background_tokens']}, денег: ${totals['cost_usd']:.4f}")
        return Reply(f"За {days} дн. (UTC):\n" + "\n".join(lines))

    def _area_status(self, args, user, actor) -> Reply:
        lines = [f"Автономность: {self.config.autonomy}"]
        if self.goals is not None:
            lines.append(f"Активных целей: {sum(g.status == 'active' for g in self.goals.list(user))}, "
                         f"ждут разрешения: {len(self.goals.approvals(user))}, "
                         f"вопросов: {len(self.goals.questions(user))}")
        if self.nodes is not None:
            described = self.nodes.describe()
            lines.append(f"Устройств в сети: {sum(d['state'] == 'online' for d in described)} из {len(described)}")
        if self.extensions is not None:
            lines.append(f"Расширений включено: {len(self.extensions.enabled())}")
        if self.hub is not None:
            totals = self.hub.totals_today()
            lines.append(f"Сегодня: {totals.background_tokens} фоновых токенов, ${totals.cost_usd:.4f}")
        return Reply("\n".join(lines), [
            [("🎯 Цели", "mx:goals"), ("🧠 Модели", "mx:models")],
            [("📟 Устройства", "mx:nodes"), ("🧩 Расширения", "mx:ext")],
            [("⚙️ Автономность", "mx:autonomy"), ("📊 Расход", "mx:usage")],
        ])

    def _area_history(self, args, user, actor) -> Reply:
        audit = self._need(self.audit, "История")
        lines = []
        for item in audit.recent(20):
            stamp = item.get("ts") or item.get("created_at") or 0
            when = f"{datetime.fromtimestamp(float(stamp)):%d.%m %H:%M} " if stamp else ""
            lines.append(f"{when}{item.get('action', '')} {str(item.get('summary', ''))[:100]}")
        return Reply("\n".join(lines) or "Пусто.")
