"""Which tests count as passed, and which commit is worth installing."""

import unittest

from matrix_alice.core.updates import MAX_FAILURES, github_slug, next_step, tests_state


def check(status="completed", conclusion="success", app="github-actions"):
    return {"status": status, "conclusion": conclusion, "app": {"slug": app}}


class DecisionTests(unittest.TestCase):
    def test_only_finished_successful_actions_runs_pass(self):
        self.assertEqual(tests_state([check(), check(conclusion="skipped")]), "passed")
        self.assertEqual(tests_state([check(), check("in_progress", None)]), "running")
        self.assertEqual(tests_state([check("queued", None), check(conclusion="failure")]), "failed")
        self.assertEqual(tests_state([check(conclusion="cancelled")]), "failed")
        self.assertEqual(tests_state([]), "missing")
        # Another app's green mark does not stand in for the tests.
        self.assertEqual(tests_state([check(app="vercel")]), "missing")

    def test_repository_names_come_from_any_github_address(self):
        for url in ("https://github.com/owner/name.git", "git@github.com:owner/name.git",
                    "ssh://git@github.com/owner/name", "https://github.com/owner/name/"):
            self.assertEqual(github_slug(url), "owner/name")
        self.assertIsNone(github_slug("/srv/mirror/matrix"))

    def test_a_commit_that_keeps_failing_is_left_alone(self):
        self.assertEqual(next_step("a", "a", {}), "current")
        self.assertEqual(next_step("a", "b", {"b": MAX_FAILURES - 1}), "update")
        self.assertEqual(next_step("a", "b", {"b": MAX_FAILURES}), "given_up")

if __name__ == "__main__":
    unittest.main()
