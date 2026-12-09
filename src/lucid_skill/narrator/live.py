"""Live narration of tracked runs: the summary, product impact, flags and block, updated while
the agent works. Cheap by design: each call sends only the facts made since the last one, plus
the previous spec and a short summary of the run.

A run is narrated when a plan step is done, an approval is requested, the run ends, or at
least 8 new facts have piled up and 20 s have passed. The first call waits for none of these:
it comes as soon as the agent has done something (the prompt and one more fact). At most one
call per run every `debounce_s`; triggers that arrive meanwhile are merged into the next call.

When the run ends, the call it triggers is the last one: its narrative becomes the run's
summary and is frozen (run_summaries); later facts or triggers change nothing. If that call
fails it is made again, END_TRIES times in all: freezing at once would keep a summary from
before the agent's last steps.

The model's reply goes through render/validate.py. If it is invalid the last valid spec stays;
with none yet, the fallback view. irreversible and plan_mismatch flags always come from the
facts, never from the model.

Each run is told one way: plain words on top, grouped by purpose; the files and the code
come when a box is opened (narrator/explain.py). The picture is the model's choice: a block,
or `none` when the change reads better as text, which takes the last picture away. A reply
with no block at all keeps the last one.
"""

import asyncio
import json
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from luseit.facts.extract import FactBuilder, doc
from luseit.git.diff import FileChange
from luseit.i18n import code
from luseit.models import Message, ToolCall
from luseit.narrator.backend import BudgetExceeded, NarratorError, Tier
from luseit.narrator.explain import DEFINITION, function_name
from luseit.narrator.guard import Narrator
from luseit.notify.events import state_dir
from luseit.render.fallback import fact_flags, fallback
from luseit.render.spec import RenderSpec, Sentence
from luseit.render.validate import MAX_FLAGS, Dropped, validate
from luseit.runs.bus import Run

SYSTEM = (Path(__file__).parent / "prompts" / "live.md").read_text(encoding="utf-8")
DEBOUNCE_S = 20
MIN_NEW_FACTS = 8
FIRST_FACTS = 2  # the prompt and the agent's first step: the first narration has something to say
BUDGET = "budget"
END_TRIES = 3  # the run's last call, a debounce apart; then what is shown is the summary
FACT_FLAGS = ("irreversible", "plan_mismatch", "false_claim")  # luseit's own, never the model's
TRIGGERS = {"plan_step_done": "plan_step", "approval_request": "approval"}
CALL = re.compile(r"(?<![\w.])([A-Za-z_][\w.]*)\s*\(")
NOT_CALLS = {  # words a "name(" can be without being a call to another part
    "if", "for", "while", "return", "elif", "and", "or", "not", "in", "print", "len", "str",
    "int", "float", "list", "dict", "set", "tuple", "bool", "range", "isinstance", "super",
    "def", "function", "func", "fn", "class", "lambda", "assert", "raise", "with", "await",
    "switch", "catch", "typeof", "new", "self", "this", "round", "sum", "min", "max", "abs",
    "sorted", "reversed", "enumerate", "zip", "map", "filter", "any", "all", "open", "repr",
    "getattr", "setattr", "hasattr", "type", "format", "join", "append", "get", "items",
}  # fmt: skip
MAX_NAMES = 6  # per file and per list: what the edits did, in a line, not the diff


class Update(BaseModel):
    """One narration: what triggered it, what was sent, and what the screen shows now."""

    run_id: str
    version: int
    reasons: list[str]
    new_facts: list[str]  # ids sent to the model in this call
    seconds: float
    spec: RenderSpec
    dropped: list[Dropped]
    kept: bool  # the model's spec is shown; False: the previous one or the fallback
    error: str | None = None
    wish: str = ""  # what the model would have drawn with a part luseit lacks


@dataclass
class _State:
    run: Run
    builder: FactBuilder
    sent: int = 0  # facts the model has already seen
    last_at: datetime | None = None  # last call
    pending: set[str] = field(default_factory=set)
    spec: RenderSpec | None = None  # last valid
    busy: bool = False
    frozen: Sentence | None = None  # the summary made when the run ended; never changes
    block_files: int | None = None  # changed files when the model last picked the block
    end_tries: int = 0  # calls made for the run's end
    language: str = ""  # what the model wrote its first narration in; the run keeps it


class LiveNarrator:
    """The tracker's downstream: deliver() and end() collect facts and triggers; tick(now)
    makes the calls that are due."""

    def __init__(
        self,
        narrator: Narrator | None,
        harness: str | Callable[[str], str],
        root: str | None | Callable[[str], str | None] = None,
        changes: Callable[[Run, list], list[FileChange]] | None = None,
        store: "SpecStore | None" = None,
        debounce_s: float = DEBOUNCE_S,
        min_new_facts: int = MIN_NEW_FACTS,
        tier: Tier = "fast",
        label: str = "",
        language: str = "auto",  # narrator.language: auto, or a code that every run is told in
    ):
        self.narrator, self.harness, self.root, self.label = narrator, harness, root, label
        self.changes, self.store, self.tier = changes, store, tier
        self.fixed_language = "" if language == "auto" else language
        self.debounce, self.min_new = timedelta(seconds=debounce_s), min_new_facts
        self.runs: dict[str, _State] = {}
        self._summaries: dict[tuple[str, str], Sentence] = {}
        self._missing: tuple[int, set] = (-1, set())  # (db version, keys not there then)

    def deliver(self, run: Run, event: Message | ToolCall) -> None:
        st = self.runs.get(run.run_id)
        if st is None:
            harness = self.harness(run.agent_id) if callable(self.harness) else self.harness
            root = self.root(run.agent_id) if callable(self.root) else self.root
            st = self.runs[run.run_id] = _State(run, FactBuilder(run, harness, root))
        if st.frozen is None:
            self._triggers(st, st.builder.add(event))

    def end(self, run: Run) -> None:
        st = self.runs.get(run.run_id)
        if st is not None and st.frozen is None:
            self._triggers(st, st.builder.finish())
            st.pending.add("run_end")

    def cancel(self, run_id: str) -> None:
        """Untracked: forget the run and stop its calls."""
        self.runs.pop(run_id, None)
        if self.narrator:
            self.narrator.cancel(run_id)

    def summary(self, run: Run) -> Sentence | None:
        """The frozen summary of an ended run, also from an earlier luseit. One frozen for a
        run that ended elsewhere (the log was cut differently then) is not this run's."""
        st = self.runs.get(run.run_id)
        if st is not None and st.frozen is not None:
            return st.frozen
        if self.store is None or run.ended_at is None:
            return None
        key = (spec_key(run), run.ended_at.isoformat())
        # Asked on every redraw, for every run, so answers are kept. "Not there" only until
        # the db changes: the run's last call may still be on its way, also in another luseit.
        if key in self._summaries:
            return self._summaries[key]
        version = self.store.version()
        if version != self._missing[0]:
            self._missing = (version, set())
        if key in self._missing[1]:
            return None
        if found := self.store.summary(*key):
            self._summaries[key] = found
        else:
            self._missing[1].add(key)
        return found

    def language(self, run_id: str) -> str:
        """What this run is told in: the setting, else what the model wrote its first
        narration in, else "auto" (nothing narrated yet: the model reads it off the prompt)."""
        st = self.runs.get(run_id)
        return self.fixed_language or (st.language if st else "") or "auto"

    def restore(self, run: Run, events: list[Message | ToolCall]) -> bool:
        """A run an earlier luseit narrated: its facts again from the log, its last spec and
        frozen summary from the store. No model call: it is frozen."""
        if run.run_id in self.runs or (summary := self.summary(run)) is None:
            return False
        run.tracked_from = run.tracked_from or run.started_at
        self.deliver(run, Message(role="user", at=run.started_at, text=run.prompt))
        for e in events:
            self.deliver(run, e)
        st = self.runs[run.run_id]
        st.builder.finish()
        st.spec, st.frozen, st.sent = self.store.latest(spec_key(run)), summary, st.builder.version
        st.language = st.spec.language if st.spec else ""
        st.pending.clear()
        return True

    def due(self, now: datetime) -> list[str]:
        return [run_id for run_id, st in self.runs.items() if self._due(st, now)]

    async def tick(self, now: datetime | None = None) -> list[Update]:
        if self.narrator is None:  # narration off: facts and plan only
            return []
        now = now or datetime.now(UTC)
        due = [self.runs[r] for r in self.due(now)]
        results = await asyncio.gather(
            *(self._narrate(st, now) for st in due), return_exceptions=True
        )
        for r in results:  # an untracked run's call is cancelled; the others still count
            if isinstance(r, BaseException) and not isinstance(r, asyncio.CancelledError):
                raise r
        return [r for r in results if isinstance(r, Update)]

    def _triggers(self, st: _State, facts) -> None:
        st.pending |= {TRIGGERS[f.kind] for f in facts if f.kind in TRIGGERS}

    def _due(self, st: _State, now: datetime) -> bool:
        if st.busy:
            return False
        if st.frozen:
            return False
        # The run's end call is made at once, the first time: it is the report the user waits
        # for, and it is one call either way. Only its retries wait a debounce.
        at_end = "run_end" in st.pending and st.end_tries == 0
        if st.last_at and now - st.last_at < self.debounce and not at_end:
            return False
        new = st.builder.version - st.sent
        if st.last_at is None:  # the first call: no wait, so tracking shows something in seconds
            if not st.pending and new >= min(FIRST_FACTS, self.min_new):
                st.pending.add("facts")
        elif new >= self.min_new and now - st.last_at >= self.debounce:
            st.pending.add("facts")
        return bool(st.pending)

    async def _narrate(self, st: _State, now: datetime) -> Update:
        run, builder = st.run, st.builder
        reasons, st.pending = sorted(st.pending), set()
        st.busy, st.last_at = True, now
        if self.changes:
            builder.changes = self.changes(run, builder.events)
        facts = doc(builder, []).model_dump(mode="json")
        upto, new = builder.version, builder.facts_since(st.sent)
        previous = st.spec
        if previous is None and self.store and (old := self.store.latest(spec_key(run))):
            checked = validate(old.model_dump(mode="json"), facts)  # an earlier luseit's spec
            previous = None if checked.fallback else checked.spec
        if previous and not st.language:
            st.language = previous.language  # an earlier luseit's: the run goes on in it
        language = self.language(run.run_id)
        shown_before = previous
        if previous and previous.block and st.block_files == 0 and facts["files"]:
            # Picked before any file changed (the first call comes with the first step, often
            # setup): only a guess at the kind of work. Let the model pick again now.
            shown_before = previous.model_copy(update={"block": None})
        start, result, error = time.monotonic(), None, None
        try:
            user = _input(facts, new, shown_before, language, builder.changes)
            reply = await self.narrator.complete(run.run_id, SYSTEM, user, RenderSpec, self.tier)
            result = validate(reply.model_dump(mode="json"), facts, code(language))
            if result.fallback:
                error = "invalid narrative"
        except BudgetExceeded as e:
            error = f"{BUDGET}: {e}"  # the UI shows "paused (budget)"
        except NarratorError as e:
            error = str(e)
        finally:
            st.busy = False
        kept = error is None
        if result and result.wish:
            note_wish(run.run_id, result.wish)
        if kept:
            spec = result.spec
            # Set by the first narration, the same for the rest of the run: whatever a later
            # reply says, the next call (and explain, verify) asks for this one.
            st.language = st.language or spec.language
            spec = spec.model_copy(update={"language": self.fixed_language or st.language})
            if spec.block is not None:
                st.block_files = len(facts["files"])
            elif previous is not None and previous.block is not None:
                # No picture this time: keep the last one, so the screen does not jump.
                again = validate(previous.model_dump(mode="json"), facts)
                spec = spec.model_copy(update={"block": again.spec.block})
            st.sent, st.spec = upto, spec
        shown = st.spec or previous or fallback(facts, code(language))
        shown = with_fact_flags(shown, facts)  # also on a kept old spec: new flags still show
        dropped = result.dropped if result else []
        version = self.store.save(spec_key(run), shown, dropped) if self.store else 0
        if "run_end" in reasons:  # the last call: its narrative is the run's summary
            st.end_tries += 1
            over_budget = bool(error and error.startswith(BUDGET))  # no later call can work
            if error and not over_budget and st.end_tries < END_TRIES:
                st.pending.add("run_end")  # again after the debounce, with the same facts
            else:
                st.frozen = shown.narrative
                if self.store:
                    ended = run.ended_at.isoformat() if run.ended_at else ""
                    self.store.freeze(spec_key(run), self.label, shown.narrative, ended)
        return Update(
            run_id=run.run_id,
            version=version,
            reasons=reasons,
            new_facts=[f.id for f in new],
            seconds=round(time.monotonic() - start, 2),
            spec=shown,
            dropped=dropped,
            kept=kept,
            error=error,
            wish=result.wish if result else "",
        )


def gist(change: FileChange) -> dict:
    """What a file's edits did, in names: the functions they change, the ones they define,
    and the names their added lines now call that no removed line called. Read from the diff
    by luseit, so the model can tell how parts link without being sent the code.
    shortcut: a regex over lines, not a parser; a name called in a string or a comment counts,
    so the prompt treats these as hints next to the facts, never as facts alone."""
    added = [t for h in change.hunks for op, t in h.lines if op == "+"]
    removed = [t for h in change.hunks for op, t in h.lines if op == "-"]
    defines = list(dict.fromkeys(m[1] for t in added if (m := DEFINITION.search(t))))
    gone = {m[1] for t in removed for m in CALL.finditer(t)}
    calls = [
        name
        for name in dict.fromkeys(m[1] for t in added for m in CALL.finditer(t))
        if name not in gone and name.split(".")[-1] not in NOT_CALLS and name not in defines
    ]
    changes = [n for n in dict.fromkeys(filter(None, map(function_name, change.hunks)))
               if n not in defines]  # fmt: skip
    out = {"defines": defines, "changes": changes, "now_calls": calls}
    return {k: v[:MAX_NAMES] for k, v in out.items() if v}


def _input(facts: dict, new, previous: RenderSpec | None, language: str = "auto",
           changes: list[FileChange] = ()) -> str:  # fmt: skip
    plan = facts.get("plan") or {}
    gists = {c.path: g for c in changes if (g := gist(c))}
    return json.dumps(
        {
            "prompt": facts["prompt"],
            "language": language,
            "tracked_mid_run": facts["tracked_mid_run"],
            "previous_spec": previous.model_dump(mode="json") if previous else None,
            "new_facts": [
                f.model_dump(mode="json", include={"id", "kind", "summary", "refs", "data"})
                for f in new
            ],
            "run": {
                "state": facts["run"]["state"],
                "mix": facts["mix"],
                "files": [
                    {k: f[k] for k in ("path", "old_path", "status", "added", "removed", "mix")}
                    | ({"edits": gists[f["path"]]} if f["path"] in gists else {})
                    for f in facts["files"]
                ],
                "plan": [
                    {"id": s["step_id"], "text": s["text"], "status": s["status"]}
                    for s in plan.get("plan", {}).get("steps", [])
                ],
            },
        },
        ensure_ascii=False,
    )


def note_wish(run_id: str, wish: str) -> None:
    """A picture the model lacked, one JSON line in state_dir/wishes.log: what to build next.
    Model text, so it stays out of luseit.log and the bug-report bundle."""
    line = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "run": run_id, "wish": wish}
    try:
        path = state_dir() / "wishes.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass  # a note we cannot write must not stop the narration


def with_fact_flags(spec: RenderSpec, facts: dict) -> RenderSpec:
    own = fact_flags(facts["facts"])
    model = [f for f in spec.flags if f.kind not in FACT_FLAGS]
    return spec.model_copy(
        update={"flags": (own + model)[:MAX_FLAGS], "tracked_mid_run": facts["tracked_mid_run"]}
    )


OLD_KEYS = "%"  # keys saved before NAR-46 were "agent-2#34@<start>": matched by their end


def spec_key(run: Run) -> str:
    """What a run's stored narration is found by, also by a later luseit: its start time. Not
    its id: agent-N names and run numbers differ between luseit processes (a run cut in two at
    an idle minute by one is one run to the next), so the same run was "#34" then "#33".
    shortcut: two agents' runs starting in the same millisecond would share a key; add the
    session id to Run if that is ever seen."""
    return f"@{run.started_at.isoformat()}"


class SpecStore:
    """Every spec shown, per run, so a reopened page shows the last one at once."""

    def __init__(self, path: Path | None = None):
        path = path or state_dir() / "luseit.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS specs (run_id TEXT, version INTEGER, spec_json TEXT, "
            "dropped_json TEXT, created_at TEXT, PRIMARY KEY (run_id, version))"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS run_summaries (run_id TEXT PRIMARY KEY, narrator TEXT, "
            "text TEXT, refs TEXT, frozen_at TEXT, ended_at TEXT)"
        )
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(run_summaries)")}
        if "ended_at" not in columns:  # a db from before ended_at: its summaries are not used
            self.db.execute("ALTER TABLE run_summaries ADD COLUMN ended_at TEXT")

    def save(self, run_id: str, spec: RenderSpec, dropped: list[Dropped]) -> int:
        with self.db:
            (last,) = self.db.execute(
                "SELECT COALESCE(MAX(version), 0) FROM specs WHERE run_id = ?", (run_id,)
            ).fetchone()
            self.db.execute(
                "INSERT INTO specs VALUES (?, ?, ?, ?, ?)",
                (
                    run_id,
                    last + 1,
                    spec.model_dump_json(),
                    json.dumps([d.model_dump() for d in dropped]),
                    datetime.now(UTC).isoformat(),
                ),
            )
        return last + 1

    def freeze(self, run_id: str, narrator: str, summary: Sentence, ended_at: str) -> None:
        """The first summary saved for a run (and its end) is kept; later ones are ignored.
        One saved for another end of the same run was a wrong cut, and is replaced."""
        with self.db:
            self.db.execute(
                "INSERT INTO run_summaries (run_id, narrator, text, refs, frozen_at, ended_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                "narrator = excluded.narrator, text = excluded.text, refs = excluded.refs, "
                "frozen_at = excluded.frozen_at, ended_at = excluded.ended_at "
                "WHERE run_summaries.ended_at IS NOT excluded.ended_at",
                (
                    run_id,
                    narrator,
                    summary.text,
                    json.dumps(summary.refs),
                    datetime.now(UTC).isoformat(),
                    ended_at,
                ),
            )

    def version(self) -> int:
        """Changes when another connection (another luseit) writes to the db."""
        return self.db.execute("PRAGMA data_version").fetchone()[0]

    def summary(self, run_id: str, ended_at: str) -> Sentence | None:
        row = self.db.execute(
            "SELECT text, refs FROM run_summaries WHERE run_id LIKE ? AND ended_at = ? "
            "ORDER BY frozen_at LIMIT 1",  # the first one frozen is the run's summary
            (OLD_KEYS + run_id, ended_at),
        ).fetchone()
        return Sentence(text=row[0], refs=json.loads(row[1])) if row else None

    def history(self, limit: int) -> list[tuple[str, str, str]]:
        """The runs' frozen summaries, newest end first: (key, ended_at, text). The key is the
        run's start (spec_key); older keys are "agent-2#34@<start>"."""
        return self.db.execute(
            "SELECT run_id, ended_at, text FROM run_summaries WHERE ended_at IS NOT NULL "
            "ORDER BY ended_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def latest(self, run_id: str) -> RenderSpec | None:
        row = self.db.execute(
            "SELECT spec_json FROM specs WHERE run_id LIKE ? ORDER BY created_at DESC LIMIT 1",
            (OLD_KEYS + run_id,),
        ).fetchone()
        return RenderSpec.model_validate_json(row[0]) if row else None
