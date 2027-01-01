import unittest

from matrix_alice.config import Settings
from matrix_alice.services.agent.monitor import WorkMonitor


class FakeOpenCode:
    def __init__(self, sessions=None, active=None, extras=None, fail=False):
        self.sessions = list(sessions or [])
        self.active = dict(active or {})
        self.extras = dict(extras or {})
        self.fail = fail

    def list_active_sessions(self):
        if self.fail:
            raise RuntimeError("opencode down")
        return dict(self.active)

    def list_sessions(self, limit=50):
        if self.fail:
            raise RuntimeError("opencode down")
        return list(self.sessions)

    def get_session(self, session_id):
        return dict(self.extras.get(session_id) or {})


def session(
    sid,
    title,
    directory="/home/developer/projects/personal/my-project",
    outcome="succeeded",
    updated=100,
):
    return {
        "id": sid,
        "title": title,
        "outcome": outcome,
        "time": {"updated": updated},
        "location": {"directory": directory},
    }


class WorkMonitorTests(unittest.TestCase):
    def test_reports_active_sessions_with_project_and_state(self):
        opencode = FakeOpenCode(
            sessions=[
                session("ses_1", "Build dashboard", outcome="interrupted"),
                session("ses_2", "Fix tests", outcome="succeeded", updated=200),
            ],
            active={"ses_1": {"type": "running"}},
        )
        monitor = WorkMonitor(opencode, Settings())
        text = monitor.format_status()
        self.assertIn("Сейчас в OpenCode выполняется", text)
        self.assertIn("my-project", text)
        self.assertIn("Build dashboard", text)
        self.assertIn("Fix tests", text)
        self.assertIn("завершена", text)

    def test_no_active_sessions_lists_recent_and_filters_internal(self):
        opencode = FakeOpenCode(
            sessions=[
                session(
                    "ses_1",
                    "alice:tg:50071",
                    directory="/home/developer/matrix-workspace",
                ),
                session(
                    "ses_2",
                    "Old main session",
                    outcome="interrupted",
                    updated=300,
                ),
            ]
        )
        monitor = WorkMonitor(opencode, Settings(opencode_dir="/home/developer/matrix-workspace"))
        text = monitor.format_status()
        self.assertIn("Сейчас активных сессий OpenCode нет", text)
        self.assertIn("Old main session", text)
        self.assertIn("прервана", text)
        self.assertNotIn("alice:tg", text)

    def test_active_session_missing_from_list_is_fetched(self):
        extra = session("ses_9", "Hidden active", outcome="failed", updated=500)
        opencode = FakeOpenCode(
            sessions=[], active={"ses_9": {"type": "running"}}, extras={"ses_9": extra}
        )
        monitor = WorkMonitor(opencode, Settings())
        text = monitor.format_status()
        self.assertIn("выполняется", text)
        self.assertIn("Hidden active", text)

    def test_opencode_failure_returns_honest_message(self):
        monitor = WorkMonitor(FakeOpenCode(fail=True), Settings())
        text = monitor.format_status()
        self.assertIn("Не удалось проверить сессии OpenCode", text)


if __name__ == "__main__":
    unittest.main()
