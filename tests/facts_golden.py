"""Builds facts for a golden case the way `luseit facts` would: runs cut by the live
segmenter, file changes from the case's start..end. Shared by the tests and by
`python tests/facts_golden.py --update`, which rewrites expected_facts.json."""

import subprocess
import sys
import tempfile
from pathlib import Path

from luseit.adapters import codex
from luseit.facts.extract import build
from luseit.facts.models import FactsDoc
from luseit.git.baseline import take
from luseit.git.diff import attribute, diff
from luseit.runs.watch import RunWatcher, collect

GOLDEN = Path(__file__).parent / "golden"
CASES = sorted(p.name for p in GOLDEN.iterdir() if (p / "session.jsonl").exists())


def case_facts(case: str) -> FactsDoc:
    run, harness, events, changes = case_run(case)
    return build(run, harness, events, root="/repo", changes=changes)


def case_run(case: str):
    """The case's last run, its events, and its file changes attributed to them."""
    log = GOLDEN / case / "session.jsonl"
    harness = "codex" if codex.is_rollout(log) else "claude_code"
    watcher = RunWatcher("agent-1", log, harness, hooks=log.with_suffix(".nohooks"))
    runs, events = collect(watcher)
    run = runs[-1]
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        bundle = str(GOLDEN / case / "repo.bundle")
        subprocess.run([*git, "clone", "-q", bundle, str(repo)], check=True, capture_output=True)
        subprocess.run([*git, "checkout", "-q", "start"], cwd=repo, check=True)
        base = take(repo, case)
        subprocess.run([*git, "checkout", "-q", "end"], cwd=repo, check=True)
        changes = diff(repo, base)
    # Paths in the log are under the anonymized /repo; attribute against that root.
    attribute(changes, events[run.run_id], Path("/repo"), run.started_at)
    return run, harness, events[run.run_id], changes


def stable(doc: FactsDoc) -> dict:
    """The fields expected_facts.json pins: what each fact says and points at, and the files."""
    return {
        "facts": [
            f.model_dump(mode="json", include={"id", "kind", "summary", "refs"}) for f in doc.facts
        ],
        "files": [
            f.model_dump(
                mode="json", include={"path", "old_path", "status", "added", "removed", "mix"}
            )
            for f in doc.files
        ],
    }


if __name__ == "__main__" and "--update" in sys.argv:
    import json

    for case in CASES:
        out = GOLDEN / case / "expected_facts.json"
        text = json.dumps(stable(case_facts(case)), indent=2, ensure_ascii=False, sort_keys=True)
        out.write_bytes((text + "\n").encode())
        print("wrote", out)
