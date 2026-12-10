# luseit

A skill and a script (luseit) that turn a finished coding-agent run into one HTML page a person can follow.

Plan: NAR-74 (LS-20).

## Install

The skill calls the script from PyPI (package `luseit`) through `uvx`, so it needs only [uv](https://docs.astral.sh/uv/):

```
npx skills add arincsener01/lucid-skill --skill luseit
```

Then `/luseit` in Claude Code, `$luseit` in Codex.

## Release

1. Set the version in the one `uvx --from luseit==X.Y.Z` line of `skills/luseit/SKILL.md` and merge it.
2. Tag that commit on main `vX.Y.Z` and push the tag; the package version comes from the tag.
3. `uv run python -m pytest -q -p no:cacheprovider` (checks the pin is the tag), then `uv build` and `uv publish`.
