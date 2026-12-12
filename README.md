# luseit

A skill and a script (luseit) that turn a finished coding-agent run into one HTML page a person can follow.

Plan: NAR-74 (LS-20).

## Install

The skill calls the script from PyPI (package `luseit`) through `uvx`, so it needs only [uv](https://docs.astral.sh/uv/):

```
npx skills add arincsener01/lucid-skill --skill luseit
```

Then `/luseit` in Claude Code, `$luseit` in Codex.

## Screenshots

A page can show how a screen looked before and after a run, from screenshots the agent took or images it read during the run. They are copied into the page, and a page is easy to pass on: check what is on them before you share it.

To have a "before" picture, ask the agent to take a screenshot before it changes a screen, for example with a line in your `CLAUDE.md`. By the time you ask for the report the old screen is gone.

## Release

1. Set the version in the one `uvx --from luseit==X.Y.Z` line of `skills/luseit/SKILL.md` and merge it.
2. Tag that commit on main `vX.Y.Z` and push the tag; the package version comes from the tag.
3. `uv run python -m pytest -q -p no:cacheprovider` (checks the pin is the tag), then `uv build` and `uv publish`.
