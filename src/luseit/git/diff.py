"""What a run changed: baseline vs the working tree now, as files and hunks. No LLM.

The diff runs against a throwaway copy of the index in which the run's new untracked files
are marked intent-to-add, so new files and renames (old file gone, new one untracked) show
like any other change while the real index stays untouched. Commits the agent makes do not
hide anything: the baseline stays where it was.
"""

import hashlib
import os
import re
import shutil
import tempfile
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from luseit.git.baseline import Baseline, git, repo_root, take, untracked
from luseit.models import Message, ToolCall, ToolKind

NOT_A_REPO = "not a git repository"
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SLACK = timedelta(seconds=2)  # file mtimes vs log timestamps
SETTLE = timedelta(seconds=3)  # how long a change waits for its log record before external
MIN_INTERVAL = timedelta(seconds=1)
POLL = timedelta(seconds=2)


class Hunk(BaseModel):
    hunk_id: str  # sha1(path + header + lines)[:10]: same change, same id
    path: str
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    header: str
    lines: list[tuple[str, str]]  # (" " | "+" | "-", text)


class FileChange(BaseModel):
    path: str
    old_path: str | None = None
    status: str = "M"  # A | M | D | R
    added: int = 0
    removed: int = 0
    binary: bool = False
    hunks: list[Hunk] = []
    touched_by: list[str] = []  # the agent's tool call ids
    external: bool = False  # changed, but not by this agent's calls
    shared_with: list[str] = []  # other tracked agents that touched it too


def diff(repo: Path, baseline: Baseline, paths: list[str] | None = None) -> list[FileChange]:
    """Changes since baseline; with paths, only those files."""
    new = sorted(set(untracked(repo, paths)) - baseline.untracked)
    # shortcut: files untracked at baseline are not followed (edits to them stay invisible);
    # snapshot their contents too if agents turn out to work in untracked files.
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        real = Path(repo) / git(repo, "rev-parse", "--git-path", "index").strip()
        if real.exists():
            shutil.copy2(real, index)  # keeps its mtime: git rechecks files written since
        env = {"GIT_INDEX_FILE": str(index)}
        if new:
            # Intent-to-add can write the empty blob. Keep that out of a read-only .git.
            objects = Path(tmp) / "objects"
            objects.mkdir()
            original = git(repo, "rev-parse", "--git-path", "objects").strip()
            alternates = [str(repo / original)]
            if existing := os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES"):
                alternates.append(existing)
            env["GIT_OBJECT_DIRECTORY"] = str(objects)
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = os.pathsep.join(alternates)
            git(repo, "add", "--intent-to-add", "--", *new, env=env)
        patch = git(
            repo,
            "diff",
            baseline.sha,
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            "-M",
            "-U3",
            "--",
            *(paths or []),
            env=env,
        )
    return parse(patch)


def parse(patch: str) -> list[FileChange]:
    changes: list[FileChange] = []
    change = hunk = None
    for line in patch.split("\n"):
        line = line.removesuffix("\r")
        if line.startswith("diff --git "):
            change, hunk = FileChange(path=_git_line_path(line)), None
            changes.append(change)
        elif change is None:
            continue
        elif m := HUNK.match(line):
            hunk = Hunk(
                hunk_id="",
                path=change.path,
                old_start=int(m[1]),
                old_len=int(m[2] or 1),
                new_start=int(m[3]),
                new_len=int(m[4] or 1),
                header=line,
                lines=[],
            )
            change.hunks.append(hunk)
        elif hunk is not None:
            if line[:1] in ("+", "-", " "):
                hunk.lines.append((line[0], line[1:]))
                change.added += line[0] == "+"
                change.removed += line[0] == "-"
        elif line.startswith("new file mode"):
            change.status = "A"
        elif line.startswith("deleted file mode"):
            change.status = "D"
        elif line.startswith("rename from "):
            change.status, change.old_path = "R", line.removeprefix("rename from ")
        elif line.startswith("rename to "):
            change.path = line.removeprefix("rename to ")
        elif line.startswith("Binary files "):
            change.binary = True
    for c in changes:
        for h in c.hunks:
            h.path = c.path
            body = "\n".join(op + text for op, text in h.lines)
            h.hunk_id = hashlib.sha1(f"{c.path}\n{h.header}\n{body}".encode()).hexdigest()[:10]
    return changes


def _git_line_path(line: str) -> str:
    # "diff --git a/<p> b/<p>": both halves are the same path unless renamed, and a rename
    # is read from its "rename to" line.
    # shortcut: paths git quotes (tabs, quotes, newlines in the name) keep their quoting.
    rest = line.removeprefix("diff --git a/")
    return rest[: (len(rest) - 3) // 2]


def attribute(
    changes: list[FileChange], events: list, repo: Path, now: datetime | None = None
) -> None:
    """touched_by: the agent's edits of the file, or shell calls running when it was last
    written (or, for a deleted file, that name it). No such call: external."""
    now = now or datetime.now(UTC)
    edits: dict[str, list[str]] = defaultdict(list)
    shells = []
    for e in events:
        if isinstance(e, ToolCall) and e.kind is ToolKind.EDIT:
            for p in e.paths:
                if (rel := relative(repo, p)) is not None:
                    edits[_key(rel)].append(e.id)
        elif isinstance(e, ToolCall) and e.kind is ToolKind.SHELL:
            shells.append(e)
    for c in changes:
        ids = edits.get(_key(c.path), []) + (edits.get(_key(c.old_path), []) if c.old_path else [])
        mtime = None
        if not ids:
            mtime = _mtime(repo / c.path)
            ids = [
                s.id
                for s in shells
                if (
                    s.started_at - SLACK <= mtime <= (s.ended_at or now) + SLACK
                    if mtime
                    else Path(c.path).name in (s.command or "")
                )
            ]
        c.touched_by = list(dict.fromkeys(ids))
        # Agents write the file before its log record: a fresh change is not external yet.
        c.external = not ids and not (mtime and now - mtime < SETTLE)


def mark_shared(by_agent: dict[str, list[FileChange]]) -> None:
    """Two tracked agents in one repo touched the same file: each change names the other."""
    owners: dict[str, set[str]] = defaultdict(set)
    for agent, changes in by_agent.items():
        for c in changes:
            if c.touched_by:
                owners[_key(c.path)].add(agent)
    for agent, changes in by_agent.items():
        for c in changes:
            c.shared_with = sorted(owners[_key(c.path)] - {agent}) if c.touched_by else []


def relative(repo: Path, path: str) -> str | None:
    try:
        rel = os.path.relpath(path, repo)  # case-insensitive on Windows, keeps path's case
    except ValueError:  # another drive
        return None
    return None if rel.startswith("..") else Path(rel).as_posix()


def _key(path: str) -> str:
    return os.path.normcase(path)


def _mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC)
    except OSError:
        return None


class DiffWatcher:
    """One agent's changes since a baseline, kept current: after an edit only the edited
    files are diffed again; after a shell call, and every 2 s for changes made outside the
    agent, the whole tree. At most once a second.

    shortcut: the 2 s poll is a full diff; on large repos where that is slow, switch the
    poll to a file system watcher (watchfiles) and diff only what it reports.
    """

    def __init__(
        self, cwd: Path | str, key: str, now: datetime | None = None, base: str | None = None
    ):
        """base: a commit to diff against instead of a snapshot of the tree now (a replay,
        whose edits may land before the snapshot could be taken)."""
        self.cwd = cwd
        self.repo = repo_root(cwd)
        self.notes = [] if self.repo else [NOT_A_REPO]
        self.baseline = None
        if self.repo and base:
            sha = git(self.repo, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
            epoch = datetime.fromtimestamp(0, UTC)  # every event counts
            self.baseline = Baseline(sha=sha, ref="", taken_at=epoch, untracked=frozenset())
        elif self.repo:
            self.baseline = take(self.repo, key, now)
        self.changes: list[FileChange] = []
        self.events: list[ToolCall] = []
        self._full, self._paths, self._last = True, set(), None

    def feed(self, event: ToolCall | Message) -> None:
        if not isinstance(event, ToolCall):
            return
        if not self.repo and event.kind is ToolKind.EDIT:
            self._adopt(event)
        if not self.repo:
            return
        if event.ended_at and event.ended_at < self.baseline.taken_at - SLACK:
            return  # done before the baseline: its changes are part of it
        if event.kind is ToolKind.EDIT:
            self.events.append(event)
            self._paths |= {r for p in event.paths if (r := relative(self.repo, p)) is not None}
        elif event.kind is ToolKind.SHELL:
            self.events.append(event)
            self._full = True

    def _adopt(self, edit: ToolCall) -> None:
        """The agent runs outside any repository but edits files in one: follow that one.
        shortcut: the edit is already made, so no snapshot can come before it; the diff is
        against HEAD, which also shows changes left uncommitted before tracking. When the
        repo is known up front (Hub finds it from the agent's earlier edits) the snapshot
        taken at tracking is exact."""
        for path in edit.paths:
            if repo := repo_root(Path(self.cwd, path).parent):  # relative: to the agent's cwd
                sha = git(repo, "rev-parse", "--verify", "HEAD^{commit}").strip()
                epoch = datetime.fromtimestamp(0, UTC)
                self.repo, self.notes, self._full = repo, [], True
                self.baseline = Baseline(sha=sha, ref="", taken_at=epoch, untracked=frozenset())
                return

    def refresh(self, now: datetime | None = None) -> bool:
        """Recompute when due; True when the changes differ from the last result."""
        now = now or datetime.now(UTC)
        if not self.repo or (self._last and now - self._last < MIN_INTERVAL):
            return False
        full = self._full or not self._last or now - self._last >= POLL
        if not (full or self._paths):
            return False
        if full:
            changes = diff(self.repo, self.baseline)
        else:
            paths = set(self._paths) | {
                c.old_path for c in self.changes if c.old_path and c.path in self._paths
            }
            keys = {_key(p) for p in paths}
            changes = [c for c in self.changes if _key(c.path) not in keys] + diff(
                self.repo, self.baseline, sorted(paths)
            )
        attribute(changes, self.events, self.repo, now)
        changes.sort(key=lambda c: c.path)
        self._full, self._paths, self._last = False, set(), now
        changed = [c.model_dump() for c in changes] != [c.model_dump() for c in self.changes]
        self.changes = changes
        return changed
