# luseit

**Your coding agent finished. Now see what it did, on one page anyone can read.**

luseit is a skill for Claude Code and Codex. When a run ends, it turns the session into one HTML page: what was asked, what changed, how we know, and what needs your decision. The page starts with plain sentences and goes down, one click at a time, to the code lines and the test runs behind them.

<p align="center">
  <img src="docs/images/report-home.png" alt="A luseit report: the outcome as a headline, why and result rows, a decision box and a diagram of the parts that changed" width="640">
</p>

<sub>A sample report. Its words are in Turkish because the request was: the page speaks the language you wrote in.</sub>

## One page, every level

| Level | What you see |
|---|---|
| **The outcome** | One headline, why it was asked, the result, and what needs your decision. |
| **The parts** | A diagram of the parts that changed and how they link. Click a box to open it. |
| **Inside a part** | What it did before, what it does now, and how it works inside (a flow or a sequence). |
| **The code** | The diff of each file, with a plain note under the blocks that matter. |
| **The evidence** | The test and build runs that back each claim, in the order they ran. |

<table>
  <tr>
    <td width="50%"><img src="docs/images/report-part.png" alt="A part of the run: before and after in one sentence each, and a sequence diagram of how it works inside"></td>
    <td width="50%"><img src="docs/images/report-code.png" alt="The diff of a file, with a note under a changed block: what changed, why, and its test run"></td>
  </tr>
  <tr>
    <td align="center"><sub>A part, and how it works inside</sub></td>
    <td align="center"><sub>The code, with a note under a block</sub></td>
  </tr>
</table>

**It can only say what the session shows.** A script reads the session log and git, and every sentence the agent writes must cite one of those facts, or the page drops it. Tests that were never run are listed as not checked, and anything the agent assumed without checking is listed too.

## How it works

```mermaid
flowchart LR
    A[Session log<br>and git diff] --> B[luseit facts]
    B --> C[The agent writes<br>the page's words]
    C --> D[luseit report<br>checks every claim]
    D --> E[One HTML page]
    E --> F[Beside the agent]
    E --> G[On the pull request]
```

## Install

You need [uv](https://docs.astral.sh/uv/). Add the skill:

```
npx skills add arincsener01/lucid-skill --skill luseit
```

The skill fetches the `luseit` package from PyPI on its own (through `uvx`). Nothing is added to your shell profile or PATH.

## Use

In Claude Code type `/luseit`, in Codex `$luseit`:

| You type | The report is on |
|---|---|
| `/luseit` | the work you just finished |
| `add X, then report` | that work, in the same message |
| `raporla` / "write up this run", as a message of its own | the message before it |
| `/luseit 2` | run number 2 of the session |
| `/luseit the login work` | the run whose request matches; the agent asks if several do |

The page is saved under `luseit/` in your project (git ignores that folder) and opens in your browser.

### From the terminal

To have a `luseit` command in your own terminal, install it as a tool. uv puts it on your PATH:

```
uv tool install luseit
```

| Command | What it does |
|---|---|
| `luseit runs` | lists the session's runs, numbered, with their requests |
| `luseit facts --run 2 --out facts.json` | the facts of run 2, as the agent reads them |
| `luseit report --run 2 --open` | a page of run 2's facts alone, without the agent's words |
| `luseit page .luseit/<run>.json --out page.html` | draws a run kept in `.luseit/` again |

Run them from the project folder: luseit finds that folder's newest Claude Code or Codex session. `--log` picks another session, and `--help` shows every option.

## Beside the agent

If [terminal-browser](https://github.com/zenbu-labs/terminal-browser) is installed, the page opens in a split right next to the agent. Read it, and ask the agent about anything on it while it still has the work in mind. Without it, the page opens in your default browser. Keyboard navigation works in both: `j`/`k` to move, Enter to open, `q` to go back.

## On the pull request

The same page can sit in the pull request's **Artifacts** tab, where reviewers decide.

1. Create a `.luseit/` folder in your repository. From then on, every report also writes the run there as `.luseit/<run>.json`. The agent commits it with the work.
2. Add this workflow:

```yaml
# .github/workflows/luseit.yml
name: luseit
on:
  pull_request:
    paths: [".luseit/**"]
permissions:
  contents: read
  pull-requests: write
jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: arincsener01/lucid-skill@main
```

On every push the action draws each run the pull request adds or changes, and publishes it under the same name, so each version stays tied to its commit. The Artifacts tab runs no JavaScript, so the action uses `--static`: Chrome draws every view once, and plain links open them.

## Before and after screenshots

A line about a screen can show it before and after the run, from screenshots the agent took or images it read. To have a "before" picture, ask the agent to take one before it changes the screen, for example with a line in your `CLAUDE.md`. By the time you ask for the report, the old screen is gone.

## Privacy

- The page masks common credentials, tokens, email addresses and the user name in home folder paths, and it hides the diff of sensitive files such as `.env` and `.npmrc`.
- Screenshots keep their pixels, and a secret in an unusual format can escape the patterns. Look at a page before you share it.
- The run file in `.luseit/` is masked the same way and has no screenshots. It keeps your request, because the request is the page's title.
- Keep `facts.json` local: it holds the path of your session log.

## Language

The agent writes the page in the language of your request. luseit's own labels ("Why", "Result", "Not checked") come in English and Turkish. Other languages get English labels.

## Release

1. Set the version in the one `uvx --from luseit==X.Y.Z` line of `skills/luseit/SKILL.md` and merge it.
2. Tag that commit on main `vX.Y.Z` and push the tag; the package version comes from the tag.
3. `uv run python -m pytest -q -p no:cacheprovider` (checks the pin is the tag), then `uv build` and `uv publish`.
