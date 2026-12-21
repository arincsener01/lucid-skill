"""Finding an agent's session log without a running process to ask.

Moved from luseit 1c24ef0 agents/discovery.py: claude_slug, latest_claude_log,
latest_codex_log, _rollout_cwd. The rest of that file read processes with psutil and did not come.
"""

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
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


def environment_session(
    cwd: Path, claude_dir: Path = CLAUDE_DIR, codex_dir: Path = CODEX_DIR
) -> str | None:
    """A nested CLI may inherit its parent's session ID. Prefer a matching project."""
    codex = os.environ.get("CODEX_THREAD_ID")
    claude = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not codex or not claude:
        return codex or claude
    local = claude_dir / "projects" / claude_slug(str(cwd)) / f"{claude}.jsonl"
    if local.is_file():
        for path in codex_dir.glob(f"sessions/*/*/*/rollout-*-{codex}.jsonl"):
            if _rollout_cwd(path) == str(cwd):
                return codex
        return claude
    return codex


def find_log(cwd: Path, log: Path | None = None, session: str | None = None,
             now: datetime | None = None, claude_dir: Path = CLAUDE_DIR,
             codex_dir: Path = CODEX_DIR) -> Path:  # fmt: skip
    """The session log to report on: `log` as given; else the log of `session` (Claude Code's
    CLAUDE_CODE_SESSION_ID or Codex's CODEX_THREAD_ID, which each sets for the commands it
    runs); else the newest Claude Code or Codex log of `cwd`. Raises LookupError when none is."""
    if log:
        return log
    if session:
        found = sorted(claude_dir.glob(f"projects/*/{session}.jsonl")) + sorted(
            codex_dir.glob(f"sessions/*/*/*/rollout-*-{session}.jsonl")
        )
        if found:
            return found[0]
    found = [p for p in (latest_claude_log(str(cwd), claude_dir),
                         latest_codex_log(str(cwd), codex_dir, now or datetime.now()))
             if p]  # fmt: skip
    if not found:
        raise LookupError(f"no Claude Code or Codex session log for {cwd}")
    return Path(max(found, key=lambda p: Path(p).stat().st_mtime))


def _rollout_cwd(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as f:
            return (json.loads(f.readline()).get("payload") or {}).get("cwd")
    except (OSError, ValueError, AttributeError):
        return None
