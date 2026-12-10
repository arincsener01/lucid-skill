from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("lucid-report")
except PackageNotFoundError:  # run from a source tree that was never installed
    __version__ = "0.0.0"


def commit() -> str | None:
    """The git commit this build came from: written at build time, else read from git."""
    try:
        from lucid_skill._version import __commit_id__

        if __commit_id__:
            return str(__commit_id__).removeprefix("g")[:12]
    except ImportError:
        pass
    import re

    if m := re.search(r"\+g([0-9a-f]{7,})", __version__):  # 0.1.1.dev3+g414590bc4.d2026…
        return m[1]
    import subprocess
    from pathlib import Path

    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None
