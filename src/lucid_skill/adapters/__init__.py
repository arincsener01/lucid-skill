# Taken from receipts@a612b85:src/receipts/adapters/__init__.py
from pathlib import Path

from lucid_skill.adapters import claude_code, codex
from lucid_skill.models import NormalizedSession


def parse(path: Path) -> NormalizedSession:
    """Parse a session file with the adapter whose format it is in."""
    return (codex if codex.is_rollout(path) else claude_code).parse(path)
