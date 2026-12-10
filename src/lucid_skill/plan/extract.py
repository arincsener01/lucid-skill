"""The agent's own plan: from its PLAN tool calls, or, when it made none, from a list it wrote.

Three shapes (docs/log-formats.md, "Plan çağrıları"):
- Claude Code TaskCreate / TaskUpdate: one step per call, ids from the agent.
- Whole-list rewrites (TodoWrite, Codex update_plan): every call sends the full list, so a
  step keeps its id through rewording when its words overlap enough (token Jaccard >= 0.6).
- Text (any harness): a numbered or checkbox list in an assistant message, right under a
  short line of its own that names it a plan ("Plan:", "Görev listesi:", "Next steps:"), in a
  message the agent follows with tool calls. Lists at the end of a turn are summaries or
  advice to the user, not plans. Later such lists rewrite the plan; a marked list (✅, [x],
  ⏳) without that line only updates the steps it matches. Never guessed from sentences
  ("Plan phase 1 is complete" stays prose). Its marks are the agent's own claims.
"""

import re
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from lucid_skill.models import Message, ToolCall, ToolKind
from lucid_skill.plan.keywords import PLAN_HEADER_WORDS, mentions, words

SAME_STEP = 0.6
HEADER_MAX_WORDS = 6  # "Here is my plan for the fix:" still fits
TASK_CREATED = re.compile(r"Task #(\w+) created")
STATUSES = {"pending", "in_progress", "completed"}
# "1. text", "2) ✅ text", "- [x] text"; a bullet counts only with a checkbox.
LIST_ITEM = re.compile(
    r"^\s*(?:\d+[.)]\s+(?P<mark>\[[ xX>]\]|[✅✓✔☑⏳🔄])?|[-*]\s+(?P<box>\[[ xX>]\]))"
    r"\s*(?P<text>\S.*)$"
)
MARKS = {
    "[x]": "completed",
    "[X]": "completed",
    "✅": "completed",
    "✓": "completed",
    "✔": "completed",
    "☑": "completed",
    "[>]": "in_progress",
    "⏳": "in_progress",
    "🔄": "in_progress",
    "[ ]": "pending",
}


class StepStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class PlanStep(BaseModel):
    step_id: str
    text: str
    status: StepStatus = StepStatus.PENDING
    first_seen: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    last_open_at: datetime  # last update that still showed it unfinished (evidence fallback)


class Plan(BaseModel):
    # "claude_tasks" | "todo_list" | "codex_update_plan" | "text" | "none"
    source: str = "none"
    steps: list[PlanStep] = []
    updated_at: datetime | None = None


def jaccard(a: str, b: str) -> float:
    x, y = set(words(a)), set(words(b))
    return len(x & y) / len(x | y) if x | y else 0.0


def extract(events: list[Message | ToolCall]) -> Plan:
    plan, text_plan = Plan(), Plan()
    work_follows = _work_follows(events)
    for i, e in enumerate(events):
        if isinstance(e, ToolCall) and e.kind is ToolKind.PLAN and e.args:
            apply(plan, e)
        elif isinstance(e, Message) and e.role == "assistant":
            apply_text(text_plan, e, before_work=work_follows[i])
    return plan if plan.source != "none" else text_plan  # a plan tool beats prose


def _work_follows(events: list[Message | ToolCall]) -> list[bool]:
    """For each event: does the agent call a tool after it, before the user speaks again?
    A list written before working is a plan; one at the end of a turn (a summary, what is
    left for the user, suggested next steps) is not."""
    out, seen = [False] * len(events), False
    for i in reversed(range(len(events))):
        e = events[i]
        out[i] = seen
        if isinstance(e, ToolCall):
            seen = True
        elif e.role == "user":
            seen = False
    return out


def _is_plan_header(line: str) -> bool:
    """A short line of its own that names the list a plan: "Plan:", "**Adımlar:**",
    "Next steps:". Not a sentence that happens to contain one of the words."""
    text = line.strip().strip("*_#>` ").rstrip("*_` ")
    return (
        text.endswith(":")
        and len(words(text)) <= HEADER_MAX_WORDS
        and mentions(text, PLAN_HEADER_WORDS)
    )


def apply_text(plan: Plan, message: Message, before_work: bool = True) -> None:
    """Fold one assistant message's first list into a text plan."""
    header, items = "", []
    for line in message.text.splitlines():
        m = LIST_ITEM.match(line)
        if m:
            mark = m.group("mark") or m.group("box")
            items.append({"text": m.group("text").strip(), "status": MARKS.get(mark or "")})
        elif items and line.strip():
            break  # the list ended
        elif line.strip():
            header = line
    marked = any(i["status"] for i in items)
    if len(items) >= 2 and before_work and _is_plan_header(header):
        for i in items:
            i["status"] = i["status"] or ("pending" if marked else None)
        _rewrite(plan, items, message.at, text_key="text")
    elif marked and plan.steps:
        for i in items:
            best = max(plan.steps, key=lambda s: jaccard(s.text, i["text"]))
            if jaccard(best.text, i["text"]) >= SAME_STEP:
                _set_status(best, i["status"], message.at)
    else:
        return  # a summary or an explanation, not a plan
    plan.source = "text"
    plan.updated_at = message.at


def apply(plan: Plan, call: ToolCall) -> None:
    """Fold one plan call into the plan (live use: call it as calls arrive)."""
    args, at = call.args or {}, call.started_at
    tool = args.get("tool")
    if tool == "TaskCreate":
        plan.source = "claude_tasks"
        m = TASK_CREATED.search(call.output_tail or "")
        step_id = m.group(1) if m else str(len(plan.steps) + 1)
        plan.steps.append(
            PlanStep(
                step_id=step_id, text=args.get("subject") or "", first_seen=at, last_open_at=at
            )
        )
    elif tool == "TaskUpdate":
        plan.source = "claude_tasks"
        step = next((s for s in plan.steps if s.step_id == str(args.get("taskId"))), None)
        if step is None:
            return
        if args.get("status") == "deleted":
            plan.steps.remove(step)
        else:
            step.text = args.get("subject") or step.text
            _set_status(step, args.get("status"), at)
    elif tool in ("TodoWrite", "update_plan"):
        plan.source = "todo_list" if tool == "TodoWrite" else "codex_update_plan"
        items = args.get("todos") if tool == "TodoWrite" else args.get("plan")
        _rewrite(plan, items or [], at, text_key="content" if tool == "TodoWrite" else "step")
    else:
        return
    plan.updated_at = at


def _rewrite(plan: Plan, items: list[dict], at: datetime, text_key: str) -> None:
    old, new = list(plan.steps), []
    for item in items:
        text = item.get(text_key) or ""
        best = max(old, key=lambda s: jaccard(s.text, text), default=None)
        if best is not None and jaccard(best.text, text) >= SAME_STEP:
            old.remove(best)
            best.text = text
        else:
            used = {s.step_id for s in plan.steps} | {s.step_id for s in new}
            step_id = next(str(i) for i in range(1, len(used) + 2) if str(i) not in used)
            best = PlanStep(step_id=step_id, text=text, first_seen=at, last_open_at=at)
        _set_status(best, item.get("status"), at)
        new.append(best)
    plan.steps = new  # steps the agent dropped from its list are gone


def _set_status(step: PlanStep, status: str | None, at: datetime) -> None:
    if status not in STATUSES:
        return
    step.status = StepStatus(status)
    if step.status is StepStatus.IN_PROGRESS and step.started_at is None:
        step.started_at = at
    if step.status is StepStatus.COMPLETED:
        step.completed_at = step.completed_at or at
    else:
        step.completed_at = None  # reopened
        step.last_open_at = at
