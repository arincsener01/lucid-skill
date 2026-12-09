"""Golden cases: every recorded session parses, and the recordings stay anonymous."""

import logging
import re
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from lucid_skill import adapters
from lucid_skill.models import ToolCall

GOLDEN = Path(__file__).parent / "golden"

# case -> (agent, tool calls by kind)
CASES = {
    "claude_refactor": ("claude_code", {"read": 4, "edit": 4, "shell": 2}),
    "claude_bugfix": ("claude_code", {"shell": 2, "edit": 3}),
    "claude_checkout_feature": ("claude_code", {"read": 6, "edit": 4, "shell": 1}),
    "codex_research": ("codex", {"shell": 2, "web_search": 3, "web_fetch": 2}),
    "codex_feature_plan": ("codex", {"shell": 4, "edit": 1}),
    "claude_pending_approval": ("claude_code", {"shell": 2, "read": 1}),
    "claude_interrupted": ("claude_code", {"shell": 4, "edit": 7}),
    "claude_plan_web_subagent": (
        "claude_code",
        {
            "other": 1,
            "plan": 9,
            "subagent": 1,
            "web_search": 1,
            "web_fetch": 1,
            "read": 2,
            "edit": 3,
            "shell": 1,
        },
    ),
}

SECRETS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.IGNORECASE),
    "api key / token": re.compile(
        r"sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[\w-]{10,}"
        r"|Bearer\s+[A-Za-z0-9._-]{20,}"
    ),
    "home dir": re.compile(
        r"[A-Za-z]:(\\\\|\\|/)+Users(\\\\|\\|/)+(?!user\b)|/Users/(?!user\b)\w|/home/(?!user\b)\w",
        re.IGNORECASE,
    ),
}


def test_every_case_is_listed():
    assert {p.name for p in GOLDEN.iterdir() if p.is_dir()} == set(CASES)


@pytest.mark.parametrize("case", CASES)
def test_case_parses(case, caplog):
    agent, calls = CASES[case]
    with caplog.at_level(logging.WARNING):
        session = adapters.parse(GOLDEN / case / "session.jsonl")
    assert not caplog.records, [r.getMessage() for r in caplog.records]
    assert session.agent == agent
    assert session.cwd == "/repo"
    assert Counter(e.kind.value for e in session.events if isinstance(e, ToolCall)) == calls


@pytest.mark.parametrize("case", CASES)
def test_case_has_notes_and_git_state(case):
    d = GOLDEN / case
    assert (d / "notes.md").read_text(encoding="utf-8").strip()
    out = subprocess.run(
        ["git", "ls-remote", str(d / "repo.bundle")], capture_output=True, text=True, check=True
    ).stdout
    assert {"refs/tags/start", "refs/tags/end"} <= {line.split()[1] for line in out.splitlines()}


@pytest.mark.parametrize("case", CASES)
def test_case_is_anonymous(case):
    for name in ("session.jsonl", "notes.md"):
        # The anonymizer's own placeholder is the only e-mail allowed.
        text = (GOLDEN / case / name).read_text(encoding="utf-8").replace("user@example.com", "")
        for kind, pattern in SECRETS.items():
            m = pattern.search(text)
            assert m is None, f"{case}/{name}: {kind} {m and m.group(0)!r}"


def test_pending_approval_ends_on_an_open_call():
    events = adapters.parse(GOLDEN / "claude_pending_approval" / "session.jsonl").events
    assert isinstance(events[-1], ToolCall) and events[-1].ended_at is None


def test_no_receipts_import():
    src = Path(__file__).parents[1] / "src" / "lucid_skill"
    hits = [
        p
        for p in src.rglob("*.py")
        if re.search(r"^\s*(from|import)\s+receipts\b", p.read_text(encoding="utf-8"), re.M)
    ]
    assert not hits
