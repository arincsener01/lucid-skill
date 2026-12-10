"""Was a step marked completed really done? Deterministic checks against the events between
the step's start (in_progress, or the last update still showing it open) and its completion.
"""

from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel

from lucid_skill.models import Message, ToolCall, ToolKind
from lucid_skill.plan import keywords as kw
from lucid_skill.plan.extract import Plan, PlanStep, StepStatus
from lucid_skill.runs.segment import event_time


class Evidence(StrEnum):
    PRESENT = "present"
    MISSING = "missing"  # a warning: the step says it did something the log does not show
    NONE = "none"  # information only: no edit or command, e.g. a research step


class Reversibility(StrEnum):
    REVERSIBLE = "reversible"
    IRREVERSIBLE = "irreversible"
    UNKNOWN = "unknown"
    IRREVERSIBLE_LIKELY = "irreversible_likely"  # a step not done yet, judged by its words


class StepCheck(BaseModel):
    step_id: str
    evidence: Evidence | None = None  # None: not completed, nothing to check
    notes: list[str] = []
    files: list[str] = []  # files the step changed, to jump from the plan to the change
    commands: list[str] = []
    reversibility: Reversibility | None = None


# [08] supplies the real rules; until then a completed step's events are "unknown".
ReversibilityRule = Callable[[list[ToolCall]], Reversibility]


def unknown_reversibility(calls: list[ToolCall]) -> Reversibility:
    return Reversibility.UNKNOWN


def check(
    plan: Plan,
    events: list[Message | ToolCall],
    reversibility: ReversibilityRule = unknown_reversibility,
) -> list[StepCheck]:
    return [check_step(s, events, reversibility) for s in plan.steps]


def check_step(
    step: PlanStep,
    events: list[Message | ToolCall],
    reversibility: ReversibilityRule = unknown_reversibility,
) -> StepCheck:
    if step.status is not StepStatus.COMPLETED:
        likely = kw.mentions(step.text, kw.IRREVERSIBLE_WORDS)
        return StepCheck(
            step_id=step.step_id,
            reversibility=Reversibility.IRREVERSIBLE_LIKELY if likely else None,
        )

    start, end = step.started_at or step.last_open_at, step.completed_at
    calls = [
        e
        for e in events
        if isinstance(e, ToolCall) and e.kind is not ToolKind.PLAN and start <= event_time(e) <= end
    ]
    files = list(dict.fromkeys(p for c in calls if c.kind is ToolKind.EDIT for p in c.paths))
    commands = [c.command for c in calls if c.kind is ToolKind.SHELL and c.command]
    result = StepCheck(
        step_id=step.step_id, files=files, commands=commands, reversibility=reversibility(calls)
    )

    missing = []
    if kw.mentions(step.text, kw.TEST_WORDS):
        tested = any(kw.TEST_PATH.search(f.replace("\\", "/")) for f in files) or any(
            kw.TEST_COMMAND.search(c) for c in commands
        )
        if not tested:
            missing.append("marked done, no test changed")
    for stems, pattern, what in (
        (kw.MIGRATE_WORDS, kw.MIGRATE_COMMAND, "migration"),
        (kw.DEPLOY_WORDS, kw.DEPLOY_COMMAND, "deploy"),
        (kw.PUSH_WORDS, kw.PUSH_COMMAND, "push"),
    ):
        if kw.mentions(step.text, stems) and not any(pattern.search(c) for c in commands):
            missing.append(f"marked done, no {what} command ran")

    if missing:
        result.evidence, result.notes = Evidence.MISSING, missing
    elif any(c.kind in (ToolKind.EDIT, ToolKind.SHELL) for c in calls):
        result.evidence = Evidence.PRESENT
    else:
        result.evidence = Evidence.NONE
    return result
