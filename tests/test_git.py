import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lucid_skill.adapters import claude_code, codex
from lucid_skill.git.baseline import REF_PREFIX, take
from lucid_skill.git.diff import NOT_A_REPO, DiffWatcher, FileChange, attribute, diff, mark_shared
from lucid_skill.models import ToolCall, ToolKind

GOLDEN = Path(__file__).parent / "golden"
CHANGED = [
    "claude_bugfix",
    "claude_interrupted",
    "claude_plan_web_subagent",
    "claude_refactor",
    "codex_feature_plan",
]
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def run(repo, *args) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())


def numstat(repo, a, b) -> dict[str, tuple[int, int]]:
    out = run(repo, "diff", "--numstat", "-M", a, b)
    return {
        p.split(" => ")[-1]: (int(x), int(y))
        for x, y, p in (r.split("\t") for r in out.splitlines())
    }


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    run(r, "init", "-q")
    write(r / "a.py", "".join(f"line {i}\n" for i in range(20)))
    write(r / "b.py", "b\n")
    run(r, "add", ".")
    run(r, "commit", "-qm", "init")
    return r


def golden(tmp_path, case) -> Path:
    r = tmp_path / case
    run(tmp_path, "clone", "-q", str(GOLDEN / case / "repo.bundle"), str(r))
    run(r, "checkout", "-q", "start")
    return r


def edit(call_id, *paths, at=T0) -> ToolCall:
    return ToolCall(id=call_id, kind=ToolKind.EDIT, started_at=at, ended_at=at, paths=list(paths))


@pytest.mark.parametrize("case", CHANGED)
def test_golden_changes_match_git_stat(tmp_path, case):
    r = golden(tmp_path, case)
    base = take(r, case)
    run(r, "restore", "--source=end", "--worktree", "--", ".")  # the agent's uncommitted work
    changes = diff(r, base)
    assert {c.path: (c.added, c.removed) for c in changes} == numstat(r, "start", "end")


@pytest.mark.parametrize("case", CHANGED)
def test_agent_commits_do_not_hide_changes(tmp_path, case):
    r = golden(tmp_path, case)
    base = take(r, case)
    run(r, "checkout", "-q", "end")  # the agent committed everything
    assert {c.path: (c.added, c.removed) for c in diff(r, base)} == numstat(r, "start", "end")


@pytest.mark.parametrize("case", CHANGED)
def test_golden_edits_are_the_agents(tmp_path, case):
    r = golden(tmp_path, case)
    base = take(r, case)
    run(r, "restore", "--source=end", "--worktree", "--", ".")
    write(r / "NOTES.txt", "mine\n")  # the user, meanwhile
    log = GOLDEN / case / "session.jsonl"
    session = (codex if codex.is_rollout(log) else claude_code).parse(log)
    for e in session.events:
        if isinstance(e, ToolCall):
            e.paths = [str(r) + p.removeprefix("/repo") for p in e.paths]
    changes = diff(r, base)
    attribute(changes, session.events, r, datetime.now(UTC) + timedelta(seconds=10))
    assert {c.path for c in changes if c.external} == {"NOTES.txt"}
    assert all(c.touched_by for c in changes if c.path != "NOTES.txt")


def test_baseline_leaves_tree_index_and_stash_alone(repo):
    write(repo / "a.py", "staged\n")
    run(repo, "add", "a.py")
    write(repo / "a.py", "staged, then edited\n")
    write(repo / "b.py", "unstaged\n")
    write(repo / "new.py", "untracked\n")
    before = [
        run(repo, *c)
        for c in (["status", "--porcelain"], ["diff", "--cached"], ["diff"], ["stash", "list"])
    ]
    base = take(repo, "agent-1#1")
    after = [
        run(repo, *c)
        for c in (["status", "--porcelain"], ["diff", "--cached"], ["diff"], ["stash", "list"])
    ]
    assert before == after
    assert run(repo, "rev-parse", base.ref).strip() == base.sha
    assert base.untracked == {"new.py"}
    assert diff(repo, base) == []  # dirty state at baseline is not the run's change


def test_clean_tree_baseline_is_head_tree(repo):
    base = take(repo, "k")
    assert run(repo, "rev-parse", f"{base.sha}^{{tree}}") == run(repo, "rev-parse", "HEAD^{tree}")


def test_old_baselines_are_dropped(repo):
    old = take(repo, "old", now=T0)
    run(repo, "update-ref", old.ref, run(repo, "rev-parse", "HEAD").strip())  # dated init
    take(repo, "new", now=datetime.now(UTC) + timedelta(days=30))
    refs = run(repo, "for-each-ref", "--format=%(refname)", REF_PREFIX).split()
    assert refs == [REF_PREFIX + "new"]


def test_rename(repo):
    base = take(repo, "k")
    (repo / "a.py").rename(repo / "renamed.py")  # plain move, not git mv
    write(repo / "renamed.py", (repo / "renamed.py").read_text() + "one more\n")
    [c] = diff(repo, base)
    assert (c.status, c.old_path, c.path, c.added, c.removed) == ("R", "a.py", "renamed.py", 1, 0)
    assert run(repo, "status", "--porcelain").split() == ["D", "a.py", "??", "renamed.py"]


def test_new_deleted_and_hunks(repo):
    base = take(repo, "k")
    lines = (repo / "a.py").read_text().splitlines(keepends=True)
    lines[2], lines[17] = "changed 2\n", "changed 17\n"
    write(repo / "a.py", "".join(lines))
    (repo / "b.py").unlink()
    write(repo / "src" / "new.py", "x\ny\n")
    a, b, new = diff(repo, base)
    assert (a.status, a.added, a.removed, len(a.hunks)) == ("M", 2, 2, 2)
    assert (
        a.hunks[0].lines[2:4] == [("-", "line 2"), ("+", "changed 2")] and a.hunks[0].old_start == 1
    )
    assert (b.status, b.removed) == ("D", 1)
    assert (new.path, new.status, new.added) == ("src/new.py", "A", 2)
    assert [h.hunk_id for h in diff(repo, base)[0].hunks] == [h.hunk_id for h in a.hunks]
    assert len({h.hunk_id for h in a.hunks}) == 2


def test_external_and_shell_attribution(repo):
    base = take(repo, "k")
    write(repo / "a.py", "agent\n")
    write(repo / "b.py", "user\n")
    write(repo / "gen.py", "from a shell call\n")
    now = datetime.now(UTC)
    shell = ToolCall(
        id="sh",
        kind=ToolKind.SHELL,
        started_at=now - timedelta(seconds=1),
        ended_at=now,
        command="python gen.py",
    )
    events = [edit("e1", str(repo / "a.py")), shell]
    write(repo / "fresh.py", "written after the call, its log record not read yet\n")
    # b.py was written in the same second as gen.py; push it back to before the call.
    os.utime(repo / "b.py", (now.timestamp() - 60,) * 2)
    os.utime(repo / "fresh.py", (now.timestamp() + 2.5,) * 2)
    changes = {c.path: c for c in diff(repo, base)}
    attribute(list(changes.values()), events, repo, now + timedelta(seconds=3))
    assert changes["a.py"].touched_by == ["e1"]
    assert changes["gen.py"].touched_by == ["sh"]
    assert changes["b.py"].external and not changes["b.py"].touched_by
    assert not changes["fresh.py"].external and not changes["fresh.py"].touched_by
    attribute(list(changes.values()), events, repo, now + timedelta(seconds=6))
    assert changes["fresh.py"].external


def test_shared_between_agents():
    a = [FileChange(path="x.py", touched_by=["1"]), FileChange(path="y.py", external=True)]
    b = [FileChange(path="x.py", touched_by=["9"])]
    mark_shared({"agent-1": a, "agent-2": b})
    assert a[0].shared_with == ["agent-2"] and b[0].shared_with == ["agent-1"]
    assert a[1].shared_with == []


def test_not_a_repo(tmp_path):
    w = DiffWatcher(tmp_path, "k")
    w.feed(edit("e", str(tmp_path / "x.py")))
    assert (w.repo, w.notes, w.refresh(), w.changes) == (None, [NOT_A_REPO], False, [])


def test_missing_folder_is_not_a_repo(tmp_path):
    assert DiffWatcher(tmp_path / "gone", "k").notes == [NOT_A_REPO]


def test_watcher_edits_diff_only_their_paths(repo, monkeypatch):
    now = datetime.now(UTC)
    w = DiffWatcher(repo, "k", now)
    assert w.refresh(now) is False and w.changes == []
    write(repo / "a.py", "agent\n")
    write(repo / "b.py", "someone else\n")
    w.feed(edit("e1", str(repo / "a.py"), at=now))
    seen = []
    real = diff

    def spy(r, base, paths=None):
        seen.append(paths)
        return real(r, base, paths)

    monkeypatch.setattr("lucid_skill.git.diff.diff", spy)
    assert w.refresh(now + timedelta(milliseconds=500)) is False  # once a second at most
    assert w.refresh(now + timedelta(seconds=1)) is True
    assert seen == [["a.py"]] and [c.path for c in w.changes] == ["a.py"]
    assert w.refresh(now + timedelta(seconds=5)) is True  # the poll finds b.py
    assert seen[-1] is None and [c.path for c in w.changes] == ["a.py", "b.py"]
    assert w.changes[1].external


def test_debug_diff_cli(repo, tmp_path):
    shutil.copy(GOLDEN / "claude_bugfix" / "session.jsonl", tmp_path / "s.jsonl")
    log = tmp_path / "s.jsonl"
    log.write_bytes(log.read_bytes().replace(b'"/repo', b'"' + repo.as_posix().encode()))
    from typer.testing import CliRunner

    from lucid_skill.cli import app

    out = CliRunner().invoke(app, ["debug", "diff", "--agent", str(log)])
    assert out.exit_code == 0, out.output
    assert "BASELINE" in out.output and "No changes since the baseline." in out.output


def test_same_size_rewrite_right_after_the_index_is_seen(tmp_path):
    # The copied index must keep its mtime, or git trusts the stat data of a file rewritten
    # in the same second with the same size ("racy git") and shows no change.
    for n in range(10):
        r = tmp_path / str(n)
        r.mkdir()
        write(r / "f.py", "aaaa\nbbbb\n")
        run(r, "init", "-q")
        run(r, "add", ".")
        run(r, "commit", "-qm", "init")
        base = take(r, "k")
        write(r / "f.py", "bbbb\naaaa\n")
        assert [c.path for c in diff(r, base)] == ["f.py"], n


def test_edited_repo_is_where_most_edits_of_an_agent_outside_any_repo_went(tmp_path):
    import subprocess
    from datetime import UTC, datetime

    from lucid_skill.git.baseline import edited_repo
    from lucid_skill.models import ToolCall, ToolKind

    repo, home = tmp_path / "repo", tmp_path / "desktop"
    (repo / "src").mkdir(parents=True)
    home.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    at = datetime(2026, 11, 12, tzinfo=UTC)

    def edit(i, path):
        return ToolCall(id=f"e{i}", kind=ToolKind.EDIT, started_at=at, ended_at=at, paths=[path])

    events = [edit(1, str(repo / "src" / "a.py")), edit(2, str(repo / "README.md")),
              edit(3, str(home / "notes.txt"))]  # fmt: skip
    assert Path(edited_repo(str(home), events)).resolve() == repo.resolve()
    assert edited_repo(str(home), [edit(4, str(home / "notes.txt"))]) is None
