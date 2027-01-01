import unittest

from matrix_alice.web.yandex import parse_yandex_request, yandex_response_payload


def payload(client_id="", screen=False, account="account", app="device"):
    session = {"session_id": "s", "message_id": 1, "user_id": app,
               "application": {"application_id": app}}
    if account:
        session["user"] = {"user_id": account}
    return {
        "meta": {"client_id": client_id, "interfaces": {"screen": {}} if screen else {}},
        "session": session,
        "request": {"command": "привет"},
    }


class YandexProtocolTests(unittest.TestCase):
    def test_the_account_is_the_user_on_every_device(self):
        request = parse_yandex_request(payload())
        self.assertEqual((request.user_id, request.app_id), ("account", "device"))

    def test_without_an_account_the_device_is_the_user(self):
        self.assertEqual(parse_yandex_request(payload(account="")).user_id, "device")

    def test_a_phone_is_told_apart_from_speakers(self):
        self.assertTrue(parse_yandex_request(payload(screen=True)).on_phone)
        self.assertFalse(parse_yandex_request(payload()).on_phone)
        station = payload("ru.yandex.quasar.app/1.0", screen=True)
        self.assertFalse(parse_yandex_request(station).on_phone)

    def test_speech_and_buttons_are_sent_only_when_set(self):
        plain = yandex_response_payload("a")["response"]
        self.assertEqual(plain, {"text": "a", "end_session": False})
        full = yandex_response_payload("a", tts="b", buttons=("Да",))["response"]
        self.assertEqual(full["tts"], "b")
        self.assertEqual(full["buttons"], [{"title": "Да", "hide": True}])


if __name__ == "__main__":
    unittest.main()
