# luseit

**Understand what your coding agent did, as deep as you want to go.**

luseit turns a finished Claude Code or Codex run into one page. It starts at the highest level, one sentence on what changed, and opens one click at a time down to the lowest: the changed lines and the test runs behind them. Someone who does not read code can stop after the first sentence. A reviewer can follow a box in the diagram down to the exact block that changed. It is the same page with the same facts at every level, so everyone reads the same story at the depth they need.

The page goes where the work is judged: beside your agent the moment it finishes, and in the pull request's **Artifacts** tab, where reviewers decide.

<p align="center">
  <img src="docs/images/report-home.png" alt="A luseit report: the outcome as a headline, why and result rows, a decision box and a diagram of the parts that changed" width="640">
</p>

<sub>A sample report: a small database that no longer breaks when a write is cut off halfway.</sub>

## Read as deep as you want

Each level answers one question and links to the level below it. Stop wherever you have your answer.

| | Level | The question it answers | What you see |
|---|---|---|---|
| 1 | **Outcome** | What happened, and do I need to act? | A headline, why it was asked, the result, and what needs your decision. |
| 2 | **Impact** | What changes for the people who use it? | One line per change, with before and after screenshots when there are any. |
| 3 | **Parts** | Which parts changed, and how do they connect? | A diagram of the parts and their links. Click a box to open it. |
| 4 | **Inside a part** | How does this part work now? | What it did before, what it does now, and its flow or sequence inside. |
| 5 | **Code** | Which lines did it, and why? | The diff of each file, with a plain note under the blocks that matter. |
| 6 | **Evidence** | How do we know it works? | The test and build runs in the order they ran, and what was never checked. |

<table>
  <tr>
    <td width="50%"><img src="docs/images/report-part.png" alt="Level 4: a part of the run, before and after in one sentence each, and a sequence diagram of how it works inside"></td>
    <td width="50%"><img src="docs/images/report-code.png" alt="Level 5: the diff of a file, with a note under a changed block: what changed, why, and its test run"></td>
  </tr>
  <tr>
    <td align="center"><sub>Level 4: a part, and how it works inside</sub></td>
    <td align="center"><sub>Level 5: the code, with a note under a block</sub></td>
  </tr>
</table>

Because the levels are linked, a sentence you doubt is a few clicks from the code and the runs behind it.

**It can only say what the session shows.** A script reads the session log and git, and every sentence the agent writes must cite one of those facts, or the page drops it. Tests that were never run are listed as not checked, and anything the agent assumed without checking is listed too.

## Where you read it

### Beside your agent, the moment it finishes

If [terminal-browser](https://github.com/zenbu-labs/terminal-browser) is installed, the page opens in a split right next to the agent. Read it, and ask the agent about anything on it while it still has the work in mind. Without it, the page opens in your default browser. Keyboard navigation works in both: `j`/`k` to move, Enter to open, `q` to go back.

### In the pull request, where reviewers decide

GitHub pull requests have an **Artifacts** tab, beside the conversation and the changed files. luseit publishes the report there, so a reviewer reads what the agent did, at any depth, without leaving the pull request or installing anything.

- **Updated on every push.** Each push publishes a new version under the same name, tied to its commit. Earlier versions stay, so you can see how the work changed during review.
- **The same page, every level.** The Artifacts tab runs no JavaScript, so luseit draws every view in advance (`report --static`). The links still open each level, and the browser's Back button returns.
- **Masked before it is committed.** The published run is masked like the page, and screenshots stay out of it (see [Privacy](#privacy)).

Set it up once per repository:

1. Create a `.luseit/` folder. From then on, every report also writes the run there as `.luseit/<run>.json`, and the agent commits it with the work.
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

On a pull request that adds or changes a run in `.luseit/`, the action draws it with Chrome and publishes it as `luseit-<run>`.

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
| "write up this run", as a message of its own | the message before it |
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

## Before and after screenshots

A line about a screen can show it before and after the run, from screenshots the agent took or images it read. To have a "before" picture, ask the agent to take one before it changes the screen, for example with a line in your `CLAUDE.md`. By the time you ask for the report, the old screen is gone.

## Privacy

- The page masks common credentials, tokens, email addresses and the user name in home folder paths, and it hides the diff of sensitive files such as `.env` and `.npmrc`.
- Screenshots keep their pixels, and a secret in an unusual format can escape the patterns. Look at a page before you share it.
- The run file in `.luseit/` is masked the same way and has no screenshots. It keeps your request, because the request is the page's title.
- Keep `facts.json` local: it holds the path of your session log.

## Language

The agent writes the page in the language of your request. luseit's own labels ("Why", "Result", "Not checked") follow it where luseit has a translation, and are in English otherwise.

## Release

1. Set the version in the one `uvx --from luseit==X.Y.Z` line of `skills/luseit/SKILL.md` and merge it.
2. Tag that commit on main `vX.Y.Z` and push the tag; the package version comes from the tag.
3. `uv run python -m pytest -q -p no:cacheprovider` (checks the pin is the tag), then `uv build` and `uv publish`.
