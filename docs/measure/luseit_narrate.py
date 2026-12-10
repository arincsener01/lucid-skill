"""luseit's narrator on one run of a log, as scripts/cost_compare.py luseit_spend does it:
one call at the run's end. Prints spend, dropped items, and writes the spec JSON."""
import asyncio, json, sys, tempfile, time
from datetime import timedelta
from pathlib import Path
from luseit import config
from luseit.git.baseline import Baseline, git
from luseit.git.diff import attribute, diff
from luseit.narrator import make_backend
from luseit.narrator.guard import Narrator
from luseit.narrator.live import LiveNarrator
from luseit.runs.watch import RunWatcher, collect

log, run_id, repo, base, until, out = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4], sys.argv[5], Path(sys.argv[6])
from datetime import datetime
from luseit.runs.segment import event_time
async def main():
    cfg = config.load().narrator
    backend = make_backend(cfg.backend, cfg)
    runs, evs = collect(RunWatcher("a", log, "claude_code", hooks=Path(tempfile.mktemp())))
    run = next(r for r in runs if r.run_id.endswith("#" + run_id.split("#")[1]))
    events = [e for e in evs[run.run_id] if event_time(e) <= datetime.fromisoformat(until)]
    sha = git(repo, "rev-parse", base).strip()
    changes = diff(repo, Baseline(sha=sha, ref="", taken_at=run.started_at, untracked=frozenset()))
    attribute(changes, events, repo)
    run.tracked_from = run.started_at
    narrator = Narrator(backend, 20, cfg.budget.max_input_chars, log_path=Path(tempfile.mktemp()))
    live = LiveNarrator(narrator, "claude_code", root=str(repo), changes=lambda r, e: changes)
    for e in events:
        live.deliver(run, e)
    live.end(run)
    t = time.monotonic()
    updates = await live.tick(run.started_at + timedelta(hours=1))
    spent = narrator.spent[run.run_id]
    u = updates[-1]
    out.write_text(u.spec.model_dump_json(indent=1), encoding="utf-8")
    print(json.dumps({"backend": backend.name, "calls": len(updates), "seconds": round(time.monotonic() - t, 1),
                      "spent": spent.model_dump() if hasattr(spent, "model_dump") else str(spent),
                      "dropped": [d.model_dump() for d in u.dropped], "kept": u.kept, "error": u.error,
                      "new_facts": len(u.new_facts)}, indent=1, default=str))
asyncio.run(main())
