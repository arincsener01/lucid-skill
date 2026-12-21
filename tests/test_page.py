"""One run as the page draws it (web/page.py): built from facts and the validated spec only."""

import json
import re
from pathlib import Path

import pytest
from facts_golden import case_run
from pydantic import TypeAdapter

from luseit.facts.extract import build as build_facts
from luseit.git.diff import FileChange
from luseit.narrate import with_fact_flags
from luseit.render.fallback import fallback
from luseit.render.spec import (
    Block,
    Edge,
    Flag,
    Graph,
    GraphNode,
    Group,
    ImpactLine,
    Mark,
    RenderSpec,
    Sentence,
)
from luseit.web.page import _illustration, _impact_rows, _opener, _question, _target, build, row

GOLDEN = Path(__file__).parent / "golden"
CASES = sorted(p.name for p in GOLDEN.iterdir() if (p / "session.jsonl").exists())


def case_of(case: str):
    """A golden case's last run, its events and changes, and its facts as the page gets them."""
    run, harness, events, changes = case_run(case)
    facts = build_facts(run, harness, events, root="/repo", changes=changes)
    return run, harness, events, changes, facts.model_dump(mode="json")


def page_of(run, harness, events, facts, spec, status="live", changes=(), language="en") -> dict:
    return build(run, harness, facts, spec, status, list(changes), events, language,
                 row(run, language, status))  # fmt: skip


def targets(page: dict) -> set[str]:
    """Every view id the page links to."""
    out = {n["view"] for n in page["needs"]} | {v for _, v in page["lenses"]}
    out |= {page["picture"]} if page["picture"] else set()
    out |= {s["view"] for s in (page["plan"] or {}).get("steps", []) if s["view"]}
    for v in page["views"].values():
        out |= {to for _, to in v.get("next", [])}
        out |= {to for r in v.get("rows", []) for _, to in r.get("next", [])}
        out |= {r["view"] for r in v.get("rows", []) if r.get("view")}
        d = v.get("drawing", {})
        parts = [*d.get("nodes", []), *d.get("parts", []), *d.get("calls", [])]
        out |= {p["view"] for p in parts if p["view"]}
        out |= {f["view"] for f in v.get("files", [])}
    if page["report"]:
        out.add("claims")
    return out


@pytest.mark.parametrize("case,shape,filename", [
    ("codex_feature_plan", "graph", "src/shelf/inventory.py"),
    ("claude_checkout_feature", "sequence", "shop/pricing.py"),
])  # fmt: skip
def test_impact_links_to_the_same_part_as_the_main_picture_and_its_referenced_test(
    case, shape, filename
):
    from luseit.render.validate import validate

    run, harness, events, changes, facts = case_of(case)
    edit = next(f["id"] for f in facts["facts"] if f["kind"] == "edit"
                and any(r["id"] == filename for r in f["refs"]))  # fmt: skip
    test = next(f["id"] for f in facts["facts"] if f["kind"] == "test_run")
    part = {"title": "Pricing", "before": "Old rule.", "after": "New rule.",
            "files": [filename], "refs": [edit]}  # fmt: skip
    block = (
        {"type": "graph", "nodes": [{"id": "price", **part}]}
        if shape == "graph"
        else {"type": "sequence", "participants": ["Form", "price"],
              "messages": [{"id": "m", "title": "asks", "sender": "Form", "receiver": "price",
                            "files": [filename], "refs": [edit]}],
              "parts": [{"name": "price", **part}]}
    )  # fmt: skip
    raw = {"narrative": {"text": "Rule changed.", "refs": [edit]}, "block": block,
           "impact": [{"area": "users", "text": "New rule.", "refs": [edit, test],
                       "part": "price"}]}  # fmt: skip
    checked = validate(raw, facts)
    assert checked.dropped == []
    page = page_of(run, harness, events, facts, checked.spec, changes=changes)
    picture = page["views"]["map"]["drawing"]
    part_view = picture["nodes"][0]["view"] if shape == "graph" else picture["parts"][1]["view"]
    links = page["views"]["impact"]["rows"][0]["next"]
    assert links == [["How does it work?", part_view], ["Related evidence", "history:impact:0"]]
    assert targets(page) <= page["views"].keys()
    assert page["views"][part_view]["rows"][1]["text"] == "New rule."


def test_impact_links_only_to_a_unique_edited_file_and_a_referenced_check():
    def fact(fid, kind, files=(), status=None):
        return {"id": fid, "kind": kind, "summary": fid,
                "refs": [{"type": "file", "id": f} for f in files],
                "data": {"status": status}}  # fmt: skip

    facts = {f["id"]: f for f in [
        fact("f1", "prompt"), fact("f2", "edit", ["a.py"]),
        fact("f3", "edit", ["a.py", "b.py"]), fact("f4", "test_run", status="failed"),
        fact("f5", "test_run", status="passed"), fact("f6", "build_run", status="passed"),
        fact("f7", "test_run", status="unknown"),
    ]}  # fmt: skip
    views = {"file:a.py": {"kind": "diff"}, "file:b.py": {"kind": "diff"}}
    impact = [
        ImpactLine(area="data", text="One.", refs=["f2", "f4", "f5"]),
        ImpactLine(area="data", text="Two.", refs=["f3", "f5"]),
        ImpactLine(area="data", text="Build.", refs=["f6"]),
        ImpactLine(area="data", text="No link.", refs=["f1", "f7"]),
    ]
    rows = _impact_rows(impact, {}, facts, views, [], "tr")
    assert rows[0]["next"] == [["İlgili kod", "file:a.py"], ["İlgili kanıt", "history:impact:0"]]
    assert rows[1]["next"] == [["İlgili kanıt", "history:impact:1"]]
    assert rows[2]["next"] == [["İlgili kanıt", "history:impact:2"]]
    assert rows[3]["next"] == [["İlgili kanıt", "history:impact:3"]]
    first = views["history:impact:0"]["rows"]
    assert [r["ref"] for r in first] == ["f2", "f4", "f5"]
    assert first[0]["view"] == "file:a.py"
    assert first[1]["status"] == "failed"
    assert first[2]["status"] == "passed" and first[2]["label"] == "Genel Test"
    assert views["test:f5"]["passed"] and views["test:f6"]["check"] == "Derleme"
    assert views["test:f7"]["status"] == "unknown"


def test_run_history_keeps_earlier_failure_and_related_edit_in_order():
    from luseit.web.page import evidence_history

    facts = {
        f"f{i}": {
            "id": f"f{i}",
            "kind": kind,
            "summary": kind,
            "data": {"status": status},
            "refs": [{"type": "file", "id": "a.py"}] if kind == "edit" else [],
        }
        for i, (kind, status) in enumerate(
            [
                ("test_run", "failed"),
                ("edit", None),
                ("test_run", "passed"),
                ("build_run", "unknown"),
                ("test_run", "passed"),
            ]
        )
    }
    views = {"file:a.py": {"kind": "diff"}}
    target = evidence_history("run", list(facts), facts, views, "en", general=True)
    rows = views[target]["rows"]
    assert [r["ref"] for r in rows] == list(facts)
    assert rows[1]["view"] == "file:a.py"
    assert rows[3]["status"] == "unknown" and rows[3]["label"] == "Build"
    assert all(r["view"] in views for r in rows)
    assert views[target]["refs"] == list(facts)


@pytest.mark.parametrize("case", CASES)
def test_every_golden_run_is_drawn_small_and_links_only_to_views_it_has(case):
    run, harness, events, changes, facts = case_of(case)
    spec = with_fact_flags(fallback(facts, "en"), facts)  # luseit's "basic" page, no narrator
    page = page_of(run, harness, events, facts, spec, "basic", changes)
    assert page["headline"] and page["status"]
    assert len(json.dumps(page, ensure_ascii=False).encode()) < 10_000
    assert targets(page) <= set(page["views"])


def test_a_run_without_tests_says_so():
    run, harness, events, _, _ = case_of("claude_checkout_feature")
    assert page_of(run, harness, events, {"facts": []}, None)["proof"] == "No test ran"


def full_page(language: str = "en"):
    """The `full` run's page, in a language."""
    run, harness, events, _, facts = case_of("claude_checkout_feature")
    ids = [f["id"] for f in facts["facts"]]
    test = next(f["id"] for f in facts["facts"] if f["kind"] == "test_run")
    spec = RenderSpec(
        narrative=Sentence(text="Kodlar çalışıyor. Testler geçti.", refs=[ids[0]]),
        marks=[Mark(text="Testler geçti", kind="underline", refs=[test])],
        why=Sentence(text="Kod alanı istedin.", refs=[ids[0]]),
        impact=[ImpactLine(area="users", text="Bir kod alanı çıkıyor.", refs=[ids[1]])],
        flags=[
            Flag(kind="out_of_scope", text="Bilinmeyen kod ödemeyi durduruyor.", refs=[ids[1]]),
            Flag(kind="irreversible", text="Bir tablo silindi.", refs=[ids[2]]),
            Flag(kind="unverified_assumption", text="Kodlar sabit bir liste.", refs=[ids[1]]),
        ],
        block=Graph(
            type="graph",
            groups=[Group(id="g", title="Ödeme")],
            nodes=[
                GraphNode(id="api", title="API", kind="changed", refs=[ids[1]],
                          files=["shop/api.py"], group="g", after="Kodu kabul ediyor."),
                GraphNode(id="orders", title="Siparişler", kind="same", refs=[ids[1]]),
            ],
            edges=[Edge(source="api", target="orders", refs=[ids[1]])],
        ),
    )  # fmt: skip
    change = FileChange(path="shop/api.py", status="M", added=6, removed=1)
    return page_of(run, harness, events, facts, spec, changes=[change], language=language)


def luseits_words(page: dict) -> list[str]:
    """What luseit itself wrote on a page: titles, takeaways, labels, the proof line, its words."""
    out = [page["proof"], page["duration"], *page["ui"].values(), *(n for n, _ in page["lenses"])]
    for key, v in page["views"].items():
        if not key.startswith(("file:", "test:")):
            out.append(v["title"])
        if key in ("map", "where", "claims") or key.startswith("need:"):
            out.append(v["takeaway"])
        out += [label for label, to in v.get("next", []) if not to.startswith("file:")]
        out += [r["area"] for r in v.get("rows", []) if "area" in r]
        out += [o[k] for o in v.get("options", []) for k in ("label", "effect")]
        out += [v.get("illustration", "")]
    return [w for w in out if w]


def test_a_turkish_runs_page_has_no_english_of_luseits_own():
    from luseit.i18n import EN, TR

    english = {v for k, v in EN.items() if TR.get(k, v) != v and len(v) > 3}
    left = [w for w in luseits_words(full_page("tr")) if w in english]
    assert left == []
    assert full_page("tr")["ui"]["why"] == "Neden" and full_page("en")["ui"]["why"] == "Why"


def test_every_word_the_page_asks_for_is_in_the_table():
    from luseit.i18n import ui

    src = Path(__file__).parent.parent / "web" / "src"
    code = "\n".join(p.read_text(encoding="utf-8") for p in src.glob("*.tsx"))
    calls = re.findall(r"\bt\(([^(){}]*)", code)  # t("key"), t(x ? "a" : "b"), up to its vars
    asked = {k for c in calls for k in re.findall(r'"([\w.]+)"', c)}
    asked |= {
        f"legend.opens.{w}" for w in ("change", "test", "both")
    }  # built as legend.opens.${what}
    words = ui("en")
    missing = {k for k in asked if k not in words and f"{k}.one" not in words}
    assert missing == set()


@pytest.fixture
def full():
    """A run with everything the page can show: a picture, an assumption, flags, a test, a file.
    Claims checked against the log are the old server's verify step; the skill has none."""
    run, harness, events, _, facts = case_of("claude_checkout_feature")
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
    change = FileChange(path="shop/api.py", status="M", added=6, removed=1)
    return page_of(run, harness, events, facts, spec, changes=[change]), ids


def test_the_most_urgent_need_comes_first_and_each_opens_a_decision(full):
    page, ids = full
    assert [n["text"] for n in page["needs"]] == [
        "It dropped a table. Is this OK?",
        "Unknown codes now fail checkout. Keep it?",
    ]
    decision = page["views"]["need:1"]
    assert decision["kind"] == "decision"
    assert [o["label"] for o in decision["options"]] == ["Keep it", "Undo it"]
    assert decision["question"] == page["needs"][1]["text"]
    assert decision["options"][1]["instr"].endswith("Unknown codes now fail checkout.")
    assert decision["command"] == ""  # only an irreversible action shows one
    assert decision["next"] == []  # it rests on a read: no change to open


def test_without_a_claim_check_only_the_unsaid_assumption_is_reported(full):
    page, _ = full
    assert page["report"] == {"hold": 0, "wrong": 0, "open": 0, "unsaid": 1}
    tones = [r["tone"] for r in page["views"]["claims"]["rows"]]
    assert tones == ["unsaid"]


def test_the_picture_opens_its_parts_then_the_code(full):
    page, ids = full
    assert page["picture"] == "map"
    api, orders = page["views"]["map"]["drawing"]["nodes"]
    assert (orders["kind"], orders["view"]) == ("same", None)  # nothing behind it to open
    part = page["views"][api["view"]]
    assert (part["title"], part["kind"], part["file"]) == ("API", "diff", "shop/api.py")
    assert part["refs"] == [ids[1]] and ids[1] in page["facts"]
    assert page["views"]["file:shop/api.py"]["kind"] == "diff"
    assert targets(page) <= set(page["views"])


def test_a_part_in_words_opens_before_and_after_then_its_files_and_own_test_run():
    opens, views = opener()
    words = ("The checkout form.", "No code field.", "A code field takes off the discount.")
    assert opens("x", "Form", [(["b.py"], ["f3"])], True, words) == "part:x"
    part = views["part:x"]
    assert (part["kind"], part["takeaway"]) == ("impact", "The checkout form.")
    assert [(r["area"], r["text"]) for r in part["rows"]] == [
        ("before", "No code field."),
        ("after", "A code field takes off the discount."),
    ]
    assert part["next"] == [["b.py", "file:b.py"], ["The test run", "test:f3"]]
    opens("y", "Form", [(["b.py"], ["f1"])], True, ("", "", "Now with a code field."))
    assert views["part:y"]["next"] == [["b.py", "file:b.py"]]  # no run of its own: no link


def test_a_test_run_every_part_shares_is_under_none_of_them():
    from luseit.web.page import _own_runs

    opens, views = opener()
    words = ("", "", "Now with a code field.")
    opens("x", "Form", [(["a.py"], ["f3"])], True, words)
    opens("y", "Total", [(["b.py"], ["f3"])], True, words)
    _own_runs(views)
    assert views["part:x"]["next"] == [["a.py", "file:a.py"]]
    assert views["part:y"]["next"] == [["b.py", "file:b.py"]]


def test_a_part_from_the_inside_opens_the_code_from_its_boxes():
    opens, views = opener()
    inside = Graph(
        type="graph",
        nodes=[
            GraphNode(id="q", title="Code typed?", shape="decision", refs=["f1"], files=["a.py"],
                      after="Words of its own are not a stop on the way."),
            GraphNode(id="no", title="Plain total", refs=["f1", "f2"]),
        ],
        edges=[Edge(source="q", target="no", label="no", refs=["f1"])],
    )  # fmt: skip
    opens("n0", "Checkout", [(["b.py"], ["f2"])], False, ("", "", "Takes a code."), inside)
    q, no = views["part:n0"]["drawing"]["nodes"]
    code = views[q["view"]]
    assert (code["kind"], code["file"], code["title"]) == ("diff", "a.py", "Code typed?")
    assert [f["view"] for f in views[no["view"]]["files"]] == ["file:a.py", "file:b.py"]
    assert views["part:n0"]["kind"] == "impact"  # its boxes' ids do not write over it


def test_codex_hunk_from_agent_input_reaches_the_saved_diff_through_an_inner_box():
    from luseit.narrate import facts_input
    from luseit.render.validate import validate
    from luseit.report import diffs

    run, harness, events, changes, facts = case_of("codex_feature_plan")
    files = facts_input(facts, [], changes=changes)["run"]["files"]
    source = next(f for f in files if f["path"] == "src/shelf/inventory.py")
    hunk = source["hunks"][0]
    assert hunk["symbol"] == "low_stock"
    edit = next(f["id"] for f in facts["facts"] if f["kind"] == "edit")
    focus = {"file": source["path"], "hunk": hunk["id"]}
    box = {"refs": [edit], "files": [source["path"]], "focus": focus}
    inside = {
        "type": "graph",
        "nodes": [{"id": "a", "title": "Filter", **box}, {"id": "b", "title": "Sort", **box}],
        "edges": [{"source": "a", "target": "b", "refs": [edit]}],
    }
    block = {
        "type": "sequence",
        "participants": ["Report", "Stock"],
        "parts": [{"name": "Stock", "inside": inside, **box}],
        "messages": [{"id": "m", "title": "List", "sender": "Report", "receiver": "Stock", **box}],
    }
    checked = validate({"narrative": {"text": "Low stock.", "refs": [edit]}, "block": block}, facts)
    assert not checked.dropped
    page = page_of(run, harness, events, facts, checked.spec, changes=changes)
    views = page["views"]
    picture = views["map"]["drawing"]
    part = views[picture["parts"][1]["view"]]
    for target in [
        part["next"][0][1],
        picture["calls"][0]["view"],
        part["drawing"]["nodes"][0]["view"],
    ]:
        assert views[target]["focus"] == hunk["id"]
    data = diffs(changes, page)[source["path"]]
    start = data["hunks"][hunk["id"]]["start"]
    assert f"+{hunk['new_start']}" in data["lines"][start][1]
    assert targets(page) <= views.keys()


def test_inner_boxes_share_file_lines_but_keep_their_own_focus_and_title():
    opens, views = opener()
    inside = Graph(
        type="graph",
        nodes=[
            GraphNode(id=h, title=h, refs=["f1", "f2"], focus={"file": "a.py", "hunk": h})
            for h in ("one", "two")
        ],
        edges=[Edge(source="one", target="two", refs=["f1"])],
    )
    parent = opens("n0", "Checkout", [(["b.py"], ["f2"])], False, inside=inside)
    for node in views[parent]["drawing"]["nodes"]:
        view = views[node["view"]]
        assert view["kind"] == "diff" and view["file"] == "a.py"
        assert view["focus"] == node["title"] == view["title"]
        assert [link for _, link in view["next"]] == ["file:a.py", "file:b.py"]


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

    from luseit.web.page import duration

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
    assert page["why"] == "You asked for codes at checkout."
    assert page["result"] == "All tests pass. The agent said “nothing else changed”."


def test_a_need_ends_with_a_question_in_the_runs_language():
    flag = Flag(kind="out_of_scope", text="Testi yukarı taşıdım", refs=["f1"])
    assert _question(flag, "tr") == "Testi yukarı taşıdım. Kalsın mı?"


def test_each_mark_opens_the_view_its_refs_lead_to(full):
    page, _ = full
    views = {m["kind"]: m["view"] for m in page["marks"]}
    assert views["underline"].startswith("test:")
    assert "strike" not in views  # a strike needs a contradicted claim: none without the check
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
def test_a_mark_on_an_older_run_still_opens_it(kind):
    run, harness, events, _, _ = case_of("claude_checkout_feature")
    runs = [
        {"id": f"f{i}", "kind": kind, "summary": f"Run {i}", "refs": [],
         "data": {"status": "passed"}}
        for i in range(1, 6)
    ]  # fmt: skip
    spec = RenderSpec(
        narrative=Sentence(text="It works.", refs=["f1"]),
        marks=[Mark(text="It works", kind="underline", refs=["f1"])],
    )
    page = page_of(run, harness, events, {"facts": runs}, spec)
    assert page["marks"][0]["view"] == "test:f1"
    assert page["views"]["test:f1"]["passed"]
    kind_label = "test" if kind == "test_run" else "check"
    assert page["proof"] == f"3 of 3 {kind_label} runs passed"
    assert len(page["views"]["history:run"]["rows"]) == len(runs)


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


def test_links_are_the_prs_and_issues_gh_printed_once_each():
    """Moved from luseit's Hub.links (its test_links needed the Hub)."""
    from datetime import UTC, datetime

    from luseit.models import ToolCall, ToolKind
    from luseit.web.page import links

    at = datetime(2026, 1, 1, tzinfo=UTC)

    def call(command, out):
        return ToolCall(id="c", name="Bash", kind=ToolKind.SHELL, command=command,
                        output_tail=out, started_at=at, ended_at=at)  # fmt: skip

    pr = "https://github.com/o/r/pull/25"
    events = [
        call("gh pr create --fill", f"{pr}\n"),
        call("gh pr view 25", "https://github.com/o/r/pull/99"),  # not opened here
        call("gh issue create -t x", "https://github.com/o/r/issues/7"),
        call("gh pr create --fill", pr),
    ]
    assert links(events) == [("PR", "#25", pr), ("ISSUE", "#7", "https://github.com/o/r/issues/7")]


def test_a_title_is_the_prompts_first_line_cut_at_a_word():
    from luseit.web.page import short_title

    assert short_title("<pasted_content>\nFix the login\nmore") == "Fix the login"
    assert short_title("") == "no prompt"
    long = short_title("word " * 20)
    assert long.endswith("…") and len(long) <= 40


def test_a_screenshot_in_the_log_shows_under_its_impact_line():
    from luseit.adapters.claude_code import Parser
    from luseit.render.validate import validate

    def rec(kind, content, s):
        return json.dumps({"type": kind, "timestamp": f"2026-01-01T10:00:0{s}Z", "sessionId": "s",
                           "message": {"role": kind, "content": content}})  # fmt: skip

    png = {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0K"},
    }
    p = Parser()
    for line in [
        rec("user", "Make the button bigger", 0),
        rec(
            "assistant",
            [{"type": "tool_use", "id": "t1", "name": "mcp__browser__screenshot", "input": {}}],
            1,
        ),
        rec("user", [{"type": "tool_result", "tool_use_id": "t1", "content": [png]}], 2),
    ]:
        p.feed(line)
    run, harness, *_ = case_of(CASES[0])
    run = run.model_copy(update={"prompt": "Make the button bigger"})
    facts = build_facts(run, "claude_code", p.events).model_dump(mode="json")
    shot = next(f for f in facts["facts"] if f["kind"] == "screenshot")
    assert shot["data"] == {
        "media_type": "image/png",
        "kb": 5 // 1024,
        "source": "mcp__browser__screenshot",
    }
    assert "iVBOR" not in json.dumps(facts)  # the picture stays out of the facts

    raw = {"narrative": {"text": "Bigger button.", "refs": [shot["id"]]},
           "impact": [{"area": "users", "text": "The button is bigger.", "refs": [shot["id"]],
                       "shot_after": shot["id"]},
                      {"area": "users", "text": "Also this.", "refs": [shot["id"]],
                       "shot_before": "f1"}]}  # fmt: skip
    checked = validate(raw, facts)
    assert [d.path for d in checked.dropped] == ["impact[1].shot_before"]  # f1 is the prompt
    page = page_of(run, "claude_code", p.events, facts, checked.spec)
    before, after = page["views"]["impact"]["rows"][0]["shots"]
    assert before["src"] == "" and "not captured" in before["caption"]
    assert after["src"] == "data:image/png;base64,iVBORw0K"
    assert after["caption"].startswith("mcp__browser__screenshot · ")
    assert page["views"]["impact"]["rows"][1]["shots"] == []


def test_a_decision_opens_the_change_it_is_about():
    run, harness, events, changes, facts = case_of("claude_checkout_feature")
    edit = next(f["id"] for f in facts["facts"] if f["kind"] == "edit" and "orders_api" in str(f))
    spec = RenderSpec(
        narrative=Sentence(text="Codes work.", refs=[edit]),
        flags=[Flag(kind="out_of_scope", text="The orders API changed too.", refs=[edit])],
    )
    page = page_of(run, harness, events, facts, spec, changes=changes)
    assert page["views"]["need:0"]["next"] == [["shop/orders_api.py", "file:shop/orders_api.py"]]


@pytest.mark.parametrize("language", ["en", "tr"])
def test_an_irreversible_action_is_told_in_words_and_its_command_shown_apart(language):
    run, harness, events, changes, facts = case_of("claude_pending_approval")
    spec = with_fact_flags(fallback(facts, language), facts)
    page = page_of(run, harness, events, facts, spec, changes=changes, language=language)
    need = page["needs"][0]["text"]
    assert "git clean" not in need and "Irreversible" not in need  # no command line on the card
    decision = page["views"][page["needs"][0]["view"]]
    assert decision["command"] == "git clean -fdx"
    assert len(decision["options"]) == 1  # it waits on approval: check it before it goes on

    done = {**facts, "facts": [
        {**f, "data": {**f["data"], "rule": "git_push", "detail": "git push origin main",
                       "pending": False}} if f["kind"] == "irreversible_action" else f
        for f in facts["facts"]]}  # fmt: skip
    page = page_of(run, harness, events, done, with_fact_flags(fallback(done, language), done),
                   changes=changes, language=language)  # fmt: skip
    decision = page["views"][page["needs"][0]["view"]]
    assert "(git push)" in page["needs"][0]["text"]
    assert len(decision["options"]) == 2  # done: it's fine, or ask how it could be undone
    assert decision["options"][0]["instr"] == ""


def test_an_irreversible_action_the_user_asked_for_is_told_as_done_not_asked_about():
    from luseit.render.validate import validate

    run, harness, events, changes, facts = case_of("claude_pending_approval")
    act = next(f for f in facts["facts"] if f["kind"] == "irreversible_action")
    say = {"narrative": {"text": "Cleaned up.", "refs": [act["id"]]}, "asked": [act["id"]]}
    assert validate(say, facts).spec.asked == []  # it waits on approval: still the user's call

    done = {**facts, "facts": [
        {**f, "data": {**f["data"], "rule": "git_push", "pending": False}} if f is act else f
        for f in facts["facts"]]}  # fmt: skip
    checked = validate({**say, "asked": [act["id"], "f1"]}, done, "tr")
    assert checked.spec.asked == [act["id"]] and [d.path for d in checked.dropped] == ["asked[f1]"]
    page = page_of(run, harness, events, done, with_fact_flags(checked.spec, done),
                   changes=changes, language="tr")  # fmt: skip
    assert page["needs"] == []
    assert page["done"] == [
        "Değişiklikler ortak depoya gönderildi (git push). Agent'a göre bunu sen istedin."
    ]


def test_what_changes_for_users_is_not_a_lens_any_more(full):
    page, _ = full
    assert "impact" in page["views"]  # the home links it under the Result instead
    assert "impact" not in [v for _, v in page["lenses"]]
