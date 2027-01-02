"""One automatic update: waiting, installing, remembering and telling."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from matrix_alice.core.updates import MAX_FAILURES
from matrix_alice.services.updates.auto import (
    Blocked, RolledBack, State, UpdateError, commit_tests, run_once,
)


class FakeTarget:
    repository = "https://github.com/owner/name.git"

    def __init__(self, outcome=None):
        self.installed, self.latest = "old", "new"
        self.outcome = outcome
        self.deployed, self.told, self.moved = [], [], []

    def versions(self):
        return self.installed, self.latest

    def deploy(self, commit):
        self.deployed.append(commit)
        if self.outcome:
            raise self.outcome
        self.installed = commit
        return "updated"

    def settled(self, commit):
        self.moved.append(commit)

    def notify(self, result):
        self.told.append(result["status"])


@unittest.skipIf(os.name == "nt", "automatic updates run on Linux and macOS")
class RunTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def once(self, target, tests="passed"):
        return run_once(target, self.home, checks=lambda repository, commit: tests)

    def test_a_tested_version_is_installed_once(self):
        target = FakeTarget()
        self.assertEqual(self.once(target)["status"], "updated")
        self.assertEqual(self.once(target)["status"], "current")
        self.assertEqual((target.deployed, target.told, target.moved), (["new"], ["updated"], ["new"]))

    def test_nothing_is_installed_before_its_tests_pass(self):
        for state in ("running", "failed", "missing", "unknown"):
            target = FakeTarget()
            self.assertEqual(self.once(target, state)["status"], "waiting")
            self.assertEqual(target.deployed, [])

    def test_a_rolled_back_version_is_not_tried_again(self):
        target = FakeTarget(RolledBack("it did not start"))
        self.assertEqual(self.once(target)["status"], "rolled_back")
        self.assertEqual(self.once(target)["status"], "gave_up")
        self.assertEqual(target.deployed, ["new"])
        target.latest, target.outcome = "newer", None
        self.assertEqual(self.once(target)["status"], "updated")

    def test_other_failures_are_retried_a_few_times(self):
        target = FakeTarget(UpdateError("no network"))
        statuses = [self.once(target)["status"] for _ in range(MAX_FAILURES + 1)]
        self.assertEqual(statuses, ["failed"] * (MAX_FAILURES - 1) + ["gave_up"] * 2)
        self.assertEqual(len(target.deployed), MAX_FAILURES)
        self.assertEqual(target.told, ["gave_up"])

    def test_a_blocked_installation_is_reported_once_and_keeps_trying(self):
        target = FakeTarget(Blocked("commit or stash your changes"))
        for _ in range(MAX_FAILURES + 1):
            self.assertEqual(self.once(target)["status"], "blocked")
        self.assertEqual(target.told, ["blocked"])

    def test_news_that_could_not_be_left_is_told_on_a_later_run(self):
        target = FakeTarget(Blocked("commit or stash your changes"))
        target.notify = lambda result: (_ for _ in ()).throw(OSError("no folder"))
        self.assertEqual(self.once(target)["status"], "blocked")
        del target.notify
        self.once(target)
        self.assertEqual(target.told, ["blocked"])

    def test_two_runs_do_not_update_at_the_same_time(self):
        target = FakeTarget()
        with State(self.home).lock() as held:
            self.assertTrue(held)
            self.assertEqual(self.once(target)["status"], "busy")
        self.assertEqual(target.deployed, [])


class CommitTestsTests(unittest.TestCase):
    def test_unreadable_test_results_do_not_pass(self):
        class Client:
            def get(self, path):
                raise RuntimeError("GitHub HTTP 403")

        url = "https://github.com/owner/name.git"
        self.assertEqual(commit_tests(url, "a" * 40, client=Client()), "unknown")


if __name__ == "__main__":
    unittest.main()
