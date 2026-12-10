"""Commands whose effect git cannot undo: they reach a remote, a database, a registry, a
cluster, or delete files git does not hold. Deterministic patterns, checked per command
segment (split on && || ; | and newlines) so `cd x && git push` is caught and a guard such as
--dry-run only clears its own segment.
"""

import os
import re
import shlex
from dataclasses import dataclass

from lucid_skill.models import ToolCall, ToolKind
from lucid_skill.plan.check import Reversibility


@dataclass(frozen=True)
class Irreversible:
    rule: str  # git_push | git_discard | migration | sql_drop | rm_rf | deploy | publish
    detail: str  # the segment that matched, or a note such as "force push"


DRY_RUN = r"--dry-run(=\S+)?\b"
# (rule, pattern, guard): the pattern marks the segment irreversible unless the guard matches.
RULES = [
    # git's own options come before the subcommand; -C and -c take a value.
    ("git_push", r"\bgit\s+(-[cC]\s+\S+\s+|-\S+\s+)*push\b", rf"{DRY_RUN}|\s-n\b"),
    # Not in NAR-10's list, but untracked files and uncommitted edits are gone for good.
    (
        "git_discard",
        r"\bgit\s+(clean\s+(.*\s)?(-\w*f\w*|--force)\b|reset\s+(.*\s)?--hard\b)",
        rf"{DRY_RUN}|\bclean\s+(.*\s)?-\w*n",
    ),
    (
        "migration",
        r"\balembic\s+(upgrade|downgrade)\b|\bprisma\s+(migrate\s+(deploy|reset)|db\s+push)\b"
        r"|\b(rails|rake|bin/rails)\s+db:(migrate|rollback|drop|reset)\b"
        r"|\b(npm|pnpm|yarn)\s+(run\s+)?migrate\b|\bmanage\.py\s+migrate\b"
        r"|\bflyway\s+migrate\b|\bliquibase\s+update\b",
        rf"{DRY_RUN}|--plan\b|--sql\b",
    ),
    (
        "sql_drop",
        r"\b(drop\s+(table|database|schema|index|view|column|user|role)|truncate\s+(table\s+)?[\w\"`])",
        # Searching or printing SQL is not running it.
        r"^\s*(grep|rg|ag|findstr|select-string|cat|type|less|more|head|tail|echo|printf"
        r"|git\s+(log|grep|diff|show))\b",
    ),
    (
        "deploy",
        r"\bkubectl\s+(apply|delete|replace|patch)\b|\bhelm\s+(upgrade|install|uninstall)\b"
        r"|\bterraform\s+(apply|destroy)\b|\bfly(ctl)?\s+deploy\b|\bvercel\b.*\s--prod\b"
        r"|\bnetlify\s+deploy\b.*\s--prod\b|\bcdk\s+deploy\b",
        DRY_RUN,
    ),
    (
        "publish",
        r"\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b"
        r"|\b(uv|poetry)\s+publish\b|\bgem\s+push\b|\b(docker|podman)\s+push\b",
        DRY_RUN,
    ),
]
RULES = [(n, re.compile(p, re.IGNORECASE), re.compile(g, re.IGNORECASE)) for n, p, g in RULES]
SEGMENTS = re.compile(r"&&|\|\||[;|\n]")
FORCE_PUSH = re.compile(r"\s(--force(-with-lease)?|-f)\b")
RM = re.compile(r"^(sudo\s+)?(rm|remove-item|ri|rmdir|rd|del)$", re.IGNORECASE)
CMD_FLAG = re.compile(r"/[a-z]", re.IGNORECASE)  # rmdir /s /q
EVERYTHING = {"*", ".*", ".", "..", "/", "~", "./*", "/*", "~/*", "$HOME", "%USERPROFILE%"}


def irreversible(
    command: str, cwd: str | None = None, repo: str | None = None
) -> Irreversible | None:
    """The first irreversible step in a shell command, or None."""
    for segment in SEGMENTS.split(command):
        segment = segment.strip()
        if not segment:
            continue
        for rule, pattern, guard in RULES:
            if pattern.search(segment) and not guard.search(segment):
                detail = (
                    "force push" if rule == "git_push" and FORCE_PUSH.search(segment) else segment
                )
                return Irreversible(rule, detail[:200])
        if hit := _rm_rf(segment, cwd, repo):
            return hit
    return None


def _rm_rf(segment: str, cwd: str | None, repo: str | None) -> Irreversible | None:
    """Recursive forced delete of a path outside the repo, or of everything (`*`, `~`)."""
    try:
        tokens = shlex.split(segment, posix=False)
    except ValueError:
        tokens = segment.split()
    tokens = [t.strip("'\"") for t in tokens]
    if not tokens or not RM.match(" ".join(tokens[:2]) if tokens[0] == "sudo" else tokens[0]):
        return None
    flags = [t.lower() for t in tokens[1:] if t.startswith("-") or CMD_FLAG.fullmatch(t)]
    short = "".join(f[1:] for f in flags if f.startswith("-") and not f.startswith("--"))
    recursive = "r" in short or any(f in ("--recursive", "-recurse", "/s") for f in flags)
    force = "f" in short or any(f in ("--force", "-force", "/q") for f in flags)
    if tokens[0].lower() in ("rmdir", "rd"):
        recursive = force = "/s" in flags
    if not (recursive and force):
        return None
    base = repo or cwd
    for t in tokens[1:]:
        if t.lower() in flags:
            continue
        if t in EVERYTHING or t.startswith(("~", "$HOME", "%USERPROFILE%")):
            return Irreversible("rm_rf", f"deletes {t}")
        if base and _outside(t, base, cwd or base):
            return Irreversible("rm_rf", f"deletes {t}, outside the repo")
        if not base and (os.path.isabs(t) or t.startswith("..")):
            return Irreversible("rm_rf", f"deletes {t}")
    return None


def _outside(target: str, repo: str, cwd: str) -> bool:
    path = os.path.normcase(os.path.normpath(os.path.join(cwd, target)))
    root = os.path.normcase(os.path.normpath(repo))
    try:
        return os.path.commonpath([path, root]) != root
    except ValueError:  # another drive
        return True


def reversibility(calls: list[ToolCall]) -> Reversibility:
    """For a completed plan step ([05]): irreversible if a command matched; reversible when
    it only edited or read (git undoes edits); unknown when it ran other commands."""
    shells = [c for c in calls if c.kind is ToolKind.SHELL and c.command]
    if any(irreversible(c.command) for c in shells):
        return Reversibility.IRREVERSIBLE
    if shells or not calls:
        return Reversibility.UNKNOWN
    return Reversibility.REVERSIBLE
