"""Find running Claude Code / Codex CLI processes and the session file each one writes.

Session mapping, most certain first (docs/log-formats.md, "Süreç → oturum dosyası"):
- Claude Code: ~/.claude/sessions/<pid>.json names the session id; the log is
  ~/.claude/projects/<slug(cwd)>/<sessionId>.jsonl.
- Codex: the process keeps its rollout file open.
- Fallback for both: the newest log for the cwd, only when no other agent of the same
  harness runs in that cwd. Anything else stays unmatched.
"""

import json
import os
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
from pydantic import BaseModel

CLAUDE_DIR = Path.home() / ".claude"
CODEX_DIR = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")

# Same executable names as the desktop apps; these markers tell them apart from the CLIs.
# lucid-narrator- is luseit's own headless narrator (narrator/headless.py), not an agent.
DESKTOP_MARKERS = (
    "--type=",
    "app-server",
    "exec-server",
    "mcp-server",
    "WindowsApps",
    "lucid-narrator-",
)
NODE_ENTRIES = {"@anthropic-ai/claude-code": "claude_code", "@openai/codex": "codex"}
SHELLS = {"bash", "sh", "zsh", "fish", "dash", "powershell", "pwsh", "cmd"}
MULTIPLEXERS = ("tmux", "herdr", "zellij", "screen")
TERMINALS = (
    "windowsterminal",
    "wezterm-gui",
    "alacritty",
    "kitty",
    "ghostty",
    "iterm2",
    "terminal",
    "gnome-terminal-server",
    "konsole",
    "code",
    "conhost",
)
REGISTRY_SLACK = timedelta(seconds=60)  # registry startedAt vs. process start (pid reuse)


class AgentProcess(BaseModel):
    pid: int
    harness: str  # "claude_code" | "codex"
    cwd: str
    tty: str | None
    started_at: datetime
    parents: list[str]  # process names, nearest first
    host: str | None  # multiplexer or terminal found among the parents
    git_root: str | None
    running_shell: bool  # a shell below the agent is alive: a tool command is executing
    stopped: bool = False  # suspended (Ctrl+Z); POSIX only
    session: str | None  # session log path; None = unmatched
    matched_by: str | None  # "registry" | "open_file" | "latest"


def _stem(name: str) -> str:
    return name.lower().removesuffix(".exe")


def harness_of(name: str, cmdline: list[str]) -> str | None:
    """Which agent CLI a process is, or None (desktop apps, unrelated processes)."""
    joined = " ".join(cmdline)
    if any(m in joined for m in DESKTOP_MARKERS):
        return None
    stem = _stem(name)
    if stem == "claude":
        return "claude_code"
    if stem == "codex":
        return "codex"
    if stem == "node":
        joined = joined.replace("\\", "/")
        return next((h for entry, h in NODE_ENTRIES.items() if entry in joined), None)
    return None


def claude_slug(cwd: str) -> str:
    # shortcut: very long cwds get a truncated + hashed slug in Claude Code; those stay
    # unmatched until we see one.
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def git_root(cwd: str) -> str | None:
    if not cwd:
        return None
    p = Path(cwd)
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return str(d)
    return None


def _host(parents: list[str]) -> str | None:
    stems = [_stem(n) for n in parents]
    for group in (MULTIPLEXERS, TERMINALS):
        if found := next((s for s in stems if s in group), None):
            return found
    return None


def claude_session(pid: int, started: datetime, claude_dir: Path) -> tuple[str, str] | None:
    """(cwd, log path) from Claude Code's per-process registry."""
    try:
        reg = json.loads((claude_dir / "sessions" / f"{pid}.json").read_text(encoding="utf-8"))
        reg_start = datetime.fromtimestamp(reg["startedAt"] / 1000, UTC)
        sid, cwd = reg["sessionId"], reg["cwd"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if abs(reg_start - started) > REGISTRY_SLACK:
        return None  # a dead process left this file and its pid was reused
    return cwd, str(claude_dir / "projects" / claude_slug(cwd) / f"{sid}.jsonl")


def codex_open_rollout(proc, codex_dir: Path) -> str | None:
    sessions = str(codex_dir / "sessions")
    try:
        files = proc.open_files()
    except (psutil.Error, OSError):
        return None
    return next(
        (
            f.path
            for f in files
            if f.path.startswith(sessions) and Path(f.path).name.startswith("rollout-")
        ),
        None,
    )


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


def find_agents(
    procs=None, claude_dir: Path = CLAUDE_DIR, codex_dir: Path = CODEX_DIR, now=None
) -> list[AgentProcess]:
    """Agent CLI processes, oldest first. `procs` defaults to psutil.process_iter()."""
    now = now or datetime.now(UTC)
    if procs is None:
        procs = list(psutil.process_iter(["name"]))
        ppids = _ppid_map()
    else:
        ppids = {p.pid: p.ppid() for p in procs}
    names, found = {}, []
    for proc in procs:
        try:
            names[proc.pid] = name = proc.name()
            # Reading cmdline opens the process; skip the expensive call for most of them.
            if _stem(name) in ("claude", "codex", "node") and (
                harness := harness_of(name, proc.cmdline())
            ):
                found.append((proc, harness))
        except (psutil.Error, OSError):
            continue

    # npm installs run node, which starts the native binary: keep only the outermost one.
    pids = {p.pid for p, _ in found}
    children: dict[int, list[int]] = {}
    for pid, ppid in ppids.items():
        children.setdefault(ppid, []).append(pid)
    agents = []
    for proc, harness in found:
        chain = _ancestors(proc.pid, ppids)
        if pids.intersection(chain):
            continue
        try:
            agents.append(
                _describe(
                    proc,
                    harness,
                    [names.get(a, "?") for a in chain],
                    [names.get(c, "") for c in _descendants(proc.pid, children)],
                    claude_dir,
                    codex_dir,
                )
            )
        except (psutil.Error, OSError):
            continue

    _fallback(agents, claude_dir, codex_dir, now)
    return sorted(agents, key=lambda a: (a.started_at, a.pid))


def _ppid_map() -> dict[int, int]:
    # shortcut: psutil's private one-shot table; per-process ppid() rebuilds it every call on
    # Windows (~0.5 s per scan). Switch to a public API if psutil adds one.
    if fn := getattr(psutil, "_ppid_map", None):
        return fn()
    return {p.pid: p.info["ppid"] for p in psutil.process_iter(["ppid"])}


def _ancestors(pid: int, ppids: dict[int, int], limit: int = 12) -> list[int]:
    chain: list[int] = []
    while (pid := ppids.get(pid, 0)) and pid not in chain and len(chain) < limit:
        chain.append(pid)
    return chain


def _descendants(pid: int, children: dict[int, list[int]], depth: int = 3) -> list[int]:
    # Codex runs commands as grandchildren: codex -> codex-command-runner -> powershell.
    level, out = [pid], []
    for _ in range(depth):
        level = [c for p in level for c in children.get(p, [])]
        out += level
    return out


def _describe(proc, harness, parents, descendants, claude_dir, codex_dir) -> AgentProcess:
    started = datetime.fromtimestamp(proc.create_time(), UTC)
    try:
        cwd = proc.cwd()
    except (psutil.Error, OSError):
        cwd = ""
    session = matched_by = None
    if harness == "claude_code" and (reg := claude_session(proc.pid, started, claude_dir)):
        cwd, session, matched_by = reg[0], reg[1], "registry"
    elif harness == "codex" and (path := codex_open_rollout(proc, codex_dir)):
        session, matched_by = path, "open_file"
    return AgentProcess(
        pid=proc.pid,
        harness=harness,
        cwd=cwd,
        tty=getattr(proc, "terminal", lambda: None)(),  # POSIX only
        started_at=started,
        parents=parents,
        host=_host(parents),
        git_root=git_root(cwd),
        running_shell=any(_stem(c) in SHELLS for c in descendants),
        # Suspending (Ctrl+Z) is POSIX only; the Windows check costs a syscall per agent.
        stopped=os.name != "nt" and proc.status() == psutil.STATUS_STOPPED,
        session=session,
        matched_by=matched_by,
    )


def _fallback(agents: list[AgentProcess], claude_dir, codex_dir, now) -> None:
    per_cwd = Counter((a.harness, a.cwd) for a in agents)
    taken = {a.session for a in agents if a.session}
    for a in agents:
        if a.session or not a.cwd or per_cwd[(a.harness, a.cwd)] > 1:
            continue  # two agents in one cwd: the newest file could be either one's
        if a.harness == "claude_code":
            path = latest_claude_log(a.cwd, claude_dir)
        else:
            path = latest_codex_log(a.cwd, codex_dir, now)
        if path and path not in taken:
            a.session, a.matched_by = path, "latest"
