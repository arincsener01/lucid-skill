"""Facts from a run's events, its file changes and its plan. Deterministic: the same log and
the same git state give byte-identical facts.json.

Incremental: FactBuilder.add() takes events as they arrive and returns the facts they made
(facts_since() for [11]). A tool call is turned into facts once its result is in, and facts
keep event order, so a call still running holds back the ones after it. Events before
tracked_from make no facts; the prompt always does.
"""

import json
import re
from datetime import datetime

from luseit.facts.irreversible import irreversible, reversibility
from luseit.facts.models import (
    AgentRef,
    Fact,
    FactKind,
    FactsDoc,
    FileSummary,
    PlanFacts,
    Ref,
    RefType,
    RunRef,
)
from luseit.git.classify import ChangeMix, Counts, classify
from luseit.git.diff import FileChange, relative
from luseit.models import Message, ToolCall, ToolKind
from luseit.plan import keywords as kw
from luseit.plan.check import check, check_step
from luseit.plan.extract import Plan, StepStatus, extract
from luseit.runs.bus import Run, RunState
from luseit.runs.segment import event_time

MESSAGE_CHARS = 500
COUNTS = re.compile(r"(\d+) (passed|failed)")
# node --test writes its counts one to a line ("ℹ pass 4" with its own reporter, "# fail 1" in
# TAP), and "✖ failing tests:" above the failures, which a `| tail` may leave alone.
NODE_COUNTS = re.compile(r"^[ℹ#] (pass|fail) (\d+)\s*$", re.MULTILINE)
NODE_FAILED = re.compile(r"^✖ failing tests:", re.MULTILINE)
# unittest: "Ran 10 tests in 1.2s", a blank line, then "OK" or "FAILED (failures=1, errors=2)"
UNITTEST = re.compile(r"^Ran (\d+) tests? in .*\s+^(OK|FAILED)\b(.*)$", re.MULTILINE)
# shortcut: Claude Code's wording for a call the permission system stopped; a Codex denial
# is not recognised yet.
DENIED = re.compile(r"requires approval|doesn't want to proceed|user-rejected", re.IGNORECASE)


class FactBuilder:
    def __init__(
        self,
        run: Run,
        harness: str,
        root: str | None = None,
        changes: list[FileChange] | None = None,
    ):
        self.run, self.harness, self.root = run, harness, root
        self.changes = changes or []
        self.facts: list[Fact] = []
        self.events: list[Message | ToolCall] = []  # tracked events, for the plan
        self._queue: list[Message | ToolCall] = []
        self._plan_seen = Plan().model_dump_json()
        self._done: set[str] = set()
        self._fact(
            FactKind.PROMPT, f"Prompt: {_line(run.prompt)}", [], run.started_at, text=run.prompt
        )

    @property
    def version(self) -> int:
        return len(self.facts)

    @property
    def waiting(self) -> list[Message | ToolCall]:
        """Events held back until a call before them finishes (that call first)."""
        return list(self._queue)

    def facts_since(self, version: int) -> list[Fact]:
        return self.facts[version:]

    def add(self, event: Message | ToolCall) -> list[Fact]:
        start = self.version
        tracked_from = self.run.tracked_from
        if event_time(event) >= (tracked_from or event_time(event)):
            if not (isinstance(event, Message) and event.role == "user"):
                self._queue.append(event)
        while self._queue and _finished(self._queue[0]):
            self._take(self._queue.pop(0))
        return self.facts_since(start)

    def finish(self) -> list[Fact]:
        """End of input: calls with no result, and the agent's last message."""
        start = self.version
        open_calls = [e for e in self._queue if isinstance(e, ToolCall)]
        for e in self._queue:
            if (
                isinstance(e, ToolCall)
                and e is open_calls[-1]
                and self.run.state is RunState.ACTIVE
            ):
                self._approval(e, pending=True)  # the run waits on it: a permission prompt
            else:
                self._take(e)
        self._queue = []
        last = next((e for e in reversed(self.events) if isinstance(e, Message)), None)
        if last is not None:
            self._fact(
                FactKind.AGENT_MESSAGE,
                "Last message from the agent",
                [],
                last.at,
                text=last.text[:MESSAGE_CHARS],
            )
        return self.facts_since(start)

    def _take(self, e: Message | ToolCall) -> None:
        self.events.append(e)
        if isinstance(e, ToolCall):
            self._call(e)
        if isinstance(e, Message) or (isinstance(e, ToolCall) and e.kind is not ToolKind.OTHER):
            self._plan()

    def _call(self, c: ToolCall) -> None:
        ref = Ref(type=RefType.TOOL_CALL, id=c.id)
        self._kind(c, ref)
        source = ", ".join(self._rel(p) for p in c.paths) or c.tool or "a tool"
        for i, (media, data) in enumerate(c.images):
            self._fact(
                FactKind.SCREENSHOT,
                f"Saw a picture from {source}",
                [Ref(type=RefType.TOOL_CALL, id=c.id, detail=str(i))],
                c.ended_at or c.started_at,
                media_type=media,
                kb=len(data) * 3 // 4 // 1024,
                source=source,
            )

    def _kind(self, c: ToolCall, ref: Ref) -> None:
        if c.kind is ToolKind.EDIT:
            paths = [self._rel(p) for p in c.paths]
            refs = [ref] + [Ref(type=RefType.FILE, id=p) for p in paths]
            refs += [Ref(type=RefType.HUNK, id=h, detail=p) for p in paths for h in self._hunks(p)]
            failed = " (failed)" if c.is_error else ""
            self._fact(
                FactKind.EDIT,
                f"Edited {', '.join(paths)}{self._counts(paths)}{failed}",
                refs,
                c.started_at,
                failed=bool(c.is_error),
            )
        elif c.kind in (ToolKind.SHELL, ToolKind.APPROVAL):
            if c.kind is ToolKind.APPROVAL or (c.is_error and DENIED.search(c.output_tail)):
                self._approval(c, pending=False)
                return
            self._command(c, ref)
        elif c.kind is ToolKind.READ:
            paths = [self._rel(p) for p in c.paths]
            summary = f"Read {', '.join(paths)}" if paths else f"Looked for {c.target or 'files'}"
            self._fact(FactKind.READ, summary, [ref], c.started_at, paths=paths, pattern=c.target)
        elif c.kind is ToolKind.WEB_FETCH:
            # Codex also reports searching inside a page; its target is then the pattern.
            target = c.target or ""
            is_url = target.startswith("http")
            refs = [ref] + ([Ref(type=RefType.URL, id=target)] if is_url else [])
            summary = (
                f"Fetched {target}"
                if is_url
                else f"Looked in a page for `{_line(target)}`"
                if target
                else "Opened a web page"
            )
            self._fact(
                FactKind.WEB_FETCH, summary, refs, c.started_at, url=target if is_url else None
            )
        elif c.kind is ToolKind.WEB_SEARCH:
            q = c.target or ""
            self._fact(
                FactKind.WEB_SEARCH, f"Searched the web: {_line(q)}", [ref], c.started_at, query=q
            )
        elif c.kind is ToolKind.SUBAGENT:
            task = c.target or ""
            self._fact(
                FactKind.SUBAGENT,
                f"Started a sub-agent: {_line(task)}",
                [ref],
                c.started_at,
                task=task,
            )

    def _command(self, c: ToolCall, ref: Ref) -> None:
        cmd = c.command or ""
        executable_text = kw.command_text(cmd)
        status = "unknown" if c.exit_code is None else "passed" if c.exit_code == 0 else "failed"
        if kw.TEST_COMMAND.search(executable_text):
            # The last summary line only: one command may run the tests more than once
            # (a check that breaks the code on purpose, then the real run).
            summaries = [line for line in c.output_tail.splitlines() if COUNTS.search(line)]
            counts = {m[2]: int(m[1]) for m in COUNTS.finditer(summaries[-1] if summaries else "")}
            for m in NODE_COUNTS.finditer(c.output_tail):  # the last of each wins
                counts[m[1] + "ed"] = int(m[2])
            for ran, verdict, rest in UNITTEST.findall(c.output_tail):  # the last wins here too
                odd = {k: int(n) for k, n in re.findall(r"(\w+)=(\d+)", rest)}
                counts = {"passed": max(0, int(ran) - sum(odd.values()))}
                if verdict == "FAILED":
                    counts["failed"] = odd.get("failures", 0) + odd.get("errors", 0) or 1
            if NODE_FAILED.search(c.output_tail):
                # shortcut: at least one; the count may be cut off by a `| tail`
                counts["failed"] = counts.get("failed") or 1
            tally = ", ".join(f"{counts[k]} {k}" for k in ("passed", "failed") if k in counts)
            if counts.get("failed"):  # the output says so, whatever the exit code: `| tail` is 0
                status = "failed"
            elif status == "unknown" and counts.get("passed"):
                status = "passed"
            self._fact(
                FactKind.TEST_RUN,
                f"Ran tests `{_line(cmd)}`: {status}" + (f" ({tally})" if tally else ""),
                [ref],
                c.started_at,
                command=cmd,
                exit_code=c.exit_code,
                status=status,
                **counts,
            )
        elif kw.BUILD_COMMAND.search(executable_text):
            self._fact(
                FactKind.BUILD_RUN,
                f"Ran build `{_line(cmd)}`: {status}",
                [ref],
                c.started_at,
                command=cmd,
                exit_code=c.exit_code,
                status=status,
            )
        else:
            code = "no exit code" if c.exit_code is None else f"exit {c.exit_code}"
            self._fact(
                FactKind.COMMAND,
                f"Ran `{_line(cmd)}` ({code})",
                [ref],
                c.started_at,
                command=cmd,
                exit_code=c.exit_code,
            )
        self._irreversible(c, pending=False)

    def _approval(self, c: ToolCall, pending: bool) -> None:
        cmd = c.command or c.target or ", ".join(c.paths)
        self._fact(
            FactKind.APPROVAL_REQUEST,
            f"{'Waiting for approval of' if pending else 'Approval denied for'} `{_line(cmd)}`",
            [Ref(type=RefType.TOOL_CALL, id=c.id)],
            c.started_at,
            command=cmd,
            pending=pending,
        )
        self._irreversible(c, pending)

    def _irreversible(self, c: ToolCall, pending: bool) -> None:
        hit = irreversible(c.command or "", self.root, self.root)
        if hit:
            self._fact(
                FactKind.IRREVERSIBLE_ACTION,
                f"Irreversible ({hit.rule}): `{_line(c.command or '')}`",
                [Ref(type=RefType.TOOL_CALL, id=c.id)],
                c.started_at,
                rule=hit.rule,
                detail=hit.detail,
                pending=pending,
            )

    def _plan(self) -> None:
        plan = extract(self.events)
        dumped = plan.model_dump_json()
        if dumped == self._plan_seen:
            return
        self._plan_seen = dumped
        at = plan.updated_at
        done = [s for s in plan.steps if s.status is StepStatus.COMPLETED]
        self._fact(
            FactKind.PLAN_UPDATE,
            f"Plan updated: {len(plan.steps)} steps, {len(done)} done, "
            f"{sum(s.status is StepStatus.IN_PROGRESS for s in plan.steps)} in progress",
            [Ref(type=RefType.PLAN_STEP, id=s.step_id) for s in plan.steps],
            at,
            source=plan.source,
            steps=[{"id": s.step_id, "text": s.text, "status": s.status.value} for s in plan.steps],
        )
        for s in done:
            if s.step_id in self._done:
                continue
            self._done.add(s.step_id)
            result = check_step(s, self.events, reversibility)
            self._fact(
                FactKind.PLAN_STEP_DONE,
                f"Step {s.step_id} marked done: {_line(s.text)}",
                [Ref(type=RefType.PLAN_STEP, id=s.step_id)]
                + [Ref(type=RefType.FILE, id=self._rel(f)) for f in result.files],
                s.completed_at,
                evidence=result.evidence,
                notes=result.notes,
                reversibility=result.reversibility,
            )

    def _fact(self, kind: FactKind, summary: str, refs: list[Ref], ts: datetime, **data) -> None:
        data = json.loads(json.dumps(data, default=str))  # plain JSON values only
        self.facts.append(
            Fact(id=f"f{self.version + 1}", kind=kind, summary=summary, refs=refs, ts=ts, data=data)
        )

    def _rel(self, path: str) -> str:
        return (relative(self.root, path) if self.root else None) or path.replace("\\", "/")

    def _hunks(self, path: str) -> list[str]:
        # shortcut: refs every hunk of the file as git shows it when the fact is made, not the
        # ones this one edit wrote; matching an edit to its hunks needs the edit's text.
        return [h.hunk_id for c in self.changes if c.path == path for h in c.hunks]

    def _counts(self, paths: list[str]) -> str:
        changes = [c for c in self.changes if c.path in paths]
        if len(paths) != 1 or not changes:
            return ""
        return f" (+{changes[0].added} −{changes[0].removed})"  # the file's total so far


def build(
    run: Run,
    harness: str,
    events: list[Message | ToolCall],
    root: str | None = None,
    changes: list[FileChange] | None = None,
    notes: list[str] | None = None,
) -> FactsDoc:
    builder = FactBuilder(run, harness, root, changes)
    for e in events:
        builder.add(e)
    builder.finish()
    return doc(builder, notes or [])


def doc(builder: FactBuilder, notes: list[str]) -> FactsDoc:
    run, changes = builder.run, builder.changes
    mix = classify(changes) if changes else ChangeMix(total=Counts(), files={}, moved=[], kinds={})
    plan = extract(builder.events)
    return FactsDoc(
        run=RunRef(
            run_id=run.run_id,
            started_at=run.started_at,
            ended_at=run.ended_at,
            end_reason=run.end_reason,
            state=run.state.value,
        ),
        agent=AgentRef(id=run.agent_id, harness=builder.harness),
        prompt=run.prompt,
        tracked_from=run.tracked_from,
        tracked_mid_run=bool(run.tracked_from and run.tracked_from > run.started_at),
        facts=builder.facts,
        files=[
            FileSummary(
                path=c.path,
                old_path=c.old_path,
                status=c.status,
                added=c.added,
                removed=c.removed,
                binary=c.binary,
                hunks=[h.hunk_id for h in c.hunks],
                touched_by=c.touched_by,
                external=c.external,
                shared_with=c.shared_with,
                mix=mix.files.get(c.path, Counts()),
            )
            for c in sorted(changes, key=lambda c: c.path)
        ],
        mix=mix.total,
        moved=mix.moved,
        plan=None
        if plan.source == "none"
        else PlanFacts(plan=plan, checks=check(plan, builder.events, reversibility)),
        notes=notes,
    )


def to_json(facts: FactsDoc) -> str:
    """Sorted keys, fixed indent: byte-identical for identical input."""
    return (
        json.dumps(facts.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, indent=2)
        + "\n"
    )


def _finished(e: Message | ToolCall) -> bool:
    return isinstance(e, Message) or e.ended_at is not None


def _line(text: str, width: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"
