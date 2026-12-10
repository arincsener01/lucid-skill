"""Follow a growing log: read only the bytes written since the last read."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from lucid_skill.adapters import claude_code, codex
from lucid_skill.models import Message, ToolCall


@dataclass(frozen=True)
class TurnEnd:
    """The agent's own end-of-turn record (Claude system record, Codex task_complete)."""

    at: datetime


class LineTail:
    """Complete lines appended to a file since the last read. A line still being written
    waits for its newline; a truncated, replaced or deleted file starts over from byte 0."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.bytes_read = 0  # total over the tail's life, for tests and budgets
        self.resets = 0
        self._start()

    def _start(self) -> None:
        self.offset = 0
        self._partial = b""
        self._identity: tuple[int, int] | None = None

    def lines(self) -> list[str]:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            if self._identity is not None:
                self._restart()
            return []
        identity = (st.st_dev, st.st_ino)
        if self._identity not in (None, identity) or st.st_size < self.offset:
            self._restart()
        self._identity = identity
        if st.st_size == self.offset:
            return []
        with self.path.open("rb") as f:
            f.seek(self.offset)
            data = f.read()
        self.offset += len(data)
        self.bytes_read += len(data)
        *complete, self._partial = (self._partial + data).split(b"\n")
        return [line.rstrip(b"\r").decode("utf-8", "replace") for line in complete]

    def _restart(self) -> None:
        self._start()
        self.resets += 1


class SessionTail(LineTail):
    """A live session log parsed incrementally with its harness's adapter."""

    def __init__(self, path: Path | str, harness: str):
        self.harness = harness
        super().__init__(path)

    def _start(self) -> None:
        super()._start()
        adapter = claude_code if self.harness == "claude_code" else codex
        self.parser = adapter.Parser(str(self.path))

    def read(self) -> list[Message | ToolCall | TurnEnd]:
        """New events in log order, with a TurnEnd wherever the agent closed its turn.
        Tool results update the ToolCall objects returned earlier (ended_at, exit_code)."""
        items: list[Message | ToolCall | TurnEnd] = []
        for line in self.lines():
            ended_before = self.parser.turn_ended_at
            items += self.parser.feed(line)
            if self.parser.turn_ended_at and self.parser.turn_ended_at != ended_before:
                items.append(TurnEnd(self.parser.turn_ended_at))
        return items
