import json
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

import jsonschema
import pytest
from facts_golden import CASES, GOLDEN, case_facts, stable

from luseit.cli import facts_schema
from luseit.facts.extract import FactBuilder, build, to_json
from luseit.facts.models import FactKind
from luseit.models import Message, ToolCall, ToolKind
from luseit.runs.bus import Run, RunState

SCHEMA = Path(__file__).parent.parent / "schemas" / "facts.schema.json"
T0 = datetime(2026, 1, 1, tzinfo=UTC)


@cache
def golden(case):
    return case_facts(case)


@pytest.mark.parametrize("case", CASES)
def test_golden_facts(case):
    expected = json.loads((GOLDEN / case / "expected_facts.json").read_text(encoding="utf-8"))
    assert stable(golden(case)) == expected


@pytest.mark.parametrize("case", CASES)
def test_facts_match_the_schema(case):
    jsonschema.validate(json.loads(to_json(golden(case))), json.loads(SCHEMA.read_text()))


def test_schema_file_is_current():
    # Regenerate with: luseit schema facts > schemas/facts.schema.json
    assert SCHEMA.read_bytes().decode() == facts_schema()


def test_same_input_same_bytes():
    assert to_json(case_facts("claude_refactor")) == to_json(case_facts("claude_refactor"))


def at(s: int) -> datetime:
    return T0 + timedelta(seconds=s)


def shell(i, s, command, exit_code=0, out="", done=True):
    return ToolCall(
        id=f"c{i}",
        kind=ToolKind.SHELL,
        started_at=at(s),
        ended_at=at(s + 1) if done else None,
        command=command,
        exit_code=exit_code if done else None,
        output_tail=out,
    )


def edit(i, s, path):
    return ToolCall(id=f"c{i}", kind=ToolKind.EDIT, started_at=at(s), ended_at=at(s), paths=[path])


def make_run(**kw) -> Run:
    return Run(run_id="agent-1#1", agent_id="agent-1", prompt="Fix it", started_at=at(0), **kw)


def kinds(facts):
    return [f.kind.value for f in facts]


def test_tracked_mid_run_skips_what_came_before():
    run = make_run(tracked_from=at(10))
    events = [
        edit(1, 5, "/r/a.py"),
        shell(2, 12, "git push"),
        Message(role="assistant", at=at(14), text="Pushed."),
    ]
    doc = build(run, "claude_code", events, root="/r")
    assert kinds(doc.facts) == ["prompt", "command", "irreversible_action", "agent_message"]
    assert doc.tracked_mid_run and doc.facts[0].summary == "Prompt: Fix it"
    assert all(r.id != "c1" for f in doc.facts for r in f.refs)


def test_incremental_facts_keep_event_order():
    b = FactBuilder(make_run(), "claude_code", root="/r")
    running = shell(1, 1, "python -m pytest -q", done=False)
    assert b.add(running) == []
    v = b.version
    assert b.add(edit(2, 3, "/r/a.py")) == []  # held behind the running call
    running.ended_at, running.exit_code, running.output_tail = at(2), 1, "1 failed, 4 passed"
    new = b.add(Message(role="assistant", at=at(4), text="One test fails."))
    assert kinds(new) == ["test_run", "edit"] and b.facts_since(v) == new
    assert new[0].summary == "Ran tests `python -m pytest -q`: failed (4 passed, 1 failed)"
    assert new[0].data == {
        "command": "python -m pytest -q",
        "exit_code": 1,
        "status": "failed",
        "passed": 4,
        "failed": 1,
    }
    assert [f.id for f in b.facts] == ["f1", "f2", "f3"]


def test_live_and_batch_agree():
    events = [shell(1, 1, "npm run build"), edit(2, 3, "/r/src/x.ts"), shell(3, 4, "ls")]
    b = FactBuilder(make_run(state=RunState.ENDED), "codex", root="/r")
    for e in events:
        b.add(e)
    b.finish()
    batch = build(make_run(state=RunState.ENDED), "codex", events, root="/r")
    assert b.facts == batch.facts
    assert kinds(batch.facts) == ["prompt", "build_run", "edit", "command"]
    assert batch.facts[2].summary == "Edited src/x.ts"


def test_open_call_at_the_end():
    pending = shell(1, 1, "git clean -fdx", done=False)
    waiting = build(make_run(), "claude_code", [pending], root="/r")
    assert kinds(waiting.facts) == ["prompt", "approval_request", "irreversible_action"]
    assert waiting.facts[2].data["pending"] is True
    ended = build(make_run(state=RunState.ENDED), "claude_code", [pending], root="/r")
    assert kinds(ended.facts) == ["prompt", "command", "irreversible_action"]
    assert ended.facts[1].summary == "Ran `git clean -fdx` (no exit code)"


def test_denied_call_is_an_approval_request():
    denied = shell(1, 1, "rm -rf /", exit_code=None, out="This command requires approval")
    denied.is_error = True
    facts = build(make_run(state=RunState.ENDED), "claude_code", [denied], root="/r").facts
    assert kinds(facts) == ["prompt", "approval_request", "irreversible_action"]
    assert facts[1].summary == "Approval denied for `rm -rf /`" and not facts[1].data["pending"]


@pytest.mark.parametrize(
    "suffix,kind",
    [
        ("", "command"),
        ("\npython -m pytest -q", "test_run"),
        ("\nnpm run build", "build_run"),
    ],
)
def test_powershell_source_strings_do_not_count_as_test_or_build_commands(suffix, kind):
    command = "@'\nexample = 'pytest and npm run build'\n'@ | python -" + suffix
    b = FactBuilder(make_run(), "codex", "/r")
    [fact] = b.add(shell(1, 1, command))
    assert fact.kind.value == kind


def test_test_counts_come_from_the_last_summary():
    out = "\n".join(
        [
            "Tests  84 passed (84)",
            "=== mutation ===",
            "Tests  1 failed | 83 skipped (84)",
            "Test Files  1 passed (1)",
            "      Tests  84 passed (84)",
        ]
    )
    run = shell(1, 1, "vitest run; vitest run -t one; vitest run", out=out)
    facts = build(make_run(state=RunState.ENDED), "claude_code", [run], root="/r").facts
    assert facts[1].data["passed"] == 84 and "failed" not in facts[1].data
    assert facts[1].summary.endswith("passed (84 passed)")
    pytest_out = "....F\n=== 1 failed, 4 passed in 0.1s ==="
    failed = shell(2, 2, "pytest", exit_code=1, out=pytest_out)
    facts = build(make_run(state=RunState.ENDED), "claude_code", [failed], root="/r").facts
    assert (facts[1].data["passed"], facts[1].data["failed"]) == (4, 1)


def test_agent_message_is_cut_at_500_chars():
    events = [Message(role="assistant", at=at(1), text="x" * 900)]
    [*_, last] = build(make_run(), "claude_code", events).facts
    assert last.kind is FactKind.AGENT_MESSAGE and len(last.data["text"]) == 500


def test_not_a_repo_note_and_no_files():
    doc = build(make_run(), "claude_code", [], notes=["not a git repository"])
    assert doc.files == [] and doc.notes == ["not a git repository"] and doc.mix.total == 0


def test_a_test_run_that_reports_failures_failed_whatever_its_exit_code():
    from datetime import UTC, datetime

    from luseit.facts.extract import FactBuilder
    from luseit.models import Message, ToolCall, ToolKind
    from luseit.runs.bus import Run

    at = datetime(2026, 11, 12, tzinfo=UTC)
    run = Run(run_id="a#1", agent_id="a", prompt="fix it", started_at=at)
    run.tracked_from = at
    b = FactBuilder(run, "claude_code", "/repo")
    b.add(Message(role="user", at=at, text="fix it"))
    piped = ToolCall(id="t1", kind=ToolKind.SHELL, started_at=at, ended_at=at, exit_code=0,
                     command="python -m pytest -q | tail -3",
                     output_tail="F....\n1 failed, 4 passed in 0.05s")  # fmt: skip
    [fact] = b.add(piped)
    assert fact.data["status"] == "failed" and fact.summary.endswith("failed (4 passed, 1 failed)")


@pytest.mark.parametrize(
    ("out", "status", "counts"),
    [
        ("ℹ tests 4\nℹ pass 4\nℹ fail 0\nℹ duration_ms 80", "passed", {"passed": 4, "failed": 0}),
        ("# pass 3\n# fail 1", "failed", {"passed": 3, "failed": 1}),
        # `| tail -8` kept the failures but not the counts: still a failed run
        ("ℹ todo 0\n\n✖ failing tests:\n\ntest at tests:1:1\n✖ tests", "failed", {"failed": 1}),
    ],
)
def test_node_test_runs_are_read_from_their_own_output(out, status, counts):
    b = FactBuilder(make_run(), "claude_code", "/r")
    [fact] = b.add(shell(1, 1, "npm test 2>&1 | tail -8", out=out))
    assert fact.data["status"] == status
    assert {k: fact.data[k] for k in ("passed", "failed") if k in fact.data} == counts


@pytest.mark.parametrize(
    "out, status, counts",
    [
        ("...\n----\nRan 10 tests in 1.211s\n\nOK", "passed", {"passed": 10}),
        ("F\n----\nRan 10 tests in 1.1s\n\nFAILED (failures=1, errors=2, skipped=1)",
         "failed", {"passed": 6, "failed": 3}),
        ("Ran 1 test in 0.1s\n\nFAILED (failures=1)\nRan 2 tests in 0.1s\n\nOK (skipped=1)",
         "passed", {"passed": 1}),
        ("Ran 2 tests in 0.1s\n\nFAILED (unexpected successes=1)",
         "failed", {"passed": 1, "failed": 1}),
    ],
)  # fmt: skip
def test_unittest_runs_are_read_from_their_own_output(out, status, counts):
    b = FactBuilder(make_run(), "claude_code", "/r")
    [fact] = b.add(shell(1, 1, "python -m unittest 2>&1 | tail -8", out=out))
    assert fact.data["status"] == status
    assert {k: fact.data[k] for k in ("passed", "failed") if k in fact.data} == counts
