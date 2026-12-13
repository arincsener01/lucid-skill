"""facts.json: what the narrator may read. Every fact points at its evidence (a tool call, a
file, a hunk, a URL, a plan step) and its summary comes from a fixed template, never an LLM.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from luseit.git.classify import Counts
from luseit.git.moves import MovedBlock
from luseit.plan.check import StepCheck
from luseit.plan.extract import Plan

SCHEMA_VERSION = 1


class FactKind(StrEnum):
    PROMPT = "prompt"
    EDIT = "edit"
    COMMAND = "command"
    TEST_RUN = "test_run"
    BUILD_RUN = "build_run"
    WEB_FETCH = "web_fetch"
    WEB_SEARCH = "web_search"
    READ = "read"
    PLAN_UPDATE = "plan_update"
    PLAN_STEP_DONE = "plan_step_done"
    APPROVAL_REQUEST = "approval_request"
    IRREVERSIBLE_ACTION = "irreversible_action"
    AGENT_MESSAGE = "agent_message"
    SUBAGENT = "subagent"
    SCREENSHOT = "screenshot"  # a picture a tool's result carried (a screenshot, an image read)


class RefType(StrEnum):
    TOOL_CALL = "tool_call"
    FILE = "file"
    HUNK = "hunk"
    URL = "url"
    PLAN_STEP = "plan_step"


class Ref(BaseModel):
    type: RefType
    id: str
    detail: str | None = None


class Fact(BaseModel):
    id: str  # f1, f2, ... in event order
    kind: FactKind
    summary: str
    refs: list[Ref] = []
    ts: datetime
    data: dict = {}


class RunRef(BaseModel):
    run_id: str
    started_at: datetime
    ended_at: datetime | None
    end_reason: str | None
    state: str


class AgentRef(BaseModel):
    id: str
    harness: str  # claude_code | codex


class FileSummary(BaseModel):
    """A FileChange without its hunk lines."""

    path: str
    old_path: str | None
    status: str
    added: int
    removed: int
    binary: bool
    hunks: list[str]  # hunk ids
    touched_by: list[str]
    external: bool
    shared_with: list[str]
    mix: Counts


class PlanFacts(BaseModel):
    plan: Plan
    checks: list[StepCheck]


class FactsDoc(BaseModel):
    schema_version: int = SCHEMA_VERSION
    run: RunRef
    agent: AgentRef
    prompt: str
    tracked_from: datetime | None
    tracked_mid_run: bool
    facts: list[Fact]
    files: list[FileSummary]
    mix: Counts
    moved: list[MovedBlock]
    plan: PlanFacts | None
    notes: list[str]  # e.g. "not a git repository"
