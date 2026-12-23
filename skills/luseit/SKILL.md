---
name: luseit
description: Turns the work you just finished into one HTML page that a person who does not read code can follow (what was asked, what changed, how we know, and what needs their decision). Use it when the user asks for a report, summary or page of the finished work ("raporla", "rapor ver", "ne yaptığını göster", "özetle sayfa olarak", "show me what you did", "write up this run") or types /luseit.
---

# luseit

You report on your own finished work as a page. A script reads the session log, so every claim on the page must be backed by a fact the script found there. You write the words; the script checks them and drops anything no fact backs.

**The command.** Below, `LUSEIT` means exactly this (use `python -m`, not a `luseit` executable: some machines block it):

```
uvx --from luseit==0.1.0 python -m luseit
```

If `uv` is missing, tell the user to install it (https://docs.astral.sh/uv/) and stop.

If `uv` fails to open its cache (a sandbox, as in Codex, keeps it out of your home folder), run every `LUSEIT` command with the environment variable `UV_CACHE_DIR` set to a folder you can write, such as one in the temp folder.

## Steps

1. **Pick the run.** The report is on the work of one user message.
   - The user typed `/luseit` alone, or asked for the report in the same message as the work ("add X, then report"): pass nothing; the script picks it.
   - The user asked for the report in a message of its own, in plain words ("raporla"): add `--run previous`, so the report is on the message before it.
   - The user named a run (`/luseit 2`, `/luseit the login work`, "report the test fix"): run `LUSEIT runs`, which lists the session's runs numbered, with when each started, its prompt's first line and the files its edits touched. A number: add `--run <number>`. Words: pick the one run whose prompt they describe and add `--run <number>`; if none or more than one fits, show the user the candidates from the list and ask, never guess.
2. **Read the facts.** Write the files to a temporary folder **outside the repository** (files inside it would show up as changes):
   ```
   LUSEIT facts [--run previous] --out <tmp>/facts.json
   ```
   Read `<tmp>/facts.json`. It has `prompt`, `new_facts` (every fact, with `id`, `kind`, `summary`, `refs`, `data`), `run` (`state`, `mix`, `files`, `plan`), `tracked_mid_run`, `language` and `lucid` (which run and base; leave it as is).
   Check that the prompt matches the requested task. If it belongs to another session, select the correct log with `--log` before continuing. Check `notes` for missing changes. Keep masked values masked and never reconstruct credentials. Review screenshots for sensitive content before including them.
3. **Write the spec** to `<tmp>/spec.json` by the rules below.
4. **Make the page:**
   ```
   LUSEIT report --spec <tmp>/spec.json --facts <tmp>/facts.json --open
   ```
   It prints the page's path and opens it in a terminal-browser right split when available, otherwise in the default browser. Lines starting `dropped` on stderr are items no fact backed. If there are any, fix the spec once and run the command again; never more than once.
5. **Answer** with the page's path, in one line, and the dropped items you could not fix. The report command has already attempted to open it. The page's folder (`luseit/`) ignores itself in git: there is nothing to add to `.gitignore`. If the repository has a `.luseit/` folder, the command also prints a `.luseit/<run>.json` path: the run kept as masked data, without screenshots, for the pull request's page. Commit it with the work when you commit; if you do not commit, tell the user it is there.

## Be honest about your own work

You are describing your own work, and nobody checks your claims against the log afterwards. Do not make it look better than it was. If you did not run a test, say the work is not checked yet. If something failed or you gave up on part of it, say so. If you relied on something you never checked, write it as an `unverified_assumption` flag.

## Who reads it

Someone who does not read code. Plain words, no jargon. Group the work by purpose ("the login flow", "the tests"), not by file. Files and the diff are one click away on the page, so name a part's `files` and keep code out of its words.

Every run is told in three parts: WHY (what was asked, and the reason), WHAT CHANGED, and HOW WE KNOW. You write the first two. The page builds the third from the test runs in the facts; you only say in the narrative whether anything checked the work.

## Rules

- Say nothing the facts do not show. If you do not know, leave it out.
- Say that behavior changed only when a fact shows it: a test that now fails, an output that differs. Otherwise say it is not confirmed either way.
- Every item carries `refs`: ids of facts (`f1`, `f2`, ...) that back it. An item without refs, or with ids that do not exist, is dropped.
- `files` may only name files listed in `run.files`.
- In `run.files`, a file's `edits` (`defines`, `changes`, `now_calls`) are names read from its diff by pattern. They show how parts link (`a.py` now calls `unit_price`, which `b.py` defines), but a name can come from a string or a comment: never draw a link from them alone.
- `mix` counts lines, not effects: `moved` (moved unchanged), `test`, `added` (new code), `behavior` (every other edited line, which *may* change behavior). A `behavior` count is never evidence that behavior changed.
- A test that fails inside a command that breaks the code on purpose (a mutation check) is expected to fail.
- `tracked_mid_run` true: you do not know what happened before the first fact; never guess it.

**Language.** Write in the language of `prompt`; if that is unclear (only code, a path, too short), write in English. Names from the code, paths, commands and the values of fixed fields (`area`, `kind`, `type`, `stance`, `label`) stay as they are. Put the language's code (`en`, `tr`, ...) in `language`.

## The spec

```json
{
  "language": "tr",
  "narrative": {"text": "...", "refs": ["f1", "f7"]},
  "why": {"text": "...", "refs": ["f1"]},
  "impact": [{"area": "users", "text": "...", "refs": ["f4"]}],
  "flags": [{"kind": "unverified_assumption", "text": "...", "refs": ["f5"]}],
  "block": {"type": "none"},
  "marks": [{"text": "...", "kind": "underline", "refs": ["f7"]}],
  "asked": ["f9"],
  "notes": [{"file": "shop/discount.py", "line": "raise UnknownCode", "what": "...", "why": "...", "refs": ["f4"]}]
}
```

- `narrative`: at most 3 short sentences and 360 characters. The first is the page's headline: the outcome alone, at most 60 characters, no detail or "but". The rest is the page's "Result": whether anything is wrong (checks passed or failed, or nothing checked it), and what the user needs to do only if no flag says it.
- `why`: one short line, what was missing or wanted, in the user's terms, usually backed by the prompt fact. `null` for a bug fix, where the `chain`'s cause says it.
- `impact`: what changes in the product, at most 4 lines; `area` is `users`, `api`, `data`, `ops` or `risk`. Behavior the prompt did not ask for ends with "a behavior change you did not ask for" (in the answer's language).
  - When the behavior belongs to one part of the main picture, add `part` with the graph/chain node's exact `id` or the sequence participant's exact name. The line and part must share a successful edit fact of a file that part reaches. Omit `part` if the link is uncertain. Include a relevant test/build fact in the line's `refs` when there is one; a general test run does not prove one particular behavior. Example: `{"area": "users", "text": "Codes work at checkout.", "refs": ["f4", "f7"], "part": "checkout"}`.
  - A line about a screen may show it: `shot_before` and `shot_after` are ids of `screenshot` facts (pictures a tool's result carried: a screenshot you took, an image you read). Pick the picture of the screen before the change and the one after; leave `shot_before` empty if none shows the old screen (the page says it was not captured). At most 4 pictures on a page. The page is a file people pass around: never pick a picture showing a password, a token, or someone's personal data.
- `flags`: at most 3 one-line warnings worth the user's time:
  - `out_of_scope`: you changed something the prompt did not ask for. The page shows it as "Your decision" and ends it with a question ("Keep it?"): write a statement, not a question.
  - `unverified_assumption`: you relied on something you never checked (no test, read or fetch backs it). The page lists it under "Not checked".
  - Never write `irreversible`, `plan_mismatch` or `false_claim`: the script adds those from the facts.
- `asked`: ids of `irreversible_action` facts the user asked for, in this prompt or in a standing instruction of theirs ("commit, push and open a PR"). The page tells each as done, under the Result, instead of asking for a decision. Leave out any you did on your own judgment: those are the user's to decide.
- `block`: WHAT CHANGED as one picture, only when it shows the change more clearly than the narrative. Pick by the kind of work:
  - A few lines in one file, or anything the narrative says in full: `{"type": "none"}`. Never `none` for work over several files or steps.
  - Bug fix: `{"type": "chain", "steps": [nodes]}`, in order `cause` → `fix` → `proof` (the proof is usually a test run fact).
  - Refactor: when the facts show how the parts now link, a `graph` with `BEFORE` and `AFTER` groups and moved code as a `dashed` edge. When they show the parts but not the links: `{"type": "before_after", "before": [nodes], "after": [nodes]}` with `kind` `same` (moved), `changed` or `new`.
  - Parts that relate (code moved into a part the first now calls, a change through parts that call each other, a check guarding a part): `{"type": "graph", "direction": "TD", "nodes": [...], "edges": [...], "groups": [...]}`. At most 8 nodes (`id`, `title`, `kind` `new`/`changed`/`same`/`plain`, `refs`, `files`, optional `shape` `decision`, `group`, `before`, `after`), at most 12 edges (`source`, `target`, a few-word `label` such as "calls", `style` `solid`/`dashed`, `refs`), groups (`id`, `title`). An edge's refs must be edits or reads showing both ends link; otherwise use `before_after` or `tree`. `LR` only for a short chain.
  - A feature that adds a path through the code: `{"type": "sequence", "participants": [...], "messages": [...]}`. At most 4 participants in plain words, in the order they act; at most 8 messages (`id`, `title`, `sender`, `receiver`, `reply`, `refs`, `files`). A message not tied to a changed file is dropped. Draw only what the edits show; nobody ran this flow. `parts` (optional) says what a click on a participant opens: `{"name": <the participant>, "before", "after", "inside", "refs", "files"}`, the fields as below.
  - A feature over many files with no single path: `{"type": "tree", "root": {"title": ".", "children": [...]}}`, at most 5 leaves, each a group of files (`title`, `files`, `refs`).
  - Research or fact-check: `{"type": "sources", "items": [{"title", "url", "stance", "refs"}], "verdict": {"label", "text", "refs"}}`. `stance`: `supports`, `limits`, `contradicts`; `label`: `true`, `false`, `conditionally_true`, `unknown`. Give `url` only when a fact shows it.
  - Dependency upgrade or config change over several entries: `{"type": "table", "columns": [...], "rows": [{"cells": [...], "refs": [...]}]}`.
  - Long operation or migration (deploy, data migration, a long series of commands): `{"type": "timeline", "items": [{"title", "sub", "refs"}]}`. Not for a feature or fix that changes files.
  - A node is `{"id", "title", "sub", "kind", "refs", "files"}`; chain kinds are `cause`, `fix`, `proof`. At most 5 nodes unless said otherwise.
  - A click on a node opens it one level down. For a node that is a part of the product (not a test run or a source), add `before` and `after`: one short plain sentence each, what this part did before the run and what it does now, in the user's terms, no code names or paths ("No code field at checkout." / "A code field takes the discount off the total."). Leave `before` empty for a new part. Only what its `refs` show; the page lists its files and its test run below them.
  - `inside`: how such a part works, as a `graph` block of its own, drawn on that part's page. Optional, on at most 2 parts of the picture, and only where the edits add choices the home picture does not show ("Was a code typed?" yes / no, and what the user sees on each side); say the cases where nothing is told to the user too. Keep the home picture as full as it would be without it, and never repeat it here: when there are no choices to add, leave `inside` out. Choices are nodes with `shape` `decision`, their answers the edges' `label`s. Same rules and limits as any `graph`; its boxes open the code, so give them `files` and no `before`, `after` or `inside`.
  - To open the relevant change directly from an inner box, add `"focus": {"file": "shop/discount.py", "hunk": "a01b2c3d4e"}`. Copy the path and exact hunk id from `run.files[].hunks` and cite the successful edit in `refs`. The symbol and line number are hints. If unsure, omit focus and keep the file link. Other nodes, sequence parts and messages accept the same field.
- `marks`: at most 2 phrases the page draws by hand, each copied word for word from inside one sentence of `narrative`, `why`, an `impact` line or an `out_of_scope` flag:
  - `underline`: a phrase a test or build run proves; its refs include a passing run of that kind with no later run that did not pass.
  - `circle`: a part the user should look at (refs the edit of that file).
  - `bracket`: something you relied on but never said; the same words as the whole text of one of your `unverified_assumption` flags.
  - Do not use `strike`: it needs a check of claims this page does not have. An empty list is fine.
- Give each inner box the specific files it explains, especially when one edit touches several files. The page can infer a code link when a successful edit supports one file with one changed block. When multiple blocks fit, keep the file link or supply an exact verified focus.
- Cite related test/build and edit facts in each impact, part or note's `refs`. The page preserves their recorded order, separates test and build, and labels shared checks as general evidence. A general test result does not establish coverage of a particular behavior.
- `notes`: at most 5, only for files with real logic changes (skip tests, docs and one-line edits). Choose a line fragment unique to one changed block. Each tells one changed block of a file one level below its lines; a reader opens it by clicking that block in the diff:
  - `file`: a path from `run.files`; `line`: a few words copied exactly from one added or removed line of the block (a note whose words no changed line holds is dropped).
  - `what`: one plain sentence, what this block does now, no code names. `why`: optional, your reason, in one sentence; the page marks it as your words, not checked.
  - `refs`: the edit of that file, and the test run that exercises this block if one does. Shared checks appear as general evidence.

`LUSEIT schema render` prints the full JSON schema, if you need it.
