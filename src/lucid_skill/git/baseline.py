"""The snapshot of the working tree a run's changes are measured against.

`git stash create` records tracked files (staged or not) as a commit without touching the
working tree, the index or the stash list. When nothing is dirty, luseit commits HEAD's tree
instead, so every baseline gets its own date. refs/luseit/baseline/<key> keeps it from git gc;
refs older than 7 days are dropped when the next baseline is taken.
"""

import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

REF_PREFIX = "refs/luseit/baseline/"
KEEP = timedelta(days=7)
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# Baseline commits need an identity; the user's may not be configured.
IDENTITY = {
    "GIT_AUTHOR_NAME": "luseit",
    "GIT_AUTHOR_EMAIL": "luseit@localhost",
    "GIT_COMMITTER_NAME": "luseit",
    "GIT_COMMITTER_EMAIL": "luseit@localhost",
}


class GitError(Exception):
    pass


def git(repo: Path | str, *args: str, env: dict | None = None) -> str:
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=repo,
            capture_output=True,
            # Paths from logs are literal, never globs.
            env={**os.environ, "GIT_LITERAL_PATHSPECS": "1", **(env or {})},
        )
    except OSError as e:  # git missing, or cwd gone
        raise GitError(str(e)) from e
    if out.returncode:
        raise GitError(out.stderr.decode("utf-8", "replace").strip())
    return out.stdout.decode("utf-8", "replace")


def repo_root(path: Path | str) -> Path | None:
    """The repository's top folder, or None when path is not inside a git repository."""
    try:
        return Path(git(path, "rev-parse", "--show-toplevel").strip())
    except GitError:
        return None


def edit_repos(cwd: str | None, events, known: dict[str, str | None] | None = None,
               newest_first: bool = False):  # fmt: skip
    """The repository of each file the agent edited, in order; files outside any are left
    out. `known` caches folder -> repository: git is slow."""
    from lucid_skill.models import ToolCall, ToolKind

    known = {} if known is None else known
    edits = [e for e in events if isinstance(e, ToolCall) and e.kind is ToolKind.EDIT]
    for e in reversed(edits) if newest_first else edits:
        for path in reversed(e.paths) if newest_first else e.paths:
            folder = str(Path(cwd or "", path).parent)  # a relative path: to the agent's folder
            if folder not in known:
                found = repo_root(folder)
                known[folder] = str(found) if found else None
            if known[folder]:
                yield known[folder]


def edited_repo(cwd: str | None, events, known: dict[str, str | None] | None = None) -> str | None:
    """The repository an agent works in: the one of its latest edit in any. Not the one it was
    started in, nor the one it edited most: on 2 Dec a session that had edited one worktree
    most, earlier on, was working in another, and none of its changes showed. None: no edit
    in any repository."""
    return next(edit_repos(cwd, events, known, newest_first=True), None)


class Baseline(BaseModel):
    sha: str
    ref: str
    taken_at: datetime
    untracked: frozenset[str]  # untracked at baseline: not the run's new files


def take(repo: Path, key: str, now: datetime | None = None) -> Baseline:
    now = now or datetime.now(UTC)
    _drop_old(repo, now)
    try:
        head = git(repo, "rev-parse", "--verify", "-q", "HEAD").strip()
    except GitError:
        head = ""  # no commits yet
    # shortcut: in a repo without commits, files staged before the baseline show as added.
    sha = git(repo, "stash", "create", env=IDENTITY).strip() if head else ""
    if not sha:
        tree = git(repo, "rev-parse", "HEAD^{tree}").strip() if head else EMPTY_TREE
        parent = ["-p", head] if head else []
        sha = git(
            repo, "commit-tree", tree, *parent, "-m", f"luseit baseline {key}", env=IDENTITY
        ).strip()
    ref = REF_PREFIX + re.sub(r"[^\w.-]", "-", key)
    git(repo, "update-ref", ref, sha)
    return Baseline(sha=sha, ref=ref, taken_at=now, untracked=frozenset(untracked(repo)))


def untracked(repo: Path, paths: list[str] | None = None) -> list[str]:
    out = git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", *(paths or []))
    return [p for p in out.split("\0") if p]


def _drop_old(repo: Path, now: datetime) -> None:
    out = git(repo, "for-each-ref", "--format=%(refname) %(committerdate:unix)", REF_PREFIX)
    for line in out.splitlines():
        ref, _, at = line.rpartition(" ")
        if at.isdigit() and now - datetime.fromtimestamp(int(at), UTC) > KEEP:
            git(repo, "update-ref", "-d", ref)
