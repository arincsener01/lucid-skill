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
from luseit.web.page import _illustration, _opener, _question, _target, build, row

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
        d = v.get("drawing", {})
        parts = [*d.get("nodes", []), *d.get("parts", []), *d.get("calls", [])]
        out |= {p["view"] for p in parts if p["view"]}
        out |= {f["view"] for f in v.get("files", [])}
    if page["report"]:
        out.add("claims")
    return out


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
        if not key.startswith(("file:", "test:", "about:")):
            out.append(v["title"])
        if key in ("map", "where", "claims") or key.startswith("need:"):
            out.append(v["takeaway"])
        out += [label for label, to in v.get("next", []) if not to.startswith("about:")]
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


def test_the_picture_opens_its_parts_file_one_level_above_its_lines(full):
    page, ids = full
    assert page["picture"] == "map"
    api, orders = page["views"]["map"]["drawing"]["nodes"]
    assert (orders["kind"], orders["view"]) == ("same", None)  # nothing behind it to open
    part = page["views"][api["view"]]
    assert (part["title"], part["next"]) == ("API", [["Line by line", "file:shop/api.py"]])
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
    assert part["next"] == [["b.py", "about:b.py"], ["The test run", "test:f3"]]
    opens("y", "Form", [(["b.py"], ["f1"])], True, ("", "", "Now with a code field."))
    assert views["part:y"]["next"] == [["b.py", "about:b.py"]]  # no run of its own: no link


def test_a_test_run_every_part_shares_is_under_none_of_them():
    from luseit.web.page import _own_runs

    opens, views = opener()
    words = ("", "", "Now with a code field.")
    opens("x", "Form", [(["a.py"], ["f3"])], True, words)
    opens("y", "Total", [(["b.py"], ["f3"])], True, words)
    _own_runs(views)
    assert views["part:x"]["next"] == [["a.py", "about:a.py"]]
    assert views["part:y"]["next"] == [["b.py", "about:b.py"]]


def test_a_file_one_level_up_names_what_its_edits_did_and_when():
    from datetime import UTC, datetime

    from luseit.git.diff import Hunk
    from luseit.models import ToolCall, ToolKind
    from luseit.web.page import _about

    lines = [("+", "def apply_code(code):"), ("+", "    return lookup(code)")]
    c = FileChange(
        path="shop/discount.py",
        status="A",
        added=2,
        touched_by=["a", "b"],
        hunks=[
            Hunk(
                hunk_id="h",
                path="shop/discount.py",
                old_start=0,
                old_len=0,
                new_start=1,
                new_len=2,
                header="",
                lines=lines,
            )
        ],
    )
    at = datetime(2026, 12, 12, 14, 2, tzinfo=UTC)
    calls = {i: ToolCall(id=i, kind=ToolKind.EDIT, started_at=at, ended_at=at) for i in "ab"}
    view = _about(c, calls)
    rows = {r["area"]: r["text"] for r in view["rows"]}
    assert rows["new"] == "apply_code" and "now calls" not in rows
    assert rows["written"] == f"by 2 edits, last at {at.astimezone():%H:%M}"
    assert view["next"] == [["Line by line", "file:shop/discount.py"]]


def opener(paths=("a.py", "b.py")):
    facts = {
        "f1": {"refs": [{"type": "file", "id": "a.py"}]},
        "f2": {"refs": [{"type": "file", "id": "b.py"}]},
        "f3": {"refs": []},
    }
    changes = [FileChange(path=p, status="M", added=1, removed=0) for p in paths]
    views = {f"file:{p}": {"kind": "diff", "file": p} for p in paths} | {"test:f3": {}}
    views |= {
        f"about:{p}": {"kind": "impact", "next": [["Line by line", f"file:{p}"]]} for p in paths
    }
    return _opener(changes, facts, views), views


def test_a_part_opens_its_own_files_else_the_ones_its_facts_touched():
    opens, views = opener()
    assert opens("x", "X", [(["b.py"], ["f1"])], False) == "part:x"
    assert (views["part:x"]["next"][0][1], views["part:x"]["refs"]) == ("file:b.py", ["f1"])
    opens("x", "X", [([], ["f1"])], False)
    assert views["part:x"]["next"][0][1] == "file:a.py"
    opens("x", "X", [(["b.py"], ["f2"]), ([], ["f1", "f2"])], False)  # more than one: a list
    assert [f["view"] for f in views["part:x"]["files"]] == ["about:b.py", "about:a.py"]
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
    assert page["proof"] == "3 of 3 test runs passed"  # the older run is not counted twice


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
    assert page["views"]["need:0"]["next"] == [["shop/orders_api.py", "about:shop/orders_api.py"]]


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
