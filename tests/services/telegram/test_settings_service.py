import unittest

from matrix_alice.config import Settings
from matrix_alice.core.agent.model_policy import AgentModel, DirectModel
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.integrations.storage.telegram_store import TelegramStore
from matrix_alice.services.dialogue.state import UserState
from matrix_alice.services.telegram.settings import (
    AgentSettingsError,
    TelegramAgentSettingsService,
)


class FakeOpenCode:
    def __init__(self):
        self.agents = [
            {"id": "build", "name": "Build", "description": "builder"},
            {"id": "plan", "name": "Plan", "description": "planner"},
            {"id": "compaction", "name": "Compaction", "hidden": True},
        ]
        self.models = [
            {
                "providerID": "opencode-go",
                "modelID": "deepseek-v4",
                "name": "DeepSeek",
                "variants": {"low": {}, "high": {}},
            },
            {"provider": "anthropic", "id": "claude-x", "type": "chat"},
            {"provider": "internal", "id": "embed", "type": "embedding"},
            "opencode-go/string-model",
            {"provider": "broken"},
        ]
        self.agent_calls = []
        self.model_calls = []
        self.set_model_result = True
        self.set_agent_result = True
        self.session_agent = "plan"
        self.raise_list = False
        self.list_agents_calls = 0

    def list_agents(self):
        self.list_agents_calls += 1
        if self.raise_list:
            raise RuntimeError("offline")
        return list(self.agents)

    def list_models(self):
        if self.raise_list:
            raise RuntimeError("offline")
        return list(self.models)

    def set_model(self, sid, model):
        self.model_calls.append((sid, model))
        return self.set_model_result

    def set_agent(self, sid, agent):
        self.agent_calls.append((sid, agent))
        return self.set_agent_result

    def get_session(self, sid):
        return {"id": sid, "agent": self.session_agent}

    def delete_session(self, sid):
        return True


class FakeGo:
    def __init__(self, models=None):
        self.models = models
        self.calls = 0

    def list_models(self):
        self.calls += 1
        if self.models is None:
            raise RuntimeError("offline")
        return self.models


class SettingsServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = TelegramStore(self.db)
        self.clock_value = 1000.0
        self.settings = Settings(
            opencode_agent="global-agent",
            agent_model_provider="opencode-go",
            agent_model_standard="deepseek-v4",
            agent_variant_standard="low",
            opencode_go_model="direct-model",
            direct_reasoning_effort="low",
            direct_deep_model="deep-model",
            direct_fallback_model="",
            telegram_voice_replies_default="off",
        )
        self.opencode = FakeOpenCode()
        self.go = FakeGo([])
        self.svc = self._make_service()

    def _make_service(self):
        return TelegramAgentSettingsService(
            self.settings,
            opencode=self.opencode,
            store=self.store,
            opencode_go=self.go,
            now_fn=lambda: self.clock_value,
            cache_ttl=10.0,
        )

    def test_agent_list_cache_filter_and_errors(self):
        agents = self.svc.list_agents()
        self.assertEqual([a["id"] for a in agents], ["build", "compaction", "plan"])
        self.assertEqual(self.opencode.list_agents_calls, 1)
        self.svc.list_agents()
        self.assertEqual(self.opencode.list_agents_calls, 1)
        self.clock_value += 11
        self.svc.list_agents()
        self.assertEqual(self.opencode.list_agents_calls, 2)
        self.svc.list_agents(force=True)
        self.assertEqual(self.opencode.list_agents_calls, 3)
        self.assertTrue(self.svc.is_service_agent({"id": "compaction"}))
        self.assertTrue(self.svc.is_service_agent({"id": "x", "hidden": True}))
        self.assertFalse(self.svc.is_service_agent({"id": "build"}))
        self.assertEqual(
            [a["id"] for a in self.svc.find_agents("plan")], ["plan"]
        )
        self.assertEqual(
            [a["id"] for a in self.svc.find_agents("compaction")],
            [],
        )
        self.assertEqual(
            [a["id"] for a in self.svc.find_agents("compaction", include_hidden=True)],
            ["compaction"],
        )
        self.opencode.raise_list = True
        with self.assertRaises(AgentSettingsError):
            self.svc.list_agents(force=True)
        svc_none = TelegramAgentSettingsService(self.settings)
        with self.assertRaises(AgentSettingsError):
            svc_none.list_agents()

    def test_model_list_normalizes_and_filters(self):
        models = self.svc.list_models()
        keys = [m["key"] for m in models]
        self.assertEqual(
            keys,
            [
                "anthropic/claude-x",
                "internal/embed",
                "opencode-go/deepseek-v4",
                "opencode-go/string-model",
            ],
        )
        deepseek = models[2]
        self.assertEqual(sorted(deepseek["variants"]), ["high", "low"])
        self.assertEqual(deepseek["modelID"], "deepseek-v4")
        self.assertEqual(
            [m["key"] for m in self.svc.find_models(provider="opencode-go")],
            ["opencode-go/deepseek-v4", "opencode-go/string-model"],
        )
        self.assertEqual(
            [m["key"] for m in self.svc.find_models("deepseek")],
            ["opencode-go/deepseek-v4"],
        )
        self.opencode.raise_list = True
        svc = self._make_service()
        with self.assertRaises(AgentSettingsError):
            svc.list_models(force=True)

    def test_direct_models_live_and_fallback(self):
        self.go.models = [
            {"providerID": "openai", "modelID": "gpt-x", "name": "GPT"},
        ]
        svc = self._make_service()
        models = svc.list_direct_models()
        # The live direct list is merged with the OpenCode Go provider catalog.
        self.assertEqual(
            [m["key"] for m in models],
            ["openai/gpt-x", "opencode-go/deepseek-v4", "opencode-go/string-model"],
        )
        self.assertEqual(
            [m["key"] for m in svc.find_models(kind="direct")],
            ["openai/gpt-x", "opencode-go/deepseek-v4", "opencode-go/string-model"],
        )

        svc2 = self._make_service()
        self.go.models = None
        models2 = svc2.list_direct_models()
        ids = [m["id"] for m in models2]
        self.assertEqual(
            ids,
            ["direct-model", "deep-model", "deepseek-v4", "string-model"],
        )
        self.assertEqual(models2[0]["variants"], ["low", "high"])
        self.assertEqual(models2[2]["variants"], ["low", "high"])

    def test_validate_agent_and_models(self):
        self.assertEqual(self.svc.validate_agent("BUILD"), "build")
        with self.assertRaises(AgentSettingsError) as ctx:
            self.svc.validate_agent("bui")
        self.assertIn("Похожие: build", str(ctx.exception))
        with self.assertRaises(AgentSettingsError):
            self.svc.validate_agent("compaction")
        self.assertEqual(
            self.svc.validate_agent("compaction", allow_hidden=True), "compaction"
        )
        with self.assertRaises(AgentSettingsError):
            self.svc.validate_agent("")

        model = self.svc.validate_agent_model("opencode-go/deepseek-v4/high")
        self.assertEqual(model.key, "opencode-go/deepseek-v4/high")
        self.assertEqual(
            self.svc.validate_agent_model("opencode-go/deepseek-v4").key,
            "opencode-go/deepseek-v4",
        )
        with self.assertRaises(AgentSettingsError) as ctx:
            self.svc.validate_agent_model("opencode-go/deepseek-v4/max")
        self.assertIn("нет варианта", str(ctx.exception))
        with self.assertRaises(AgentSettingsError) as ctx:
            self.svc.validate_agent_model("opencode-go/nope")
        self.assertIn("не найдена", str(ctx.exception))
        with self.assertRaises(AgentSettingsError):
            self.svc.validate_agent_model("bad")

        direct = self.svc.validate_direct_model("direct-model/high")
        self.assertEqual(direct, DirectModel("direct-model", "high"))
        with self.assertRaises(AgentSettingsError):
            self.svc.validate_direct_model("missing")
        with self.assertRaises(AgentSettingsError):
            self.svc.validate_direct_model("a/b/c")

        self.go.models = [{"providerID": "p", "modelID": "m"}]
        svc2 = self._make_service()
        self.assertEqual(
            svc2.validate_direct_model("m/high"),
            DirectModel("m", "high"),
        )
        with self.assertRaises(AgentSettingsError):
            svc2.validate_direct_model("other")

    def test_settings_precedence_and_voice_inheritance(self):
        # Global defaults
        value, source = self.svc.effective_setting(
            "agent", surface="telegram_text", chat_id="42", user_id="tg:7"
        )
        self.assertEqual((value, source), ("global-agent", "global"))
        value, source = self.svc.effective_setting(
            "agent_model", surface="telegram_text"
        )
        self.assertEqual((value, source), ("opencode-go/deepseek-v4/low", "global"))
        value, source = self.svc.effective_setting(
            "direct_model", surface="telegram_text"
        )
        self.assertEqual((value, source), ("direct-model/low", "global"))
        value, source = self.svc.effective_setting(
            "notify", surface="telegram_text"
        )
        self.assertEqual((value, source), ("1", "global"))

        self.store.set_setting("user", "tg:7", "telegram_text", "agent", "user-agent")
        self.store.set_setting("channel", "telegram_text", "telegram_text", "agent", "channel-agent")
        self.store.set_setting("chat", "42", "telegram_text", "agent", "chat-agent")
        self.assertEqual(
            self.svc.effective_setting(
                "agent", surface="telegram_text", chat_id="42", user_id="tg:7"
            ),
            ("chat-agent", "chat:42"),
        )
        self.store.delete_setting("chat", "42", "telegram_text", "agent")
        self.assertEqual(
            self.svc.effective_setting(
                "agent", surface="telegram_text", chat_id="42", user_id="tg:7"
            ),
            ("channel-agent", "channel:telegram_text"),
        )
        self.store.delete_setting("channel", "telegram_text", "telegram_text", "agent")
        self.assertEqual(
            self.svc.effective_setting(
                "agent", surface="telegram_text", chat_id="42", user_id="tg:7"
            ),
            ("user-agent", "user:tg:7"),
        )

        # Voice inherits telegram_text channel/user values
        self.assertEqual(
            self.svc.effective_setting(
                "agent", surface="telegram_voice", chat_id="42", user_id="tg:7"
            ),
            ("user-agent", "user:tg:7"),
        )
        self.store.set_setting("channel", "telegram_voice", "telegram_voice", "agent", "voice-agent")
        self.assertEqual(
            self.svc.effective_setting(
                "agent", surface="telegram_voice", chat_id="42", user_id="tg:7"
            ),
            ("voice-agent", "channel:telegram_voice"),
        )
        self.assertEqual(
            self.svc.effective_setting(
                "agent", surface="telegram_text", chat_id="42", user_id="tg:7"
            ),
            ("user-agent", "user:tg:7"),
        )

    def test_set_reset_validation_and_scopes(self):
        saved = self.svc.set_setting(
            "agent",
            "plan",
            surface="telegram_text",
            chat_id="42",
            user_id="tg:7",
            scope="chat",
            updated_by="tg:7",
        )
        self.assertEqual(saved, "plan")
        self.assertEqual(
            self.store.get_setting("chat", "42", "telegram_text", "agent"), "plan"
        )
        self.svc.set_setting(
            "agent_model",
            "opencode-go/deepseek-v4/high",
            surface="telegram_text",
            chat_id="42",
            user_id="7",
            scope="channel",
        )
        self.assertEqual(
            self.store.get_setting(
                "channel", "telegram_text", "telegram_text", "agent_model"
            ),
            "opencode-go/deepseek-v4/high",
        )
        self.svc.set_setting(
            "response_style",
            "detailed",
            surface="telegram_text",
            chat_id="42",
            user_id="7",
            scope="user",
        )
        self.assertEqual(
            self.store.get_setting("user", "7", "telegram_text", "response_style"),
            "detailed",
        )
        self.assertTrue(
            self.svc.reset_setting(
                "agent",
                surface="telegram_text",
                chat_id="42",
                user_id="7",
                scope="chat",
            )
        )
        self.assertFalse(
            self.svc.reset_setting(
                "agent",
                surface="telegram_text",
                chat_id="42",
                user_id="7",
                scope="chat",
            )
        )
        with self.assertRaises(AgentSettingsError):
            self.svc.set_setting("unknown", "x", chat_id="42")
        with self.assertRaises(AgentSettingsError):
            self.svc.set_setting("agent", "missing", chat_id="42")
        with self.assertRaises(AgentSettingsError):
            self.svc.set_setting("notify", "maybe", chat_id="42")
        with self.assertRaises(AgentSettingsError):
            self.svc.set_setting("agent", "plan", scope="chat")
        with self.assertRaises(AgentSettingsError):
            self.svc.set_setting("agent", "plan", scope="user")
        with self.assertRaises(AgentSettingsError):
            self.svc.set_setting("agent", "plan", scope="bad", chat_id="42")
        self.svc.set_setting("notify", "off", validate=False, chat_id="42")
        self.assertEqual(self.store.get_setting("chat", "42", "telegram_text", "notify"), "0")
        no_store = TelegramAgentSettingsService(self.settings)
        with self.assertRaises(AgentSettingsError):
            no_store.set_setting("agent", "plan", chat_id="42")

    def test_snapshot_and_apply_to_state(self):
        self.store.set_setting("chat", "42", "telegram_text", "agent", "plan")
        self.store.set_setting(
            "chat", "42", "telegram_text", "agent_model", "opencode-go/deepseek-v4/high"
        )
        self.store.set_setting("chat", "42", "telegram_text", "direct_model", "direct-model/high")
        self.store.set_setting("chat", "42", "telegram_text", "response_style", "short")
        snap = self.svc.snapshot(
            surface="telegram_text", chat_id="42", user_id="tg:7"
        )
        self.assertEqual(snap["agent"]["value"], "plan")
        self.assertEqual(snap["agent"]["source"], "chat:42")
        self.assertEqual(snap["agent"]["global"], "global-agent")
        self.assertEqual(snap["voice_replies"]["value"], "off")

        st = UserState("tg:7", self.opencode, self.settings)
        st.transport = "telegram"
        st.surface = "telegram_text"
        st.chat_id = "42"
        st.user_id = "tg:7"
        st.canonical_user_id = "canon:7"
        applied = self.svc.apply_to_state(st)
        self.assertEqual(st.agent_override, "plan")
        self.assertEqual(st.agent_model_override, AgentModel("opencode-go", "deepseek-v4", "high"))
        self.assertEqual(st.direct_model_override, DirectModel("direct-model", "high"))
        self.assertEqual(st.response_style_override, "short")
        self.assertEqual(st.notify_override, "1")
        self.assertEqual(st.voice_replies_override, "off")
        self.assertEqual(applied["agent"], ("plan", "chat:42"))

        # Response style global empty
        st2 = UserState("tg:9", self.opencode, self.settings)
        st2.transport = "telegram"
        st2.surface = "telegram_text"
        st2.chat_id = "99"
        st2.canonical_user_id = "canon:9"
        self.svc.apply_to_state(st2)
        self.assertEqual(st2.response_style_override, "")

    def test_apply_to_session_model_and_agent(self):
        st = UserState("tg:7", self.opencode, self.settings)
        st.chat_id = "42"
        st.oc_session = "ses_123"
        st.busy = True
        deferred = self.svc.apply_to_session(st, "agent_model", "opencode-go/deepseek-v4/high")
        self.assertTrue(deferred["deferred"])
        self.assertFalse(deferred["applied"])

        st.busy = False
        result = self.svc.apply_to_session(st, "agent_model", "opencode-go/deepseek-v4/high")
        self.assertTrue(result["applied"])
        self.assertEqual(st.oc_model_key, "opencode-go/deepseek-v4/high")
        self.assertEqual(len(self.opencode.model_calls), 1)

        self.opencode.set_model_result = False
        result = self.svc.apply_to_session(st, "agent_model", AgentModel("p", "m"))
        self.assertFalse(result["applied"])
        self.assertTrue(result["deferred"])

        st2 = UserState("tg:8", self.opencode, self.settings)
        no_session = self.svc.apply_to_session(st2, "agent", "plan")
        self.assertTrue(no_session["deferred"])

        st.oc_session = "ses_456"
        self.opencode.session_agent = "plan"
        ok = self.svc.apply_to_session(st, "agent", "plan")
        self.assertTrue(ok["applied"])
        self.assertEqual(st.oc_agent_key, "plan")

        st.oc_session = "ses_789"
        self.opencode.session_agent = "other"
        rotated = self.svc.apply_to_session(st, "agent", "plan")
        self.assertTrue(rotated["rotated"])
        self.assertFalse(rotated["applied"])
        self.assertIsNone(st.oc_session)

        st.oc_session = "ses_999"
        self.opencode.session_agent = None
        self.assertTrue(self.svc._session_agent_matches("ses_999", "plan"))

        self.opencode.set_agent_result = False
        st.oc_session = "ses_abc"
        rotated2 = self.svc.apply_to_session(st, "agent", "plan")
        self.assertTrue(rotated2["rotated"])


if __name__ == "__main__":
    unittest.main()
