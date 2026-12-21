# luseit

A skill and a script (luseit) that turn a finished coding-agent run into one HTML page a person can follow.

Plan: NAR-74 (LS-20).

## Install

The skill calls the script from PyPI (package `luseit`) through `uvx`, so it needs only [uv](https://docs.astral.sh/uv/):

```
npx skills add arincsener01/lucid-skill --skill luseit
```

Then `/luseit` in Claude Code, `$luseit` in Codex.

## Terminal browser

When [terminal-browser](https://github.com/zenbu-labs/terminal-browser) is installed
and available on PATH, `report --open` attempts to open the saved HTML in a right
split. If the command is unavailable or fails, the default browser opens the report.
The same local HTML and keyboard navigation work in either browser. See the project's
installation instructions for supported terminals and Windows/WSL requirements.

## Sharing a report

Luseit masks common credentials, email addresses and home directory usernames
in exported text. It hides diff lines for sensitive files such as `.env` and
`.npmrc`. Review the HTML before sharing it. Screenshots retain their original
pixels, and custom secrets can escape pattern matching. Keep the intermediate
facts file local because it contains the session log path used to rebuild the report.

`report --static` writes a copy that runs no script, for places that run none, such as a
pull request's Artifacts tab: every view is drawn once by a local Chrome, Chromium or Edge,
and links open them without JavaScript. Diagrams and marks are fixed at that width and theme.

## The run on its pull request

Create a `.luseit/` folder in the repository, and `report` also writes the run there as
`.luseit/<run>.json`: masked like the page, without screenshots. Commit it with the work.
`luseit page .luseit/<run>.json --static --out page.html` draws it again without the session
log or git, for a pull request's Artifacts tab. The prompt stays in it: it is the page's title.

## Screenshots

A page can show how a screen looked before and after a run, from screenshots the agent took or images it read during the run. They are copied into the page, and a page is easy to pass on: check what is on them before you share it.

To have a "before" picture, ask the agent to take a screenshot before it changes a screen, for example with a line in your `CLAUDE.md`. By the time you ask for the report the old screen is gone.

## Release

1. Set the version in the one `uvx --from luseit==X.Y.Z` line of `skills/luseit/SKILL.md` and merge it.
2. Tag that commit on main `vX.Y.Z` and push the tag; the package version comes from the tag.
3. `uv run python -m pytest -q -p no:cacheprovider` (checks the pin is the tag), then `uv build` and `uv publish`.
