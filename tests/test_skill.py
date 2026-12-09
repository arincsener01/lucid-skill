"""The skill the agent loads (skills/lucid-report/SKILL.md): what agents need to find it, and
the one line that calls the script."""

import re
from pathlib import Path

SKILL = Path(__file__).parents[1] / "skills" / "lucid-report" / "SKILL.md"


def test_the_skill_has_the_frontmatter_agents_read_and_stays_short():
    text = SKILL.read_text(encoding="utf-8")
    head = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert head, "SKILL.md starts with YAML frontmatter"
    fields = dict(line.split(": ", 1) for line in head[1].splitlines())
    assert fields["name"] == "lucid-report" == SKILL.parent.name
    assert 0 < len(fields["description"]) <= 1024  # the Agent Skills limit
    assert len(text.splitlines()) < 500


def test_the_command_is_written_once_and_runs_python_dash_m():
    text = SKILL.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if "python -m lucid_skill" in ln]
    assert len(lines) == 1  # one place to change when it moves to PyPI
    assert "lucid-skill.exe" not in text
