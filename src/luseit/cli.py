"""luseit: `facts` for the agent to read, `report` to turn its spec into one HTML file."""

import json
import shutil
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from luseit.facts.models import FactsDoc
from luseit.git.baseline import repo_root
from luseit.logs import environment_session, find_log
from luseit.privacy import mask, redact
from luseit.render.spec import RenderSpec
from luseit.report import agent_input, facts_of, file_name, pick, render, run_list
from luseit.web.export import page_file, run_file, static_page
from luseit.web.page import first_line

HELP = "Turn a coding agent's finished run into one page a person can follow."
app = typer.Typer(no_args_is_help=True, add_completion=False, help=HELP)
schema = typer.Typer(no_args_is_help=True, help="JSON schemas of luseit's inputs and outputs.")
app.add_typer(schema, name="schema")

Log = Annotated[
    Path | None,
    typer.Option(
        help="The session log. Default: this Claude Code or Codex "
        "session, else the newest Claude Code or Codex log of the current folder."
    ),
]
Session = Annotated[
    str | None,
    typer.Option(help="Session id. Defaults to the current Codex or Claude Code session."),
]
RunId = Annotated[
    str | None,
    typer.Option(
        "--run",
        help="Run number (`luseit runs`), id, or 'previous'. "
        "Default: the last run, or the one before a bare skill call.",
    ),
]
Base = Annotated[
    str | None,
    typer.Option(help="Commit to measure changes from. Default: HEAD at the run's start."),
]
# fmt: skip


def _log(log: Path | None, session: str | None) -> Path:
    try:
        cwd = Path.cwd()
        return find_log(cwd, log, session or (None if log else environment_session(cwd)))
    except LookupError as e:
        raise typer.BadParameter(str(e)) from e


def _pick(log: Path, run: str | None, base: str | None, until: datetime | None = None):
    try:
        return pick(log, run, base, until)
    except LookupError as e:
        raise typer.BadParameter(str(e)) from e


@app.command()
def facts(
    log: Log = None, session: Session = None, run: RunId = None, base: Base = None,
    out: Annotated[Path | None, typer.Option(help="Write here instead of stdout.")] = None,
) -> None:  # fmt: skip
    """The run's facts, short, for the agent to write its spec from."""
    p = _pick(_log(log, session), run, base)
    text = json.dumps(agent_input(p, facts_of(p)), ensure_ascii=False, indent=1) + "\n"
    if out:
        out.write_bytes(text.encode())
        typer.echo(str(out))
    else:
        _write_bytes(text)


@app.command()
def report(
    spec: Annotated[Path | None, typer.Option(help="The spec the agent wrote. "
                                              "None: a page of the facts alone.")] = None,
    facts: Annotated[Path | None, typer.Option(help="The `facts` output: "
                                               "report on the same run and base.")] = None,
    log: Log = None, session: Session = None, run: RunId = None, base: Base = None,
    out: Annotated[Path | None, typer.Option(help="The HTML file. "
                                             "Default: ./luseit/<run>.html")] = None,
    keep_spec: Annotated[bool, typer.Option(help="Keep a copy of the spec next to it.")] = False,
    open_: Annotated[bool, typer.Option("--open", help="Open the report.")] = False,
    static: Annotated[bool, typer.Option("--static", help="Every view drawn, no script: "
                                         "for a PR's Artifacts tab. Needs Chrome/Edge.")] = False,
) -> None:  # fmt: skip
    """Validate the spec against the run's facts and write the run as one HTML file."""
    until = None
    if facts:
        saved = json.loads(facts.read_text(encoding="utf-8"))["lucid"]
        log, run, base = Path(saved["log"]), saved["run"], saved["base"]
        until = datetime.fromisoformat(saved["until"]) if saved["until"] else None
    p = _pick(_log(log, session), run, base, until)
    raw = json.loads(spec.read_text(encoding="utf-8")) if spec else None
    (page, diffs), dropped, fell_back = render(p, raw)
    html = page_file(page, diffs)
    for d in dropped:  # the agent reads these and may fix its spec once
        typer.echo(mask(f"dropped {d.path}: {d.reason}"), err=True)
    if fell_back:
        typer.echo("no valid narrative: the page shows the facts alone", err=True)
    html = _static(html) if static else html
    target = out or Path("luseit") / file_name(p.run)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not out:  # git ignores the folder: old reports must not show as a later run's changes
        (target.parent / ".gitignore").write_text("*\n")
    target.write_bytes(html.encode())
    if keep_spec and spec:
        target.with_suffix(".spec.json").write_text(
            json.dumps(redact(raw), ensure_ascii=False, indent=2), encoding="utf-8"
        )
    typer.echo(str(target.resolve()))
    # A repository with a .luseit/ folder keeps each run as data, for its PR's page (PR Artifacts).
    if (root := repo_root(Path.cwd())) and (root / ".luseit").is_dir():
        saved = root / ".luseit" / Path(file_name(p.run)).with_suffix(".json")
        saved.write_text(json.dumps(run_file(page, diffs), ensure_ascii=False), encoding="utf-8")
        typer.echo(str(saved))
    if open_:
        open_report(target.resolve())


@app.command()
def runs(log: Log = None, session: Session = None) -> None:
    """The session's runs, numbered for `--run`: when each started, what was asked, files edited."""
    lines = [
        f"{n:>3}  {r.started_at.astimezone():%H:%M}  {first_line(r.prompt)[:70]:<70}  {files} files"
        for n, (r, files) in enumerate(run_list(_log(log, session)), 1)
    ]
    _write_bytes(mask("\n".join(lines)) + "\n")  # files: what its edit calls touched


@app.command("page")
def page_cmd(
    file: Annotated[Path, typer.Argument(help="A run kept in .luseit/ by `report`.")],
    out: Annotated[Path, typer.Option(help="The HTML file.")],
    static: Annotated[bool, typer.Option("--static", help="Every view drawn, no script.")] = False,
) -> None:  # fmt: skip
    """Draw a run kept in .luseit/ as one HTML file, with no session log or git at hand."""
    data = json.loads(file.read_text(encoding="utf-8"))
    html = page_file(data["page"], data["diffs"])
    html = _static(html) if static else html
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(html.encode())
    typer.echo(str(out.resolve()))


def _static(html: str) -> str:
    try:
        return static_page(html)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        raise typer.BadParameter(str(e), param_hint="--static") from e


def open_report(target: Path) -> None:
    """Prefer a terminal split where supported, retaining the ordinary browser fallback."""
    if terminal := shutil.which("terminal-browser"):
        try:
            proc = subprocess.Popen([terminal, "open", "--split", "right", str(target)])
            if proc.wait(timeout=5) == 0:
                return
        except subprocess.TimeoutExpired:
            return  # still running: it stays open with the page, the report must not wait on it
        except OSError:
            pass
    webbrowser.open(target.as_uri())


@schema.command("render")
def schema_render() -> None:
    """The JSON schema of the spec the agent writes (schemas/render-spec.schema.json)."""
    _write_bytes(render_schema())


@schema.command("facts")
def schema_facts() -> None:
    """The JSON schema of the full facts document."""
    _write_bytes(facts_schema())


def render_schema() -> str:
    return json.dumps(RenderSpec.model_json_schema(), indent=2, sort_keys=True) + "\n"


def facts_schema() -> str:
    return json.dumps(FactsDoc.model_json_schema(), indent=2, sort_keys=True) + "\n"


def _write_bytes(text: str) -> None:
    # Bytes, not text: Windows would turn \n into \r\n and break byte-identical output.
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode())
    sys.stdout.buffer.flush()
