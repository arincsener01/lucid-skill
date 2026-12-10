"""Follow one agent: its session log plus its hook events, cut into runs."""

import heapq
import json
from datetime import UTC, datetime
from pathlib import Path

from lucid_skill.adapters.tail import LineTail, SessionTail, TurnEnd
from lucid_skill.models import Message, ToolCall
from lucid_skill.runs.bus import Run, RunEvent, RunStarted
from lucid_skill.runs.segment import Out, Segmenter, event_time


class RunWatcher:
    def __init__(
        self,
        agent_id: str,
        session: Path | str,
        harness: str,
        hooks: Path | str | None = None,
        idle_after_s: float | None = None,
    ):
        self.agent_id, self.harness = agent_id, harness
        self.tail = SessionTail(session, harness)
        self.hooks = LineTail(hooks) if hooks else None  # skill mode: no hook file
        self._seg_args = {} if idle_after_s is None else {"idle_after_s": idle_after_s}
        self.segmenter = Segmenter(agent_id, **self._seg_args)
        self._resets = 0

    def poll(self, now: datetime | None = None) -> Out:
        """Everything new since the last poll, as run events, then the idle check."""
        items = self.tail.read()
        if self.tail.resets != self._resets:  # the log was replaced: start over
            self._resets = self.tail.resets
            self.segmenter = Segmenter(self.agent_id, **self._seg_args)
        hooks = [h for line in self.hooks.lines() if (h := _hook(line))] if self.hooks else []
        out: Out = []
        # Both streams are in write order; interleave them by time without reordering either.
        for item in heapq.merge(items, hooks, key=_time):
            out += self._apply(item)
        return out + self.segmenter.tick(now or datetime.now(UTC))

    def _apply(self, item) -> Out:
        if not isinstance(item, dict):
            return self.segmenter.feed(item)
        event, payload, at = item["event"], item["payload"], item["at"]
        if event == "UserPromptSubmit" and isinstance(payload.get("prompt"), str):
            return self.segmenter.prompt_submitted(payload["prompt"], at)
        if event == "Stop" or payload.get("type") == "agent-turn-complete":
            return self.segmenter.end(at, "stop")
        return []


def _hook(line: str) -> dict | None:
    try:
        rec = json.loads(line)
        return {
            "event": rec["event"],
            "payload": rec.get("payload") or {},
            "at": datetime.fromtimestamp(rec["at"], UTC),
        }
    except (ValueError, KeyError, TypeError):
        return None


def _time(item: Message | ToolCall | TurnEnd | dict) -> datetime:
    if isinstance(item, dict):
        return item["at"]
    if isinstance(item, TurnEnd):
        return item.at
    return event_time(item)


def collect(watcher: RunWatcher, now: datetime | None = None) -> tuple[list[Run], dict[str, list]]:
    """Every run read so far, and each run's events."""
    runs, events = [], {}
    for out in watcher.poll(now):
        if isinstance(out, RunStarted):
            runs.append(out.run)
            events[out.run.run_id] = []
        elif isinstance(out, RunEvent):
            events[out.run.run_id].append(out.event)
    return runs, events
