"""Authentication and routing for Mini App agent runs."""

import json
import tempfile
import threading
import unittest
from unittest.mock import patch

from matrix_alice.bootstrap import build_application
from matrix_alice.services.miniapp.tasks import RunError
from tests.services.miniapp.test_miniapp import (
    NOW,
    TOKEN,
    make_miniapp,
    signed,
)
from tests.test_bootstrap_telegram import make_settings


class RunService:
    def __init__(self):
        self.calls = []
        self.error = None

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if self.error:
            raise RunError(self.error)
        return {"value": name}

    def options(self, owner):
        return self._call("options", owner)

    def prepare(self, owner, payload):
        return self._call("prepare", owner, payload)

    def browse(self, owner, payload):
        return self._call("browse", owner, payload)

    def confirm(self, owner, token):
        return self._call("confirm", owner, token)

    def get(self, owner, number):
        return self._call("get", owner, number)

    def cancel(self, owner, number):
        return self._call("cancel", owner, number)

    def retry_preview(self, owner, number):
        return self._call("retry_preview", owner, number)


class RunRoutingTests(unittest.TestCase):
    def setUp(self):
        self.app = make_miniapp(owner="100")
        self.service = RunService()
        self.app.tasks = self.service
        self.app.router._audit = lambda *args, **kwargs: None
        self.app.screens.build = lambda *args: {}

    def call(self, verb, args, init=None):
        request = {
            "init": signed(100) if init is None else init,
            "screen": "weather",
            "verb": verb,
            "args": args,
        }
        return self.app.handle(json.dumps(request).encode())

    def test_routes_only_authenticated_owner_and_passes_server_identity(self):
        task = {"task": " preserve\nthis ", "effort": "", "agent": "", "model": "",
                "target": "server", "working_dir": "/srv/work"}
        browse = {"target": "server", "path": "/srv/work"}
        cases = (
            ("options", {}, ("options", "tg:100")),
            ("prepare", task, ("prepare", "tg:100", task)),
            ("browse", browse, ("browse", "tg:100", browse)),
            ("confirm", {"token": "preview-token"}, ("confirm", "tg:100", "preview-token")),
            ("get", {"id": 7}, ("get", "tg:100", 7)),
            ("cancel", {"id": 7}, ("cancel", "tg:100", 7)),
            ("retry", {"id": 7}, ("retry_preview", "tg:100", 7)),
        )
        for verb, args, expected in cases:
            status, body = self.call("run." + verb, args)
            self.assertEqual((status, body["ok"], body["value"]), (200, True, expected[0]))
            self.assertEqual(self.service.calls[-1], expected)

        calls = list(self.service.calls)
        self.assertEqual(self.call("run.confirm", {"token": "x"}, signed(200))[0], 403)
        self.assertEqual(self.call("run.confirm", {"token": "x"}, "invalid")[0], 401)
        self.assertEqual(self.service.calls, calls)

    def test_non_object_and_extra_control_fields_do_not_reach_service(self):
        for verb, args in (
            ("options", None),
            ("options", {"user_id": "tg:200"}),
            ("confirm", {"token": "x", "user_id": "tg:200"}),
            ("confirm", {"token": "x", "task": "replacement"}),
            ("browse", {"target": "server"}),
            ("browse", {"target": "server", "path": "/srv/work", "extra": "x"}),
            ("browse", {"target": "server", "path": "/srv/work", "user_id": "tg:200"}),
            ("browse", None),
            ("get", {"id": 7, "channel": "telegram"}),
            ("cancel", {"id": 7, "destructive": False}),
            ("retry", {"id": 7, "task": "changed"}),
            ("retry", {}),
            ("unknown", {}),
        ):
            status, body = self.call("run." + verb, args)
            self.assertEqual((status, body["ok"], body["say"]), (200, False, "bad_request"))
        self.assertEqual(self.service.calls, [])

    def test_safe_service_error_is_returned_without_exception_text(self):
        self.service.error = "confirmation_unknown"
        status, body = self.call("run.confirm", {"token": "x"})
        self.assertEqual((status, body["ok"]), (200, False))
        self.assertEqual(body["code"], "confirmation_unknown")
        self.assertEqual(body["say"], "confirmation_unknown")
        self.assertNotIn("x", json.dumps(body))

    def test_absent_service_is_unavailable_not_an_in_memory_fallback(self):
        self.app.tasks = None
        status, body = self.call("run.options", {})
        self.assertEqual(status, 200)
        self.assertEqual(
            (
                body["ok"],
                body["available"],
                body["working_dir"],
                body["agents"],
                body["models"],
                body["targets"],
                body["auto_model"],
            ),
            (True, False, "", [], [], [], None),
        )
        status, body = self.call("run.confirm", {"token": "x"})
        self.assertEqual((status, body["ok"], body["say"]), (200, False, "unavailable"))


class RunWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def build(self, *, owners="100"):
        app = build_application(make_settings(
            self.tmp.name,
            telegram_bot_token=TOKEN,
            telegram_miniapp_url="https://example.org/app",
            telegram_owner_user_ids=owners,
        ))
        self.addCleanup(lambda: app.db.close() if app.db is not None else None)
        app.miniapp.clock = lambda: NOW
        app.miniapp.screens.build = lambda *args: {}
        catalog = app.miniapp.tasks.catalog
        catalog.list_agents = lambda **kwargs: [
            {"id": "build", "name": "Build", "hidden": False}
        ]
        catalog.list_models = lambda **kwargs: [
            {
                "provider": "example",
                "id": "model",
                "key": "example/model",
                "name": "Model",
                "type": "chat",
                "variants": ["low"],
            }
        ]
        return app

    def test_run_store_is_wired_to_the_live_miniapp(self):
        app = self.build()
        status, body = app.miniapp.handle(json.dumps({
            "init": signed(100), "screen": "weather",
            "verb": "run.options", "args": {},
        }).encode())
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn("available", body)

    def test_run_store_failure_does_not_disable_other_storage(self):
        with patch(
            "matrix_alice.bootstrap.MiniAppRunStore",
            side_effect=RuntimeError("private-marker"),
        ), patch("matrix_alice.bootstrap.log") as logged:
            app = self.build()
        self.assertIsNotNone(app.db)
        self.assertIsNotNone(app.jobs)
        self.assertIsNotNone(app.miniapp)
        self.assertNotIn("private-marker", repr(logged.call_args_list))
        status, body = app.miniapp.handle(json.dumps({
            "init": signed(100), "screen": "weather",
            "verb": "run.options", "args": {},
        }).encode())
        self.assertEqual(status, 200)
        self.assertFalse(body["available"])

    def test_signed_preview_confirm_and_replay_through_real_runner(self):
        app = self.build()
        prompted = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        calls = []

        class OpenCode:
            def create_session(self, title, directory, **options):
                calls.append(("session", title, directory, options))
                return "ses_example"


            def prompt(self, session_id, text):
                calls.append(("prompt", session_id, text))
                prompted.set()

            def wait(self, session_id):
                release.wait(5)

            def list_messages(self, session_id, limit=30):
                return [{"type": "assistant", "content": [{"type": "text", "text": "done"}]}]

            def interrupt(self, session_id):
                calls.append(("interrupt", session_id))

        runner = app.miniapp.tasks.runner
        runner.opencode = OpenCode()
        runner.on_finished = lambda *args: finished.set()
        self.addCleanup(release.set)

        def send(verb, args, user=100):
            return app.miniapp.handle(json.dumps({
                "init": signed(user), "screen": "weather",
                "verb": "run." + verb, "args": args,
            }).encode())

        task = {"task": "  first line\nsecond line  ", "effort": "low",
                "agent": "build", "model": "example/model",
                "target": "server", "working_dir": app.settings.opencode_dir}
        status, preview = send("prepare", task)
        self.assertEqual((status, preview["ok"]), (200, True))
        self.assertEqual(preview["task"], "first line\nsecond line")
        self.assertEqual(preview["effort"], "low")
        self.assertEqual(preview["model"], "example/model")
        self.assertEqual(preview["target"], "server")
        self.assertEqual(preview["target_name"], "server")
        self.assertEqual(preview["working_dir"], app.settings.opencode_dir)
        self.assertEqual(calls, [])

        token = preview["token"]
        self.assertFalse(send("confirm", {"token": token, "task": "changed"})[1]["ok"])
        self.assertEqual(calls, [])
        self.assertEqual(send("confirm", {"token": token}, user=200)[0], 403)
        status, started = send("confirm", {"token": token})
        self.assertEqual((status, started["ok"], started["reused"]), (200, True, False))
        self.assertTrue(prompted.wait(5))
        job_id = started["run_id"]
        status, replay = send("confirm", {"token": token})
        self.assertEqual((status, replay["run_id"], replay["reused"]), (200, job_id, True))
        self.assertEqual(sum(call[0] == "prompt" for call in calls), 1)
        session_call = next(c for c in calls if c[0] == "session")
        self.assertEqual(session_call[2], app.settings.opencode_dir)
        self.assertIn("first line\nsecond line", next(c[2] for c in calls if c[0] == "prompt"))

        status, live = send("get", {"id": job_id})
        self.assertEqual((status, live["status"], live["can_cancel"]), (200, "running", True))
        self.assertNotIn("ses_example", json.dumps(live))
        release.set()
        self.assertTrue(finished.wait(5))
        status, result = send("get", {"id": job_id})
        self.assertEqual((status, result["status"], result["result"]), (200, "done", "done"))
        self.assertFalse(result["result_truncated"])
        self.assertFalse(result["error_truncated"])
        self.assertTrue(result["retryable"])

        status, retry_preview = send("retry", {"id": job_id})
        self.assertEqual((status, retry_preview["ok"]), (200, True))
        self.assertEqual(retry_preview["task"], "first line\nsecond line")
        self.assertEqual(retry_preview["effort"], "low")
        self.assertEqual(retry_preview["model"], "example/model")
        self.assertEqual(retry_preview["target"], "server")
        self.assertEqual(retry_preview["working_dir"], app.settings.opencode_dir)
        self.assertNotEqual(retry_preview["token"], token)
        self.assertEqual(send("retry", {"id": job_id}, user=200)[0], 403)

    def test_two_signed_owners_cannot_inspect_or_cancel_each_others_runs(self):
        app = self.build(owners="100,200")
        prompted = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        calls = []

        class OpenCode:
            def create_session(self, title, directory, **options):
                calls.append("session")
                return "ses_owner_a"

            def prompt(self, session_id, text):
                calls.append("prompt")
                prompted.set()

            def wait(self, session_id):
                release.wait(5)

            def list_messages(self, session_id, limit=30):
                return [{"type": "assistant", "content": [{"type": "text", "text": "done"}]}]

            def interrupt(self, session_id):
                calls.append("interrupt")

        runner = app.miniapp.tasks.runner
        runner.opencode = OpenCode()
        runner.on_finished = lambda *args: finished.set()

        def finish_worker():
            release.set()
            if prompted.is_set():
                finished.wait(5)

        self.addCleanup(finish_worker)

        def send(user, verb, args):
            return app.miniapp.handle(json.dumps({
                "init": signed(user), "screen": "weather",
                "verb": "run." + verb, "args": args,
            }).encode())

        status, preview = send(100, "prepare", {"task": "owner A private task"})
        self.assertEqual((status, preview["ok"]), (200, True))
        token = preview["token"]
        status, foreign_confirm = send(200, "confirm", {"token": token})
        self.assertEqual((status, foreign_confirm["ok"], foreign_confirm["code"]),
                         (200, False, "confirmation_unknown"))
        self.assertEqual(calls, [])

        status, started = send(100, "confirm", {"token": token})
        self.assertEqual((status, started["ok"]), (200, True))
        self.assertTrue(prompted.wait(5))
        job_id = started["run_id"]

        status, foreign_get = send(200, "get", {"id": job_id})
        self.assertEqual((status, foreign_get["ok"], foreign_get["code"]),
                         (200, False, "not_found"))
        status, foreign_cancel = send(200, "cancel", {"id": job_id})
        self.assertEqual((status, foreign_cancel["ok"], foreign_cancel["outcome"]),
                         (200, True, "not_found"))
        self.assertNotIn("interrupt", calls)
        self.assertNotIn("owner A private task", json.dumps(foreign_get))

        status, own_get = send(100, "get", {"id": job_id})
        self.assertEqual((status, own_get["ok"], own_get["status"]),
                         (200, True, "running"))
        release.set()
        self.assertTrue(finished.wait(5))

    def test_signed_cancel_during_submission_remains_unresolved(self):
        app = self.build()
        submitted = threading.Event()
        release = threading.Event()
        persisted = threading.Event()
        calls = []

        class OpenCode:
            def create_session(self, title, directory, **options):
                return "ses_cancel_race"

            def prompt(self, session_id, text):
                calls.append("prompt")
                submitted.set()
                release.wait(5)

            def interrupt(self, session_id):
                calls.append("interrupt")

            def wait(self, session_id):
                raise AssertionError("an ambiguous submission must not be followed")

            def list_messages(self, session_id, limit=30):
                raise AssertionError("an ambiguous submission must not be read as done")

        runner = app.miniapp.tasks.runner
        runner.opencode = OpenCode()
        original_mark_status = runner.jobs.mark_status

        def mark_status(*args, **kwargs):
            result = original_mark_status(*args, **kwargs)
            persisted.set()
            return result

        runner.jobs.mark_status = mark_status

        def finish_worker():
            release.set()
            if submitted.is_set():
                persisted.wait(5)

        self.addCleanup(finish_worker)

        def send(verb, args):
            return app.miniapp.handle(json.dumps({
                "init": signed(100), "screen": "weather",
                "verb": "run." + verb, "args": args,
            }).encode())

        _, preview = send("prepare", {"task": "work that may still be running"})
        _, started = send("confirm", {"token": preview["token"]})
        self.assertTrue(submitted.wait(5))
        job_id = started["run_id"]

        status, cancelled = send("cancel", {"id": job_id})
        self.assertEqual((status, cancelled["ok"], cancelled["outcome"]),
                         (200, True, "requested"))
        status, live = send("get", {"id": job_id})
        self.assertEqual((status, live["status"], live["cancel_requested"]),
                         (200, "running", True))

        release.set()
        self.assertTrue(persisted.wait(5))
        status, unresolved = send("get", {"id": job_id})
        self.assertEqual((status, unresolved["status"], unresolved["cancel_requested"]),
                         (200, "cancel_requested", True))
        self.assertFalse(unresolved["can_cancel"])
        self.assertEqual(calls.count("prompt"), 1)
        self.assertEqual(calls.count("interrupt"), 2)


if __name__ == "__main__":
    unittest.main()
