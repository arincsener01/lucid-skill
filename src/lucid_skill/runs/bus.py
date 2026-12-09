"""Run model and the events that flow between the readers, the tracker and the UI."""

import asyncio
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from luseit.agents.registry import AgentStateChanged
from luseit.models import Message, ToolCall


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


class TrackingChanged(BaseModel):
    agent_id: str
    run_id: str
    tracking: bool
    at: datetime


BusEvent = RunStarted | RunEvent | RunEnded | AgentStateChanged | TrackingChanged


class EventBus:
    """Fan-out: every subscriber gets every event, in publish order."""

    def __init__(self) -> None:
        self._queues: list[asyncio.Queue] = []

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._queues.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._queues.remove(q)

    def publish(self, event: BusEvent) -> None:
        for q in self._queues:
            q.put_nowait(event)
