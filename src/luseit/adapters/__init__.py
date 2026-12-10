# Taken from receipts@a612b85:src/receipts/adapters/__init__.py
from pathlib import Path

from luseit.adapters import claude_code, codex
from luseit.models import NormalizedSession


def parse(path: Path) -> NormalizedSession:
    """Parse a session file with the adapter whose format it is in."""
    return (codex if codex.is_rollout(path) else claude_code).parse(path)
