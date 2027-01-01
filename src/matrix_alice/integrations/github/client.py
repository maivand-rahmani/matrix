from __future__ import annotations

import re

from ..http import HttpConnectionPool

API = "https://api.github.com"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def valid_repo(name: str) -> bool:
    return bool(_REPO_RE.match(str(name or "")))


def _line(value, limit=140) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def describe_event(repo: str, item: dict) -> tuple[str, str] | None:
    """``(event type, one line)`` for the changes worth knowing, else ``None``."""
    kind = item.get("type")
    payload = item.get("payload") or {}
    who = (item.get("actor") or {}).get("login") or "?"
    if kind == "PushEvent":
        ref = str(payload.get("ref") or "").removeprefix("refs/heads/")
        commits = payload.get("commits") or []
        first = _line(commits[-1].get("message")) if commits else ""
        return "github.push", f"{repo}: {who} отправил в {ref} {first}".strip()
    if kind == "ReleaseEvent":
        release = payload.get("release") or {}
        return "github.release", f"{repo}: релиз {_line(release.get('tag_name'))}"
    if kind in ("IssuesEvent", "PullRequestEvent"):
        thing = payload.get("issue") or payload.get("pull_request") or {}
        family = "issue" if kind == "IssuesEvent" else "pr"
        return f"github.{family}", (
            f"{repo}: {family} #{thing.get('number')} {payload.get('action')}: {_line(thing.get('title'))}"
        )
    if kind == "IssueCommentEvent":
        issue = payload.get("issue") or {}
        return "github.comment", f"{repo}: {who} написал в #{issue.get('number')}: {_line(issue.get('title'))}"
    return None


class GitHubClient:
    def __init__(self, token=lambda: "", *, pool=None):
        self.token = token  # read at each call: it may be set later
        self.pool = pool or HttpConnectionPool(default_timeout=20.0)

    def get(self, path: str, etag: str = ""):
        """``(payload or None when unchanged, new etag)``."""
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "matrix-alice/2.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = self.token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if etag:
            headers["If-None-Match"] = etag
        response = self.pool.request("GET", API + path, headers=headers, timeout=20)
        if response.status == 304:
            return None, etag
        if response.status != 200:
            raise RuntimeError(f"GitHub HTTP {response.status}")
        return response.json(), response.headers.get("etag", "")
