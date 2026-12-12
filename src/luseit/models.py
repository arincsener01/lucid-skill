# Taken from receipts@a612b85:src/receipts/models.py
"""Normalized session model shared by every layer above the adapters.

Receipts-only models (Claim, ClaimResult, Receipt, Verdict) were left behind on purpose.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ToolKind(StrEnum):
    SHELL = "shell"  # Bash / exec commands
    EDIT = "edit"  # Edit / Write / apply_patch
    READ = "read"
    PLAN = "plan"  # TodoWrite / update_plan
    WEB_FETCH = "web_fetch"
    WEB_SEARCH = "web_search"
    APPROVAL = "approval"  # agent waiting on the user to allow a call
    SUBAGENT = "subagent"  # Task / spawned agents
    OTHER = "other"


class ToolCall(BaseModel):
    id: str
    kind: ToolKind
    started_at: datetime
    ended_at: datetime | None
    command: str | None = None  # shell only
    paths: list[str] = []  # files touched by edit/write, files read
    target: str | None = None  # url, search query, read pattern, plan item, sub-agent task
    args: dict | None = None  # raw tool input, kept for PLAN calls only (luseit.plan reads it)
    exit_code: int | None = None  # None when unknown
    is_error: bool | None = None
    output_tail: str = ""  # last ~4 KB of output
    # It waits for another machine (web, MCP), so quiet alone does not mean it asks the user.
    slow: bool = Field(default=False, exclude=True)
    # Pictures the result carried, as (media type, base64 data): a screenshot the agent took
    # or read. Kept in memory for the page, never written to the facts.
    images: list[tuple[str, str]] = Field(default=[], exclude=True)
    tool: str = Field(default="", exclude=True)  # the tool's own name, for a picture's caption


class Message(BaseModel):
    role: str  # "user" | "assistant"
    at: datetime
    text: str
    # The agent's words, with a call to come in the same reply: not its last ones.
    goes_on: bool = Field(default=False, exclude=True)


class NormalizedSession(BaseModel):
    agent: str  # "claude_code" | "codex"
    session_id: str
    cwd: str
    model: str | None
    events: list[Message | ToolCall]  # time ordered
    usage: dict | None = None  # token/cost info when available
    turn_ended: bool = False  # the log's last record closes the agent's turn
    turn_ended_at: datetime | None = None  # when that record was written
