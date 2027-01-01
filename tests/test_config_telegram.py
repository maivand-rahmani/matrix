import os
import unittest
from unittest.mock import patch

from matrix_alice.config import Settings, load_settings


class TelegramConfigTests(unittest.TestCase):
    def test_telegram_defaults(self):
        settings = Settings()
        self.assertEqual(settings.telegram_owner_user_ids, "")
        self.assertEqual(settings.telegram_allowed_user_ids, "")
        self.assertEqual(settings.telegram_access_mode, "allowlist")
        self.assertTrue(settings.telegram_blocked_reply)
        self.assertEqual(settings.telegram_rate_limit_per_min, 60)
        self.assertEqual(settings.telegram_rate_limit_burst, 20)
        self.assertTrue(settings.telegram_command_log_enabled)
        self.assertEqual(settings.telegram_log_lines_default, 60)
        self.assertEqual(settings.telegram_log_lines_max, 300)
        self.assertEqual(settings.telegram_max_upload_mb, 20)
        self.assertEqual(settings.telegram_max_voice_seconds, 300)
        self.assertEqual(settings.telegram_alert_mute_minutes, 60)
        self.assertEqual(settings.telegram_alert_check_interval, 60.0)
        self.assertEqual(
            settings.telegram_digest_sections,
            "server,work,jobs,personal",
        )
        self.assertEqual(settings.telegram_voice_replies_default, "off")
        self.assertEqual(settings.telegram_tts_voice, "")
        self.assertEqual(settings.telegram_tts_folder_id, "")
        self.assertEqual(
            settings.telegram_media_dir,
            "/root/.cache/matrix-alice/telegram-media",
        )
        self.assertEqual(
            settings.telegram_export_dir,
            "/root/.cache/matrix-alice/exports",
        )
        self.assertEqual(settings.telegram_export_ttl_seconds, 3600)
        self.assertEqual(settings.telegram_export_max_messages, 5000)
        self.assertEqual(settings.telegram_webapp_url, "")
        self.assertEqual(settings.telegram_miniapp_url, "")

    def test_telegram_env_overrides(self):
        env = {
            "TELEGRAM_OWNER_USER_IDS": "1,2",
            "TELEGRAM_ALLOWED_USER_IDS": "3",
            "TELEGRAM_ALLOWED_CHAT_IDS": "-1001",
            "TELEGRAM_ACCESS_MODE": "open",
            "TELEGRAM_BLOCKED_REPLY": "0",
            "TELEGRAM_BOT_USERNAME": "@alice_bot",
            "TELEGRAM_RATE_LIMIT_PER_MIN": "120",
            "TELEGRAM_RATE_LIMIT_BURST": "30",
            "TELEGRAM_COMMAND_LOG_ENABLED": "false",
            "TELEGRAM_LOG_LINES_DEFAULT": "25",
            "TELEGRAM_LOG_LINES_MAX": "100",
            "TELEGRAM_MAX_UPLOAD_MB": "10",
            "TELEGRAM_MAX_VOICE_SECONDS": "60",
            "TELEGRAM_ALERT_CHAT_ID": "-1002",
            "TELEGRAM_ALERT_MUTE_MINUTES": "15",
            "TELEGRAM_ALERT_CHECK_INTERVAL": "30",
            "TELEGRAM_DIGEST_SECTIONS": "server,personal",
            "TELEGRAM_VOICE_REPLIES_DEFAULT": "auto",
            "TELEGRAM_STT_PROVIDER": "whisper",
            "TELEGRAM_STT_BASE_URL": "https://stt.local/v1",
            "TELEGRAM_STT_MODEL": "whisper-1",
            "TELEGRAM_STT_API_KEY_PATH": "/tmp/stt-key",
            "TELEGRAM_STT_API_KEY": "stt-secret",
            "TELEGRAM_TTS_PROVIDER": "yandex",
            "TELEGRAM_TTS_BASE_URL": "https://tts.local",
            "TELEGRAM_TTS_MODEL": "tts-model",
            "TELEGRAM_TTS_VOICE": "alena",
            "TELEGRAM_TTS_FOLDER_ID": "folder-1",
            "TELEGRAM_TTS_API_KEY_PATH": "/tmp/tts-key",
            "TELEGRAM_TTS_API_KEY": "tts-secret",
            "TELEGRAM_MEDIA_DIR": "/tmp/media",
            "TELEGRAM_EXPORT_DIR": "/tmp/exports",
            "TELEGRAM_EXPORT_TTL_SECONDS": "60",
            "TELEGRAM_EXPORT_MAX_MESSAGES": "100",
            "TELEGRAM_WEBAPP_URL": "https://app.local",
            "TELEGRAM_MINIAPP_URL": "  https://example.org/app  ",
        }
        with patch.dict(os.environ, env, clear=True):
            settings = load_settings()
        self.assertEqual(settings.telegram_owner_user_ids, "1,2")
        self.assertEqual(settings.telegram_allowed_user_ids, "3")
        self.assertEqual(settings.telegram_allowed_chat_ids, "-1001")
        self.assertEqual(settings.telegram_access_mode, "open")
        self.assertFalse(settings.telegram_blocked_reply)
        self.assertEqual(settings.telegram_bot_username, "alice_bot")
        self.assertEqual(settings.telegram_rate_limit_per_min, 120)
        self.assertEqual(settings.telegram_rate_limit_burst, 30)
        self.assertFalse(settings.telegram_command_log_enabled)
        self.assertEqual(settings.telegram_log_lines_default, 25)
        self.assertEqual(settings.telegram_log_lines_max, 100)
        self.assertEqual(settings.telegram_max_upload_mb, 10)
        self.assertEqual(settings.telegram_max_voice_seconds, 60)
        self.assertEqual(settings.telegram_alert_chat_id, "-1002")
        self.assertEqual(settings.telegram_alert_mute_minutes, 15)
        self.assertEqual(settings.telegram_alert_check_interval, 30.0)
        self.assertEqual(settings.telegram_digest_sections, "server,personal")
        self.assertEqual(settings.telegram_voice_replies_default, "auto")
        self.assertEqual(settings.telegram_stt_provider, "whisper")
        self.assertEqual(settings.telegram_stt_base_url, "https://stt.local/v1")
        self.assertEqual(settings.telegram_stt_model, "whisper-1")
        self.assertEqual(settings.telegram_stt_api_key_path, "/tmp/stt-key")
        self.assertEqual(settings.telegram_stt_api_key, "stt-secret")
        self.assertEqual(settings.telegram_tts_provider, "yandex")
        self.assertEqual(settings.telegram_tts_base_url, "https://tts.local")
        self.assertEqual(settings.telegram_tts_model, "tts-model")
        self.assertEqual(settings.telegram_tts_voice, "alena")
        self.assertEqual(settings.telegram_tts_folder_id, "folder-1")
        self.assertEqual(settings.telegram_tts_api_key_path, "/tmp/tts-key")
        self.assertEqual(settings.telegram_tts_api_key, "tts-secret")
        self.assertEqual(settings.telegram_media_dir, "/tmp/media")
        self.assertEqual(settings.telegram_export_dir, "/tmp/exports")
        self.assertEqual(settings.telegram_export_ttl_seconds, 60)
        self.assertEqual(settings.telegram_export_max_messages, 100)
        self.assertEqual(settings.telegram_webapp_url, "https://app.local")
        self.assertEqual(settings.telegram_miniapp_url, "https://example.org/app")


if __name__ == "__main__":
    unittest.main()
