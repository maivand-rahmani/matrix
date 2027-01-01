import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from unittest.mock import patch

from matrix_alice.core.text import chunk_text as core_chunk_text
from matrix_alice.integrations.yandex import quasar as yandex_quasar


class YandexQuasarHelperTests(unittest.TestCase):
    def test_chunk_text_is_shared(self):
        self.assertIs(yandex_quasar.chunk_text, core_chunk_text)
        parts = yandex_quasar.chunk_text("Привет. " * 5, limit=20)
        self.assertTrue(all(len(p) <= 20 for p in parts))

    def test_read_token_env_and_file_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "token"
            path.write_text(" file-token \n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("YANDEX_X_TOKEN", None)
                self.assertEqual(yandex_quasar.read_token(str(path)), "file-token")
            with patch.dict(os.environ, {"YANDEX_X_TOKEN": " env-token "}):
                self.assertEqual(yandex_quasar.read_token(str(path)), "env-token")
            self.assertEqual(
                yandex_quasar.read_token(str(Path(tmp) / "missing")), ""
            )

    def test_long_speech_is_sent_in_short_phrases(self):
        client = yandex_quasar.YandexQuasar.__new__(yandex_quasar.YandexQuasar)
        client.phrase_limit = yandex_quasar.MAX_PHRASE_LEN
        sent = []
        client._server_action = lambda instance, value: sent.append(value)
        with mock.patch.object(yandex_quasar.time, "sleep"):
            client.say("Раз два три четыре пять. " * 20)
        self.assertGreater(len(sent), 4)
        self.assertTrue(all(len(part) <= 100 for part in sent))


if __name__ == "__main__":
    unittest.main()
