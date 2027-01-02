"""The server tells its owner what the updater did."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from matrix_alice.services.events import EventBus, UpdateNoticeSource


class NoticeTests(unittest.TestCase):
    def test_news_from_the_server_updater_is_published_once(self):
        class Store:
            keys = []

            def add(self, event):
                if event.key in self.keys:
                    return 0
                self.keys.append(event.key)
                self.event = event
                return len(self.keys)

        with TemporaryDirectory() as root:
            path = Path(root) / "update-notice.json"
            store = Store()
            source = UpdateNoticeSource(path, EventBus(store))
            self.assertEqual(source.poll(), 0)
            path.write_text(json.dumps(
                {"result": "rolled_back", "commit": "abc", "text": "Matrix server: went back"},
            ), encoding="utf-8")
            self.assertEqual((source.poll(), source.poll()), (1, 0))
            self.assertEqual(store.event.type, "update.rolled_back")


if __name__ == "__main__":
    unittest.main()
