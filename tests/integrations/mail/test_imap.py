import unittest

from matrix_alice.integrations.mail import Mailbox

LETTER = (
    "From: =?utf-8?b?0JDQvdGP?= <anya@example.com>\r\n"
    "Subject: =?utf-8?b?0JLRgdGC0YDQtdGH0LA=?=\r\n"
    "Date: Mon, 1 Feb 2027 10:00:00 +0300\r\n"
    "Content-Type: text/html; charset=utf-8\r\n\r\n"
    "<p>Увидимся <b>в пять</b></p>"
).encode("utf-8")


class FakeImap:
    def __init__(self, log):
        self.log = log
        self.literal = None

    def __call__(self, host, port, timeout=None):
        return self

    def login(self, user, password):
        self.log.append(("login", user))

    def select(self, folder, readonly=False):
        self.log.append(("select", folder, readonly))
        return "OK", [b"2"]

    def uid(self, command, *args):
        self.log.append((command, args, self.literal))
        if command == "SEARCH":
            return "OK", [b"3 7"]
        return "OK", [(b"1 (BODY[] {1}", LETTER), b")"]

    def logout(self):
        self.log.append(("logout",))


class MailboxTests(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.mailbox = Mailbox("imap.example.com", "me", "p", factory=FakeImap(self.log))

    def test_newest_first_without_marking_as_read(self):
        letters = self.mailbox.list(limit=5)
        self.assertEqual([item["id"] for item in letters], ["7", "3"])
        self.assertEqual(letters[0]["subject"], "Встреча")
        self.assertIn("Аня", letters[0]["sender"])
        self.assertIn(("select", "INBOX", True), self.log)
        fetched = [entry for entry in self.log if entry[0] == "FETCH"]
        self.assertTrue(all("PEEK" in entry[1][1] for entry in fetched))

    def test_search_text_is_sent_as_a_literal(self):
        self.mailbox.list(query='счет "x" )', unread=True)
        command = next(entry for entry in self.log if entry[0] == "SEARCH")
        self.assertEqual(command[1], ("CHARSET", "UTF-8", "UNSEEN", "TEXT"))
        self.assertEqual(command[2].decode(), 'счет "x" )')

    def test_html_letter_is_read_as_text(self):
        letter = self.mailbox.read("7")
        self.assertIn("Увидимся", letter["body"])
        self.assertNotIn("<b>", letter["body"])

    def test_only_numbers_are_ids(self):
        self.assertIsNone(self.mailbox.read("1:*"))
        self.assertEqual(self.log, [])

    def test_off_without_settings(self):
        self.assertFalse(Mailbox("", "", "").available)


if __name__ == "__main__":
    unittest.main()
