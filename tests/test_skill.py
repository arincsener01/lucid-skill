"""The skill the agent loads (skills/luseit/SKILL.md): what agents need to find it, and
the one line that calls the script."""

import re
from pathlib import Path

SKILL = Path(__file__).parents[1] / "skills" / "luseit" / "SKILL.md"


def test_the_skill_has_the_frontmatter_agents_read_and_stays_short():
    text = SKILL.read_text(encoding="utf-8")
    head = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert head, "SKILL.md starts with YAML frontmatter"
    fields = dict(line.split(": ", 1) for line in head[1].splitlines())
    assert fields["name"] == "luseit" == SKILL.parent.name
    assert 0 < len(fields["description"]) <= 1024  # the Agent Skills limit
    # Plain YAML: ": " inside a value breaks strict parsers (`npx skills add` skips the skill)
    assert all(": " not in v and not v.startswith(("'", '"')) for v in fields.values())
    assert len(text.splitlines()) < 500


def test_the_command_is_written_once_and_runs_python_dash_m():
    text = SKILL.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if "python -m luseit" in ln]
    assert len(lines) == 1  # one place to change for a new version
    assert "luseit.exe" not in text


def test_the_skill_pins_the_version_being_released():
    """The skill's rules and the script's validator ship together: a release (built from its tag,
    v<version>) must be the version SKILL.md pins. Between releases the version is a dev one."""
    import pytest

    from luseit import __version__

    pin = re.search(r"uvx --from luseit==(\S+) python -m luseit", SKILL.read_text("utf-8"))
    assert pin, "SKILL.md calls a pinned release from PyPI"
    if not re.fullmatch(r"\d+(\.\d+)*", __version__):
        pytest.skip(f"{__version__} is not a release")
    assert pin[1] == __version__
