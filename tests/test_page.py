"""One run as the page draws it (web/page.py): built from facts and the validated spec only."""

import json
import shutil
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from lucid_skill.agents.logs import LogRegistry
from lucid_skill.git.diff import FileChange
from lucid_skill.hub import Hub, View
from lucid_skill.narrator.verify import Claim, Verification
from lucid_skill.render.spec import (
    Block,
    Edge,
    Flag,
    Graph,
    GraphNode,
    ImpactLine,
    Mark,
    RenderSpec,
    Sentence,
)
from lucid_skill.web.page import _illustration, _opener, _target
from lucid_skill.web.server import Engine

GOLDEN = Path(__file__).parent / "golden"
CASES = sorted(p.name for p in GOLDEN.iterdir() if (p / "session.jsonl").exists())


def hub_for(case: str, tmp_path: Path) -> Hub:
    log = tmp_path / "session.jsonl"
    shutil.copy(GOLDEN / case / "session.jsonl", log)
    hub = Hub(LogRegistry([log]))
    hub.auto = {LogRegistry.name(1)}
    hub.apply_scan(hub.scan())
    hub.apply_read(hub.read())
    return hub


def targets(page: dict) -> set[str]:
    """Every view id the page links to."""
    out = {n["view"] for n in page["needs"]} | {v for _, v in page["lenses"]}
    out |= {page["picture"]} if page["picture"] else set()
    out |= {s["view"] for s in (page["plan"] or {}).get("steps", []) if s["view"]}
    for v in page["views"].values():
        out |= {to for _, to in v.get("next", [])}
        d = v.get("drawing", {})
        parts = [*d.get("nodes", []), *d.get("parts", []), *d.get("calls", [])]
        out |= {p["view"] for p in parts if p["view"]}
        out |= {f["view"] for f in v.get("files", [])}
        out |= {t[3] for t in v.get("tiles", []) if t[3]}
    if page["report"]:
        out.add("claims")
    return out


@pytest.mark.parametrize("case", CASES)
def test_every_golden_run_is_drawn_small_and_links_only_to_views_it_has(case, tmp_path):
    page = Engine(hub_for(case, tmp_path)).page("latest")
    assert page["headline"] and page["status"]
    assert len(json.dumps(page, ensure_ascii=False).encode()) < 10_000
    assert targets(page) <= set(page["views"])


@pytest.fixture
def full(tmp_path, monkeypatch):
    """A run with everything the page can show: a picture, claims, flags, a test, a file."""
    hub = hub_for("claude_checkout_feature", tmp_path)
    run = hub.runs("log-1")[0]
    real = hub.view_of(run)
    facts = real.facts
    ids = [f["id"] for f in facts["facts"]]
    test = next(f["id"] for f in facts["facts"] if f["kind"] == "test_run")
    spec = RenderSpec(
        narrative=Sentence(
            text="Discount codes now work at checkout. All tests pass. "
            "The agent said “nothing else changed”.",
            refs=[ids[0]],
        ),
        marks=[
            Mark(text="All tests pass", kind="underline", refs=[test]),
            Mark(text="nothing else changed", kind="strike", refs=[ids[1]]),
        ],
        why=Sentence(text="You asked for codes at checkout.", refs=[ids[0]]),
        impact=[ImpactLine(area="users", text="A code field appears.", refs=[ids[1]])],
        flags=[
            Flag(kind="out_of_scope", text="Unknown codes now fail checkout.", refs=[ids[1]]),
            Flag(kind="irreversible", text="It dropped a table.", refs=[ids[2]]),
            Flag(kind="unverified_assumption", text="Codes are a fixed list.", refs=[ids[1]]),
        ],
        block=Graph(
            type="graph",
            nodes=[
                GraphNode(
                    id="api", title="API", kind="changed", refs=[ids[1]], files=["shop/api.py"]
                ),
                GraphNode(id="orders", title="Orders", kind="same", refs=[ids[1]]),
            ],
            edges=[Edge(source="api", target="orders", refs=[ids[1]])],
        ),
    )
    claims = Verification(claims=[
        Claim(text="All tests pass", verdict="backed", refs=[ids[-1]]),
        Claim(text="Nothing else changed", verdict="contradicted", why="api.py changed", refs=[]),
    ])  # fmt: skip
    view = View(spec=spec, status="live", facts=facts, steps=len(ids), claims=claims)
    monkeypatch.setattr(hub, "view_of", lambda r: view)
    change = FileChange(path="shop/api.py", status="M", added=6, removed=1)
    monkeypatch.setattr(hub, "_changes", lambda r, extra: [change])
    return Engine(hub).page(run.run_id), ids


def test_the_most_urgent_need_comes_first_and_each_opens_a_decision(full):
    page, ids = full
    assert [n["text"] for n in page["needs"]] == [
        "It dropped a table.",
        "Unknown codes now fail checkout.",
    ]
    decision = page["views"]["need:1"]
    assert decision["kind"] == "decision"
    assert [o["label"] for o in decision["options"]] == ["Keep it", "Undo it"]
    assert "Unknown codes now fail checkout." in decision["options"][1]["instr"]
    assert decision["context"]  # the facts it rests on, in words


def test_the_agents_report_is_counted_and_an_assumption_is_never_said(full):
    page, _ = full
    assert page["report"] == {"hold": 1, "wrong": 1, "open": 0, "unsaid": 1}
    tones = [r["tone"] for r in page["views"]["claims"]["rows"]]
    assert tones == ["ok", "bad", "unsaid"]


def test_the_picture_opens_the_diff_and_the_facts_of_its_parts(full):
    page, ids = full
    assert page["picture"] == "map"
    api, orders = page["views"]["map"]["drawing"]["nodes"]
    assert (orders["kind"], orders["view"]) == ("same", None)  # nothing behind it to open
    part = page["views"][api["view"]]
    assert (part["kind"], part["file"], part["title"]) == ("diff", "shop/api.py", "API")
    assert part["refs"] == [ids[1]] and ids[1] in page["facts"]
    assert targets(page) <= set(page["views"])


def opener(paths=("a.py", "b.py")):
    facts = {
        "f1": {"refs": [{"type": "file", "id": "a.py"}]},
        "f2": {"refs": [{"type": "file", "id": "b.py"}]},
        "f3": {"refs": []},
    }
    changes = [FileChange(path=p, status="M", added=1, removed=0) for p in paths]
    views = {f"file:{p}": {"kind": "diff", "file": p} for p in paths} | {"test:f3": {}}
    return _opener(changes, facts, views), views


def test_a_part_opens_its_own_files_else_the_ones_its_facts_touched():
    opens, views = opener()
    assert opens("x", "X", [(["b.py"], ["f1"])], False) == "part:x"
    assert (views["part:x"]["file"], views["part:x"]["refs"]) == ("b.py", ["f1"])
    opens("x", "X", [([], ["f1"])], False)
    assert views["part:x"]["file"] == "a.py"
    opens("x", "X", [(["b.py"], ["f2"]), ([], ["f1", "f2"])], False)  # more than one: a list
    assert [f["view"] for f in views["part:x"]["files"]] == ["file:b.py", "file:a.py"]
    assert views["part:x"]["refs"] == ["f2", "f1"]


def test_a_part_without_a_changed_file_opens_its_test_run_or_nothing():
    opens, views = opener(paths=())
    assert opens("x", "X", [(["a.py"], ["f1", "f3"])], True) == "test:f3"
    assert opens("x", "X", [(["a.py"], ["f1", "f3"])], False) is None
    assert opens("x", "X", [([], ["f1"])], True) is None
    assert "part:x" not in views


def test_only_the_facts_a_view_rests_on_are_sent(full):
    page, ids = full
    used = {r for v in page["views"].values() for r in v.get("refs", [])}
    assert set(page["facts"]) == used & set(ids)
    assert len(page["facts"]) < len(ids)


def test_a_live_runs_duration_changes_once_a_minute():
    from datetime import UTC, datetime, timedelta

    from lucid_skill.web.page import duration

    start = datetime(2026, 1, 1, tzinfo=UTC)
    assert duration(start, start + timedelta(seconds=59)) == "under a minute"
    assert (
        duration(start, start + timedelta(seconds=61))
        == duration(start, start + timedelta(seconds=119))
        == "1 min"
    )


def test_the_narratives_first_sentence_heads_the_page_and_the_rest_reads_below(full):
    page, _ = full
    assert page["headline"] == "Discount codes now work at checkout."
    assert page["summary"] == (
        "You asked for codes at checkout. All tests pass. The agent said “nothing else changed”."
    )


def test_each_mark_opens_the_view_its_refs_lead_to(full):
    page, _ = full
    views = {m["kind"]: m["view"] for m in page["marks"]}
    assert views["underline"].startswith("test:") and views["strike"] == "claims"
    assert set(views.values()) <= set(page["views"])


def target(kind: str, text: str = "x", facts=None, views=None, proof=()) -> str | None:
    mark = Mark(text=text, kind=kind, refs=["f1"])
    return _target(mark, facts or {}, views or {}, set(proof))


def test_a_circle_opens_the_changed_file_else_where_to_look():
    facts = {"f1": {"refs": [{"type": "file", "id": "a.py"}]}}
    assert target("circle", facts=facts, views={"file:a.py": {}, "where": {}}) == "file:a.py"
    assert target("circle", facts=facts, views={"where": {}}) == "where"
    assert target("circle", facts=facts) is None


def test_an_underline_goes_once_its_run_no_longer_proves_it():
    assert target("underline", views={"test:f1": {}}, proof=["f1"]) == "test:f1"
    assert target("underline", views={"test:f1": {}}) is None


@pytest.mark.parametrize(
    ("kind", "tone", "said", "drawn"),
    [
        ("strike", "bad", "Tests fail.", True),
        ("strike", "bad", "No tests fail.", False),  # part of a false claim can be true
        ("strike", "ok", "Tests fail.", False),
        ("strike", "open", "Tests fail.", False),
        ("strike", "unsaid", "Tests fail.", False),
        ("bracket", "unsaid", "Tests fail.", True),
        ("bracket", "bad", "Tests fail.", False),
    ],
)
def test_a_strike_is_a_false_claim_and_a_bracket_an_unsaid_one(kind, tone, said, drawn):
    views = {"claims": {"rows": [{"tone": tone, "said": said}]}}
    assert target(kind, "tests fail", views=views) == ("claims" if drawn else None)
    assert target(kind, "tests fail") is None  # no claims checked yet


@pytest.mark.parametrize("kind", ["test_run", "build_run"])
def test_a_mark_on_an_older_run_still_opens_it(kind, tmp_path, monkeypatch):
    hub = hub_for("claude_checkout_feature", tmp_path)
    run = hub.runs("log-1")[0]
    runs = [
        {"id": f"f{i}", "kind": kind, "summary": f"Run {i}", "refs": [],
         "data": {"status": "passed"}}
        for i in range(1, 6)
    ]  # fmt: skip
    spec = RenderSpec(
        narrative=Sentence(text="It works.", refs=["f1"]),
        marks=[Mark(text="It works", kind="underline", refs=["f1"])],
    )
    view = View(spec=spec, status="live", facts={"facts": runs}, steps=5)
    monkeypatch.setattr(hub, "view_of", lambda r: view)
    page = Engine(hub).page(run.run_id)
    assert page["marks"][0]["view"] == "test:f1"
    assert page["views"]["test:f1"]["passed"]
    proof = next(t for t in page["views"]["summary"]["tiles"] if t[0] == "proof")
    assert proof[1] == "3 of 3 test runs passed"  # the older run is not counted twice


NODE = {"id": "n", "title": "Part", "kind": "new", "refs": ["f1"]}
CALL = {"id": "m", "title": "asks", "sender": "A", "receiver": "B", "refs": ["f1"]}


def leaf(path: str) -> dict:
    return {"title": "leaf", "files": [path]}


@pytest.mark.parametrize(
    ("block", "label"),
    [
        ({"type": "chain", "steps": [NODE, NODE]}, "the arrows"),
        ({"type": "chain", "steps": [NODE]}, ""),
        ({"type": "timeline", "items": [NODE, NODE]}, "the arrows"),
        (
            {"type": "before_after", "before": [NODE], "after": [NODE]},
            "the frames and the arrow between them",
        ),
        ({"type": "graph", "nodes": [NODE]}, ""),
        ({"type": "graph", "nodes": [NODE], "groups": [{"id": "g", "title": "G"}]}, "the frames"),
        ({"type": "sequence", "participants": ["A", "B"], "messages": [CALL]}, ""),
        ({"type": "sequence", "participants": ["A", "B", "C"], "messages": [CALL]}, "C"),
        (
            {"type": "tree", "root": {"title": ".", "children": [
                {"title": "shop", "children": [leaf("shop/api.py")]}]}},
            "",
        ),
        (
            {"type": "tree", "root": {"title": ".", "children": [
                {"title": "The checkout", "children": [leaf("shop/api.py")]}]}},
            "the group names",
        ),
    ],
)  # fmt: skip
def test_what_no_fact_backs_in_a_picture_is_called_an_illustration(block, label):
    assert _illustration(TypeAdapter(Block).validate_python(block)) == label
