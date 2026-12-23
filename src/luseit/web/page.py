"""One run as the page draws it (LS-07): a headline, why and the result, what the user must
decide, what was not checked, the plan, one picture, and views to open one at a time.

Everything here comes from facts luseit read or from the validated spec; a view the facts cannot
back is left out, never filled in. Text from the agent and the model goes out as data, and the
page prints it as plain text. Diff views share one set of lines per file.

Views are addressed by id: "map", "claims", "where", "impact", "file:<path>",
"test:<fact id>", "need:<n>", and "part:<id>" for what a part of the picture opens.

Each click goes one level down (NAR-79): the picture, a part (before and after, in the agent's
words, and how it works inside when the home picture does not show it), a file's lines (the diff),
the facts.
"""

import re
from datetime import datetime

from luseit.facts.irreversible import reversibility
from luseit.git.diff import FileChange
from luseit.i18n import TABLES, tr, ui
from luseit.models import Message, ToolCall
from luseit.plan.check import check
from luseit.plan.extract import extract
from luseit.render.fallback import proof_runs, test_runs
from luseit.render.spec import ImpactLine, RenderSpec
from luseit.render.validate import SENTENCE_END, same_words
from luseit.runs.bus import Run
from luseit.web.drawing import drawing, part_views

TAG = re.compile(r"^</?[\w-]+[^>]*>$")
OPENED = {  # what the agent opened with gh, as (kind, the command, the URL gh printed)
    "PR": ("gh pr create", re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)")),
    "ISSUE": ("gh issue create", re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/issues/(\d+)")),
}
TITLE_CHARS = 40
HARNESS = {"claude_code": "Claude Code", "codex": "Codex"}
NEEDS = ("irreversible", "false_claim", "out_of_scope", "plan_mismatch")  # most urgent first
# The notes a run's status needs; "live" needs none.
STATUS = {"basic": "status.basic", "paused": "status.paused", "finishing": "finishing",
          "waiting": "waiting"}  # fmt: skip
MAX_NEXT = 3  # a part's files one level down; the rest are in "where"


def first_line(prompt: str) -> str:
    """The prompt's first line of words: a wrapper tag such as <pasted_content> is skipped."""
    lines = (ln.strip() for ln in prompt.splitlines())
    return next((ln for ln in lines if ln and not TAG.match(ln)), "")


def short_title(prompt: str, language: str = "en") -> str:
    """A run's title: its first line, cut to TITLE_CHARS at a word."""
    line = " ".join(first_line(prompt).split()) or tr(language, "no_prompt")
    if len(line) <= TITLE_CHARS:
        return line
    cut = line[: TITLE_CHARS - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut[TITLE_CHARS // 2 :] else cut) + "…"


def links(events: list[Message | ToolCall]) -> list[tuple[str, str, str]]:
    """The pull requests and issues the agent opened in the run (`gh pr create` and
    `gh issue create` print their URL): ("PR", "#25", url), in order. Read from the log."""
    found = [
        (kind, f"#{m.group(1)}", m.group(0))
        for e in events
        if isinstance(e, ToolCall) and e.command
        for kind, (command, url) in OPENED.items()
        if command in e.command
        for m in url.finditer(e.output_tail)
    ]
    return list(dict.fromkeys(found))


def cost_line(spent, language: str) -> str:
    """What luseit's own report cost, at API list prices: at least, as its last reply is
    written after the page."""
    if not spent:
        return ""
    model, used = spent
    dot = lambda x: x.replace(".", tr(language, "page.decimal"))  # noqa: E731
    if used.usd is None:
        amount = tr(language, "page.cost.tokens", m=dot(f"{used.tokens / 1e6:.1f}"))
    else:
        amount = tr(language, "page.cost.usd", x=dot(f"{used.usd:.2f}"))
    return tr(language, "page.cost", model=model or "?", amount=amount)


def row(run: Run, language: str, status: str | None) -> dict:
    """The run as luseit's run list had it (server._row): what the page reads of it."""
    return {
        "id": run.run_id,
        "title": short_title(run.prompt, language),
        "active": run.ended_at is None,
        "started_at": run.started_at.isoformat(),
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
        "followed": True,
        "status": status,
    }


def duration(start: datetime, end: datetime | None, language: str = "en") -> str:
    minutes = int(((end or datetime.now(start.tzinfo)) - start).total_seconds() // 60)
    return tr(language, "page.minutes", n=minutes) if minutes else tr(language, "page.minutes.zero")


def _file_of(fact: dict) -> list[str]:
    return [x["id"] for x in fact.get("refs", []) if x["type"] == "file"]


def _stat(change) -> str:
    return f"+{change.added} −{change.removed}"


def _gist(change, language: str = "en") -> str:
    status = f"page.gist.{change.status}"
    return tr(language, status) if status in TABLES["en"] else change.status


def _files(changes, language: str = "en") -> list[dict]:
    return [
        {"path": c.path, "gist": _gist(c, language), "stat": _stat(c), "view": f"file:{c.path}"}
        for c in changes
    ]


def _opener(changes, facts: dict, views: dict, language: str = "en"):
    """What a part of the picture opens, with the facts it rests on: the diff of its changed
    file, the list of them when there are more, else (a box) its test run. Nothing: None, and
    the page does not let it be clicked. A part's files are the ones it names, or the ones its
    facts touched."""
    by_path = {c.path: c for c in changes}

    def opens(
        key, title, behind, tests, words=("", "", ""), inside=None, *, focus=None
    ) -> str | None:
        refs = list(dict.fromkeys(r for _, rs in behind for r in rs))
        paths = [p for fs, rs in behind
                 for p in fs or [p for r in rs for p in _file_of(facts.get(r, {}))]]  # fmt: skip
        mine = [by_path[p] for p in dict.fromkeys(paths) if p in by_path]
        sub, before, after = words
        links = [[c.path, f"file:{c.path}"] for c in mine]
        target = None
        if focus and any(c.path == focus.file for c in mine):
            # Keep each box's title and evidence even when two boxes share the same hunk.
            target = f"code:{key}:{focus.hunk}"
            full = f"file:{focus.file}"
            others = [link for link in links if link[1] != full]
            views[target] = {
                **views[full],
                "title": title,
                "takeaway": focus.file,
                "refs": refs,
                "focus": focus.hunk,
                "next": [[tr(language, "page.next.full"), full], *others],
            }
            links = [[focus.file, target], *others]
        if before or after or inside:  # the part in words; below it, its files and own test run
            runs = [f"test:{r}" for r in refs if f"test:{r}" in views]
            views[f"part:{key}"] = {
                "kind": "impact",
                "title": title,
                "takeaway": sub,
                "rows": [{"area": tr(language, f"page.row.{a}"), "text": t, "refs": []}
                         for a, t in (("before", before), ("after", after)) if t],
                "refs": refs,
                "next": links[:MAX_NEXT]
                + [[tr(language, "page.next.test"), r] for r in runs[:1]],
            }  # fmt: skip
            if inside:  # its boxes go straight to the code: no words of their own in between
                views[f"part:{key}"]["drawing"] = drawing(
                    inside,
                    lambda k, title, behind, *_, focus=None: opens(
                        f"{key}.{k}", title, behind, True, focus=focus
                    ),
                )
                views[f"part:{key}"]["illustration"] = _illustration(inside, language)
            return f"part:{key}"
        if target:
            return target
        if not mine:
            return next((f"test:{r}" for r in refs if tests and f"test:{r}" in views), None)
        if len(mine) == 1:
            c = mine[0]
            view = {**views[f"file:{c.path}"],
                    "takeaway": f"{c.path} · {_gist(c, language)} · {_stat(c)}"}  # fmt: skip
        else:
            view = {"kind": "where", "takeaway": tr(language, "page.where.files", n=len(mine)),
                    "files": _files(mine, language)}  # fmt: skip
        views[f"part:{key}"] = {**view, "title": title, "refs": refs}
        return f"part:{key}"

    return opens


def _own_runs(views: dict) -> None:
    """A test run every part leans on says nothing about any one of them: it stays on the
    home page's proof line, not under each part."""
    parts = [v for k, v in views.items() if k.startswith("part:") and "next" in v]
    if len(parts) < 2:
        return
    runs = [{to for label, to in v["next"] if to.startswith("test:")} for v in parts]
    shared = set.intersection(*runs)
    for v in parts:
        v["next"] = [n for n in v["next"] if n[1] not in shared]


def _question(flag, language: str) -> str:
    """The flag's text, ended with what the user is asked about it."""
    text = flag.text.strip()
    keep = flag.kind in ("out_of_scope", "plan_mismatch")
    return f"{text}{'' if text.endswith(('.', '!', '?', '…')) else '.'} " + (
        tr(language, "ask.keep") if keep else tr(language, "ask.ok")
    )


def _decision(flag, act: dict | None, language: str) -> dict:
    """What the user can tell the agent about a flag. luseit never acts on the agent: each
    option is an instruction to copy. An irreversible action shows the command it was found
    in; once done, there is nothing left to stop, only to ask how it could be undone."""
    kind = flag.kind if flag.kind in ("irreversible", "false_claim", "plan_mismatch") else "other"
    data = (act or {}).get("data") or {}
    done = ["fine", "revert"] if not data.get("pending") else ["check"]
    names = {"irreversible": done, "false_claim": ["correct"]}.get(flag.kind, ["keep", "undo"])
    word = lambda key, **kw: tr(language, f"page.decision.{key}", **kw)  # noqa: E731
    options = [
        (
            word(n),
            word(f"{n}.effect"),
            "" if n in ("keep", "fine") else word(f"{n}.instr", text=flag.text),
        )
        for n in names
    ]
    return {
        "kind": "decision",
        "title": word("title"),
        "takeaway": word(f"why.{kind}"),
        "question": _question(flag, language),
        "command": data.get("detail", "") if flag.kind == "irreversible" else "",
        "options": [{"label": a, "effect": b, "instr": c} for a, b, c in options],
        "refs": flag.refs,
    }


CHECKS = ("test_run", "build_run")


def _status(fact: dict) -> str:
    status = (fact.get("data") or {}).get("status")
    return status if status in ("passed", "failed") else "unknown"


def _test(fact: dict, language: str = "en") -> dict:
    status = _status(fact)
    passed = status == "passed"
    return {
        "kind": "test",
        "title": fact["summary"],
        "takeaway": tr(language, f"page.test.{status}"),
        "passed": passed,
        "status": status,
        "check": tr(language, f"page.check.{fact['kind']}"),
        "refs": [fact["id"]],
    }


def evidence_history(
    key: str,
    refs: list[str],
    facts: dict,
    views: dict,
    language: str,
    *,
    general: bool = False,
    shared: set[str] | frozenset[str] = frozenset(),
) -> str | None:
    """Only cited edits and checks, in recorded order. A reference is not a coverage claim."""
    selected = [f for f in facts.values() if f["id"] in refs and f["kind"] in (*CHECKS, "edit")]
    if not any(f["kind"] in CHECKS for f in selected):
        return None
    rows = []
    for f in selected:
        fid, kind = f["id"], f["kind"]
        row = {
            "ref": fid,
            "kind": kind,
            "label": tr(language, f"page.check.{kind}"),
            "title": f["summary"],
            "detail": "",
        }
        if kind in CHECKS:
            row["status"] = _status(f)
            row["detail"] = tr(language, f"page.test.{row['status']}")
            if fid in shared:
                row["label"] = tr(language, "page.check.shared", kind=row["label"])
            row["view"] = f"test:{fid}"
            views.setdefault(row["view"], _test(f, language))
        elif not (f.get("data") or {}).get("failed"):
            paths = list(dict.fromkeys(p for p in _file_of(f) if f"file:{p}" in views))
            if len(paths) == 1:
                row["view"] = f"file:{paths[0]}"
            elif paths:
                row["next"] = [[p, f"file:{p}"] for p in paths]
        rows.append(row)
    target = f"history:{key}"
    views[target] = {
        "kind": "history",
        "title": tr(language, "page.history.title"),
        "takeaway": tr(language, "page.history.run" if general else "page.history.related"),
        "scope": tr(language, "page.history.scope"),
        "rows": rows,
        "refs": [r["ref"] for r in rows],
    }
    return target


def _impact_rows(impact: list[ImpactLine], parts: dict[str, str], facts: dict, views: dict,
                 events: list, language: str) -> list[dict]:  # fmt: skip
    """One path to the part or code, and one to a referenced check, when they exist."""
    rows = []
    shared = {
        r for line in impact for r in line.refs if sum(r in other.refs for other in impact) > 1
    }
    for i, line in enumerate(impact):
        next_views = []
        target = parts.get(line.part)
        if target and target in views:
            label = "code" if views[target]["kind"] == "diff" else "part"
            next_views.append([tr(language, f"page.impact.{label}"), target])
        else:
            # Without an explicit part, a single changed file reached by successful edits
            # is still worth opening. A shared test or prompt does not pick a file.
            files = {
                path for ref in line.refs if (fact := facts.get(ref, {})).get("kind") == "edit"
                and not (fact.get("data") or {}).get("failed")
                for path in _file_of(fact) if f"file:{path}" in views
            }  # fmt: skip
            if len(files) == 1:
                next_views.append([tr(language, "page.impact.code"), f"file:{next(iter(files))}"])

        history = evidence_history(f"impact:{i}", line.refs, facts, views, language, shared=shared)
        if history:
            next_views.append([tr(language, "page.history.link"), history])
        row = {"area": ui(language).get(f"area.{line.area}", line.area),
               "text": line.text, "refs": line.refs,
               "shots": _shots(line, facts, events, language)}  # fmt: skip
        if next_views:
            row["next"] = next_views
        rows.append(row)
    return rows


def _illustration(block, language: str = "en") -> str:
    """What the picture draws that no fact backs: the page says so under it."""
    word = lambda key: tr(language, f"page.ill.{key}")  # noqa: E731
    if block.type in ("chain", "timeline"):
        steps = block.steps if block.type == "chain" else block.items
        return word("arrows") if len(steps) > 1 else ""
    if block.type == "before_after":
        return word("frames_arrow")
    if block.type == "sequence":
        used = {p for m in block.messages for p in (m.sender, m.receiver)}
        return ", ".join(p for p in block.participants if p not in used)
    if block.type == "graph":
        return word("frames") if block.groups else ""
    if block.type == "tree":
        return word("groups") if any(_made_up(c) for c in block.root.children) else ""
    return ""


def _made_up(node) -> bool:
    """A group whose name is not a folder all its files are in, or that holds such a group."""
    if not node.children:
        return False
    paths, todo = [], list(node.children)
    while todo:
        n = todo.pop()
        paths += n.files
        todo += n.children
    real = paths and all(node.title.strip("/") in p.split("/")[:-1] for p in paths)
    return not real or any(_made_up(c) for c in node.children)


def _target(mark, facts: dict, views: dict, proof: set[str]) -> str | None:
    """The view a mark opens, checked again on what is known now: a run that still proves it,
    the changed file to look at, the claim that is not true or was never said. None: it is
    not drawn."""
    if mark.kind == "underline":
        found = [f"test:{r}" for r in mark.refs if r in proof]
    elif mark.kind == "circle":
        paths = [p for r in mark.refs for p in _file_of(facts.get(r, {}))]
        found = [f"file:{p}" for p in paths] + ["where"]
    else:
        tone = "bad" if mark.kind == "strike" else "unsaid"
        rows = views.get("claims", {}).get("rows", [])
        said = any(r["tone"] == tone and same_words(mark.text, r["said"]) for r in rows)
        found = ["claims"] if said else []
    return next((v for v in found if v in views), None)


def _shots(line, facts: dict, events: list, language: str) -> list[dict]:
    """The line's before / after pictures as the page shows them. An after with no before
    says so: the old screen is gone once the run changed it."""
    if not (line.shot_before or line.shot_after):
        return []
    calls = {e.id: e for e in events if isinstance(e, ToolCall)}
    out = []
    for side, fid in (("before", line.shot_before), ("after", line.shot_after)):
        fact = facts.get(fid)
        ref = fact["refs"][0] if fact else {}
        call = calls.get(ref.get("id"))
        label = tr(language, f"page.row.{side}")
        if call is None or int(ref.get("detail") or 0) >= len(call.images):
            if side == "before":
                out.append({"label": label, "src": "", "caption": tr(language, "page.shot.none")})
            continue
        media, data = call.images[int(ref.get("detail") or 0)]
        at = datetime.fromisoformat(fact["ts"]).astimezone().strftime("%H:%M")
        name = fact["data"].get("source", "").rsplit("/", 1)[-1]  # a file's name, not its folder
        out.append({"label": label, "src": f"data:{media};base64,{data}",
                    "caption": f"{name} · {at}"})  # fmt: skip
    return out


def build(run: Run, harness: str, facts: dict, spec: RenderSpec | None, status: str,
          changes: list[FileChange], events: list, language: str, row: dict) -> dict:  # fmt: skip
    """One run's page from what luseit's Hub gave it, now passed in: the facts, the validated
    spec (with the facts' own flags), the files changed and the run's events. No independent
    check of the agent's claims: the claims view comes from unverified_assumption flags."""
    run_facts = facts
    base = {
        "agent": run.agent_id,
        "harness": HARNESS.get(harness, harness),
        "run": row,
        # when it started: a run picked from `luseit runs` may not be the last one
        "duration": f"{run.started_at.astimezone():%H:%M} · "
        + duration(run.started_at, run.ended_at, language),
        "language": language,
        "ui": ui(language),
        "headline": short_title(run.prompt, language),
        "why": "",
        "result": "",
        "marks": [],
        "status": None,
        "status_text": "",
        "proof": "",
        "needs": [],
        "done": [],  # irreversible actions the user asked for, told as done
        "report": None,
        "checking": False,
        "plan": None,
        "picture": None,
        "lenses": [],
        "views": {},
        "facts": {},
        "links": [{"kind": k, "ref": r, "url": u} for k, r, u in links(events)],
    }
    first, *rest = SENTENCE_END.split(spec.narrative.text.strip()) if spec else [""]
    facts = {f["id"]: f for f in run_facts.get("facts", [])}
    flags = spec.flags if spec else []
    views: dict[str, dict] = {}

    for c in changes:
        views[f"file:{c.path}"] = {
            "kind": "diff",
            "title": c.path,
            "takeaway": f"{_gist(c, language)} · {_stat(c)}",
            "file": c.path,
            "binary": c.binary,
        }
    if changes:
        views["where"] = {
            "kind": "where",
            "title": tr(language, "page.where.title"),
            "takeaway": tr(language, "page.where.files", n=len(changes)),
            "files": _files(changes, language),
        }

    tests = test_runs(run_facts)
    all_checks = [f for f in facts.values() if f["kind"] in CHECKS]
    views.update({f"test:{t['id']}": _test(t, language) for t in all_checks})
    if all_checks:
        evidence_history("run", list(facts), facts, views, language, general=True)
        for t in all_checks:
            views[f"test:{t['id']}"]["next"] = [[tr(language, "page.history.link"), "history:run"]]

    files = {c.path for c in changes}
    picture = drawing(spec.block, _opener(changes, facts, views, language)) if spec else None
    _own_runs(views)
    parts = {k: v for k, v in views.items() if k.startswith(("part:", "code:"))}
    shared = {
        r
        for v in parts.values()
        for r in v.get("refs", [])
        if sum(r in other.get("refs", []) for other in parts.values()) > 1
    }
    for key, view in parts.items():
        if history := evidence_history(
            key, view.get("refs", []), facts, views, language, shared=shared
        ):
            view["next"] = [n for n in view.get("next", []) if not n[1].startswith("test:")]
            view["next"].append([tr(language, "page.history.link"), history])
    if picture:
        views["map"] = {
            "kind": "diagram",
            "title": tr(language, "page.map.title"),
            "takeaway": tr(language, "page.map.takeaway"),
            "drawing": picture,
            "illustration": _illustration(spec.block, language),
            "refs": spec.narrative.refs,
            "next": [[tr(language, "page.where.title"), "where"]] if changes else [],
        }

    claims = []  # no independent check (luseit's narrator/verify.py): the agent wrote the spec
    unsaid = [f for f in flags if f.kind == "unverified_assumption"]
    tone = {"backed": "ok", "contradicted": "bad", "unbacked": "open", "unverifiable": "open"}
    if claims or unsaid:
        rows = [
            {"said": c.text, "tone": tone[c.verdict], "ev": c.why, "refs": c.refs} for c in claims
        ] + [{"said": f.text, "tone": "unsaid", "ev": "", "refs": f.refs} for f in unsaid]
        views["claims"] = {
            "kind": "claims",
            "title": tr(language, "page.claims.title"),
            "takeaway": tr(language, "page.claims.takeaway"),
            "rows": rows,
            "refs": sorted({r for row in rows for r in row["refs"]}),
        }
        count = lambda v: sum(c.verdict == v for c in claims)  # noqa: E731
        base["report"] = {
            "hold": count("backed"),
            "wrong": count("contradicted"),
            "open": count("unbacked") + count("unverifiable"),
            "unsaid": len(unsaid),
        }

    if spec and spec.impact:
        views["impact"] = {
            "kind": "impact",
            "title": tr(language, "page.impact.title"),
            "takeaway": spec.impact[0].text,
            "rows": _impact_rows(
                spec.impact, part_views(spec.block, picture), facts, views, events, language
            ),  # fmt: skip
            "refs": sorted({r for m in spec.impact for r in m.refs}),
        }

    needs = sorted((f for f in flags if f.kind in NEEDS), key=lambda f: NEEDS.index(f.kind))
    for i, f in enumerate(needs):
        act = next(
            (facts[r] for r in f.refs if facts.get(r, {}).get("kind") == "irreversible_action"),
            None,
        )
        if act:  # in the reader's words, not the command line it was found in
            data = act.get("data") or {}
            key = (
                "page.irr.force"
                if data.get("detail") == "force push"
                else f"page.irr.{data.get('rule')}"
            )
            if key in TABLES["en"]:
                f = f.model_copy(update={"text": tr(language, key)})
        if act and spec and act["id"] in spec.asked:
            base["done"].append(tr(language, "page.asked", what=f.text))
            continue
        views[f"need:{i}"] = _decision(f, act, language)
        files = [p for r in f.refs for p in _file_of(facts.get(r, {})) if f"file:{p}" in views]
        views[f"need:{i}"]["next"] = [[p, f"file:{p}"] for p in dict.fromkeys(files)][:MAX_NEXT]
        base["needs"].append({"text": _question(f, language), "view": f"need:{i}"})

    passed = sum((t.get("data") or {}).get("status") == "passed" for t in tests)
    base["proof"] = (
        tr(
            language,
            "page.proof" if all(t["kind"] == "test_run" for t in tests) else "page.proof.checks",
            passed=passed,
            total=len(tests),
        )
        if tests
        else tr(language, "page.proof.none")
    )

    plan = extract(events)
    if plan.source != "none" and plan.steps:
        steps = []
        for s, step in zip(plan.steps, check(plan, events, reversibility), strict=True):
            to = next((f"file:{p}" for p in step.files if p in files), None)
            missing = step.evidence is not None and step.evidence.value == "missing"
            steps.append({
                "text": s.text, "done": s.status.value == "completed",
                "note": tr(language, "page.plan.missing") if missing else "", "view": to,
            })  # fmt: skip
        base["plan"] = {"source": plan.source, "steps": steps}

    # A mark may rest on a run older than the latest ones shown above.
    marks, proof = spec.marks if spec else [], proof_runs(run_facts)
    for r in sorted({r for m in marks if m.kind == "underline" for r in m.refs} & proof):
        views.setdefault(f"test:{r}", _test(facts[r], language))

    used = {r for v in views.values() for r in v.get("refs", [])}
    base.update(
        # The narrative's first sentence is the headline; why and the rest (result) read below it.
        headline=first or base["headline"],
        why=spec.why.text if spec and spec.why else "",
        result=" ".join(rest),
        marks=[
            {"text": m.text, "kind": m.kind, "view": to}
            for m in marks
            if (to := _target(m, facts, views, proof))
        ],
        status=status,
        status_text=tr(language, STATUS[status]) if status in STATUS else "",
        checking=False,
        picture="map" if picture else "where" if changes else None,
        lenses=[
            [tr(language, f"page.lens.{v}"), v] for v in ("claims", "where") if v in views
        ],  # fmt: skip
        views=views,
        facts={r: [facts[r]["kind"], facts[r]["summary"]] for r in sorted(used) if r in facts},
    )
    return base
