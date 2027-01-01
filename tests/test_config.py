import os
import unittest
from unittest.mock import patch

from matrix_alice.config import Settings, load_settings


class ConfigTests(unittest.TestCase):
    def test_defaults_carry_no_personal_details(self):
        settings = Settings()
        self.assertEqual(settings.opencode_base_url, "http://127.0.0.1:4096")
        self.assertEqual(settings.opencode_dir, "/srv/alice-workspace")
        self.assertEqual(settings.second_ssh, "")
        self.assertEqual(settings.yandex_station_id, "")
        self.assertEqual(settings.jev_model, "jev-1.13-free")
        self.assertEqual(settings.answer_command, "скажи ии агенту ответ")
        self.assertEqual(
            settings.opencode_go_base_url, "https://opencode.ai/inference/go"
        )
        self.assertEqual(
            settings.opencode_go_model, "deepseek-v4.1-flash-fast"
        )
        self.assertTrue(settings.direct_enabled)
        self.assertEqual(settings.direct_max_tokens, 600)
        self.assertEqual(settings.direct_history_messages, 12)
        self.assertEqual(settings.direct_deep_model, "deepseek-v4.1-flash")
        self.assertEqual(settings.direct_reasoning_effort, "low")
        self.assertEqual(settings.direct_deep_reasoning_effort, "high")
        self.assertEqual(settings.direct_inline_wait_sec, 3.5)
        self.assertEqual(settings.agent_model_provider, "opencode-go")
        self.assertEqual(
            settings.agent_model_quick, "deepseek-v4.1-flash-fast"
        )
        self.assertEqual(
            settings.agent_model_standard, "deepseek-v4.1-flash-fast"
        )
        self.assertEqual(
            settings.agent_model_deep, "deepseek-v4.1-flash-fast"
        )
        self.assertEqual(settings.agent_variant_quick, "low")
        self.assertEqual(settings.agent_variant_standard, "high")
        self.assertEqual(settings.agent_variant_deep, "max")
        self.assertEqual(settings.max_tts, 1200)
        self.assertEqual(settings.session_ttl, 3600)
        self.assertEqual(settings.cleanup_interval, 120)
        self.assertEqual(settings.progress_interval, 60)
        self.assertEqual(settings.progress_poll, 15)
        self.assertTrue(settings.dialog_mode_default)

    def test_load_settings_from_environment(self):
        env = {
            "PORT": "8042",
            "BIND_ADDRESS": "127.0.0.2",
            "YANDEX_STATION_DEVICE_ID": "station-1",
            "YANDEX_X_TOKEN_PATH": "/x/token",
            "YANDEX_SESSION_PATH": "/x/session.json",
            "YANDEX_X_TOKEN": " secret ",
            "JEV_URL": "https://example.test/jev",
            "JEV_MODEL": "jev-test",
            "JEV_TIMEOUT": "2.5",
            "JEV_ENABLED": "0",
            "JEV_CONFIRM_RISKY": "false",
            "JEV_RISKY_THRESHOLD": "0.5",
            "JEV_SEND_CONTEXT": "off",
            "ANSWER_COMMAND": "ответ",
            "OPENCODE_GO_BASE_URL": "https://go.example.test",
            "OPENCODE_GO_MODEL": "glm-test",
            "OPENCODE_GO_API_KEY_PATH": "/x/go-key",
            "OPENCODE_GO_API_KEY": " go-secret ",
            "OPENCODE_GO_TIMEOUT": "7.5",
            "DIRECT_ENABLED": "0",
            "DIRECT_MAX_TOKENS": "123",
            "DIRECT_HISTORY_MESSAGES": "4",
            "DIRECT_INLINE_WAIT_SEC": "0.5",
            "DIRECT_DEEP_MODEL": "deep-test",
            "DIRECT_REASONING_EFFORT": " high ",
            "DIRECT_DEEP_REASONING_EFFORT": "max",
            "OPENCODE_AGENT_PROVIDER": "prov",
            "OPENCODE_AGENT_MODEL_QUICK": "mq",
            "OPENCODE_AGENT_MODEL_STANDARD": "ms",
            "OPENCODE_AGENT_MODEL_DEEP": "md",
            "OPENCODE_AGENT_VARIANT_QUICK": "vq",
            "OPENCODE_AGENT_VARIANT_STANDARD": "vs",
            "OPENCODE_AGENT_VARIANT_DEEP": "vd",
        }
        with patch.dict(os.environ, env, clear=True):
            settings = load_settings()
        self.assertEqual((settings.host, settings.port), ("127.0.0.2", 8042))
        self.assertEqual(settings.yandex_station_id, "station-1")
        self.assertEqual(settings.yandex_x_token_path, "/x/token")
        self.assertEqual(settings.yandex_session_path, "/x/session.json")
        self.assertEqual(settings.yandex_x_token, "secret")
        self.assertEqual(settings.jev_url, "https://example.test/jev")
        self.assertEqual(settings.jev_model, "jev-test")
        self.assertEqual(settings.jev_timeout, 2.5)
        self.assertFalse(settings.jev_enabled)
        self.assertFalse(settings.jev_confirm_risky)
        self.assertEqual(settings.jev_risky_threshold, 0.5)
        self.assertFalse(settings.jev_send_context)
        self.assertEqual(settings.answer_command, "ответ")
        self.assertEqual(
            settings.opencode_go_base_url, "https://go.example.test"
        )
        self.assertEqual(settings.opencode_go_model, "glm-test")
        self.assertEqual(settings.opencode_go_api_key_path, "/x/go-key")
        self.assertEqual(settings.opencode_go_api_key, "go-secret")
        self.assertEqual(settings.opencode_go_timeout, 7.5)
        self.assertFalse(settings.direct_enabled)
        self.assertEqual(settings.direct_max_tokens, 123)
        self.assertEqual(settings.direct_history_messages, 4)
        self.assertEqual(settings.direct_inline_wait_sec, 0.5)
        self.assertEqual(settings.direct_deep_model, "deep-test")
        self.assertEqual(settings.direct_reasoning_effort, "high")
        self.assertEqual(settings.direct_deep_reasoning_effort, "max")
        self.assertEqual(settings.agent_model_provider, "prov")
        self.assertEqual(settings.agent_model_quick, "mq")
        self.assertEqual(settings.agent_model_standard, "ms")
        self.assertEqual(settings.agent_model_deep, "md")
        self.assertEqual(settings.agent_variant_quick, "vq")
        self.assertEqual(settings.agent_variant_standard, "vs")
        self.assertEqual(settings.agent_variant_deep, "vd")

    def test_new_integration_settings_defaults(self):
        settings = Settings()
        self.assertEqual(
            settings.storage_path,
            "/root/.cache/matrix-alice/matrix.sqlite3",
        )
        self.assertTrue(settings.memory_enabled)
        self.assertEqual(settings.memory_context_limit, 6)
        self.assertEqual(settings.memory_history_limit, 8)
        self.assertTrue(settings.memory_summary_enabled)
        self.assertEqual(settings.memory_summary_every, 8)
        self.assertTrue(settings.memory_auto_profile)
        self.assertEqual(
            settings.telegram_bot_token_path,
            "/root/.secrets/telegram-bot-token",
        )
        self.assertEqual(
            settings.telegram_chat_id_path,
            "/root/.secrets/telegram-chat-id",
        )
        self.assertFalse(settings.telegram_bridge_enabled)
        self.assertEqual(settings.telegram_long_answer_threshold, 900)
        self.assertTrue(settings.scheduler_enabled)
        self.assertEqual(settings.scheduler_poll, 5.0)
        self.assertEqual(settings.user_timezone, "Europe/Moscow")
        self.assertEqual(settings.morning_brief_time, "")
        self.assertEqual(settings.morning_brief_user, "")
        self.assertTrue(settings.preferences_enabled)
        self.assertTrue(settings.watchdog_enabled)
        self.assertEqual(settings.watchdog_interval, 300)
        self.assertEqual(settings.disk_warn_percent, 85)
        self.assertEqual(settings.mem_warn_percent, 90)
        self.assertEqual(settings.cert_warn_days, 14)
        self.assertEqual(
            settings.watchdog_domain, ""
        )
        self.assertTrue(settings.metrics_enabled)
        self.assertEqual(
            settings.webhook_skill_id,
            "",
        )
        self.assertTrue(settings.webhook_verify_skill_id)
        self.assertEqual(settings.webhook_user_allowlist, "")
        self.assertEqual(settings.webhook_rate_limit_per_min, 60)
        self.assertEqual(settings.webhook_rate_limit_burst, 20)
        self.assertFalse(settings.debug_endpoints_allow_remote)
        self.assertTrue(settings.risk_policy_enabled)

    def test_new_settings_loaded_from_environment(self):
        env = {
            "MATRIX_DB_PATH": "/tmp/custom.sqlite3",
            "MEMORY_ENABLED": "0",
            "MEMORY_CONTEXT_LIMIT": "3",
            "MEMORY_HISTORY_LIMIT": "4",
            "MEMORY_SUMMARY_ENABLED": "off",
            "MEMORY_SUMMARY_EVERY": "6",
            "MEMORY_AUTO_PROFILE": "no",
            "TELEGRAM_BOT_TOKEN": " tok ",
            "TELEGRAM_CHAT_ID": " 123 ",
            "TELEGRAM_BRIDGE_ENABLED": "1",
            "TELEGRAM_ALLOWED_CHAT_IDS": "1,2",
            "TELEGRAM_LONG_ANSWER_THRESHOLD": "500",
            "SCHEDULER_ENABLED": "0",
            "SCHEDULER_POLL": "2.5",
            "USER_TIMEZONE": "Asia/Yekaterinburg",
            "MORNING_BRIEF_TIME": "08:30",
            "MORNING_BRIEF_USER": "u42",
            "PREFERENCES_ENABLED": "false",
            "WATCHDOG_ENABLED": "0",
            "WATCHDOG_INTERVAL": "120",
            "DISK_WARN_PERCENT": "70",
            "MEM_WARN_PERCENT": "80",
            "CERT_WARN_DAYS": "7",
            "WATCHDOG_DOMAIN": "example.test",
            "METRICS_ENABLED": "0",
            "WEBHOOK_SKILL_ID": "skill-9",
            "WEBHOOK_VERIFY_SKILL_ID": "0",
            "WEBHOOK_USER_ALLOWLIST": "u1,u2",
            "WEBHOOK_RATE_LIMIT_PER_MIN": "10",
            "WEBHOOK_RATE_LIMIT_BURST": "5",
            "DEBUG_ENDPOINTS_ALLOW_REMOTE": "true",
            "RISK_POLICY_ENABLED": "0",
        }
        with patch.dict(os.environ, env, clear=True):
            settings = load_settings()
        self.assertEqual(settings.storage_path, "/tmp/custom.sqlite3")
        self.assertFalse(settings.memory_enabled)
        self.assertEqual(settings.memory_context_limit, 3)
        self.assertEqual(settings.memory_history_limit, 4)
        self.assertFalse(settings.memory_summary_enabled)
        self.assertEqual(settings.memory_summary_every, 6)
        self.assertFalse(settings.memory_auto_profile)
        self.assertEqual(settings.telegram_bot_token, "tok")
        self.assertEqual(settings.telegram_chat_id, "123")
        self.assertTrue(settings.telegram_bridge_enabled)
        self.assertEqual(settings.telegram_allowed_chat_ids, "1,2")
        self.assertEqual(settings.telegram_long_answer_threshold, 500)
        self.assertFalse(settings.scheduler_enabled)
        self.assertEqual(settings.scheduler_poll, 2.5)
        self.assertEqual(settings.user_timezone, "Asia/Yekaterinburg")
        self.assertEqual(settings.morning_brief_time, "08:30")
        self.assertEqual(settings.morning_brief_user, "u42")
        self.assertFalse(settings.preferences_enabled)
        self.assertFalse(settings.watchdog_enabled)
        self.assertEqual(settings.watchdog_interval, 120)
        self.assertEqual(settings.disk_warn_percent, 70)
        self.assertEqual(settings.mem_warn_percent, 80)
        self.assertEqual(settings.cert_warn_days, 7)
        self.assertEqual(settings.watchdog_domain, "example.test")
        self.assertFalse(settings.metrics_enabled)
        self.assertEqual(settings.webhook_skill_id, "skill-9")
        self.assertFalse(settings.webhook_verify_skill_id)
        self.assertEqual(settings.webhook_user_allowlist, "u1,u2")
        self.assertEqual(settings.webhook_rate_limit_per_min, 10)
        self.assertEqual(settings.webhook_rate_limit_burst, 5)
        self.assertTrue(settings.debug_endpoints_allow_remote)
        self.assertFalse(settings.risk_policy_enabled)

    def test_opencode_connection_settings_defaults(self):
        settings = Settings()
        self.assertEqual(settings.opencode_user, "opencode")
        self.assertEqual(
            settings.opencode_password_path,
            "/root/.secrets/opencode-deploy-password",
        )
        self.assertEqual(settings.opencode_password, "")
        self.assertEqual(settings.agent_timeout, 900)
        self.assertEqual(settings.jev_api_key_path, "/root/.secrets/jev-api-key")

    def test_opencode_connection_settings_from_environment(self):
        env = {
            "OPENCODE_BASE_URL": "http://100.64.0.10:4096",
            "OPENCODE_USER": "opencode",
            "OPENCODE_DIR": "/home/developer/matrix-workspace",
            "OPENCODE_PASSWORD_PATH": "/run/secrets/opencode",
            "OPENCODE_PASSWORD": " secret ",
            "AGENT_TIMEOUT": "1200",
            "SECOND_SERVER_SSH": "root@10.0.0.5",
            "JEV_API_KEY_PATH": "/data/jev-api-key",
        }
        with patch.dict(os.environ, env, clear=True):
            settings = load_settings()
        self.assertEqual(settings.opencode_base_url, "http://100.64.0.10:4096")
        self.assertEqual(settings.opencode_user, "opencode")
        self.assertEqual(settings.opencode_dir, "/home/developer/matrix-workspace")
        self.assertEqual(settings.opencode_password_path, "/run/secrets/opencode")
        self.assertEqual(settings.opencode_password, "secret")
        self.assertEqual(settings.agent_timeout, 1200)
        self.assertEqual(settings.second_ssh, "root@10.0.0.5")
        self.assertEqual(settings.jev_api_key_path, "/data/jev-api-key")

    def test_opencode_connection_defaults_loaded_when_env_missing(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = load_settings()
        self.assertEqual(settings.opencode_base_url, "http://127.0.0.1:4096")
        self.assertEqual(settings.opencode_user, "opencode")
        self.assertEqual(settings.opencode_dir, "/srv/alice-workspace")
        self.assertEqual(
            settings.opencode_password_path,
            "/root/.secrets/opencode-deploy-password",
        )
        self.assertEqual(settings.opencode_password, "")
        self.assertEqual(settings.agent_timeout, 900)
        self.assertEqual(settings.second_ssh, "")
        self.assertEqual(settings.jev_api_key_path, "/root/.secrets/jev-api-key")

    def test_with_overrides(self):
        settings = Settings().with_overrides(port=9999)
        self.assertEqual(settings.port, 9999)
        self.assertEqual(Settings().port, 8080)


if __name__ == "__main__":
    unittest.main()
