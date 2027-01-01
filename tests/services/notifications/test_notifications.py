import unittest

from matrix_alice.services.notifications import NotificationService


class FakeTelegram:
    def __init__(self, available=True, result=True, error=None):
        self.available = available
        self.result = result
        self.error = error
        self.sent = []

    def send(self, user_id, text, **kwargs):
        if self.error is not None:
            raise self.error
        self.sent.append((user_id, text, kwargs))
        return self.result


class NotificationTests(unittest.TestCase):
    def test_empty_text_is_not_sent(self):
        telegram = FakeTelegram()
        voice_calls = []
        svc = NotificationService(telegram, lambda text: voice_calls.append(text) or True)
        self.assertFalse(svc.send("u1", "   "))
        self.assertEqual(telegram.sent, [])
        self.assertEqual(voice_calls, [])

    def test_telegram_success_skips_voice(self):
        telegram = FakeTelegram()
        voice_calls = []
        svc = NotificationService(telegram, lambda text: voice_calls.append(text) or True)
        self.assertTrue(svc.available)
        self.assertTrue(
            svc.send(
                "u1",
                " привет ",
                buttons=[[("ok", "confirm")]],
                disable_notification=True,
            )
        )
        self.assertEqual(
            telegram.sent,
            [
                (
                    "u1",
                    "привет",
                    {
                        "buttons": [[("ok", "confirm")]],
                        "disable_notification": True,
                    },
                )
            ],
        )
        self.assertEqual(voice_calls, [])

    def test_telegram_failure_falls_back_to_voice(self):
        telegram = FakeTelegram(result=False)
        voice_calls = []
        svc = NotificationService(
            telegram, lambda text: voice_calls.append(text) or True
        )
        self.assertTrue(svc.send("u1", "текст"))
        self.assertEqual(voice_calls, ["текст"])

    def test_telegram_exception_falls_back_to_voice(self):
        telegram = FakeTelegram(error=RuntimeError("boom"))
        voice_calls = []
        svc = NotificationService(
            telegram, lambda text: voice_calls.append(text) or False
        )
        self.assertFalse(svc.send("u1", "текст"))
        self.assertEqual(voice_calls, ["текст"])

    def test_telegram_user_never_falls_back_to_voice(self):
        telegram = FakeTelegram(result=False)
        voice_calls = []
        svc = NotificationService(
            telegram, lambda text: voice_calls.append(text) or True
        )
        self.assertFalse(svc.send("tg:123", "текст"))
        self.assertEqual(voice_calls, [])
        unavailable = NotificationService(
            FakeTelegram(available=False),
            lambda text: voice_calls.append(text) or True,
        )
        self.assertFalse(unavailable.send("tg:123", "текст"))
        self.assertEqual(voice_calls, [])

    def test_no_telegram_uses_voice_and_never_raises(self):
        voice_calls = []
        svc = NotificationService(None, lambda text: voice_calls.append(text) or True)
        self.assertTrue(svc.available)
        self.assertTrue(svc.send("u1", "текст"))
        self.assertEqual(voice_calls, ["текст"])

        def broken_voice(text):
            raise RuntimeError("voice down")

        broken = NotificationService(None, broken_voice)
        self.assertFalse(broken.send("u1", "текст"))
        empty = NotificationService()
        self.assertFalse(empty.available)
        self.assertFalse(empty.send("u1", "текст"))


if __name__ == "__main__":
    unittest.main()
