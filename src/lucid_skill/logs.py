"""Finding an agent's session log without a running process to ask.

Moved from luseit 1c24ef0 agents/discovery.py: claude_slug, latest_claude_log,
latest_codex_log, _rollout_cwd. The rest of that file read processes with psutil and did not come.
"""

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

CLAUDE_DIR = Path.home() / ".claude"
CODEX_DIR = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_slug(cwd: str) -> str:
    # shortcut: very long cwds get a truncated + hashed slug in Claude Code; those stay
    # unmatched until we see one.
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def latest_claude_log(cwd: str, claude_dir: Path) -> str | None:
    d = claude_dir / "projects" / claude_slug(cwd)
    logs = list(d.glob("*.jsonl")) if d.is_dir() else []
    return str(max(logs, key=lambda p: p.stat().st_mtime)) if logs else None


def latest_codex_log(cwd: str, codex_dir: Path, now: datetime) -> str | None:
    """Newest rollout of today or yesterday whose session_meta cwd is `cwd`."""
    best = None
    for day in (now, now - timedelta(days=1)):
        d = codex_dir / "sessions" / day.strftime("%Y/%m/%d")
        for p in d.glob("rollout-*.jsonl") if d.is_dir() else []:
            if _rollout_cwd(p) == cwd and (
                best is None or p.stat().st_mtime > best.stat().st_mtime
            ):
                best = p
    return str(best) if best else None


def _rollout_cwd(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as f:
            return (json.loads(f.readline()).get("payload") or {}).get("cwd")
    except (OSError, ValueError, AttributeError):
        return None
