"""Explanations made when the user opens a box or a file, then cached.

explain_node: what a box changes in the product, and one line per file.
explain_file: one note per diff hunk. Only hunks that may change behavior (and a new file, as a
whole) go to the model; moved and test hunks get notes built from the facts. A note's why_ref
must point at the prompt, a tool call or a fetched source; without one, the why stays empty.

Cached in SQLite by (run, node or path, facts hash): new facts make a new hash, so a stale
explanation is never shown.
"""

import asyncio
import hashlib
import json
import re
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from luseit.git.classify import KINDS, classify
from luseit.git.diff import FileChange, Hunk
from luseit.git.moves import find_moves
from luseit.narrator.guard import Narrator
from luseit.notify.events import state_dir
from luseit.plan.keywords import TEST_PATH
from luseit.render.spec import ImpactLine, Node, TreeNode
from luseit.render.validate import MAX_IMPACT, Dropped, Evidence, _items, _refs_problem

PROMPTS = Path(__file__).parent / "prompts"
MAX_HUNKS = 12  # behavior hunks explained per file; the rest point at the raw diff
HUNK_LINES = 80  # lines of one hunk sent to the model
# Facts a why may point at: the prompt and the agent's own calls, not its claims or plan.
WHY_KINDS = {
    "prompt", "edit", "command", "test_run", "build_run", "web_fetch", "web_search", "read",
    "subagent", "approval_request", "irreversible_action",
}  # fmt: skip
DEFINITION = re.compile(r"\b(?:def|function|func|fn)\s+([A-Za-z_]\w*)")
TEST_NAME = re.compile(
    r"\b(?:def|function|func)\s+(test\w*)|\b(?:it|test)\(\s*['\"`]([^'\"`]+)", re.IGNORECASE
)

Kind = Literal["behavior", "moved", "test", "added"]


class FileGist(BaseModel):
    path: str
    gist: str
    kind: str  # the file's main kind of change (ChangeMix), not the model's word


class NodeExplanation(BaseModel):
    summary: str  # empty when the model's summary was not backed by facts
    impact: list[ImpactLine] = []
    files: list[FileGist] = []
    refs: list[str] = []
    dropped: list[Dropped] = []


class HunkNote(BaseModel):
    hunk_ids: list[str]
    kind: Kind
    note: str
    why_ref: str | None = None  # a fact id: the prompt, a tool call or a source


class FileExplanation(BaseModel):
    path: str
    notes: list[HunkNote]
    dropped: list[Dropped] = []


# What the model returns.
class _NodeReply(BaseModel):
    summary: str
    refs: list[str]
    impact: list[ImpactLine] = []
    files: list[dict] = []  # {path, gist}


class _Note(BaseModel):
    hunk_ids: list[str]
    note: str
    why_ref: str | None = None


class _FileReply(BaseModel):
    notes: list[_Note]


@dataclass
class RunData:
    """One run as explain needs it: facts.json as a dict, its file changes, the repo."""

    facts: dict
    changes: list[FileChange]
    root: Path | None = None
    tests: dict[str, str] | None = None  # test file -> text; read from root when None
    language: str = "auto"  # what the explanations are written in: the run's language

    @property
    def run_id(self) -> str:
        return self.facts["run"]["run_id"]

    def test_sources(self) -> dict[str, str]:
        if self.tests is None:
            self.tests = _read_tests(self.root) if self.root else {}
        return self.tests


class Explainer:
    def __init__(self, narrator: Narrator, cache: "ExplainCache | None" = None):
        self.narrator, self.cache = narrator, cache
        self._running: dict[tuple[str, str, str], asyncio.Task] = {}  # calls in flight

    async def explain_node(self, run: RunData, node: Node | TreeNode) -> NodeExplanation:
        key = f"node:{getattr(node, 'id', None) or node.title}"
        return await self._cached(run, key, NodeExplanation, lambda: self._node(run, node))

    async def explain_file(self, run: RunData, path: str) -> FileExplanation:
        return await self._cached(
            run, f"file:{path}", FileExplanation, lambda: self._file(run, path)
        )

    async def _cached(self, run: RunData, target: str, model, make: Callable):
        digest = facts_hash(run.facts)
        if run.language != "auto":  # the same box in another language is another text
            digest += f":{run.language}"
        if self.cache and (hit := self.cache.get(run.run_id, target, digest)):
            return model.model_validate_json(hit)
        key = (run.run_id, target, digest)
        task = self._running.get(key)
        if task is None:  # one call per explanation, however often the box is opened
            task = self._running[key] = asyncio.ensure_future(self._make(key, make))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # seen if unawaited
        # Leaving the screen cancels its worker, not the call: it finishes and is cached, and
        # opening the box again waits on it. Untracking the run still cancels it (Narrator).
        return await asyncio.shield(task)

    async def _make(self, key: tuple[str, str, str], make: Callable):
        try:
            result = await make()
            if self.cache:
                self.cache.put(*key, result.model_dump_json())
            return result
        finally:
            self._running.pop(key, None)

    async def _node(self, run: RunData, node: Node | TreeNode) -> NodeExplanation:
        files = _node_files(node)
        ev, dropped = Evidence(run.facts), []

        def drop(path: str, reason: str) -> None:
            dropped.append(Dropped(path=path, reason=reason))

        mix = classify(run.changes)
        shown = [c for c in run.changes if c.path in files or c.old_path in files]
        facts = [
            f
            for f in run.facts["facts"]
            if f["id"] in node.refs
            or f["kind"] in ("prompt", "test_run")
            or any(r["type"] == "file" and r["id"] in files for r in f["refs"])
        ]
        user = json.dumps(
            {
                "prompt": run.facts["prompt"],
                "language": run.language,
                "box": {"title": node.title, "refs": node.refs, "files": sorted(files)},
                "facts": [_fact(f) for f in facts],
                "files": [
                    {
                        "path": c.path,
                        "status": c.status,
                        "mix": mix.files[c.path].model_dump(),
                        "changes": [_hunk_text(h) for h in _behavior(c, mix.kinds)][:MAX_HUNKS],
                    }
                    for c in shown
                ],
            },
            ensure_ascii=False,
        )
        reply = await self.narrator.complete(
            run.run_id, _prompt("explain_node"), user, _NodeReply, "strong"
        )
        summary = reply.summary
        if problem := _refs_problem(reply.refs, ev):
            drop("summary", problem)
            summary = ""
        impact = _items(
            [i.model_dump() for i in reply.impact], ImpactLine, "impact", MAX_IMPACT, ev, drop
        )
        gists = []
        for i, g in enumerate(reply.files):
            path = g.get("path")
            change = next((c for c in shown if c.path == path), None)
            if change is None:
                drop(f"files[{i}]", f"file {path} is not in this box")
                continue
            counts = mix.files[change.path]
            kind = max(KINDS, key=lambda k: getattr(counts, k))
            gists.append(FileGist(path=change.path, gist=str(g.get("gist", "")), kind=kind))
        return NodeExplanation(
            summary=summary,
            impact=impact,
            files=gists,
            refs=[] if not summary else reply.refs,
            dropped=dropped,
        )

    async def _file(self, run: RunData, path: str) -> FileExplanation:
        change = next((c for c in run.changes if path in (c.path, c.old_path)), None)
        if change is None:
            return FileExplanation(path=path, notes=[])
        mix = classify(run.changes)
        blocks, moved, edited = find_moves(run.changes)
        in_blocks = moved | edited
        is_test_file = bool(TEST_PATH.search(change.path))
        notes: list[HunkNote] = []
        ask: list[Hunk] = []  # behavior hunks for the model
        added: list[Hunk] = []  # a new file: one note for all of it
        for h in change.hunks:
            kinds = {k for k in mix.kinds.get(h.hunk_id, []) if k}
            lines = [(h.hunk_id, i) for i, (op, _) in enumerate(h.lines) if op != " "]
            if is_test_file:
                notes.append(_test_note(h, run.facts))
                continue
            if "moved" in kinds:  # also when the hunk has other changes besides
                notes.append(_moved_note(h, change, blocks, sum(ln in edited for ln in lines)))
                if all(ln in in_blocks or not h.lines[ln[1]][1].strip() for ln in lines):
                    continue
            if "behavior" in kinds:
                ask.append(h)
            elif kinds:
                added.append(h)
        dropped: list[Dropped] = []
        if ask[MAX_HUNKS:]:
            rest = ask[MAX_HUNKS:]
            notes.append(
                HunkNote(
                    hunk_ids=[h.hunk_id for h in rest],
                    kind="behavior",
                    note=f"{len(rest)} more changes — show raw diff",
                )
            )
        if ask[:MAX_HUNKS] or added:
            notes += await self._model_notes(run, change, ask[:MAX_HUNKS], added, mix, dropped)
        if ask and not mix.total.test:  # a run that changed tests is left to them
            notes += _missing_tests(ask, run.test_sources())
        order = {h.hunk_id: i for i, h in enumerate(change.hunks)}
        notes.sort(key=lambda n: min((order.get(i, 1 << 30) for i in n.hunk_ids), default=0))
        return FileExplanation(path=change.path, notes=notes, dropped=dropped)

    async def _model_notes(self, run, change, ask, added, mix, dropped) -> list[HunkNote]:
        user = json.dumps(
            {
                "prompt": run.facts["prompt"],
                "language": run.language,
                "file": change.path,
                "status": change.status,
                "facts": [_fact(f) for f in run.facts["facts"]],
                "hunks": [_hunk_text(h) for h in ask],
                "new_file": [_hunk_text(h) for h in added] or None,
            },
            ensure_ascii=False,
        )
        reply = await self.narrator.complete(
            run.run_id, _prompt("explain_file"), user, _FileReply, "strong"
        )
        kinds = {h.hunk_id: "behavior" for h in ask} | {h.hunk_id: "added" for h in added}
        why_ok = {f["id"] for f in run.facts["facts"] if f["kind"] in WHY_KINDS}
        notes = []
        for i, n in enumerate(reply.notes):
            ids = [h for h in n.hunk_ids if h in kinds]
            if not ids:
                dropped.append(Dropped(path=f"notes[{i}]", reason="no hunk of this file"))
                continue
            why = n.why_ref
            if why is not None and why not in why_ok:
                dropped.append(
                    Dropped(
                        path=f"notes[{i}].why_ref",
                        reason=f"{why} is not the prompt, a tool call or a source",
                    )
                )
                why = None
            kind = "behavior" if any(kinds[h] == "behavior" for h in ids) else "added"
            notes.append(HunkNote(hunk_ids=ids, kind=kind, note=n.note, why_ref=why))
        return notes


def _moved_note(h: Hunk, change: FileChange, blocks, edited: int) -> HunkNote:
    new = (h.new_start, h.new_start + max(h.new_len, 1) - 1)
    old = (h.old_start, h.old_start + max(h.old_len, 1) - 1)
    paths = {change.path, change.old_path}
    into = [b for b in blocks if b.to_path in paths and _overlap(b.to_range, new)]
    out = [b for b in blocks if b.from_path in paths and _overlap(b.from_range, old)]
    if into:
        where = ", ".join(sorted({b.from_path for b in into}))
        text = f"Moved from {where}" + (
            f" with {edited} edited line{'s' * (edited != 1)}" if edited else ", identical"
        )
    else:
        text = f"Moved to {', '.join(sorted({b.to_path for b in out})) or 'another place'}"
    return HunkNote(hunk_ids=[h.hunk_id], kind="moved", note=text)


def _test_note(h: Hunk, facts: dict) -> HunkNote:
    names = []
    for op, text in h.lines:
        if op == "+" and (m := TEST_NAME.search(text)):
            names.append(m[1] or m[2])
    runs = [f for f in facts["facts"] if f["kind"] == "test_run"]
    last = runs[-1] if runs else None
    result = f"last test run: {last['summary'].rsplit(': ', 1)[-1]}" if last else "no test run yet"
    head = f"Tests {', '.join(names)}" if names else "Test changes"
    return HunkNote(
        hunk_ids=[h.hunk_id],
        kind="test",
        note=f"{head}; {result}",
        why_ref=last["id"] if last else None,
    )


def _missing_tests(hunks: list[Hunk], tests: dict[str, str]) -> list[HunkNote]:
    """A behavior hunk in a function no test file names: say so (v1: a plain name search)."""
    notes = []
    for h in hunks:
        name = function_name(h)
        if name and not any(re.search(rf"\b{re.escape(name)}\b", t) for t in tests.values()):
            notes.append(
                HunkNote(hunk_ids=[h.hunk_id], kind="test", note=f"No test covers {name} yet")
            )
    return notes


def function_name(h: Hunk) -> str | None:
    """The function a hunk changes: one it defines, else the nearest one above its first
    change (in the context lines, then in git's header)."""
    for op, text in h.lines:
        if op != " " and (m := DEFINITION.search(text)):
            return m[1]
    name = m[1] if (m := DEFINITION.search(h.header)) else None
    for op, text in h.lines:
        if op != " ":
            break
        if m := DEFINITION.search(text):
            name = m[1]
    return name


def _behavior(c: FileChange, kinds: dict) -> list[Hunk]:
    return [h for h in c.hunks if "behavior" in kinds.get(h.hunk_id, [])]


def _hunk_text(h: Hunk) -> dict:
    lines = [f"{op}{text}" for op, text in h.lines][:HUNK_LINES]
    return {"hunk_id": h.hunk_id, "header": h.header, "lines": lines}


def _fact(f: dict) -> dict:
    return {k: f[k] for k in ("id", "kind", "summary") if k in f}


def _node_files(node: Node | TreeNode) -> set[str]:
    files = set(node.files)
    for child in getattr(node, "children", []):
        files |= _node_files(child)
    return files


def _overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def _read_tests(root: Path) -> dict[str, str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout
    tests = {}
    for path in out.splitlines():
        if TEST_PATH.search(path):
            try:
                tests[path] = (root / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
    return tests


def facts_hash(facts: dict) -> str:
    return hashlib.sha1(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()[:16]


class ExplainCache:
    def __init__(self, path: Path | None = None):
        path = path or state_dir() / "luseit.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS explanations (run_id TEXT, target TEXT, facts_hash TEXT, "
            "json TEXT, created_at TEXT, PRIMARY KEY (run_id, target, facts_hash))"
        )

    def get(self, run_id: str, target: str, digest: str) -> str | None:
        row = self.db.execute(
            "SELECT json FROM explanations WHERE run_id = ? AND target = ? AND facts_hash = ?",
            (run_id, target, digest),
        ).fetchone()
        return row[0] if row else None

    def put(self, run_id: str, target: str, digest: str, text: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO explanations VALUES (?, ?, ?, ?, ?)",
                (run_id, target, digest, text, datetime.now(UTC).isoformat()),
            )
