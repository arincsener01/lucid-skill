"""One run as the page draws it (LS-07): a headline, what needs the user, the agent's report
checked, the plan, one picture, and views to open one at a time.

Everything here comes from facts luseit read or from the validated spec; a view the facts cannot
back is left out, never filled in. Text from the agent and the model goes out as data, and the
page prints it as plain text. Diffs stay out: the page asks /diff for a file when it opens it.

Views are addressed by id: "map", "claims", "where", "impact", "summary", "file:<path>",
"test:<fact id>", "need:<n>", and "part:<id>" for what a part of the picture opens.
"""

from datetime import datetime

from lucid_skill.hub import Hub, short_title
from lucid_skill.i18n import tr
from lucid_skill.render.fallback import proof_runs, test_runs
from lucid_skill.render.validate import SENTENCE_END, same_words
from lucid_skill.runs.bus import Run
from lucid_skill.web.drawing import drawing

HARNESS = {"claude_code": "Claude Code", "codex": "Codex"}
NEEDS = ("irreversible", "false_claim", "out_of_scope", "plan_mismatch")  # most urgent first
# The notes a run's status needs; "live" needs none.
STATUS = {"basic": "status.basic", "paused": "status.paused", "finishing": "finishing",
          "waiting": "waiting"}  # fmt: skip
FILE_STATUS = {"A": "new", "M": "changed", "D": "deleted", "R": "renamed"}


def duration(start: datetime, end: datetime | None) -> str:
    # Minutes only: a live run's page is sent again whenever this text changes.
    minutes = int(((end or datetime.now(start.tzinfo)) - start).total_seconds() // 60)
    return f"{minutes} min" if minutes else "under a minute"


def _file_of(fact: dict) -> list[str]:
    return [x["id"] for x in fact.get("refs", []) if x["type"] == "file"]


def _stat(change) -> str:
    return f"+{change.added} −{change.removed}"


def _gist(change) -> str:
    return FILE_STATUS.get(change.status, change.status)


def _files(changes) -> list[dict]:
    return [
        {"path": c.path, "gist": _gist(c), "stat": _stat(c), "view": f"file:{c.path}"}
        for c in changes
    ]


def _opener(changes, facts: dict, views: dict):
    """What a part of the picture opens, with the facts it rests on: the diff of its changed
    file, the list of them when there are more, else (a box) its test run. Nothing: None, and
    the page does not let it be clicked. A part's files are the ones it names, or the ones its
    facts touched."""
    by_path = {c.path: c for c in changes}

    def opens(key, title, behind, tests) -> str | None:
        refs = list(dict.fromkeys(r for _, rs in behind for r in rs))
        paths = [p for fs, rs in behind
                 for p in fs or [p for r in rs for p in _file_of(facts.get(r, {}))]]  # fmt: skip
        mine = [by_path[p] for p in dict.fromkeys(paths) if p in by_path]
        if not mine:
            return next((f"test:{r}" for r in refs if tests and f"test:{r}" in views), None)
        if len(mine) == 1:
            c = mine[0]
            view = {**views[f"file:{c.path}"], "takeaway": f"{c.path} · {_gist(c)} · {_stat(c)}"}
        else:
            view = {"kind": "where", "takeaway": f"{len(mine)} files changed.",
                    "files": _files(mine)}  # fmt: skip
        views[f"part:{key}"] = {**view, "title": title, "refs": refs}
        return f"part:{key}"

    return opens


def _decision(flag, context: list[str]) -> dict:
    """What the user can tell the agent about a flag. luseit never acts on the agent: each
    option is an instruction to copy."""
    text = flag.text
    why = {
        "irreversible": "This may not be undoable.",
        "false_claim": "The agent's report says otherwise.",
        "plan_mismatch": "This is not what the plan said.",
    }.get(flag.kind, "You didn't ask for this.")
    if flag.kind == "irreversible":
        options = [
            ("Check it before it goes on", "The agent stops and explains first.",
             f"Stop before you go on: {text} Tell me what it changes and how to undo it."),
        ]  # fmt: skip
    elif flag.kind == "false_claim":
        options = [
            ("Ask for a correction", "The agent fixes the work or its report.",
             f"Your report says something that isn't so: {text} Fix it, or correct the report."),
        ]  # fmt: skip
    else:
        options = [
            ("Keep it", "Nothing to send.", ""),
            ("Undo it", "The agent takes it back out.",
             f"Undo this, I didn't ask for it: {text}"),
        ]  # fmt: skip
    return {
        "kind": "decision",
        "title": "Needs you",
        "takeaway": why,
        "question": text,
        "context": context,
        "options": [{"label": a, "effect": b, "instr": c} for a, b, c in options],
        "refs": flag.refs,
    }


def _test(fact: dict) -> dict:
    passed = (fact.get("data") or {}).get("status") == "passed"
    return {
        "kind": "test",
        "title": fact["summary"],
        "takeaway": "It passed." if passed else "It did not pass.",
        "passed": passed,
        "refs": [fact["id"]],
    }


def _illustration(block) -> str:
    """What the picture draws that no fact backs: the page says so under it."""
    if block.type in ("chain", "timeline"):
        steps = block.steps if block.type == "chain" else block.items
        return "the arrows" if len(steps) > 1 else ""
    if block.type == "before_after":
        return "the frames and the arrow between them"
    if block.type == "sequence":
        used = {p for m in block.messages for p in (m.sender, m.receiver)}
        return ", ".join(p for p in block.participants if p not in used)
    if block.type == "graph":
        return "the frames" if block.groups else ""
    if block.type == "tree":
        return "the group names" if any(_made_up(c) for c in block.root.children) else ""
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


def build(hub: Hub, name: str, run: Run, row: dict) -> dict:
    view = hub.view_of(run)
    base = {
        "agent": name,
        "harness": HARNESS.get(hub._harness(name), hub._harness(name)),
        "run": row,
        "duration": duration(run.started_at, run.ended_at),
        "headline": short_title(run.prompt, hub.language_of(run)),
        "summary": "",
        "marks": [],
        "status": None,
        "status_text": "",
        "needs": [],
        "report": None,
        "checking": False,
        "plan": None,
        "picture": None,
        "lenses": [],
        "views": {},
        "facts": {},
        "links": [{"kind": k, "ref": r, "url": u} for k, r, u in hub.links(run)],
    }
    if view is None:
        return base
    spec = view.spec
    first, *rest = SENTENCE_END.split(spec.narrative.text.strip()) if spec else [""]
    facts = {f["id"]: f for f in view.facts.get("facts", [])}
    flags = spec.flags if spec else []
    views: dict[str, dict] = {}

    changes = hub._changes(run, [])
    for c in changes:
        views[f"file:{c.path}"] = {
            "kind": "diff",
            "title": c.path,
            "takeaway": f"{_gist(c)} · {_stat(c)}",
            "file": c.path,
            "binary": c.binary,
        }
    if changes:
        views["where"] = {
            "kind": "where",
            "title": "Where to look",
            "takeaway": f"{len(changes)} file{'s' if len(changes) > 1 else ''} changed.",
            "files": _files(changes),
        }

    tests = test_runs(view.facts)
    views.update({f"test:{t['id']}": _test(t) for t in tests})

    files = {c.path for c in changes}
    picture = drawing(spec.block, _opener(changes, facts, views)) if spec else None
    if picture:
        views["map"] = {
            "kind": "diagram",
            "title": "What changed",
            "takeaway": "The parts this run touched, and how they connect.",
            "drawing": picture,
            "illustration": _illustration(spec.block),
            "refs": spec.narrative.refs,
            "next": [["Where to look", "where"]] if changes else [],
        }

    claims = view.claims.claims if view.claims else []
    unsaid = [f for f in flags if f.kind == "unverified_assumption"]
    tone = {"backed": "ok", "contradicted": "bad", "unbacked": "open", "unverifiable": "open"}
    if claims or unsaid:
        rows = [
            {"said": c.text, "tone": tone[c.verdict], "ev": c.why, "refs": c.refs} for c in claims
        ] + [{"said": f.text, "tone": "unsaid", "ev": "", "refs": f.refs} for f in unsaid]
        views["claims"] = {
            "kind": "claims",
            "title": "What the agent said vs what happened",
            "takeaway": "Each claim against what the log shows.",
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
            "title": "What changes for users",
            "takeaway": spec.impact[0].text,
            "rows": [{"area": m.area, "text": m.text, "refs": m.refs} for m in spec.impact],
            "refs": sorted({r for m in spec.impact for r in m.refs}),
        }

    needs = sorted((f for f in flags if f.kind in NEEDS), key=lambda f: NEEDS.index(f.kind))
    for i, f in enumerate(needs):
        context = [facts[r]["summary"] for r in f.refs if r in facts]
        views[f"need:{i}"] = _decision(f, context)
        base["needs"].append({"text": f.text, "view": f"need:{i}"})

    first_test = next(iter(t for t in views if t.startswith("test:")), None)
    passed = sum(v.get("passed", False) for v in views.values() if v["kind"] == "test")
    risky = next((f for f in flags if f.kind == "irreversible"), None)
    tiles = [
        ["outcome", first or base["headline"], "",
         "map" if picture else "where" if changes else None],
        ["proof", f"{passed} of {len(tests)} test runs passed" if tests else "No test ran",
         "" if tests and passed == len(tests) else "warn", first_test],
        ["decide", needs[0].text if needs else "Nothing", "warn" if needs else "",
         "need:0" if needs else None],
        ["risk", risky.text if risky else "No irreversible step seen", "warn" if risky else "",
         "need:0" if risky else None],
    ]  # fmt: skip
    views["summary"] = {"kind": "brief", "title": "Manager summary",
                        "takeaway": "The run in four lines.", "tiles": tiles}  # fmt: skip

    plan = hub.plan(name, run)
    if plan and plan.plan.source != "none" and plan.plan.steps:
        steps = []
        for s, check in zip(plan.plan.steps, plan.checks, strict=True):
            to = next((f"file:{p}" for p in check.files if p in files), None)
            missing = check.evidence is not None and check.evidence.value == "missing"
            steps.append({
                "text": s.text, "done": s.status.value == "completed",
                "note": "the log doesn't show it" if missing else "", "view": to,
            })  # fmt: skip
        base["plan"] = {"source": plan.plan.source, "steps": steps}

    # A mark may rest on a run older than the latest ones shown above.
    marks, proof = spec.marks if spec else [], proof_runs(view.facts)
    for r in sorted({r for m in marks if m.kind == "underline" for r in m.refs} & proof):
        views.setdefault(f"test:{r}", _test(facts[r]))

    language = view.language
    used = {r for v in views.values() for r in v.get("refs", [])}
    base.update(
        # The narrative's first sentence is the headline; why and the rest read below it.
        headline=first or base["headline"],
        summary=" ".join(([spec.why.text] if spec and spec.why else []) + rest),
        marks=[
            {"text": m.text, "kind": m.kind, "view": to}
            for m in marks
            if (to := _target(m, facts, views, proof))
        ],
        status=view.status,
        status_text=tr(language, STATUS[view.status]) if view.status in STATUS else "",
        checking=view.checking,
        picture="map" if picture else "where" if changes else None,
        lenses=[
            [label, v]
            for label, v in (
                ("said vs done", "claims"),
                ("what changes for users", "impact"),
                ("manager summary", "summary"),
                ("where to look", "where"),
            )
            if v in views
        ],  # fmt: skip
        views=views,
        facts={r: [facts[r]["kind"], facts[r]["summary"]] for r in sorted(used) if r in facts},
    )
    return base
