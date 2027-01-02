"""Watch the outside for changes and publish them as events."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from ...core.goals import GOAL_ACTIVE
from ...integrations.github.client import describe_event, valid_repo
from ...observability import log

MAX_REPOS = 20


class GitHubSource:
    """New pushes, releases, issues, pull requests and failed CI runs."""

    def __init__(self, client, config, bus, state):
        self.client = client
        self.config = config
        self.bus = bus
        self.state = state  # get_state / set_state

    def repos(self) -> list[str]:
        return [r for r in self.config.get("events.github.repos", []) if valid_repo(r)][:MAX_REPOS]

    def _load(self, repo) -> dict:
        raw = self.state.get_state(f"github:{repo}") if self.state else None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    def poll(self) -> int:
        published = 0
        for repo in self.repos():
            memo = self._load(repo)
            try:
                published += self._events(repo, memo) + self._runs(repo, memo)
            except Exception as exc:
                log("github poll failed", repo, type(exc).__name__, str(exc)[:120])
                self.bus.publish(
                    "integration.failed", f"GitHub: не читается {repo}", source="github",
                    key=f"github-failed:{repo}:{date.today().isoformat()}",
                )
            if self.state:
                self.state.set_state(f"github:{repo}", json.dumps(memo))
        return published

    def _events(self, repo, memo) -> int:
        items, memo["etag"] = self.client.get(f"/repos/{repo}/events?per_page=30", memo.get("etag", ""))
        if not items:
            return 0
        newest = max(int(i.get("id") or 0) for i in items)
        last = memo.get("last")
        memo["last"] = max(newest, last or 0)
        if last is None:
            return 0  # the first look must not report the whole past
        count = 0
        for item in reversed(items):
            if int(item.get("id") or 0) <= last:
                continue
            described = describe_event(repo, item)
            if described and self.bus.publish(
                described[0], described[1], {"repo": repo}, key=f"github:{item['id']}",
                source="github", untrusted=True,
            ):
                count += 1
        return count

    def _runs(self, repo, memo) -> int:
        payload, memo["runs_etag"] = self.client.get(
            f"/repos/{repo}/actions/runs?status=failure&per_page=5", memo.get("runs_etag", "")
        )
        runs = (payload or {}).get("workflow_runs") or []
        if payload is None:
            return 0
        newest = max((int(r.get("id") or 0) for r in runs), default=0)
        last = memo.get("last_run")
        memo["last_run"] = max(newest, last or 0)
        if last is None:
            return 0
        count = 0
        for run in reversed(runs):
            if int(run.get("id") or 0) <= last:
                continue
            title = " ".join(str(run.get("display_title") or run.get("name") or "").split())[:140]
            if self.bus.publish(
                "github.ci_failed", f"{repo}: упала проверка {title} ({run.get('head_branch')})",
                {"repo": repo}, key=f"github-run:{run['id']}", source="github", untrusted=True,
            ):
                count += 1
        return count


class UpdateNoticeSource:
    """News the server's automatic updater left in the data folder."""

    RESULTS = ("updated", "rolled_back", "gave_up", "blocked")

    def __init__(self, path, bus):
        self.path = Path(path)
        self.bus = bus

    def poll(self) -> int:
        try:
            notice = json.loads(self.path.read_text(encoding="utf-8"))
            result = notice["result"]
            text = " ".join(str(notice["text"]).split())[:300]
        except (OSError, ValueError, KeyError, TypeError):
            return 0
        if result not in self.RESULTS or not text:
            return 0
        # The key keeps one notice from being told twice.
        return int(bool(self.bus.publish(
            f"update.{result}", text, source="updater",
            key=f"update:{result}:{notice.get('commit', '')}",
        )))


class DeadlineSource:
    def __init__(self, goal_store, bus, *, today=lambda: datetime.now().date(), near_days: int = 2):
        self.store = goal_store
        self.bus = bus
        self.today = today
        self.near_days = near_days

    def poll(self) -> int:
        count = 0
        for goal in self.store.list(statuses=(GOAL_ACTIVE,)):
            if not goal.deadline:
                continue
            try:
                left = (date.fromisoformat(goal.deadline) - self.today()).days
            except ValueError:
                continue
            if left > self.near_days:
                continue
            state = "passed" if left < 0 else "near"
            words = "прошёл" if left < 0 else "подходит"
            count += bool(self.bus.publish(
                f"deadline.{state}", f"Срок цели «{goal.title}» ({goal.deadline}) {words}",
                {"goal": goal.id}, key=f"deadline:{goal.id}:{goal.deadline}:{state}",
                source="deadline", user_id=goal.user_id,
            ))
        return count
