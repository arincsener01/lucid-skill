"""The skill's two commands (NAR-74): finding the log, picking the run and its base, and the
page written from the agent's spec."""

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest
from typer.testing import CliRunner

from luseit.cli import app
from luseit.logs import claude_slug, environment_session, find_log
from luseit.report import base_of, pick_run
from luseit.runs.bus import Run

GOLDEN = Path(__file__).parent / "golden"
T0 = datetime(2026, 12, 9, 10, tzinfo=UTC)


def run(n: int, prompt: str) -> Run:
    return Run(run_id=f"a#{n}", agent_id="a", prompt=prompt, started_at=T0 + timedelta(hours=n))


# --- finding the log -----------------------------------------------------------------------


def test_nested_claude_uses_its_own_project_over_inherited_codex_id(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_THREAD_ID", "parent")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "child")
    cwd = tmp_path / "shop"
    folder = tmp_path / "projects" / claude_slug(str(cwd))
    folder.mkdir(parents=True)
    (folder / "child.jsonl").touch()
    rollout = tmp_path / "sessions/2026/12/21/rollout-test-parent.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text(json.dumps({"payload": {"cwd": str(tmp_path)}}))
    assert environment_session(cwd, tmp_path, tmp_path) == "child"
    assert environment_session(tmp_path, tmp_path, tmp_path) == "parent"


def test_a_claude_log_is_found_by_session_id_else_by_the_folders_slug(tmp_path):
    claude, codex = tmp_path / "claude", tmp_path / "codex"
    cwd = "C:\\dev\\shop"
    folder = claude / "projects" / claude_slug(cwd)
    folder.mkdir(parents=True)
    (folder / "old.jsonl").write_text("{}\n")
    (folder / "s1.jsonl").write_text("{}\n")
    os.utime(folder / "old.jsonl", (1, 1))
    assert claude_slug(cwd) == "C--dev-shop"
    assert (
        find_log(Path(cwd), session="old", claude_dir=claude, codex_dir=codex).name == "old.jsonl"
    )
    newest = find_log(Path(cwd), claude_dir=claude, codex_dir=codex)
    assert newest.name == "s1.jsonl"
    given = tmp_path / "given.jsonl"
    assert find_log(Path(cwd), log=given, claude_dir=claude, codex_dir=codex) == given


def test_a_codex_rollout_is_found_by_the_cwd_it_starts_with(tmp_path):
    codex = tmp_path / "codex"
    day = codex / "sessions" / T0.strftime("%Y/%m/%d")
    day.mkdir(parents=True)
    for name, cwd in (("rollout-a.jsonl", "/w/other"), ("rollout-b.jsonl", "/w/shop")):
        meta = {"type": "session_meta", "payload": {"cwd": str(Path(cwd))}}  # as the OS writes it
        (day / name).write_text(json.dumps(meta) + "\n")
    found = find_log(Path("/w/shop"), now=T0, claude_dir=tmp_path / "none", codex_dir=codex)
    assert found.name == "rollout-b.jsonl"
    # by CODEX_THREAD_ID, the id at the end of the rollout's name, whatever the cwd
    (day / "rollout-2026-01-01T00-00-00-t1.jsonl").write_text("")
    by_id = find_log(Path("/w/none"), session="t1", claude_dir=tmp_path / "none", codex_dir=codex)
    assert by_id.name == "rollout-2026-01-01T00-00-00-t1.jsonl"
    with pytest.raises(LookupError):
        find_log(Path("/w/none"), now=T0, claude_dir=tmp_path / "none", codex_dir=codex)


# --- which run -----------------------------------------------------------------------------

SLASH = (
    "<command-message>luseit</command-message>\n"
    "<command-name>/luseit</command-name>\n<command-args></command-args>"
)


@pytest.mark.parametrize(
    "prompt",
    [
        SLASH,
        SLASH.replace("luseit<", "plug:luseit<").replace("/luseit", "/plug:luseit"),
        "/luseit",
        "$luseit",
    ],
)
def test_a_bare_skill_call_is_skipped_for_the_run_before_it(prompt):
    runs = [run(1, "fix the login"), run(2, prompt)]
    assert pick_run(runs).run_id == "a#1"


def test_work_then_report_in_one_prompt_is_the_last_run():
    runs = [run(1, "fix the login"), run(2, "add a test, then /luseit")]
    assert pick_run(runs).run_id == "a#2"
    assert pick_run(runs, "previous").run_id == "a#1"  # "raporla" alone: the agent says so
    assert pick_run(runs, "a#1").run_id == "a#1"
    assert pick_run(runs, "1").run_id == "a#1"  # its number in `luseit runs`
    with pytest.raises(LookupError):
        pick_run(runs, "3")
    with pytest.raises(LookupError):
        pick_run(runs, "a#9")
    with pytest.raises(LookupError):
        pick_run([run(1, SLASH)], "previous")


# --- the diff base -------------------------------------------------------------------------


def git(repo: Path, *args: str, at: datetime | None = None) -> str:
    env = {**os.environ}
    if at:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = at.isoformat()
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, cwd=repo, env=env, check=True, capture_output=True,
                          text=True).stdout.strip()  # fmt: skip


def test_the_base_is_head_when_the_run_started_so_its_own_commits_count(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before", at=T0)
    before = git(repo, "rev-parse", "HEAD")
    started = run(0, "go")
    started.started_at = T0 + timedelta(minutes=5)
    (repo / "a.txt").write_text("2\n")
    git(repo, "commit", "-qam", "during the run", at=T0 + timedelta(minutes=10))
    assert base_of(repo, started, None) == before
    assert base_of(repo, started, "HEAD") == git(repo, "rev-parse", "HEAD")
    started.started_at = T0 - timedelta(days=1)  # before any commit: everything is the run's
    assert base_of(repo, started, None) == "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


# --- facts, then report --------------------------------------------------------------------


def test_facts_then_report_writes_one_safe_page_and_says_what_it_dropped(tmp_path):
    log = GOLDEN / "claude_bugfix" / "session.jsonl"
    facts_file = tmp_path / "facts.json"
    out = CliRunner().invoke(app, ["facts", "--log", str(log), "--out", str(facts_file)])
    assert out.exit_code == 0, out.output
    facts = json.loads(facts_file.read_text(encoding="utf-8"))
    assert facts["lucid"]["run"].endswith("#1") and facts["language"] == "auto"
    assert "previous_spec" not in facts
    first = facts["new_facts"][0]["id"]
    spec = {
        "narrative": {"text": "It fixed </script><b>the bug</b>.", "refs": [first]},
        "impact": [{"area": "users", "text": "Nothing backs this.", "refs": ["f999"]}],
    }
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    page = tmp_path / "out" / "run.html"
    out = CliRunner().invoke(app, ["report", "--spec", str(spec_file), "--facts",
                                   str(facts_file), "--out", str(page), "--keep-spec"])  # fmt: skip
    assert out.exit_code == 0, out.output
    assert "dropped impact[0]: unknown fact id f999" in out.stderr
    assert out.stdout.strip() == str(page.resolve())
    html = page.read_text(encoding="utf-8")
    assert '<meta http-equiv="Content-Security-Policy"' in html
    data = re.search(r'<script id="luseit-run" type="application/json">(.*?)</script>', html, re.S)
    assert data and "<" not in data[1]  # the agent's </script> stays text
    assert "It fixed" in json.loads(data[1])["page"]["headline"]
    assert page.with_suffix(".spec.json").exists()


def test_without_a_spec_the_page_shows_the_facts_alone(tmp_path):
    log = GOLDEN / "codex_research" / "session.jsonl"
    page = tmp_path / "p.html"
    out = CliRunner().invoke(app, ["report", "--log", str(log), "--out", str(page)])
    assert out.exit_code == 0, out.output
    assert "facts alone" in out.stderr and page.stat().st_size > 1000


def test_the_cli_loads_no_server_tui_or_model_package():
    code = (
        "import sys, luseit.cli, luseit.report\n"
        "heavy = ('psutil', 'uvicorn', 'starlette', 'rich', 'anthropic', 'openai')\n"
        "print([m for m in heavy if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_the_default_folder_ignores_itself_so_reports_never_look_like_changes(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    log = GOLDEN / "codex_research" / "session.jsonl"
    out = CliRunner().invoke(app, ["report", "--log", str(log)])
    assert out.exit_code == 0, out.output
    folder = tmp_path / "luseit"
    assert (folder / ".gitignore").read_text() == "*\n"
    assert Path(out.stdout.strip()).parent == folder.resolve()


def test_static_draws_every_view_and_leaves_no_script(tmp_path):
    """For a PR's Artifacts tab, which runs no script: each view a section CSS :target opens."""
    import shutil

    from luseit.web.export import BROWSERS

    if not any(map(shutil.which, BROWSERS)):
        pytest.skip("no Chrome, Chromium or Edge")
    page = tmp_path / "page.html"
    log = GOLDEN / "claude_bugfix" / "session.jsonl"
    out = CliRunner().invoke(app, ["report", "--log", str(log), "--out", str(page), "--static"])
    assert out.exit_code == 0, out.output
    html = page.read_text(encoding="utf-8")
    assert "<script" not in html and ".v:target{display:block}" in html
    views = re.findall(r'<section id="([^"]+)" class="v"', html)
    assert views[0] == "luseit-home" and len(views) > 1
    for href in set(re.findall(r'href="#([^"]+)"', html)):  # every link opens a drawn view
        assert unquote(href) in views, href


def test_static_without_a_browser_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _: None)
    log = GOLDEN / "claude_bugfix" / "session.jsonl"
    out = CliRunner().invoke(
        app, ["report", "--log", str(log), "--out", str(tmp_path / "p.html"), "--static"]
    )
    assert out.exit_code != 0 and "Chrome" in out.output
    assert not (tmp_path / "p.html").exists()


def test_open_shows_the_page_in_the_browser(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    monkeypatch.setattr("shutil.which", lambda _: None)
    page = tmp_path / "page.html"
    log = GOLDEN / "codex_research" / "session.jsonl"
    out = CliRunner().invoke(app, ["report", "--log", str(log), "--out", str(page), "--open"])
    assert out.exit_code == 0, out.output
    assert opened == [page.resolve().as_uri()]


@pytest.mark.parametrize("result", [0, 1, None, "running"])
def test_open_prefers_terminal_browser_and_falls_back(tmp_path, monkeypatch, result):
    import subprocess
    from types import SimpleNamespace

    from luseit.cli import open_report

    page = tmp_path / "report with spaces.html"
    calls, opened = [], []
    monkeypatch.setattr("shutil.which", lambda name: "terminal-browser")
    monkeypatch.setattr("webbrowser.open", opened.append)

    def wait(timeout):
        if result == "running":  # a terminal-browser that stays open must not hang the report
            raise subprocess.TimeoutExpired("terminal-browser", timeout)
        return result

    def launch(args):
        calls.append(args)
        if result is None:
            raise OSError("unsupported")
        return SimpleNamespace(wait=wait)

    monkeypatch.setattr("subprocess.Popen", launch)
    open_report(page)
    assert calls == [["terminal-browser", "open", "--split", "right", str(page)]]
    assert opened == ([] if result in (0, "running") else [page.as_uri()])


# --- only the run's own changes (NAR-75) ---------------------------------------------------


def test_only_files_a_step_of_the_run_wrote_are_its_changes(tmp_path):
    """Dirty before the run, untracked before it, or written by a later run (what
    `--run previous` used to show): not the run's. Its edit and a file its shell call wrote: are."""
    from luseit.git.baseline import Baseline
    from luseit.git.diff import diff
    from luseit.models import ToolCall, ToolKind
    from luseit.report import own_changes

    start = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    for name in ("dirty.txt", "edited.txt"):
        (repo / name).write_text("1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base", at=start - timedelta(hours=1))

    def write(name: str, at: datetime) -> None:
        (repo / name).write_text("2\n")
        os.utime(repo / name, (at.timestamp(), at.timestamp()))

    write("dirty.txt", start - timedelta(minutes=30))  # changed before the run, never by it
    write("old-untracked.txt", start - timedelta(minutes=20))
    write("edited.txt", start + timedelta(minutes=1))  # the run's edit
    write("built.txt", start + timedelta(minutes=2, seconds=30))  # its shell call wrote it
    write("later.txt", start + timedelta(hours=2))  # a later run
    events = [
        ToolCall(id="e1", kind=ToolKind.EDIT, paths=[str(repo / "edited.txt")],
                 started_at=start + timedelta(minutes=1), ended_at=start + timedelta(minutes=1)),
        ToolCall(id="s1", kind=ToolKind.SHELL, command="make",
                 started_at=start + timedelta(minutes=2), ended_at=start + timedelta(minutes=3)),
    ]  # fmt: skip
    base = Baseline(sha=git(repo, "rev-parse", "HEAD"), ref="", taken_at=start,
                    untracked=frozenset())  # fmt: skip
    changes = diff(repo, base)
    assert len(changes) == 5
    own, notes = own_changes(changes, events, repo)
    assert {c.path: c.touched_by for c in own} == {"edited.txt": ["e1"], "built.txt": ["s1"]}
    assert notes == ["3 changed file(s) no step of this run wrote were left out"]
    assert own_changes(own, events, repo)[1] == []  # nothing left out: no note


def test_a_note_opens_on_the_block_holding_its_line_with_a_test_run_of_its_own():
    from luseit.render.spec import Note
    from luseit.report import with_notes

    lines = [(" ", "@@ -1,4 +1,6 @@"), (" ", "a"), ("+", "import webbrowser"), (" ", "b"),
             ("-", "old = 1"), ("+", "if open_:"), ("+", "    webbrowser.open(url)")]  # fmt: skip
    out = {"cli.py": {"path": "cli.py", "lines": lines, "cut": 0}}
    page = {"views": {"test:f5": {}, "test:f6": {}}, "language": "en", "facts": {}}
    facts = {
        r: {"id": r, "kind": "test_run", "summary": r, "data": {"status": status}}
        for r, status in [("f5", "failed"), ("f6", "passed")]
    }
    notes = [
        Note(file="cli.py", line="webbrowser.open", what="Opens the page.", refs=["f5", "f6"]),
        Note(file="cli.py", line="import webbrowser", what="Brings the browser in.", refs=["f5"]),
        Note(file="cli.py", line="not in the diff", what="Nowhere.", refs=["f5"]),
        Note(file="gone.py", line="x", what="No such diff.", refs=["f5"]),
    ]
    dropped = with_notes(out, notes, page, facts)
    got = out["cli.py"]["notes"]
    assert got["1"]["history"] == "history:note:cli.py:1"
    history = page["views"][got["1"]["history"]]
    assert [r["status"] for r in history["rows"]] == ["failed", "passed"]
    assert history["rows"][0]["label"] == "General Test"
    assert got["0"]["history"] == "history:note:cli.py:0"
    assert set(page["facts"]) == {"f5", "f6"}
    assert [d.path for d in dropped] == ["notes[cli.py]", "notes[gone.py]"]


@pytest.mark.parametrize("limit", [4, 5, 6, 7])
def test_focus_respects_the_file_budget_and_global_note_numbers(monkeypatch, limit):
    from luseit import report
    from luseit.git.diff import parse
    from luseit.render.spec import Note

    changes = parse("""diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-old
+first
@@ -40,2 +40,2 @@
 context
-second
+last
""")
    hunk = changes[0].hunks[1].hunk_id
    view = {
        "kind": "diff",
        "file": "a.py",
        "focus": hunk,
        "next": [["All", "file:a.py"], ["b.py", "file:b.py"]],
    }
    page = {
        "views": {"code": view, "file:a.py": {"kind": "diff", "file": "a.py"}},
        "language": "en",
    }
    monkeypatch.setattr(report, "MAX_DIFF_LINES", limit)
    out = report.diffs(changes, page)
    assert list(out) == ["a.py"]
    data = out["a.py"]
    assert len(data["lines"]) == limit and data["cut"] == 7 - limit
    if limit < 6:
        assert view["unavailable"] and "focus" not in view
        assert view["next"] == [["b.py", "file:b.py"]]
    else:
        assert data["hunks"][view["focus"]] == {"start": 3, "end": limit, "truncated": limit < 7}
        note = Note(file="a.py", line="second", what="Replacement", refs=[])
        assert not report.with_notes(out, [note], page, {})
        assert list(data["notes"]) == ["1"]


def test_a_repeated_fragment_cannot_assign_a_note_to_the_wrong_hunk():
    from luseit.report import _block_holding

    assert _block_holding([("+", "call()"), (" ", "context"), ("-", "call()")], "call") is None
    assert _block_holding([("-", "call(1)"), ("+", "call(2)")], "call") == 0


def test_the_page_says_what_the_report_itself_cost_once_it_is_a_run_of_its_own():
    from types import SimpleNamespace

    from luseit.cost import Usage
    from luseit.report import _spent
    from luseit.web.page import cost_line

    t0 = datetime(2026, 12, 14, tzinfo=UTC)
    work = Run(run_id="s#1", agent_id="s", prompt="add codes", started_at=t0)
    ask = Run(run_id="s#2", agent_id="s", prompt="/luseit", started_at=t0 + timedelta(minutes=5))
    parser = SimpleNamespace(model="claude-opus-5-5", costs={
        "m1": (t0 + timedelta(minutes=1), Usage(output=10, usd=1.5)),
        "m2": (t0 + timedelta(minutes=6), Usage(cache_read=900, usd=0.3)),
        "m3": (t0 + timedelta(minutes=7), Usage(output=20, usd=0.08)),
    })  # fmt: skip
    model, used = _spent(parser, ask, work)
    assert model == "claude-opus-5-5" and round(used.usd, 2) == 0.38 and used.tokens == 920
    assert _spent(parser, work, work) is None  # work and report in one run: not told apart
    assert cost_line((model, used), "en") == "this report: claude-opus-5-5, at least $0.38"
    assert cost_line((model, used), "tr") == "bu rapor: claude-opus-5-5 ile en az 0,38 $"
    assert cost_line(("new-model", Usage(input=1_250_000, usd=None)), "tr").endswith("1,2 M token")
    assert cost_line(None, "en") == ""


# --- a run kept as data in .luseit/, for its PR's page --------------------------------------


def test_a_repository_with_a_luseit_folder_keeps_the_run_and_page_draws_it(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".luseit").mkdir()
    monkeypatch.chdir(tmp_path)
    log = GOLDEN / "claude_bugfix" / "session.jsonl"
    out = CliRunner().invoke(app, ["report", "--log", str(log), "--out", str(tmp_path / "a.html")])
    assert out.exit_code == 0, out.output
    [kept] = (tmp_path / ".luseit").glob("*.json")
    assert sorted(json.loads(kept.read_text(encoding="utf-8"))) == ["diffs", "page"]
    out = CliRunner().invoke(app, ["page", str(kept), "--out", str(tmp_path / "b.html")])
    assert out.exit_code == 0, out.output
    same = (tmp_path / "a.html").read_text(encoding="utf-8")
    assert (tmp_path / "b.html").read_text(encoding="utf-8") == same


def test_no_luseit_folder_keeps_nothing(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    log = GOLDEN / "claude_bugfix" / "session.jsonl"
    out = CliRunner().invoke(app, ["report", "--log", str(log), "--out", str(tmp_path / "a.html")])
    assert out.exit_code == 0 and not (tmp_path / ".luseit").exists()


def test_the_kept_run_has_no_screenshots_and_is_masked():
    from luseit.web.export import run_file

    shot = {"label": "after", "src": "data:image/png;base64,AAAA", "caption": "c"}
    page = {"language": "en", "headline": "token=privateValue",
            "views": {"impact": {"kind": "impact", "rows": [{"shots": [shot]}]}}}  # fmt: skip
    kept = run_file(page, {})
    assert "privateValue" not in json.dumps(kept) and "data:image" not in json.dumps(kept)
    [row] = kept["page"]["views"]["impact"]["rows"]
    assert row["shots"][0]["caption"].startswith("The picture")


def test_runs_lists_each_run_numbered_with_its_prompt():
    log = GOLDEN / "claude_bugfix" / "session.jsonl"
    out = CliRunner().invoke(app, ["runs", "--log", str(log)])
    assert out.exit_code == 0, out.output
    lines = out.output.splitlines()
    assert lines and lines[0].split()[0] == "1" and lines[0].endswith("files")
