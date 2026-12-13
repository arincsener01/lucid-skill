# Taken from receipts@a612b85:src/receipts/adapters/claude_code.py
"""Claude Code session adapter.

The only module that knows Claude Code's log fields; see docs/log-formats.md for what each
rule below is based on.
"""

import json
import logging
import re
from collections.abc import Iterable
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from luseit import cost
from luseit.cost import Usage
from luseit.models import Message, NormalizedSession, ToolCall, ToolKind

log = logging.getLogger(__name__)

SHELL_TOOLS = {"Bash", "PowerShell"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read", "Grep", "Glob"}
# TodoWrite in older versions; TaskCreate / TaskUpdate since 2.1 (docs/log-formats.md).
PLAN_TOOLS = {"TodoWrite", "TaskCreate", "TaskUpdate"}
SUBAGENT_TOOLS = {"Agent", "Task"}  # Task was renamed Agent
TAIL_CHARS = 4096
# Failed commands start their result with "Exit code N"; there is no structured exit code field.
EXIT_CODE = re.compile(r"\AExit code (-?\d+)\b")
# System records written once the agent has finished its turn.
TURN_END = {"turn_duration", "stop_hook_summary"}


def _text(content: str | list) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))


def _images(content) -> list[tuple[str, str]]:
    blocks = content if isinstance(content, list) else []
    sources = [
        b.get("source") or {} for b in blocks if isinstance(b, dict) and b.get("type") == "image"
    ]
    return [
        (s.get("media_type", ""), s["data"])
        for s in sources
        if s.get("type") == "base64" and s.get("data")
    ]


def _exit_code(rec: dict, block: dict) -> int | None:
    if m := EXIT_CODE.match(_text(block.get("content", ""))):
        return int(m.group(1))
    result = rec.get("toolUseResult")
    # Denied or interrupted commands did not finish, so their code is unknown.
    if rec.get("toolDenialKind") or (isinstance(result, dict) and result.get("interrupted")):
        return None
    # Success writes no code; is_error false is the only signal for exit 0.
    return 0 if block.get("is_error") is False else None


def _tool_call(block: dict, at: datetime) -> ToolCall:
    name, args = block.get("name"), block.get("input") or {}
    call = ToolCall(id=block["id"], kind=ToolKind.OTHER, started_at=at, ended_at=None)
    if name in SHELL_TOOLS:
        call.kind, call.command = ToolKind.SHELL, args.get("command")
    elif name in EDIT_TOOLS:
        call.kind = ToolKind.EDIT
        if path := args.get("file_path") or args.get("notebook_path"):
            call.paths = [path]
    elif name in READ_TOOLS:
        call.kind, call.target = ToolKind.READ, args.get("pattern")
        if path := args.get("file_path") or args.get("path"):
            call.paths = [path]
    elif name in PLAN_TOOLS:
        call.kind, call.target = ToolKind.PLAN, _plan_target(name, args)
        call.args = {"tool": name, **args}
    elif name == "WebFetch":
        call.kind, call.target = ToolKind.WEB_FETCH, args.get("url")
    elif name == "WebSearch":
        call.kind, call.target = ToolKind.WEB_SEARCH, args.get("query")
    elif name in SUBAGENT_TOOLS:
        call.kind, call.target = ToolKind.SUBAGENT, args.get("description")
    call.tool = str(name or "")
    call.slow = name in ("WebFetch", "WebSearch") or str(name).startswith("mcp__")
    return call


def _plan_target(name: str, args: dict) -> str | None:
    if name == "TaskUpdate":
        return f"#{args.get('taskId')} {args.get('status') or 'updated'}"
    if name == "TodoWrite":
        return f"{len(args.get('todos') or [])} items"
    return args.get("subject")


class Parser:
    """Reads a session one line at a time, so a live log can be fed as it grows.
    Tool calls with no result keep ended_at=None until their result line arrives."""

    def __init__(self, source: str = "<session>"):
        self.source = source
        self.events: list[Message | ToolCall] = []
        self.pending: dict[str, ToolCall] = {}
        self.usage_by_msg: dict[str, dict] = {}
        self.costs: dict[str, tuple[datetime, Usage]] = {}  # message id -> (when, its usage)
        self.session_id = self.cwd = self.model = None
        self.turn_ended_at: datetime | None = None
        self.lineno = 0

    def feed(self, line: str) -> list[Message | ToolCall]:
        """Parse one line; return the events it added (results update earlier calls)."""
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
        kind = rec.get("type")
        if kind == "system" and rec.get("subtype") in TURN_END:
            self.turn_ended_at = datetime.fromisoformat(rec["timestamp"])
        if kind not in ("user", "assistant"):
            return
        # Sub-agents write their own transcript under <session>/subagents/; any sidechain
        # record left in the main log is not part of the main conversation.
        if rec.get("isSidechain"):
            return
        self.turn_ended_at = None
        self.session_id = self.session_id or rec.get("sessionId")
        self.cwd = self.cwd or rec.get("cwd")
        at = datetime.fromisoformat(rec["timestamp"])
        msg = rec["message"]
        content = msg.get("content")

        if kind == "assistant":
            self.model = msg.get("model") or self.model
            if msg.get("id") and msg.get("usage"):
                self.usage_by_msg[msg["id"]] = msg["usage"]  # repeated per block (one id)
                self.costs[msg["id"]] = (at, cost.claude(msg["usage"], msg.get("model")))
            # A reply's records are written together once it is whole, each with its stop reason.
            goes_on = msg.get("stop_reason") == "tool_use"
            for block in content or []:
                if block.get("type") == "text":
                    self.events.append(
                        Message(role="assistant", at=at, text=block["text"], goes_on=goes_on)
                    )
                elif block.get("type") == "tool_use":
                    call = _tool_call(block, at)
                    self.pending[call.id] = call
                    self.events.append(call)
            return

        if rec.get("isMeta"):
            return  # injected by Claude Code (command caveats, reminders), not typed by the user
        if isinstance(content, str):
            self.events.append(Message(role="user", at=at, text=content))
            return
        for block in content or []:
            if block.get("type") == "text":
                self.events.append(Message(role="user", at=at, text=block["text"]))
            elif block.get("type") == "tool_result":
                call = self.pending.pop(block.get("tool_use_id"), None)
                if call is None:
                    log.warning("%s:%d: tool_result with no tool_use", self.source, self.lineno)
                    continue
                call.ended_at = at
                call.is_error = block.get("is_error")
                call.output_tail = _text(block.get("content", ""))[-TAIL_CHARS:]
                call.images = _images(block.get("content"))
                if call.kind is ToolKind.SHELL:
                    call.exit_code = _exit_code(rec, block)

    def session(self, default_id: str) -> NormalizedSession:
        return NormalizedSession(
            agent="claude_code",
            session_id=self.session_id or default_id,
            cwd=self.cwd or "",
            model=self.model,
            events=self.events,
            usage=_sum_usage(self.usage_by_msg.values()) if self.usage_by_msg else None,
            turn_ended=self.turn_ended_at is not None,
            turn_ended_at=self.turn_ended_at,
        )


def parse(path: Path, lines: Iterable[str] | None = None) -> NormalizedSession:
    """Read a session JSONL (or the given lines of it, e.g. its tail)."""
    parser = Parser(str(path))
    with path.open(encoding="utf-8") if lines is None else nullcontext(lines) as f:
        for line in f:
            parser.feed(line)
    return parser.session(path.stem)


def _sum_usage(usages) -> dict:
    total: dict[str, int] = {}
    for u in usages:
        for k, v in u.items():
            if isinstance(v, int):
                total[k] = total.get(k, 0) + v
    return total
