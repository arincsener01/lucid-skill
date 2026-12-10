# Taken from receipts@a612b85:src/receipts/adapters/codex.py
"""Codex session adapter.

The only module that knows Codex's rollout fields; see docs/log-formats.md. Everything comes
from the structured `event_msg` / `item_completed` items. The `response_item` records hold the
same calls as JavaScript run through one `exec` tool, which is much harder to read.
"""

import json
import logging
from collections.abc import Iterable
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path

from lucid_skill import cost
from lucid_skill.cost import Usage
from lucid_skill.models import Message, NormalizedSession, ToolCall, ToolKind

log = logging.getLogger(__name__)

TAIL_CHARS = 4096
# Shells Codex wraps commands in; the command itself is the last argv element.
SHELL_FLAGS = {"-Command", "-c", "-lc"}


def is_rollout(path: Path) -> bool:
    """Codex rollouts start with a session_meta record; file names are not reliable."""
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    return json.loads(line).get("type") == "session_meta"
                except (ValueError, AttributeError):
                    return False
    return False


class Parser:
    """Reads a rollout one line at a time, so a live log can be fed as it grows."""

    def __init__(self, source: str = "<rollout>"):
        self.source = source
        self.events: list[Message | ToolCall] = []
        self.session_id = self.cwd = self.model = None
        self.usage: dict | None = None
        self.costs: dict[str, tuple[datetime, Usage]] = {}  # per token_count event
        self.turn_ended_at: datetime | None = None
        self.lineno = 0

    def feed(self, line: str) -> list[Message | ToolCall]:
        """Parse one line; return the events it added."""
        self.lineno += 1
        before = len(self.events)
        if not line.strip():
            return []
        try:
            self._record(json.loads(line))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            # The error's kind only: its text can quote the record (what the agent wrote).
            log.warning("%s:%d: skipped unreadable record (%s)", self.source, self.lineno,
                        type(e).__name__)  # fmt: skip
        return self.events[before:]

    def _record(self, rec: dict) -> None:
        kind, p = rec.get("type"), rec.get("payload") or {}
        if kind == "session_meta":
            self.session_id, self.cwd = p.get("session_id") or p.get("id"), p.get("cwd")
            return
        if kind == "response_item" and p.get("type") == "function_call":
            if p.get("name") == "update_plan":
                at = datetime.fromisoformat(rec["timestamp"])
                self.events.append(_plan_call(p, at))
            return
        if kind != "event_msg":
            return
        event = p.get("type")
        if event == "thread_settings_applied":
            self.model = (p.get("thread_settings") or {}).get("model") or self.model
        elif event == "token_count":
            self.usage = (p.get("info") or {}).get("total_token_usage") or self.usage
            if last := (p.get("info") or {}).get("last_token_usage"):
                at = datetime.fromisoformat(rec["timestamp"])
                self.costs[f"line{self.lineno}"] = (at, cost.codex(last))
        elif event == "task_complete":
            self.turn_ended_at = datetime.fromisoformat(rec["timestamp"])
        elif event in ("task_started", "item_completed"):
            self.turn_ended_at = None
        if event == "item_completed":
            if e := _event(p["item"], datetime.fromisoformat(rec["timestamp"])):
                self.events.append(e)

    def session(self, default_id: str) -> NormalizedSession:
        return NormalizedSession(
            agent="codex",
            session_id=self.session_id or default_id,
            cwd=self.cwd or "",
            model=self.model,
            events=self.events,
            usage=self.usage,
            turn_ended=self.turn_ended_at is not None,
            turn_ended_at=self.turn_ended_at,
        )


def parse(path: Path, lines: Iterable[str] | None = None) -> NormalizedSession:
    """Read a rollout (or the given lines of it, e.g. its tail)."""
    parser = Parser(str(path))
    with path.open(encoding="utf-8") if lines is None else nullcontext(lines) as f:
        for line in f:
            parser.feed(line)
    return parser.session(path.stem)


def _event(item: dict, at: datetime) -> Message | ToolCall | None:
    kind = item.get("type")
    if kind in ("UserMessage", "AgentMessage"):
        text = "\n".join(c.get("text", "") for c in item.get("content") or [])
        return Message(role="user" if kind == "UserMessage" else "assistant", at=at, text=text)
    if kind == "CommandExecution":
        d = item.get("duration") or {}
        started = at - timedelta(seconds=d.get("secs", 0), microseconds=d.get("nanos", 0) / 1000)
        return ToolCall(
            id=item["id"],
            kind=ToolKind.SHELL,
            started_at=started,
            ended_at=at,
            command=_command(item.get("command")),
            exit_code=item.get("exit_code"),
            is_error=item.get("status") == "failed",
            output_tail=(item.get("aggregated_output") or "")[-TAIL_CHARS:],
        )
    if kind == "FileChange":
        # apply_patch lands here, with the patched paths already parsed out of its headers.
        paths = list(item.get("changes") or {})
        return ToolCall(id=item["id"], kind=ToolKind.EDIT, started_at=at, ended_at=at, paths=paths)
    if kind == "Extension" and item.get("kind") == "web.search":
        action = item.get("action") or {}
        if action.get("type") == "search":
            query = action.get("query") or "; ".join(action.get("queries") or []) or None
            return ToolCall(
                id=item["id"], kind=ToolKind.WEB_SEARCH, started_at=at, ended_at=at, target=query
            )
        # Opening a result or searching inside a page: reading the web, not searching it.
        target = action.get("url") or action.get("pattern")
        return ToolCall(
            id=item["id"], kind=ToolKind.WEB_FETCH, started_at=at, ended_at=at, target=target
        )
    return None  # Reasoning and anything new


def _plan_call(p: dict, at: datetime) -> ToolCall:
    # shortcut: shape from Codex's rollout format (function_call "update_plan" with JSON
    # arguments {explanation, plan: [{step, status}]}); codex exec 0.163 has no such tool, so
    # no real rollout confirmed it yet. Check it against the first interactive rollout.
    args = json.loads(p.get("arguments") or "{}")
    return ToolCall(
        id=p.get("call_id") or p.get("id") or f"plan-{at.isoformat()}",
        kind=ToolKind.PLAN,
        started_at=at,
        ended_at=at,
        target=f"{len(args.get('plan') or [])} steps",
        args={"tool": "update_plan", **args},
    )


def _command(argv: list[str] | str | None) -> str | None:
    if isinstance(argv, str) or not argv:
        return argv or None
    if len(argv) >= 3 and argv[-2] in SHELL_FLAGS:
        return argv[-1]
    return " ".join(argv)
