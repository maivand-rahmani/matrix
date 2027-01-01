"""Mini App screens and management actions against the real services."""

from __future__ import annotations

import json
import tempfile
import unittest

from matrix_alice.bootstrap import build_application
from matrix_alice.core.ai.models import BILLING_SUBSCRIPTION
from matrix_alice.services.extensions import ExtensionError
from matrix_alice.services.miniapp.service import MiniApp
from matrix_alice.services.nodes import NodeError
from matrix_alice.services.telegram.settings import TelegramAgentSettingsService
from tests.services.miniapp.test_miniapp import NOW, TOKEN, signed
from tests.test_bootstrap_telegram import make_settings


class FakeOpenCode:
    def __init__(self):
        self.agents = [
            {"id": "builder", "name": "Builder", "description": "Builds things"},
            {"id": "compaction", "name": "Compaction", "description": "Hidden"},
        ]
        self.models = [
            {
                "providerID": "opencode-go",
                "modelID": "deepseek-v4.1",
                "id": "deepseek-v4.1",
                "name": "DeepSeek",
                "variants": {"high": {}, "low": {}},
            }
        ]
        self.set_agents = []
        self.set_models = []

    def list_agents(self):
        return list(self.agents)

    def list_models(self):
        return list(self.models)

    def get_session(self, sid):
        return {"id": sid}

    def set_agent(self, sid, agent_id):
        self.set_agents.append((sid, agent_id))
        return True

    def set_model(self, sid, model):
        self.set_models.append((sid, model))
        return True


class FakeNodes:
    def __init__(self):
        self.pairing = "ABCDEF1234"
        self.seen = []

    def create_pairing(self):
        return self.pairing

    def approve(self, name):
        self.seen.append(("approve", name))
        if name == "missing":
            raise NodeError("Устройство не найдено.")
        return ["system.info"]

    def allow(self, name, capability, allowed=True):
        self.seen.append(("allow", name, capability, allowed))
        return [capability] if allowed else []

    def remove(self, name):
        self.seen.append(("remove", name))

    def nodes(self):
        return []

    store = None

    def cancel(self, job_id):
        self.seen.append(("cancel", job_id))
        return job_id == 5


class FakeManifest:
    def fingerprint(self):
        return "fp-1"


class FakeExtensions:
    def __init__(self):
        self.enabled = False
        self.disabled = False

    def get(self, ident):
        if ident != "demo":
            raise ExtensionError("нет расширения")
        return FakeManifest(), "/tmp"

    def describe(self):
        return [{"id": "demo", "status": "off"}]

    def enable(self, ident, *, actor="cli", expected_fingerprint=""):
        if expected_fingerprint != "fp-1":
            raise ExtensionError("Расширение изменилось после просмотра разрешений.")
        self.enabled = True
        return "permissions"

    def disable(self, ident, *, actor="cli"):
        self.disabled = True

    def check(self, ident):
        return "MCP отвечает, инструментов: 2"


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = make_settings(
            self.tmp.name,
            telegram_bot_token=TOKEN,
            telegram_miniapp_url="https://example.org/app",
            telegram_owner_user_ids="100,200",
            telegram_bot_username="matrix_test_bot",
        )
        self.app = build_application(self.settings)
        self.addCleanup(lambda: self.app.db.close() if self.app.db is not None else None)
        self.router = self.app.telegram_router
        self.router._now = lambda: NOW
        self.router.monitor = None
        self.miniapp = self.app.miniapp
        self.miniapp.clock = lambda: NOW
        self.fake_oc = FakeOpenCode()
        self.router.agent_settings = TelegramAgentSettingsService(
            self.settings, opencode=self.fake_oc, store=self.app.telegram_store
        )

    def send(self, screen, verb=None, args=None, user=100):
        request = {"init": signed(user), "screen": screen}
        if verb is not None:
            request["verb"] = verb
            request["args"] = args or {}
        return self.miniapp.handle(json.dumps(request).encode())

    # -- screens -------------------------------------------------------

    def test_new_screens_build_and_shape_matches_frontend(self):
        for screen, keys in (
            ("work", {"tasks", "done", "reminders", "goals", "work", "working_dir"}),
            (
                "agents",
                {
                    "available",
                    "management",
                    "opencode",
                    "direct_models",
                    "settings",
                    "roles",
                    "providers",
                    "paid_fallback",
                    "autonomy",
                    "limits",
                    "executor",
                    "executor_options",
                },
            ),
            (
                "system",
                {"health", "usage", "events", "audit", "nodes", "extensions", "speaker"},
            ),
            (
                "settings",
                {
                    "voice",
                    "style",
                    "city",
                    "weather",
                    "keyboard",
                    "settings",
                    "notifications",
                    "preferences",
                    "profile",
                    "integrations",
                },
            ),
        ):
            with self.subTest(screen=screen):
                status, body = self.send(screen)
                self.assertEqual((status, body["screen"]), (200, screen))
                self.assertTrue(keys.issubset(body["data"]), body["data"].keys())
        status, body = self.send("settings")
        profile = body["data"]["profile"]
        self.assertEqual(profile["user_id"], "tg:100")
        self.assertEqual(profile["role"], "owner")
        self.assertTrue(body["data"]["settings"]["available"])
        item = next(
            row for row in body["data"]["settings"]["items"] if row["key"] == "agent"
        )
        self.assertEqual(
            set(item), {"key", "value", "global", "source", "scopes", "own", "inherited"}
        )
        self.assertEqual(set(item["scopes"]), {"chat", "channel", "user"})
        self.assertEqual(body["data"]["settings"]["effect"], "next_use")
        # No secret values in screen data.
        raw = json.dumps(body, ensure_ascii=False)
        for secret in (
            self.settings.opencode_password,
            self.settings.opencode_go_api_key,
        ):
            if secret:
                self.assertNotIn(secret, raw)

    def test_today_includes_notes_calendar_and_work_working_dir(self):
        status, body = self.send("today")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["notes"], {"available": True, "items": []})
        self.assertEqual(body["data"]["calendar"], {"available": True, "events": []})
        status, work = self.send("work")
        self.assertEqual(status, 200)
        self.assertEqual(work["data"]["working_dir"], self.settings.opencode_dir)

    # -- personal actions ----------------------------------------------

    def test_notes_crud_is_owner_scoped(self):
        status, body = self.send("today", "note.add", {"text": "  first\nline  "})
        self.assertEqual((status, body["ok"]), (200, True))
        note_id = body["id"]
        status, body = self.send("today")
        notes = body["data"]["notes"]["items"]
        self.assertEqual([item["text"] for item in notes], ["first\nline"])

        # Another allowed owner sees only their own notes.
        status, body = self.send("today", user=200)
        self.assertEqual(body["data"]["notes"]["items"], [])

        status, body = self.send(
            "today", "note.edit", {"id": note_id, "text": "changed"}, user=200
        )
        self.assertEqual((body["ok"], body["say"]), (False, "gone"))
        status, body = self.send("today", "note.edit", {"id": note_id, "text": "changed"})
        self.assertEqual((body["ok"], body["say"]), (True, "saved"))
        status, body = self.send("today")
        self.assertEqual(body["data"]["notes"]["items"][0]["text"], "changed")

        status, body = self.send("today", "note.delete", {"id": note_id})
        self.assertEqual((body["ok"], body["say"]), (True, "saved"))
        status, body = self.send("today")
        self.assertEqual(body["data"]["notes"]["items"], [])
        status, body = self.send("today", "note.delete", {"id": note_id})
        self.assertEqual((body["ok"], body["say"]), (False, "gone"))

    def test_calendar_add_parse_explicit_and_delete(self):
        status, body = self.send(
            "today", "calendar.add", {"text": "завтра в 15 встреча с командой"}
        )
        self.assertEqual((body["ok"], body["say"]), (True, "added"))
        event_id = body["id"]
        status, body = self.send("today")
        events = body["data"]["calendar"]["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "встреча с командой")
        self.assertEqual(events[0]["group"], "tomorrow")

        status, body = self.send("today", "calendar.add", {"text": "просто текст"})
        self.assertEqual((body["ok"], body["say"]), (False, "no_event"))
        status, body = self.send(
            "today", "calendar.add", {"title": "встреча", "start_at": NOW - 86400 * 3}
        )
        self.assertEqual((body["ok"], body["say"]), (False, "past"))

        status, body = self.send("today", "calendar.delete", {"id": event_id})
        self.assertEqual((body["ok"], body["say"]), (True, "saved"))
        status, body = self.send("today")
        self.assertEqual(body["data"]["calendar"]["events"], [])
        status, body = self.send("today", "calendar.delete", {"id": event_id})
        self.assertEqual((body["ok"], body["say"]), (False, "gone"))

    def test_goal_add_update_richer_fields_and_owner_scope(self):
        self.assertIsNotNone(self.router.console.goals)
        status, body = self.send(
            "work",
            "goal.add",
            {
                "title": "Переезд",
                "description": "Собрать вещи",
                "criteria": ["Коробки собраны", "Адрес известен"],
                "priority": 1,
                "deadline": "2027-02-01",
            },
        )
        self.assertEqual((body["ok"], body["say"]), (True, "goal_added"))
        status, body = self.send("work")
        goals = body["data"]["goals"]["items"]
        self.assertEqual(len(goals), 1)
        goal = goals[0]
        self.assertEqual(goal["title"], "Переезд")
        self.assertEqual(goal["criteria"], ["Коробки собраны", "Адрес известен"])
        self.assertEqual(goal["priority"], 1)
        self.assertEqual(goal["deadline"], "2027-02-01")
        self.assertIn("journal", goal)

        status, body = self.send(
            "work",
            "goal.update",
            {
                "id": goal["id"],
                "criteria": ["Итоговый критерий"],
                "autonomy": "assist",
                "priority": 3,
            },
        )
        self.assertEqual((body["ok"], body["say"]), (True, "saved"))
        status, body = self.send("work")
        goal = body["data"]["goals"]["items"][0]
        self.assertEqual(goal["criteria"], ["Итоговый критерий"])
        self.assertEqual(goal["autonomy"], "assist")
        self.assertEqual(goal["priority"], 3)

        status, body = self.send(
            "work", "goal.update", {"id": goal["id"], "priority": 9}
        )
        self.assertEqual((status, body["ok"], body["say"]), (200, False, "bad_value"))
        status, body = self.send(
            "work", "goal.update", {"id": goal["id"], "title": "Чужая правка"}, user=200
        )
        self.assertFalse(body["ok"])
        status, body = self.send("work")
        self.assertEqual(body["data"]["goals"]["items"][0]["title"], "Переезд")

    # -- agent settings ------------------------------------------------

    def test_agents_set_reset_scopes_inheritance_and_validation(self):
        service = self.router.agent_settings
        status, body = self.send(
            "agents", "agents.set", {"key": "agent", "value": "builder"}
        )
        self.assertEqual((body["ok"], body["say"]), (True, "saved"))
        self.assertIn(("set",), [("set",)] if body["ok"] else [])
        self.assertEqual(
            service.effective_setting(
                "agent", surface="telegram_text", chat_id="100", user_id="tg:100"
            )[0],
            "builder",
        )
        status, body = self.send("settings")
        item = next(
            row for row in body["data"]["settings"]["items"] if row["key"] == "agent"
        )
        self.assertEqual(item["value"], "builder")
        self.assertEqual(item["source"], "chat:100")
        self.assertEqual(item["scopes"]["chat"], "builder")
        self.assertFalse(item["inherited"])

        status, body = self.send(
            "agents",
            "agents.set",
            {
                "key": "agent_model",
                "value": "opencode-go/deepseek-v4.1/high",
                "scope": "channel",
            },
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send(
            "settings", "agents.set", {"key": "agent_model", "value": "opencode-go/deepseek-v4.1/low"}
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send("settings")
        item = next(
            row
            for row in body["data"]["settings"]["items"]
            if row["key"] == "agent_model"
        )
        self.assertEqual(item["value"], "opencode-go/deepseek-v4.1/low")
        self.assertEqual(item["scopes"]["channel"], "opencode-go/deepseek-v4.1/high")

        status, body = self.send(
            "settings", "agents.set", {"key": "agent", "value": "compaction"}
        )
        self.assertFalse(body["ok"])
        self.assertIn("служебный", body["text"])
        status, body = self.send(
            "settings", "agents.set", {"key": "agent_model", "value": "opencode-go/missing"}
        )
        self.assertFalse(body["ok"])
        self.assertIn("не найдена", body["text"])
        status, body = self.send(
            "settings", "agents.set", {"key": "agent", "value": "builder", "scope": "other"}
        )
        self.assertEqual(body["say"], "bad_value")

        status, body = self.send(
            "settings", "agents.reset", {"key": "agent", "scope": "chat"}
        )
        self.assertEqual((body["ok"], body["say"]), (True, "saved"))
        self.assertEqual(
            service.effective_setting(
                "agent", surface="telegram_text", chat_id="100", user_id="tg:100"
            ),
            ("", "global"),
        )

        # User 200 has a separate chat scope.
        status, body = self.send(
            "settings", "agents.set", {"key": "agent", "value": "builder"}, user=200
        )
        self.assertTrue(body["ok"])
        self.assertEqual(
            service.effective_setting(
                "agent", surface="telegram_text", chat_id="100", user_id="tg:100"
            )[0],
            "",
        )
        self.assertEqual(
            service.effective_setting(
                "agent", surface="telegram_text", chat_id="200", user_id="tg:200"
            )[0],
            "builder",
        )

    # -- preferences / notifications / profile -------------------------

    def test_preferences_and_notifications_actions(self):
        status, body = self.send(
            "settings", "pref.set", {"key": "avoid_tech", "value": True}
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send(
            "settings", "pref.set", {"key": "prefer_telegram", "value": False}
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send(
            "settings", "pref.set", {"key": "timezone", "value": "Europe/Berlin"}
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send(
            "settings",
            "pref.set",
            {"key": "quiet_hours", "start": "22:00", "end": "08:00"},
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send(
            "settings", "pref.set", {"key": "response_style", "value": "short"}
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send("settings")
        prefs = body["data"]["preferences"]
        self.assertTrue(prefs["available"])
        self.assertTrue(prefs["avoid_tech"])
        self.assertFalse(prefs["prefer_telegram"])
        self.assertEqual(prefs["quiet_start"], "22:00")
        self.assertEqual(prefs["quiet_end"], "08:00")
        self.assertEqual(prefs["timezone"], "Europe/Berlin")
        self.assertEqual(body["data"]["style"]["value"], "short")
        self.assertEqual(body["data"]["profile"]["timezone"], "Europe/Berlin")

        status, body = self.send(
            "settings", "pref.set", {"key": "quiet_hours", "start": "25:00", "end": "08:00"}
        )
        self.assertEqual((body["ok"], body["say"]), (False, "bad_value"))
        status, body = self.send(
            "settings", "pref.set", {"key": "timezone", "value": "Mars/Olympus"}
        )
        self.assertEqual((body["ok"], body["say"]), (False, "bad_value"))

        status, body = self.send("settings", "notify.set", {"enabled": False})
        self.assertTrue(body["ok"], body)
        status, body = self.send(
            "settings", "notify.quiet", {"start": "23:00", "end": "07:00"}
        )
        self.assertTrue(body["ok"], body)
        status, body = self.send("settings")
        notes = body["data"]["notifications"]
        self.assertEqual(notes["enabled"], False)
        self.assertEqual((notes["quiet_start"], notes["quiet_end"]), ("23:00", "07:00"))
        record = self.app.telegram_store.get_chat("100")
        self.assertFalse(record["notifications_enabled"])
        self.assertEqual(record["quiet_start"], "23:00")
        # Clears quiet hours when both are empty.
        status, body = self.send(
            "settings", "notify.quiet", {"start": "", "end": ""}
        )
        self.assertTrue(body["ok"], body)
        self.assertEqual(
            self.app.telegram_store.get_chat("100")["quiet_start"], ""
        )

    def test_profile_link_and_unlink(self):
        identity = self.router.identity
        self.assertIsNotNone(identity)
        code = identity.create_code("ya:42", channel="yandex")
        status, body = self.send("settings", "profile.link", {"code": code})
        self.assertEqual((body["ok"], body["say"]), (True, "profile_linked"))
        status, body = self.send("settings")
        profile = body["data"]["profile"]
        self.assertTrue(profile["linked"])
        self.assertIn("telegram", profile["channels"])
        self.assertIn("yandex", profile["channels"])
        self.assertIn("ya:42", profile["canonical_id"])

        status, body = self.send("settings", "profile.link", {})
        self.assertTrue(body["ok"], body)
        self.assertTrue(body["code"].isdigit())
        self.assertIn(body["code"], body["url"])
        status, body = self.send("settings", "profile.link", {"code": "abc"})
        self.assertEqual((body["ok"], body["say"]), (False, "bad_value"))
        status, body = self.send("settings", "profile.link", {"code": "000000"})
        self.assertFalse(body["ok"])

        status, body = self.send("settings", "profile.unlink", {})
        self.assertTrue(body["ok"], body)
        status, body = self.send("settings")
        self.assertFalse(body["data"]["profile"]["linked"])

    # -- Matrix management ---------------------------------------------

    def test_matrix_roles_providers_paid(self):
        console = self.router.console
        config = console.config
        status, body = self.send(
            "agents",
            "matrix.role.set",
            {
                "role": "dialogue",
                "model": "opencode-go/deepseek-v4.1",
                "effort": "high",
                "fallback": ["openrouter/some/model"],
            },
        )
        self.assertTrue(body["ok"], body)
        own = config.role_settings()["dialogue"]
        self.assertEqual(own["model"], "opencode-go/deepseek-v4.1")
        self.assertEqual(own["effort"], "high")
        self.assertEqual(own["fallback"], ["openrouter/some/model"])
        status, body = self.send("agents")
        row = next(r for r in body["data"]["roles"] if r["role"] == "dialogue")
        self.assertEqual(row["own"]["model"], "opencode-go/deepseek-v4.1")
        self.assertEqual(row["own"]["effort"], "high")
        self.assertEqual(row["own_fallback"], ["openrouter/some/model"])
        self.assertEqual(row["parent"], "")
        self.assertTrue(row["needs_tools"])
        memory = next(r for r in body["data"]["roles"] if r["role"] == "memory")
        self.assertEqual(memory["parent"], "summary")
        self.assertIn("mode", next(a for a in body["data"]["opencode"]["agents"] if a["id"] == "builder"))

        status, body = self.send(
            "agents", "matrix.role.set", {"role": "unknown", "model": "x/y"}
        )
        self.assertFalse(body["ok"])
        status, body = self.send(
            "agents", "matrix.role.set", {"role": "dialogue", "model": "nope/x"}
        )
        self.assertFalse(body["ok"])
        self.assertIn("провайдера", body["text"])

        status, body = self.send(
            "agents", "matrix.role.set", {"role": "dialogue", "fallback": "-"}
        )
        self.assertTrue(body["ok"], body)
        self.assertNotIn("fallback", config.role_settings()["dialogue"])
        status, body = self.send(
            "agents",
            "matrix.role.set",
            {"role": "dialogue", "model": "", "max_tokens": 0},
        )
        self.assertTrue(body["ok"], body)
        own = config.role_settings()["dialogue"]
        self.assertNotIn("model", own)
        self.assertNotIn("max_tokens", own)
        self.assertEqual(own.get("effort"), "high")
        status, body = self.send("agents", "matrix.role.reset", {"role": "dialogue"})
        self.assertTrue(body["ok"], body)
        self.assertNotIn("dialogue", config.role_settings())

        status, body = self.send(
            "agents", "matrix.provider.toggle", {"id": "openrouter", "enabled": False}
        )
        self.assertTrue(body["ok"], body)
        row = next(r for r in console.hub.describe_providers() if r["id"] == "openrouter")
        self.assertFalse(row["enabled"])
        status, body = self.send(
            "agents",
            "matrix.provider.billing",
            {"id": "openrouter", "billing": BILLING_SUBSCRIPTION},
        )
        self.assertTrue(body["ok"], body)
        row = next(r for r in console.hub.describe_providers() if r["id"] == "openrouter")
        self.assertEqual(row["billing"], BILLING_SUBSCRIPTION)
        status, body = self.send(
            "agents", "matrix.provider.billing", {"id": "openrouter", "billing": "bogus"}
        )
        self.assertFalse(body["ok"])
        status, body = self.send(
            "agents", "matrix.provider.toggle", {"id": "missing", "enabled": True}
        )
        self.assertFalse(body["ok"])

        status, body = self.send("agents", "matrix.paid", {"enabled": True})
        self.assertTrue(body["ok"], body)
        self.assertTrue(config.allow_paid_fallback)
        status, body = self.send("agents", "matrix.paid", {"enabled": False})
        self.assertTrue(body["ok"], body)
        self.assertFalse(config.allow_paid_fallback)

    def test_autonomy_limits_and_executor(self):
        config = self.router.console.config
        status, body = self.send("agents", "autonomy.level", {"level": "act"})
        self.assertTrue(body["ok"], body)
        self.assertEqual(config.autonomy, "act")
        status, body = self.send("agents", "autonomy.level", {"level": "bogus"})
        self.assertFalse(body["ok"])
        status, body = self.send(
            "agents", "autonomy.limit", {"name": "steps_day", "value": "12"}
        )
        self.assertTrue(body["ok"], body)
        self.assertEqual(config.limit("steps_day"), 12)
        status, body = self.send(
            "agents", "autonomy.limit", {"name": "steps_day", "value": "-1"}
        )
        self.assertFalse(body["ok"])
        status, body = self.send(
            "agents", "autonomy.limit", {"name": "steps_day", "value": True}
        )
        self.assertEqual((body["ok"], body["say"]), (False, "bad_value"))
        status, body = self.send("agents", "autonomy.executor", {"value": "opencode"})
        self.assertTrue(body["ok"], body)
        self.assertEqual(config.get("executor", "opencode"), "opencode")
        status, body = self.send("agents", "autonomy.executor", {"value": "node:missing"})
        self.assertFalse(body["ok"])
        status, body = self.send("agents", "autonomy.executor", {"value": "bad"})
        self.assertFalse(body["ok"])

    def test_nodes_and_extensions_actions(self):
        console = self.router.console
        console.nodes = FakeNodes()
        console.extensions = FakeExtensions()
        status, body = self.send("system", "nodes.pair", {})
        self.assertEqual((body["ok"], body["code"]), (True, "ABCDEF1234"))
        status, body = self.send("system", "nodes.approve", {"name": "laptop"})
        self.assertEqual((body["ok"], body["granted"]), (True, ["system.info"]))
        status, body = self.send("system", "nodes.approve", {"name": "missing"})
        self.assertFalse(body["ok"])
        self.assertIn("не найдено", body["text"])
        status, body = self.send(
            "system", "nodes.allow", {"name": "laptop", "capability": "shell"}
        )
        self.assertEqual((body["ok"], body["allowed"]), (True, ["shell"]))
        status, body = self.send(
            "system", "nodes.deny", {"name": "laptop", "capability": "shell"}
        )
        self.assertEqual((body["ok"], body["allowed"]), (True, []))
        status, body = self.send("system", "nodes.remove", {"name": "laptop"})
        self.assertTrue(body["ok"])
        status, body = self.send("system", "nodes.cancel", {"id": 5})
        self.assertTrue(body["ok"])
        status, body = self.send("system", "nodes.cancel", {"id": 6})
        self.assertEqual((body["ok"], body["say"]), (False, "gone"))

        status, body = self.send("system", "ext.enable", {"id": "demo"})
        self.assertEqual((body["ok"], body["say"]), (False, "bad_value"))
        status, body = self.send(
            "system", "ext.enable", {"id": "demo", "fingerprint": "wrong"}
        )
        self.assertEqual((body["ok"], body["say"]), (False, "ext_changed"))
        self.assertFalse(console.extensions.enabled)
        status, body = self.send(
            "system", "ext.enable", {"id": "demo", "fingerprint": "fp-1"}
        )
        self.assertTrue(body["ok"], body)
        self.assertTrue(console.extensions.enabled)
        status, body = self.send("system", "ext.check", {"id": "demo"})
        self.assertEqual(body["ok"], True)
        self.assertIn("инструментов", body["result"])
        status, body = self.send("system", "ext.disable", {"id": "demo"})
        self.assertTrue(body["ok"], body)
        self.assertTrue(console.extensions.disabled)
        status, body = self.send("system", "ext.enable", {"id": "missing", "fingerprint": "x"})
        self.assertFalse(body["ok"])

    def test_actions_refused_for_non_owner_and_bad_verbs(self):
        status, body = self.send("settings", "note.add", {"text": "x"}, user=300)
        self.assertEqual((status, body), (403, {"error": "owner"}))
        status, body = self.send("settings", "nope.verb", {})
        self.assertEqual((body["ok"], body["say"]), (False, "stale"))
        status, body = self.send("settings", "note.edit", {"id": True, "text": "x"})
        self.assertEqual((body["ok"], body["say"]), (False, "gone"))


if __name__ == "__main__":
    unittest.main()
