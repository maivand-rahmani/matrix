import unittest

from matrix_alice.config import Settings
from matrix_alice.core.ai import RoleChoice, parse_ref
from matrix_alice.integrations.llm.resilience import HttpStatusError
from matrix_alice.integrations.storage import ConfigStore, SqliteDatabase, UsageStore
from matrix_alice.services.ai import BudgetExceeded, ModelHub, NoModel
from matrix_alice.services.config import ConfigError, ConfigService, SecretStore


class Fake:
    def __init__(self, name, fail=None):
        self.name, self.fail, self.calls = name, fail, []

    def complete(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if self.fail:
            raise self.fail
        return {"role": "assistant", "content": self.name, "_usage": {"input": 10, "output": 5}}


def make_hub(keys=("opencode-go",), **settings):
    db = SqliteDatabase(":memory:")
    secrets = SecretStore("", fallbacks={k: "key" for k in keys}, environ={})
    hub = ModelHub(
        Settings(**settings), ConfigService(ConfigStore(db)), secrets, usage=UsageStore(db)
    )
    hub.clients = {}
    hub._client = lambda provider: hub.clients.setdefault(provider.id, Fake(provider.id))
    return hub


ASK = [{"role": "user", "content": "hi"}]


class RefTests(unittest.TestCase):
    def test_only_a_known_provider_is_split_off(self):
        self.assertEqual(parse_ref("openrouter/meta/llama", {"openrouter"}, "x").model, "meta/llama")
        self.assertEqual(parse_ref("meta/llama", {"openrouter"}, "x").key, "x/meta/llama")


class HubTests(unittest.TestCase):
    def test_every_role_works_with_one_key(self):
        hub = make_hub()
        for role in ("dialogue", "planning", "watch", "memory", "triage"):
            self.assertTrue(hub.available(role), role)
        self.assertFalse(make_hub(keys=()).available())

    def test_a_role_takes_its_own_model_and_keeps_the_rest(self):
        hub = make_hub(keys=("opencode-go", "anthropic"))
        hub.config.set_role("planning", model="anthropic/claude-opus-5-6")
        self.assertEqual(hub.complete("autonomy", ASK)["content"], "anthropic")
        self.assertEqual(hub.complete("dialogue", ASK)["content"], "opencode-go")

    def test_fallback_after_an_error_and_cooldown_after_429(self):
        hub = make_hub(keys=("opencode-go", "anthropic"))
        hub.config.set_role("dialogue", model="anthropic/a", fallback=["opencode-go/b"])
        hub.clients["anthropic"] = Fake("anthropic", HttpStatusError("limit", status=429, retry_after="30"))
        self.assertEqual(hub.complete("dialogue", ASK)["content"], "opencode-go")
        hub.complete("dialogue", ASK)
        self.assertEqual(len(hub.clients["anthropic"].calls), 1)

    def test_never_moves_to_a_paid_model_on_its_own(self):
        hub = make_hub(keys=("opencode-go", "openai"))
        hub.config.set_role("dialogue", model="opencode-go/a", fallback=["openai/b"])
        hub.clients["opencode-go"] = Fake("opencode-go", HttpStatusError("down", status=500))
        with self.assertRaises(HttpStatusError):
            hub.complete("dialogue", ASK)
        hub.config.set("models.allow_paid_fallback", True)
        self.assertEqual(hub.complete("dialogue", ASK)["content"], "openai")

    def test_usage_is_counted_and_the_background_limit_stops(self):
        hub = make_hub()
        hub.config.set_limit("background_tokens_day", 10)
        hub.complete("watch", ASK, background=True)
        with self.assertRaises(BudgetExceeded):
            hub.complete("watch", ASK, background=True)
        self.assertTrue(hub.complete("dialogue", ASK))
        self.assertEqual(hub.usage.summary(0)[0]["provider"], "opencode-go")

    def test_cost_of_a_paid_model_and_the_money_limit(self):
        hub = make_hub(keys=("openai",))
        hub.config.set_role("dialogue", model="openai/m")
        hub.config.set("models.prices", {"openai/m": [1000000, 1000000]})
        hub.config.set_limit("cost_usd_day", 1)
        hub.complete("dialogue", ASK)
        self.assertEqual(hub.totals_today().cost_usd, 15)
        with self.assertRaises(BudgetExceeded):
            hub.complete("dialogue", ASK)

    def test_switching_the_model_keeps_the_conversation(self):
        hub = make_hub(keys=("opencode-go", "openrouter"))
        history = [*ASK, {"role": "assistant", "content": "a", "reasoning_content": "r", "_by": "opencode-go"}, *ASK]
        hub.config.set_role("dialogue", model="openrouter/x")
        hub.complete("dialogue", history)
        sent = hub.clients["openrouter"].calls[0][0]
        self.assertEqual(len(sent), 3)
        self.assertNotIn("_by", sent[1])
        self.assertNotIn("reasoning_content", sent[1])

    def test_no_model_and_bad_settings_are_refused(self):
        hub = make_hub(keys=())
        with self.assertRaises(NoModel):
            hub.complete("dialogue", ASK)
        with self.assertRaises(ConfigError):
            hub.config.set_role("nope", model="x")
        with self.assertRaises(ConfigError):
            hub.config.set_provider("x", {"base_url": "ftp://x"})


if __name__ == "__main__":
    unittest.main()
