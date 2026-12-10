"""Run model and the events the segmenter cuts a log into."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from lucid_skill.models import Message, ToolCall


class RunState(StrEnum):
    ACTIVE = "active"
    ENDED = "ended"


class Run(BaseModel):
    """One user prompt and the work the agent did for it until it went idle again."""

    run_id: str
    agent_id: str
    prompt: str
    started_at: datetime
    ended_at: datetime | None = None
    state: RunState = RunState.ACTIVE
    end_reason: str | None = None  # "stop" | "turn_end" | "idle" | "next_prompt"
    git_baseline: str | None = None  # [06]
    tracked_from: datetime | None = None
    tracked_until: datetime | None = None
    resumed: bool = False  # no new prompt: the agent went on after an idle end


class RunStarted(BaseModel):
    run: Run


class RunEvent(BaseModel):
    run: Run
    event: ToolCall | Message


class RunEnded(BaseModel):
    run: Run
