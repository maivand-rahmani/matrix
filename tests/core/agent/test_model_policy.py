import unittest

from matrix_alice.config import Settings
from matrix_alice.core.agent.model_policy import (
    AgentModel,
    DirectModel,
    choose_agent_model,
    choose_direct_model,
    decision_tier,
)


class ModelPolicyTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()

    def test_decision_tier_explicit_and_fallback(self):
        self.assertEqual(decision_tier({"tier": "deep"}), "deep")
        self.assertEqual(decision_tier({"tier": "unknown"}), "standard")
        self.assertEqual(decision_tier({"ack": "ack_chat"}), "quick")
        self.assertEqual(decision_tier({"ack": "ack_long"}), "deep")
        self.assertEqual(decision_tier({"route": "web"}), "standard")
        self.assertEqual(decision_tier({}), "standard")

    def test_direct_models_per_tier(self):
        self.assertEqual(
            choose_direct_model({"tier": "quick"}, self.settings),
            DirectModel("deepseek-v4.1-flash-fast", "low"),
        )
        self.assertEqual(
            choose_direct_model({"tier": "deep"}, self.settings),
            DirectModel("deepseek-v4.1-flash", "high"),
        )

    def test_agent_models_per_tier(self):
        self.assertEqual(
            choose_agent_model({"tier": "quick"}, self.settings),
            AgentModel("opencode-go", "deepseek-v4.1-flash-fast", "low"),
        )
        self.assertEqual(
            choose_agent_model({"tier": "standard"}, self.settings),
            AgentModel("opencode-go", "deepseek-v4.1-flash-fast", "high"),
        )
        self.assertEqual(
            choose_agent_model({"tier": "deep"}, self.settings),
            AgentModel("opencode-go", "deepseek-v4.1-flash-fast", "max"),
        )

    def test_provider_disabled_returns_none(self):
        settings = self.settings.with_overrides(agent_model_provider="")
        self.assertIsNone(choose_agent_model({"tier": "quick"}, settings))


if __name__ == "__main__":
    unittest.main()
