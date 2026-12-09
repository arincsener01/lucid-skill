"""Cut an agent's event stream into runs.

Based on receipts@a612b85:src/receipts/segment.py (REC-6), which picked the last task after
the fact; this version works live, one event at a time.

A run starts with a user prompt and is published when the agent first reacts to it, so
lines that look like prompts but get no reaction (/clear, command output, an interrupt
notice) never become runs. A UserPromptSubmit hook starts it at once. It ends on the agent's
own end of turn (Stop hook or the end-of-turn log record), on the next prompt (an interrupt is
written as one), or when it goes quiet while no tool call is open. After words that can be its
last, a minute is enough. After a prompt or a result the agent has yet to answer, it is
thinking or writing, which the log shows only once the reply is whole: only WORKING_AFTER_S
says that it is not coming back. The quiet is measured on the log's own times as well as the
clock, so a log read all at once (luseit reopened) is cut into the same runs as when it was
followed live.
"""

from datetime import datetime, timedelta

from lucid_skill.adapters.tail import TurnEnd
from lucid_skill.models import Message, ToolCall, ToolKind
from lucid_skill.runs.bus import Run, RunEnded, RunEvent, RunStarted, RunState

IDLE_AFTER_S = 60
WORKING_AFTER_S = 900  # 3503 replies to a result in real logs: 34 took over 60 s, none this long
# Hook events and log lines are read separately; one prompt can reach us twice, this far apart.
HOOK_SLACK = timedelta(seconds=30)

Out = list[RunStarted | RunEvent | RunEnded]


def event_time(e: Message | ToolCall) -> datetime:
    return e.at if isinstance(e, Message) else e.started_at


class Segmenter:
    def __init__(self, agent_id: str, idle_after_s: float = IDLE_AFTER_S):
        self.agent_id = agent_id
        self.idle_after = timedelta(seconds=idle_after_s)
        self.run: Run | None = None
        self.runs: list[Run] = []
        self._prompt: Message | None = None  # waiting for the agent to react
        self._from_hook = False  # the current run was started by UserPromptSubmit
        self._last_activity: datetime | None = None
        self._last_words = False  # the last thing it did can be the end of its turn
        self._open: dict[str, ToolCall] = {}

    def feed(self, item: Message | ToolCall | TurnEnd) -> Out:
        if isinstance(item, TurnEnd):
            return self.end(item.at, "turn_end")
        if isinstance(item, Message) and item.role == "user":
            if self._from_hook and self._active() and item.text.strip() == self.run.prompt.strip():
                self._from_hook = False  # the log's copy of the prompt the hook reported
                return []
            out = self.end(self._last_activity or item.at, "next_prompt")
            self._prompt = item
            return out

        out: Out = []
        if self._prompt is None and self._active():
            out += self.tick(event_time(item))  # a quiet minute in the log, as if seen live
        if self._prompt is not None:
            out.append(self._start(self._prompt.text, self._prompt.at))
        elif not self._active():
            # Activity with no prompt we saw: the agent resumed after an idle end, or we
            # started reading mid-run. Keep it in a run rather than drop it.
            prev = self.runs[-1].prompt if self.runs else ""
            out.append(self._start(prev, event_time(item)))
            self.run.resumed = bool(self.runs[:-1])
        if isinstance(item, ToolCall) and item.ended_at is None:
            self._open[item.id] = item
        # A call read after it finished (a log read all at once) was active until its end.
        t = item.ended_at if isinstance(item, ToolCall) and item.ended_at else event_time(item)
        self._last_activity = max(self._last_activity or t, t)
        self._last_words = isinstance(item, Message) and not item.goes_on
        out.append(RunEvent(run=self.run, event=item))
        return out

    def prompt_submitted(self, text: str, at: datetime) -> Out:
        """UserPromptSubmit hook: the run starts now, not when the log catches up."""
        same = text.strip()
        if self._prompt is not None and self._prompt.text.strip() == same:
            self._prompt = None  # the log got there first; the hook only confirms it
        elif self._active() and self.run.prompt.strip() == same:
            if abs(self.run.started_at - at) <= HOOK_SLACK:
                return []  # read after the log had already started this run
        out = self.end(self._last_activity or at, "next_prompt")
        out.append(self._start(text, at))
        self._from_hook = True
        return out

    def end(self, at: datetime, reason: str) -> Out:
        if not self._active() or at < self.run.started_at:
            return []  # nothing open, or a late signal about an earlier run
        self._prompt = None
        self.run.state, self.run.ended_at, self.run.end_reason = RunState.ENDED, at, reason
        self._open.clear()
        self._from_hook = False
        return [RunEnded(run=self.run)]

    def tick(self, now: datetime) -> Out:
        """End the run when it has been quiet, unless a call is still running or waiting."""
        for c in self._open.values():  # a call that just finished is activity, not its start
            if c.ended_at is not None:
                self._last_activity = max(self._last_activity or c.ended_at, c.ended_at)
        self._open = {k: c for k, c in self._open.items() if c.ended_at is None}
        if self._active() and not self._open and self._last_activity is not None:
            quiet = self.idle_after if self._last_words else timedelta(seconds=WORKING_AFTER_S)
            if now - self._last_activity >= quiet:
                return self.end(self._last_activity, "idle")
        return []

    def waiting_approval(self) -> str | None:
        """The id of an approval the agent is waiting on, if any."""
        return next(
            (c.id for c in self._open.values() if c.kind is ToolKind.APPROVAL and not c.ended_at),
            None,
        )

    def _active(self) -> bool:
        return self.run is not None and self.run.state is RunState.ACTIVE

    def _start(self, prompt: str, at: datetime) -> RunStarted:
        self._prompt = None
        self.run = Run(
            run_id=f"{self.agent_id}#{len(self.runs) + 1}",
            agent_id=self.agent_id,
            prompt=prompt,
            started_at=at,
        )
        self.runs.append(self.run)
        self._last_activity, self._last_words = at, False
        return RunStarted(run=self.run)
