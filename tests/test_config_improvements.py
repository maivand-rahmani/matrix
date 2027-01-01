import os
import unittest
from unittest.mock import patch

from matrix_alice.config import Settings, load_settings


class ConfigImprovementTests(unittest.TestCase):
    def test_new_defaults(self):
        settings = Settings()
        self.assertEqual(settings.agent_context_budget_chars, 8000)
        self.assertEqual(settings.agent_context_compact_tokens, 150000)
        self.assertEqual(settings.agent_context_compact_delivery, "steer")
        self.assertEqual(settings.direct_fallback_model, "")
        self.assertTrue(settings.memory_retrieval_enabled)
        self.assertEqual(settings.memory_transcript_max_messages, 1000)
        self.assertTrue(settings.delivery_outbox_enabled)
        self.assertEqual(settings.delivery_outbox_max_attempts, 5)
        self.assertEqual(settings.jobs_retention_days, 30)
        self.assertTrue(settings.maintenance_enabled)
        self.assertEqual(settings.maintenance_interval, 3600)
        self.assertTrue(settings.audit_enabled)
        self.assertTrue(settings.log_redaction_enabled)
        self.assertTrue(settings.trace_id_enabled)
        self.assertTrue(settings.identity_enabled)

    def test_new_env_overrides(self):
        env = {
            "AGENT_CONTEXT_BUDGET_CHARS": "4000",
            "AGENT_CONTEXT_COMPACT_TOKENS": "120000",
            "DIRECT_FALLBACK_MODEL": "fallback-model",
            "LLM_RETRY_ATTEMPTS": "4",
            "LLM_CIRCUIT_FAILURE_THRESHOLD": "3",
            "MEMORY_RETRIEVAL_ENABLED": "0",
            "MEMORY_TRANSCRIPT_MAX_MESSAGES": "500",
            "DELIVERY_OUTBOX_MAX_ATTEMPTS": "7",
            "JOBS_RETENTION_DAYS": "10",
            "SCHEDULER_RETRY_ATTEMPTS": "5",
            "MAINTENANCE_ENABLED": "false",
            "MAINTENANCE_INTERVAL": "600",
            "AUDIT_RETENTION_DAYS": "45",
            "TRACE_ID_ENABLED": "no",
            "IDENTITY_LINK_TTL_SECONDS": "300",
        }
        with patch.dict(os.environ, env, clear=True):
            settings = load_settings()
        self.assertEqual(settings.agent_context_budget_chars, 4000)
        self.assertEqual(settings.agent_context_compact_tokens, 120000)
        self.assertEqual(settings.direct_fallback_model, "fallback-model")
        self.assertEqual(settings.llm_retry_attempts, 4)
        self.assertEqual(settings.llm_circuit_failure_threshold, 3)
        self.assertFalse(settings.memory_retrieval_enabled)
        self.assertEqual(settings.memory_transcript_max_messages, 500)
        self.assertEqual(settings.delivery_outbox_max_attempts, 7)
        self.assertEqual(settings.jobs_retention_days, 10)
        self.assertEqual(settings.scheduler_retry_attempts, 5)
        self.assertFalse(settings.maintenance_enabled)
        self.assertEqual(settings.maintenance_interval, 600)
        self.assertEqual(settings.audit_retention_days, 45)
        self.assertFalse(settings.trace_id_enabled)
        self.assertEqual(settings.identity_link_ttl_seconds, 300)


if __name__ == "__main__":
    unittest.main()
