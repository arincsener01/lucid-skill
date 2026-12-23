"""A finished run, from its session log to one HTML file, with no server and no model call.

`facts` picks the run and the commit its changes are measured from, and writes what the agent
reads to write its spec. `report` rebuilds the same facts (same log, run, base and cut-off time),
validates the agent's spec against them and writes the page. Started from luseit's cli._run_facts.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from luseit.adapters import codex
from luseit.cost import Usage
from luseit.facts.extract import build
from luseit.facts.models import FactsDoc
from luseit.git.baseline import EMPTY_TREE, Baseline, GitError, edited_repo, git, repo_root
from luseit.git.diff import NOT_A_REPO, FileChange, attribute, diff
from luseit.i18n import code
from luseit.models import ToolKind
from luseit.narrate import facts_input, with_fact_flags
from luseit.privacy import redact
from luseit.render.validate import Dropped, validate
from luseit.runs.bus import Run
from luseit.runs.segment import event_time
from luseit.runs.watch import RunWatcher, collect
from luseit.web.page import build as build_page
from luseit.web.page import cost_line, evidence_history, row

MAX_DIFF_LINES = 400  # per file, as luseit's server sent it
# The prompt that only calls the skill: Claude Code's slash command block, or "/x" or "$x"
# typed alone (Codex). Its run is the report's own, so the run before it is reported.
SKILL_CALL = re.compile(
    r"^\s*(?:<command-message>[^<]*</command-message>\s*)?"
    r"(?:<command-name>[/$]?(?:[\w.-]+:)?luseit</command-name>|[/$](?:[\w.-]+:)?luseit\b)"
)


@dataclass
class Picked:
    """One run and what its facts are built from: enough to build the same facts again."""

    log: Path
    harness: str
    run: Run
    events: list
    root: Path | None
    base: str | None  # the commit (or tree) its changes are measured from
    until: datetime | None  # events after this are left out: the report's own steps
    changes: list[FileChange] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # The report's own model calls so far (the run asking for it, when that is a later one)
    # and the model: the page says what luseit itself cost.
    spent: tuple[str, Usage] | None = None


def pick_run(runs: list[Run], run_id: str | None = None) -> Run:
    """`run_id` if given ("previous": the one before the last); else the last run, unless its
    prompt only calls this skill: then the one before it ("do X, then report" is one run, and
    the last). A report asked in plain words ("raporla") cannot be told from work by its prompt:
    the agent knows, and passes "previous"."""
    if run_id == "previous":
        if len(runs) < 2:
            raise LookupError("no run before this one")
        return runs[-2]
    if run_id and run_id.isdigit():  # its number in `luseit runs`, from 1
        if not 1 <= int(run_id) <= len(runs):
            raise LookupError(f"no run {run_id}: the log has {len(runs)}")
        return runs[int(run_id) - 1]
    if run_id:
        found = next((r for r in runs if r.run_id == run_id), None)
        if found is None:
            raise LookupError(f"no run {run_id!r}; runs: {[r.run_id for r in runs]}")
        return found
    if not runs:
        raise LookupError("the log has no run yet")
    if len(runs) > 1 and SKILL_CALL.match(runs[-1].prompt):
        return runs[-2]
    return runs[-1]


def base_of(root: Path, run: Run, base: str | None) -> str:
    """`base` as a commit; else the commit HEAD was at when the run started, so commits the run
    made count as its changes too. A repo with no commit before the run: the empty tree.
    Files no step of the run wrote are left out afterwards (own_changes)."""
    if base:
        return git(root, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    at = run.started_at.isoformat()
    return git(root, "rev-list", "-1", f"--before={at}", "HEAD").strip() or EMPTY_TREE


def run_list(log: Path) -> list[tuple[Run, int]]:
    """The log's runs in order, each with how many files its edits touched."""
    harness = "codex" if codex.is_rollout(log) else "claude_code"
    runs, run_events = collect(RunWatcher(log.stem, log, harness))
    edited = {
        r.run_id: {p for e in run_events[r.run_id] if getattr(e, "kind", None) == ToolKind.EDIT
                   for p in e.paths}
        for r in runs
    }  # fmt: skip
    return [(r, len(edited[r.run_id])) for r in runs]


def pick(log: Path, run_id: str | None = None, base: str | None = None,
         until: datetime | None = None) -> Picked:  # fmt: skip
    harness = "codex" if codex.is_rollout(log) else "claude_code"
    watcher = RunWatcher(log.stem, log, harness)
    runs, run_events = collect(watcher)
    run = pick_run(runs, run_id)
    events = [e for e in run_events[run.run_id] if until is None or event_time(e) <= until]
    if until is None and events:
        until = max(event_time(e) for e in events)
    cwd = watcher.tail.parser.cwd
    every = [e for evs in run_events.values() for e in evs]
    found = edited_repo(cwd, every) or (repo_root(cwd) if cwd else None)
    p = Picked(log, harness, run, events, Path(found) if found else None, None, until)
    p.spent = _spent(watcher.tail.parser, runs[-1], run)
    if p.root is None:
        p.notes.append(NOT_A_REPO)
        return p
    try:
        p.base = base_of(p.root, run, base)
        p.changes = diff(p.root, Baseline(sha=p.base, ref="", taken_at=run.started_at,
                                          untracked=frozenset()))  # fmt: skip
    except GitError as e:
        p.notes.append(f"no file changes: {e}")
        return p
    p.changes, left_out = own_changes(p.changes, events, p.root)
    p.notes += left_out
    return p


def _spent(parser, asking: Run, run: Run) -> tuple[str, Usage] | None:
    """What the run asking for the report has cost so far. None when the work and the report
    are one run ("add X, then report"): the two cannot be told apart."""
    if asking.run_id == run.run_id:
        return None
    calls = [u for at, u in getattr(parser, "costs", {}).values() if at >= asking.started_at]
    return (getattr(parser, "model", None) or "", sum(calls, Usage())) if calls else None


def own_changes(changes: list[FileChange], events: list, root: Path):
    """The changes a step of the run wrote: an edit of the file, or a shell call running when it
    was last written (attribute). The rest (dirty before the run, untracked, written by a later
    run) is not the run's work and is left out, with a note.
    shortcut: a file the run wrote and something else also changed (before or after it) shows
    all of its diff; and a file a shell call wrote is matched by its mtime, so one rewritten
    since (a later edit, `git switch`) is left out. Fine when the report follows the work;
    snapshot the tree at each run's start and end if that misleads."""
    attribute(changes, events, root)
    own = [c for c in changes if not c.external]
    left = len(changes) - len(own)
    note = f"{left} changed file(s) no step of this run wrote were left out"
    return own, [note] if left else []


def facts_of(p: Picked) -> FactsDoc:
    return build(p.run, p.harness, p.events, str(p.root or ""), p.changes, p.notes)


def agent_input(p: Picked, doc: FactsDoc) -> dict:
    """What the agent reads: luseit's narrator input, and what `report` needs to rebuild it."""
    facts = doc.model_dump(mode="json")
    return {
        "lucid": {
            "log": str(p.log),
            "run": p.run.run_id,
            "base": p.base,
            "until": p.until.isoformat() if p.until else None,
        },
        **redact(facts_input(facts, doc.facts, "auto", p.changes)),
        **({"notes": redact(p.notes)} if p.notes else {}),
    }


def diffs(changes: list[FileChange], page: dict) -> dict[str, dict]:
    """Store lines once per file. Hunk offsets include the header and exclude the end."""
    files = {v["file"] for v in page["views"].values() if v["kind"] == "diff"}
    out = {}
    for c in changes:
        if c.path in files:
            lines, ranges = [], {}
            total = 0
            for h in c.hunks:
                total += 1 + len(h.lines)
                start = len(lines)
                if start >= MAX_DIFF_LINES:
                    continue
                lines.append((" ", h.header))
                visible = h.lines[: MAX_DIFF_LINES - len(lines)]
                lines.extend(visible)
                if any(mark in ("+", "-") for mark, _ in visible):
                    ranges[h.hunk_id] = {
                        "start": start,
                        "end": len(lines),
                        "truncated": len(visible) < len(h.lines),
                    }
            out[c.path] = {"path": c.path, "lines": lines, "cut": total - len(lines)}
            if ranges:
                out[c.path]["hunks"] = ranges
    for view in page["views"].values():
        if not (focus := view.get("focus")):
            continue
        path = view["file"]
        if focus not in out[path].get("hunks", {}):
            # No changed line survived the cap. Show the file without a link back to itself.
            del view["focus"]
            view["unavailable"] = True
            view["next"] = [link for link in view.get("next", []) if link[1] != f"file:{path}"]
    return out


def with_notes(out: dict[str, dict], notes: list, page: dict, facts: dict) -> list[Dropped]:
    """Each note on the unique changed block of its file holding its line, as the page counts
    blocks (web/src/App.tsx Diff): a run of + / - lines. Shared checks are labelled as
    general evidence. Returns the notes no block holds."""
    shared = {r for n in notes for r in n.refs if sum(r in other.refs for other in notes) > 1}
    dropped = []
    for n in notes:
        diff = out.get(n.file)
        at = _block_holding(diff["lines"], n.line.strip()) if diff else None
        if at is None:
            dropped.append(
                Dropped(path=f"notes[{n.file}]", reason=f"no unique changed block holds {n.line!r}")
            )
            continue
        if str(at) in diff.get("notes", {}):
            continue
        history = evidence_history(
            f"note:{n.file}:{at}", n.refs, facts, page["views"], page["language"], shared=shared
        )
        note = {"what": n.what, "why": n.why, "test": "", "history": history}
        diff.setdefault("notes", {})[str(at)] = note
        if history:
            for ref in page["views"][history]["refs"]:
                page["facts"][ref] = [facts[ref]["kind"], facts[ref]["summary"]]
    return dropped


def _block_holding(lines: list[tuple[str, str]], words: str) -> int | None:
    """A repeated fragment is safe only within one changed block."""
    block = -1
    found = None
    for i, (mark, text) in enumerate(lines):
        if mark == " ":
            continue
        if i == 0 or lines[i - 1][0] == " ":
            block += 1
        if words in text:
            if found is not None and block != found:
                return None
            found = block
    return found


def render(p: Picked, raw: dict | None) -> tuple[tuple[dict, dict], list[Dropped], bool]:
    """The page and its diffs (`page_file` makes them one HTML file), what the validator
    dropped from the spec, and whether the page fell back to the facts alone (no spec, or no
    valid narrative)."""
    facts = facts_of(p).model_dump(mode="json")
    language = code((raw or {}).get("language"))
    checked = validate(raw or {}, facts, language)
    spec = with_fact_flags(checked.spec, facts)
    status = "basic" if checked.fallback else "live"
    page = build_page(p.run, p.harness, facts, spec, status, p.changes, p.events, language,
                      row(p.run, language, status))  # fmt: skip
    page["cost"] = cost_line(p.spent, language)
    out = diffs(p.changes, page)
    dropped = checked.dropped + with_notes(
        out, spec.notes, page, {f["id"]: f for f in facts["facts"]}
    )
    return (page, out), dropped, checked.fallback


def file_name(run: Run) -> str:
    return f"{run.run_id.replace('#', '-')}.html"
