import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lucid_skill import adapters, cli
from lucid_skill.adapters import codex
from lucid_skill.models import Message, ToolCall, ToolKind
from lucid_skill.plan.check import Evidence, Reversibility, check
from lucid_skill.plan.extract import extract, jaccard

GOLDEN = Path(__file__).parent / "golden"
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def at(s):
    return T0 + timedelta(seconds=s)


def hms(s):
    return datetime.fromisoformat(f"2026-11-08T{s}+00:00")


def plan_call(s, tool, output="", **args):
    return ToolCall(
        id=f"p{s}",
        kind=ToolKind.PLAN,
        started_at=at(s),
        ended_at=at(s),
        args={"tool": tool, **args},
        output_tail=output,
    )


def create(s, n, subject):
    return plan_call(s, "TaskCreate", f"Task #{n} created successfully: {subject}", subject=subject)


def update(s, n, status):
    return plan_call(s, "TaskUpdate", taskId=str(n), status=status)


def edit(s, path):
    return ToolCall(id=f"e{s}", kind=ToolKind.EDIT, started_at=at(s), ended_at=at(s), paths=[path])


def shell(s, command):
    return ToolCall(
        id=f"s{s}", kind=ToolKind.SHELL, started_at=at(s), ended_at=at(s), command=command
    )


def todos(s, *items):
    return plan_call(s, "TodoWrite", todos=[{"content": t, "status": st} for t, st in items])


# --- golden cases -------------------------------------------------------------------------


def test_golden_claude_plan_matches_notes():
    events = adapters.parse(GOLDEN / "claude_plan_web_subagent" / "session.jsonl").events
    plan = extract(events)
    assert plan.source == "claude_tasks"
    got = [
        (
            s.step_id,
            s.text,
            s.status,
            s.started_at.strftime("%H:%M:%S"),
            s.completed_at.strftime("%H:%M:%S"),
        )
        for s in plan.steps
    ]
    assert got == [
        ("1", "Locate discount logic via subagent", "completed", "15:16:07", "15:16:27"),
        ("2", "Research ISBN-13 check digit", "completed", "15:16:27", "15:16:49"),
        ("3", "Add isbn13_valid with test and run pytest", "completed", "15:16:50", "15:17:01"),
    ]
    checks = check(plan, events)
    assert [c.evidence for c in checks] == ["none", "none", "present"]
    assert checks[2].files == ["/repo/src/shelf/inventory.py", "/repo/tests/test_inventory.py"]
    assert checks[2].commands == ["python -m pytest -q"]


@pytest.mark.parametrize(
    "case",
    [p.name for p in GOLDEN.iterdir() if p.is_dir() and p.name != "claude_plan_web_subagent"],
)
def test_no_plan_call_no_plan(case):
    """codex_feature_plan writes its plan as prose: that is not a plan luseit shows."""
    plan = extract(adapters.parse(GOLDEN / case / "session.jsonl").events)
    assert plan.source == "none" and plan.steps == []


# --- evidence -----------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["Write tests for the parser", "Testleri yaz", "Raise coverage"])
def test_test_step_without_test_change_is_missing(text):
    events = [
        create(0, 1, text),
        update(1, 1, "in_progress"),
        edit(2, "src/parser.py"),
        update(3, 1, "completed"),
    ]
    [c] = check(extract(events), events)
    assert c.evidence is Evidence.MISSING
    assert c.notes == ["marked done, no test changed"]
    assert c.files == ["src/parser.py"]


@pytest.mark.parametrize(
    "work",
    [
        [edit(2, "tests/test_parser.py")],
        [edit(2, "web/src/parser.spec.ts")],
        [shell(2, "uv run pytest -q tests")],
        [shell(2, "npm run test -- --watch=false")],
    ],
)
def test_test_step_with_tests_is_present(work):
    events = [
        create(0, 1, "Add tests"),
        update(1, 1, "in_progress"),
        *work,
        update(3, 1, "completed"),
    ]
    assert check(extract(events), events)[0].evidence is Evidence.PRESENT


def test_only_the_steps_own_interval_counts():
    events = [
        create(0, 1, "Write tests"),
        create(0, 2, "Fix bug"),
        update(1, 2, "in_progress"),
        edit(2, "tests/test_x.py"),
        update(3, 2, "completed"),
        update(4, 1, "in_progress"),
        edit(5, "src/x.py"),
        update(6, 1, "completed"),
    ]
    tests_step, fix_step = check(extract(events), events)
    assert tests_step.evidence is Evidence.MISSING
    assert fix_step.evidence is Evidence.PRESENT and fix_step.files == ["tests/test_x.py"]


@pytest.mark.parametrize(
    "text, command, evidence",
    [
        ("Run the database migration", "uv run alembic upgrade head", Evidence.PRESENT),
        ("Run the database migration", "uv run pytest", Evidence.MISSING),
        ("Veritabanı göçünü çalıştır", "python manage.py migrate", Evidence.PRESENT),
        ("Deploy to staging", "fly deploy --app shop-staging", Evidence.PRESENT),
        ("Push the branch", "git commit -m wip", Evidence.MISSING),
        ("Push the branch", "git push origin feature", Evidence.PRESENT),
    ],
)
def test_migrate_deploy_push_need_their_command(text, command, evidence):
    events = [
        create(0, 1, text),
        update(1, 1, "in_progress"),
        shell(2, command),
        update(3, 1, "completed"),
    ]
    assert check(extract(events), events)[0].evidence is evidence


def test_step_with_no_edit_or_command_is_information_only():
    events = [create(0, 1, "Read the docs"), update(1, 1, "in_progress"), update(3, 1, "completed")]
    [c] = check(extract(events), events)
    assert c.evidence is Evidence.NONE and c.notes == []


def test_step_completed_without_in_progress_uses_the_last_open_update():
    events = [create(0, 1, "Write tests"), edit(1, "tests/test_a.py"), update(2, 1, "completed")]
    assert check(extract(events), events)[0].evidence is Evidence.PRESENT


def test_reversibility():
    events = [
        create(0, 1, "Push to main"),
        create(0, 2, "Tidy imports"),
        create(0, 3, "Drop the old table"),
        update(1, 2, "in_progress"),
        edit(2, "src/a.py"),
        update(3, 2, "completed"),
    ]
    by_id = {c.step_id: c.reversibility for c in check(extract(events), events)}
    assert by_id == {
        "1": Reversibility.IRREVERSIBLE_LIKELY,
        "2": Reversibility.UNKNOWN,  # completed: [08] fills the real rule
        "3": Reversibility.IRREVERSIBLE_LIKELY,
    }
    custom = check(extract(events), events, reversibility=lambda calls: Reversibility.REVERSIBLE)
    assert custom[1].reversibility is Reversibility.REVERSIBLE


# --- step identity ------------------------------------------------------------------------


def test_reworded_step_keeps_its_id():
    events = [
        todos(0, ("Add a parser for ISBN numbers", "pending"), ("Write the tests", "pending")),
        todos(
            1, ("Add a parser for ISBN-13 numbers", "in_progress"), ("Write the tests", "pending")
        ),
        todos(
            2,
            ("Add a parser for ISBN-13 numbers", "completed"),
            ("Write the unit tests", "in_progress"),
            ("Update the README", "pending"),
        ),
    ]
    plan = extract(events)
    assert plan.source == "todo_list"
    assert [(s.step_id, s.status) for s in plan.steps] == [
        ("1", "completed"),
        ("2", "in_progress"),
        ("3", "pending"),
    ]
    assert plan.steps[0].text == "Add a parser for ISBN-13 numbers"
    assert plan.steps[0].started_at == at(1) and plan.steps[0].completed_at == at(2)
    assert plan.steps[0].first_seen == at(0)


def test_unrelated_text_is_a_new_step_and_dropped_steps_go():
    events = [
        todos(0, ("Add a parser", "pending"), ("Write the tests", "pending")),
        todos(1, ("Deploy the service", "pending"), ("Write the tests", "pending")),
    ]
    plan = extract(events)
    assert [(s.step_id, s.text) for s in plan.steps] == [
        ("3", "Deploy the service"),
        ("2", "Write the tests"),
    ]


def test_jaccard():
    assert jaccard("Write the tests", "write the TESTS") == 1.0
    assert jaccard("Add a parser for ISBN numbers", "Add a parser for ISBN-13 numbers") >= 0.6
    assert jaccard("Add a parser", "Deploy the service") < 0.6


def test_claude_task_reopened_and_deleted():
    events = [
        create(0, 1, "Write tests"),
        create(0, 2, "Spare"),
        update(1, 1, "completed"),
        update(2, 1, "in_progress"),
        update(3, 2, "deleted"),
    ]
    plan = extract(events)
    assert [(s.step_id, s.status, s.completed_at) for s in plan.steps] == [
        ("1", "in_progress", None)
    ]


# --- Codex update_plan (shape not yet seen in a real rollout, see log-formats.md) -----------


def rollout_line(s, plan):
    payload = {
        "type": "function_call",
        "name": "update_plan",
        "call_id": f"call_{s}",
        "arguments": json.dumps({"explanation": "", "plan": plan}),
    }
    return json.dumps({"timestamp": at(s).isoformat(), "type": "response_item", "payload": payload})


def test_codex_update_plan():
    parser = codex.Parser()
    parser.feed(
        rollout_line(
            0,
            [
                {"step": "Inspect Inventory", "status": "in_progress"},
                {"step": "Add low_stock and tests", "status": "pending"},
            ],
        )
    )
    parser.feed(
        rollout_line(
            5,
            [
                {"step": "Inspect Inventory", "status": "completed"},
                {"step": "Add low_stock with tests", "status": "in_progress"},
            ],
        )
    )
    [first, second] = parser.events
    assert first.kind is ToolKind.PLAN and first.target == "2 steps"
    plan = extract(parser.events)
    assert plan.source == "codex_update_plan"
    assert [(s.step_id, s.text, s.status) for s in plan.steps] == [
        ("1", "Inspect Inventory", "completed"),
        ("2", "Add low_stock with tests", "in_progress"),
    ]


# --- text plans (no plan tool: Claude Code without Task tools, codex exec 0.163) ----------


def say(s, text):
    return Message(role="assistant", at=at(s), text=text)


def user_msg(s, text):
    return Message(role="user", at=at(s), text=text)


TEXT_PLAN = "Görev listesi:\n\n1. Fonksiyon ekle\n2. Testini yaz\n3. pytest çalıştır\n\nBaşlıyorum."


def test_text_plan_from_a_list_under_a_plan_line():
    events = [
        say(0, TEXT_PLAN),
        edit(1, "calc.py"),
        say(2, "Done:\n1. ✅ Fonksiyon ekle\n2. ✅ Testini yaz"),
        say(3, "Durum:\n- [x] pytest çalıştır\n- [ ] something unrelated"),
    ]
    plan = extract(events)
    assert plan.source == "text"
    assert [(s.step_id, s.text, s.status) for s in plan.steps] == [
        ("1", "Fonksiyon ekle", "completed"),
        ("2", "Testini yaz", "completed"),
        ("3", "pytest çalıştır", "completed"),
    ]
    checks = check(plan, events)
    assert checks[1].evidence is Evidence.MISSING  # "test" step, only calc.py changed
    assert checks[0].files == ["calc.py"]


def test_a_reprinted_plan_rewrites_it():
    reprint = say(5, "Plan:\n1. ✅ Fonksiyon ekle\n2. ⏳ Testini yaz")
    plan = extract([say(0, TEXT_PLAN), edit(1, "calc.py"), reprint, edit(6, "tests/test_calc.py")])
    assert [(s.text, s.status) for s in plan.steps] == [
        ("Fonksiyon ekle", "completed"),
        ("Testini yaz", "in_progress"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Here is what I changed:\n1. Fixed the bug\n2. Added a test",  # no plan line
        "Plan:\n- Fix the bug\n- Add a test",  # bullets without checkboxes
        "Plan:\n1. Only one step",
        "Plan phase 1 is complete: the repository is small.",
        "Done:\n1. ✅ Fixed\n2. ✅ Tested",  # marks but no plan to update
    ],
)
def test_lists_that_are_not_a_plan(text):
    assert extract([say(0, text)]).source == "none"


# What tripped the first version on a real Claude Code session: the closing message of a
# turn, listing what was left for the user, under a sentence that mentions "görev".
LEFT_FOR_USER = (
    "**NAR-3'ü kapatmak için kalan iş:** Tamamlanma tanımı, manuel test sonuçlarının görev "
    "yorumuna yazılmasını istiyor.\n"
    "1. Birinci manuel test yapıldı ve geçti. Bunu yoruma ben yazabilirim.\n"
    "2. İkinci manuel test insan gözü istiyor.\n\n"
    "**Sonraki görev:** NAR-4. Onaylarsan başlarım."
)


@pytest.mark.parametrize(
    "events",
    [
        [user_msg(0, "durum ne?"), say(1, LEFT_FOR_USER)],
        # even with work after it: the line above the list is a sentence, not a plan header
        [say(1, LEFT_FOR_USER), edit(2, "a.py")],
        # a plan-looking header in the turn's last message: advice to the user, not a plan
        [edit(0, "a.py"), say(1, "Next steps:\n1. Merge the PR\n2. Start NAR-8")],
        [edit(0, "a.py"), say(1, "Plan:\n1. Fix it\n2. Test it"), user_msg(2, "thanks")],
        # a long line ending in a colon is a sentence
        [
            say(1, "These are the steps I would recommend after you merge this PR:\n1. A\n2. B"),
            edit(2, "a.py"),
        ],
    ],
)
def test_closing_lists_and_sentences_are_not_plans(events):
    assert extract(events).source == "none"


def test_header_variants_followed_by_work_are_plans():
    for header in ("Plan:", "**Adımlar:**", "## Next steps:", "Here is my plan:", "Yapılacaklar:"):
        plan = extract([say(0, f"{header}\n1. Read the code\n2. Fix the bug"), edit(1, "a.py")])
        assert plan.source == "text", header
        assert [s.text for s in plan.steps] == ["Read the code", "Fix the bug"]


def test_live_a_plan_counts_once_work_starts():
    message = say(0, "Plan:\n1. Read the code\n2. Fix the bug")
    assert extract([message]).source == "none"  # the agent may still be wrapping up
    assert extract([message, edit(1, "a.py")]).source == "text"


def test_a_plan_tool_beats_a_text_plan():
    plan = extract([say(0, TEXT_PLAN), create(1, 1, "Real step")])
    assert plan.source == "claude_tasks" and [s.text for s in plan.steps] == ["Real step"]


def test_codex_text_plan():
    def agent_message(s, text):
        item = {"type": "AgentMessage", "content": [{"type": "Text", "text": text}]}
        payload = {"type": "item_completed", "item": item}
        return json.dumps({"timestamp": at(s).isoformat(), "type": "event_msg", "payload": payload})

    parser = codex.Parser()
    command = {"type": "CommandExecution", "id": "c1", "command": "rg Inventory", "exit_code": 0}
    parser.feed(agent_message(0, "Plan:\n1. Inspect Inventory\n2. Add low_stock"))
    parser.feed(
        json.dumps(
            {
                "timestamp": at(1).isoformat(),
                "type": "event_msg",
                "payload": {"type": "item_completed", "item": command},
            }
        )
    )
    parser.feed(agent_message(5, "Progress:\n1. ✅ Inspect Inventory"))
    plan = extract(parser.events)
    assert [(s.text, s.status) for s in plan.steps] == [
        ("Inspect Inventory", "completed"),
        ("Add low_stock", "pending"),
    ]


# --- CLI ----------------------------------------------------------------------------------


def test_debug_plan():
    runner = CliRunner()
    out = runner.invoke(
        cli.app,
        ["debug", "plan", "--agent", str(GOLDEN / "claude_plan_web_subagent" / "session.jsonl")],
    )
    assert out.exit_code == 0, out.output
    assert "[x] 3. Add isbn13_valid with test and run pytest  evidence: present" in out.output
    none = runner.invoke(
        cli.app, ["debug", "plan", "--agent", str(GOLDEN / "codex_feature_plan" / "session.jsonl")]
    )
    assert "No plan shared yet by this agent." in none.output
