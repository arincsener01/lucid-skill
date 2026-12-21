import copy
import json
from functools import cache
from pathlib import Path

import pytest
from facts_golden import CASES, GOLDEN, case_facts

from luseit.cli import render_schema
from luseit.render.fallback import fallback
from luseit.render.validate import validate

HERE = Path(__file__).parent
SCHEMA = HERE.parent / "schemas" / "render-spec.schema.json"
BUGFIX_FACTS = json.loads((GOLDEN / "claude_bugfix" / "expected_facts.json").read_text("utf-8"))
BUGFIX_SPEC = json.loads((HERE / "render" / "bugfix_spec.json").read_text("utf-8"))

# Facts for the block examples: ids f1..f9, two changed files, one fetched URL.
FACTS = {
    "facts": [{"id": f"f{i}", "kind": "command", "summary": "", "refs": []} for i in range(1, 9)]
    + [
        {
            "id": "f9",
            "kind": "web_fetch",
            "summary": "",
            "refs": [{"type": "url", "id": "https://isbn.org/check"}],
        }
    ],
    "files": [{"path": "src/a.py", "old_path": "src/old_a.py"}, {"path": "src/b.py"}],
}
SAY = {"text": "Did the thing.", "refs": ["f1"]}


def node(i, refs=("f1",), files=(), kind="changed"):
    return {
        "id": f"n{i}",
        "title": f"Node {i}",
        "kind": kind,
        "refs": list(refs),
        "files": list(files),
    }


VALID_BLOCKS = {
    "before_after": {
        "type": "before_after",
        "before": [node(1, files=["src/old_a.py"])],
        "after": [node(2, files=["src/a.py"]), node(3, files=["src/b.py"], kind="new")],
    },
    "chain": {
        "type": "chain",
        "steps": [
            node(1, kind="cause"),
            node(2, kind="fix", files=["src/b.py"]),
            node(3, kind="proof"),
        ],
    },
    "sources": {
        "type": "sources",
        "items": [
            {"title": "ISBN", "url": "https://isbn.org/check", "stance": "supports", "refs": ["f9"]}
        ],
        "verdict": {"label": "true", "text": "Holds.", "refs": ["f9"]},
    },
    "tree": {
        "type": "tree",
        "root": {
            "title": ".",
            "children": [
                {
                    "title": "src",
                    "children": [{"title": "a.py", "files": ["src/a.py"], "refs": ["f2"]}],
                }
            ],
        },
    },
    "table": {
        "type": "table",
        "columns": ["package", "before", "after"],
        "rows": [{"cells": ["rich", "13.0", "14.1"], "refs": ["f3"]}],
    },
    "timeline": {
        "type": "timeline",
        "items": [{"title": "Migrated", "refs": ["f4"]}, {"title": "Verified", "refs": ["f5"]}],
    },
}
# One broken item per block type: the path that must be dropped, and why.
INVALID_BLOCKS = {
    "before_after": (["after", 0, "refs"], ["f77"], "block.after[0]", "unknown fact id f77"),
    "chain": (["steps", 1, "files"], ["src/c.py"], "block.steps[1]", "src/c.py did not change"),
    "sources": (["items", 0, "refs"], ["f42"], "block.items[0]", "unknown fact id f42"),
    "tree": (
        ["root", "children", 0, "children", 0, "files"],
        ["README.md"],
        "block.root.children[0].children[0]",
        "README.md did not change",
    ),
    "table": (["rows", 0, "cells"], ["rich", "13.0"], "block.rows[0]", "2 cells for 3 columns"),
    "timeline": (["items", 1, "refs"], [], "block.items[1]", "no refs"),
}


def spec(**kw):
    return {"narrative": SAY, **kw}


def test_impact_part_is_optional_and_requires_a_surviving_part_with_a_shared_edit():
    facts = copy.deepcopy(FACTS)
    facts["facts"][1].update(kind="edit", refs=[{"type": "file", "id": "src/a.py"}])
    facts["facts"][2].update(kind="edit", refs=[{"type": "file", "id": "src/b.py"}])
    facts["facts"][3].update(kind="test_run", data={"status": "passed"})
    block = {"type": "graph", "nodes": [
        node(1, refs=["f2"], files=["src/a.py"]),
        node(2, refs=["f3", "f4"], files=["src/b.py"]),
        node(3, refs=["f77"], files=["src/a.py"]),
    ]}  # fmt: skip
    impact = [
        {"area": "users", "text": "Unknown fact.", "refs": ["f77"]},
        {"area": "users", "text": "Works.", "refs": ["f2"], "part": "n1"},
        {"area": "users", "text": "Missing.", "refs": ["f2"], "part": "n3"},
        {"area": "users", "text": "Wrong part.", "refs": ["f2", "f4"], "part": "n2"},
        {"area": "users", "text": "Malformed.", "refs": ["f2"], "part": ["n1"]},
    ]
    checked = validate(spec(impact=impact, block=block), facts)
    assert [(m.text, m.part) for m in checked.spec.impact] == [
        ("Works.", "n1"), ("Missing.", ""), ("Wrong part.", ""), ("Malformed.", ""),
    ]  # fmt: skip
    assert {d.path for d in checked.dropped} == {
        "impact[0]", "block.nodes[2]", "impact[2].part", "impact[3].part", "impact[4].part",
    }  # fmt: skip


def test_impact_part_cannot_use_a_failed_edit_or_an_ambiguous_chain_id():
    facts = copy.deepcopy(FACTS)
    facts["facts"][1].update(kind="edit", refs=[{"type": "file", "id": "src/a.py"}])
    facts["facts"][2].update(kind="edit", refs=[{"type": "file", "id": "src/a.py"}],
                             data={"failed": True})  # fmt: skip
    block = {"type": "chain", "steps": [
        node(1, refs=["f2"], files=["src/a.py"]),
        node(1, refs=["f2"], files=["src/a.py"]),
        node(2, refs=["f3"], files=["src/a.py"]),
    ]}  # fmt: skip
    impact = [
        {"area": "data", "text": "Ambiguous.", "refs": ["f2"], "part": "n1"},
        {"area": "data", "text": "Failed.", "refs": ["f3"], "part": "n2"},
    ]
    checked = validate(spec(impact=impact, block=block), facts)
    assert [m.part for m in checked.spec.impact] == ["", ""]
    assert [d.path for d in checked.dropped] == ["impact[0].part", "impact[1].part"]


@pytest.mark.parametrize("kind", VALID_BLOCKS)
def test_valid_block(kind):
    result = validate(spec(block=VALID_BLOCKS[kind]), FACTS)
    assert result.dropped == [] and not result.fallback
    assert result.spec.block.type == kind


@pytest.mark.parametrize("kind", INVALID_BLOCKS)
def test_invalid_item_in_block_is_dropped(kind):
    path, value, where, why = INVALID_BLOCKS[kind]
    block = copy.deepcopy(VALID_BLOCKS[kind])
    target = block
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    result = validate(spec(block=block), FACTS)
    assert [(d.path, why in d.reason) for d in result.dropped][0] == (where, True)
    assert not result.fallback


def test_malformed_block_is_dropped_whole():
    result = validate(spec(block={"type": "chain", "steps": [{"title": "no id or kind"}]}), FACTS)
    assert result.spec.block is None and result.dropped[0].path == "block"
    assert result.dropped[0].reason.startswith("invalid: ")


def test_block_with_nothing_left_is_dropped():
    block = {"type": "chain", "steps": [node(1, refs=["f99"])]}
    result = validate(spec(block=block), FACTS)
    assert result.spec.block is None
    assert [d.path for d in result.dropped] == ["block.steps[0]", "block"]


def test_sources_without_a_backed_verdict_is_dropped():
    block = copy.deepcopy(VALID_BLOCKS["sources"])
    block["verdict"]["refs"] = []
    result = validate(spec(block=block), FACTS)
    assert result.spec.block is None and result.dropped[0].path == "block.verdict"


def test_size_limits():
    impact = [{"area": "users", "text": f"i{i}", "refs": ["f1"]} for i in range(6)]
    flags = [{"kind": "irreversible", "text": f"x{i}", "refs": ["f2"]} for i in range(5)]
    block = {"type": "chain", "steps": [node(i) for i in range(10)]}
    narrative = {"text": "One. Two. Three. Four.", "refs": ["f1"]}
    result = validate(
        {"narrative": narrative, "impact": impact, "flags": flags, "block": block}, FACTS
    )
    s = result.spec
    assert s.narrative.text == "One. Two. Three."
    assert (len(s.impact), len(s.flags), len(s.block.steps)) == (4, 3, 5)
    reasons = [d.path for d in result.dropped]
    assert reasons == [
        "narrative",
        "impact[4]",
        "impact[5]",
        "flags[3]",
        "flags[4]",
        *(f"block.steps[{i}]" for i in range(5, 10)),
    ]


def test_a_group_must_lead_to_its_files():
    facts = copy.deepcopy(FACTS)
    facts["facts"].append(
        {"id": "f10", "kind": "edit", "summary": "", "refs": [{"type": "file", "id": "src/b.py"}]}
    )
    block = {
        "type": "before_after",
        "before": [node(1, refs=["f1"])],  # a command: enter on it would reach no file
        "after": [node(2, refs=["f10"]), node(3, files=["src/a.py"])],  # an edit, or its files
    }
    result = validate(spec(block=block), facts)
    assert [d.path for d in result.dropped] == ["block.before[0]"]
    assert "files" in result.dropped[0].reason
    assert [n.id for n in result.spec.block.after] == ["n2", "n3"]


def call(i, sender="Form", receiver="API", files=("src/a.py",), **kw):
    return {"id": f"m{i}", "title": f"call {i}", "sender": sender, "receiver": receiver,
            "refs": ["f1"], "files": list(files), **kw}  # fmt: skip


def test_a_sequence_keeps_only_the_calls_between_its_participants_that_reach_a_changed_file():
    block = {
        "type": "sequence",
        "participants": ["Form", "API", "Pricing"],
        "messages": [
            call(1),
            call(2, "API", "Database"),  # not a participant
            call(3, "API", "API"),  # to itself
            call(4, "API", "Pricing", files=()),  # a command backs it: no changed file
            call(5, "Pricing", "API", reply=True, files=["src/b.py"]),
        ],
    }
    result = validate(spec(block=block), FACTS)
    assert [m.id for m in result.spec.block.messages] == ["m1", "m5"]
    reasons = {d.path: d.reason for d in result.dropped}
    assert "not two participants" in reasons["block.messages[1]"]
    assert "not two participants" in reasons["block.messages[2]"]
    assert sum("files" in r for r in reasons.values()) == 1
    crowded = {**block, "participants": ["A", "B", "C", "D", "E"]}
    result = validate(spec(block=crowded), FACTS)
    assert result.spec.block is None
    assert result.dropped[0].reason == "5 participants, limit 4"


def test_no_picture_is_a_valid_choice_and_why_needs_refs():
    result = validate(
        spec(block={"type": "none"}, why={"text": "Wanted X.", "refs": ["f1"]}), FACTS
    )
    assert result.spec.block.type == "none" and result.spec.why.text == "Wanted X."
    assert result.dropped == []
    result = validate(spec(why={"text": "Made up.", "refs": ["f42"]}), FACTS)
    assert result.spec.why is None and result.dropped[0].path == "why"
    chain = {"type": "chain", "steps": [node(1, kind="cause")]}
    result = validate(spec(block=chain, why={"text": "Wanted X.", "refs": ["f1"]}), FACTS)
    assert result.spec.why is None  # the cause box says it
    assert result.dropped[0].reason == "a chain's cause box says why"


def test_the_wish_is_taken_out_of_the_spec():
    result = validate({**spec(), "wish": "a sequence diagram of the two services"}, FACTS)
    assert result.wish == "a sequence diagram of the two services"
    assert result.spec.wish == ""  # never shown
    assert validate({**spec(), "wish": '""'}, FACTS).wish == ""


@pytest.mark.parametrize(
    "narrative",
    [
        {"text": "No refs.", "refs": []},
        {"text": "Unknown fact.", "refs": ["f42"]},
        {"text": "x" * 370 + ".", "refs": ["f1"]},
        {"refs": ["f1"]},
        None,
    ],
)
def test_invalid_narrative_falls_back(narrative):
    result = validate({"narrative": narrative, "block": VALID_BLOCKS["chain"]}, BUGFIX_FACTS)
    assert result.fallback and result.dropped[0].path == "narrative"
    assert result.spec.narrative.text.startswith("Changed 2 files")


def test_tracked_mid_run_comes_from_the_facts():
    result = validate(spec(tracked_mid_run=True), {**FACTS, "tracked_mid_run": False})
    assert result.spec.tracked_mid_run is False


def test_handwritten_bugfix_spec_is_valid():
    result = validate(BUGFIX_SPEC, BUGFIX_FACTS)
    assert result.dropped == [] and not result.fallback


def test_broken_bugfix_spec():
    # The manual test of NAR-12: empty refs, a file that did not change, 4 sentences.
    broken = copy.deepcopy(BUGFIX_SPEC)
    broken["narrative"]["text"] += " It was quick. Nothing else changed."
    broken["impact"][0]["refs"] = []
    broken["block"]["steps"][1]["files"] = ["src/shelf/pricing.py"]
    result = validate(broken, BUGFIX_FACTS)
    assert [(d.path, d.reason.split(":")[0]) for d in result.dropped] == [
        ("narrative", "cut to 3 sentences"),
        ("impact[0]", "no refs"),
        ("block.steps[1]", "file src/shelf/pricing.py did not change in this run"),
    ]


@cache
def golden_facts(case):
    return case_facts(case).model_dump(mode="json")


@pytest.mark.parametrize("case", CASES)
def test_fallback_for_every_golden_case(case):
    facts = golden_facts(case)
    view = fallback(facts)
    again = validate(view.model_dump(mode="json"), facts)  # the fallback passes its own checks
    assert again.dropped == [] and not again.fallback
    if facts["files"]:
        assert view.narrative.text.startswith(f"Changed {len(facts['files'])} file")
        assert view.block.type == "tree"
    else:
        assert view.narrative.text == "No files changed." and view.block is None


def test_fallback_counts_and_flags():
    view = fallback(golden_facts("claude_refactor"))
    assert view.narrative.text == "Changed 3 files: 6 lines change behavior, 10 moved."
    src = view.block.root.children[0]
    assert [c.title for c in src.children] == ["shelf"]
    pricing = next(c for c in src.children[0].children if c.title == "pricing.py")
    assert pricing.badges == {"moved": 5, "added": 2}
    pending = fallback(golden_facts("claude_pending_approval"))
    assert [(f.kind, f.text) for f in pending.flags] == [
        ("irreversible", "Irreversible (git_discard): `git clean -fdx`")
    ]


def test_schema_file_is_current():
    # Regenerate with: luseit schema render > schemas/render-spec.schema.json
    assert SCHEMA.read_bytes().decode() == render_schema()


def test_unfetched_url_drops_only_the_link():
    block = copy.deepcopy(VALID_BLOCKS["sources"])
    block["items"][0]["url"] = "https://other.org"
    result = validate(spec(block=block), FACTS)
    assert result.spec.block.items[0].url is None and result.spec.block.items[0].title == "ISBN"
    assert [(d.path, "was not fetched" in d.reason) for d in result.dropped] == [
        ("block.items[0].url", True)
    ]


def gnode(i, group=None, **kw):
    return {"id": f"n{i}", "title": f"Part {i}", "refs": ["f1"], "group": group, **kw}


def gedge(a, b, label="calls", refs=("f2",), **kw):
    return {"source": f"n{a}", "target": f"n{b}", "label": label, "refs": list(refs), **kw}


def graph(nodes, edges=(), groups=()):
    return {"type": "graph", "nodes": list(nodes), "edges": list(edges), "groups": list(groups)}


def test_a_graph_keeps_edges_only_between_its_nodes_and_backed_by_facts():
    block = graph(
        [gnode(1), gnode(2), gnode(3, refs=["f42"])],  # n3: unknown fact, dropped
        [
            gedge(1, 2),
            gedge(1, 3),  # n3 was dropped
            gedge(1, 9),  # no such node
            gedge(2, 2),  # to itself
            gedge(1, 2),  # the same edge again
            gedge(2, 1, refs=[]),  # nothing backs it
            gedge(2, 1, label="checks", style="dashed"),
        ],
    )
    result = validate(spec(block=block), FACTS)
    g = result.spec.block
    assert [n.id for n in g.nodes] == ["n1", "n2"]
    assert [(e.source, e.target, e.label, e.style) for e in g.edges] == [
        ("n1", "n2", "calls", "solid"),
        ("n2", "n1", "checks", "dashed"),
    ]
    reasons = {d.path: d.reason for d in result.dropped}
    assert reasons == {
        "block.nodes[2]": "unknown fact id f42",
        "block.edges[1]": "no node n3",
        "block.edges[2]": "no node n9",
        "block.edges[3]": "an edge from a node to itself",
        "block.edges[4]": "the same edge twice",
        "block.edges[5]": "no refs: nothing backs it",
    }


def test_a_graph_has_at_most_8_nodes_12_edges_and_one_id_per_node():
    nodes = [gnode(i) for i in range(10)] + [gnode(0)]  # 10 nodes, then n0 again
    edges = [gedge(a, b) for a in range(5) for b in range(5) if a != b]  # 20 edges
    result = validate(spec(block=graph(nodes, edges)), FACTS)
    g = result.spec.block
    assert len(g.nodes) == 8 and len(g.edges) == 12
    reasons = [d.reason for d in result.dropped]
    assert reasons.count("over the limit of 8 per block") == 2
    assert "a second node with id n0" in reasons
    assert reasons.count("over the limit of 12 edges") == 8


def test_a_graphs_groups_nest_two_deep_without_loops():
    groups = [
        {"id": "a", "title": "A"},
        {"id": "b", "title": "B", "parent": "a"},
        {"id": "c", "title": "C", "parent": "b"},  # three deep
        {"id": "x", "title": "X", "parent": "y"},  # loops through y
        {"id": "y", "title": "Y", "parent": "x"},
        {"id": "z", "title": "Z", "parent": "nowhere"},
    ]
    nodes = [gnode(1, "b"), gnode(2, "c"), gnode(3, "x")]
    result = validate(spec(block=graph(nodes, groups=groups)), FACTS)
    g = result.spec.block
    assert [gr.id for gr in g.groups] == ["a", "b"]
    assert [(n.id, n.group) for n in g.nodes] == [("n1", "b"), ("n2", None), ("n3", None)]
    reasons = {d.path: d.reason for d in result.dropped}
    assert reasons["block.groups[2]"] == "3 levels of groups, limit 2"
    assert (
        reasons["block.groups[3]"]
        == reasons["block.groups[4]"]
        == "its parent group loops back to it"
    )
    assert reasons["block.groups[5]"] == "no group nowhere"
    assert reasons["block.nodes[1].group"] == "no group c"


def test_a_graph_with_no_node_left_is_no_block():
    result = validate(spec(block=graph([gnode(1, refs=[])], [gedge(1, 1)])), FACTS)
    assert result.spec.block is None
    assert result.dropped[-1].reason == "nothing left after dropping"


def run(id: str, kind: str, status: str) -> dict:
    return {"id": id, "kind": kind, "refs": [], "data": {"status": status}}


def mark_facts(*runs: dict) -> dict:
    return {**FACTS, "facts": [*FACTS["facts"], *runs]}


def test_a_mark_needs_its_phrase_its_refs_and_at_most_two_stay():
    said = {"text": "Discounts work and all tests pass.", "refs": ["f1"]}
    marks = [
        {"text": "all tests pass", "kind": "underline", "refs": ["f10"]},
        {"text": "Discounts work", "kind": "underline", "refs": ["f1"]},  # f1 is no test run
        {"text": "never written", "kind": "circle", "refs": ["f1"]},
        {"text": "Discounts", "kind": "circle", "refs": []},
        {"text": "Discounts", "kind": "circle", "refs": ["f99"]},
        {"text": "work", "kind": "circle", "refs": ["f2"]},
        {"text": "pass", "kind": "strike", "refs": ["f2"]},  # a third mark
    ]
    out = validate(
        {"narrative": said, "marks": marks}, mark_facts(run("f10", "test_run", "passed"))
    )
    kept = [(m.text, m.kind) for m in out.spec.marks]
    assert kept == [("all tests pass", "underline"), ("work", "circle")]
    assert [d.path for d in out.dropped] == [f"marks[{i}]" for i in (1, 2, 3, 4, 6)]
    assert "test or build run" in out.dropped[0].reason


@pytest.mark.parametrize(
    ("runs", "kept"),
    [
        ([("test_run", "passed")], True),
        ([("build_run", "passed")], True),
        ([("test_run", "failed")], False),
        ([("test_run", "unknown")], False),
        ([("test_run", "passed"), ("test_run", "failed")], False),  # it broke again
        ([("test_run", "passed"), ("build_run", "failed")], True),  # another kind of run
        ([("test_run", "passed"), ("test_run", "passed")], True),
    ],
)
def test_an_underline_needs_a_run_that_passed_and_did_not_break_later(runs, kept):
    facts = mark_facts(*(run(f"f{10 + i}", *r) for i, r in enumerate(runs)))
    mark = {"text": "All tests pass", "kind": "underline", "refs": ["f10"]}
    raw = {"narrative": {"text": "All tests pass.", "refs": ["f1"]}, "marks": [mark]}
    assert bool(validate(raw, facts).spec.marks) is kept


@pytest.mark.parametrize(
    ("kind", "flag", "kept"),
    [
        ("unverified_assumption", "codes are a fixed list.", True),
        ("out_of_scope", "codes are a fixed list.", False),
        ("unverified_assumption", "It is not known that codes are a fixed list.", False),
    ],
)
def test_a_bracket_needs_an_assumption_flag_in_the_same_words(kind, flag, kept):
    raw = {
        "narrative": {"text": "It assumes Codes are a fixed list.", "refs": ["f1"]},
        "flags": [{"kind": kind, "text": flag, "refs": ["f1"]}],
        "marks": [{"text": "Codes are a fixed list", "kind": "bracket", "refs": ["f1"]}],
    }
    assert bool(validate(raw, FACTS).spec.marks) is kept


def test_a_mark_stays_inside_one_sentence_of_any_text_the_page_shows():
    raw = {
        "narrative": {"text": "Codes work. Nothing else changed.", "refs": ["f1"]},
        "why": {"text": "You asked for codes.", "refs": ["f1"]},
        "impact": [{"area": "users", "text": "A code field appears.", "refs": ["f1"]}],
        "flags": [{"kind": "out_of_scope", "text": "Unknown codes fail.", "refs": ["f1"]}],
    }

    def kept(text: str) -> bool:
        mark = {"text": text, "kind": "circle", "refs": ["f1"]}
        return bool(validate(copy.deepcopy({**raw, "marks": [mark]}), FACTS).spec.marks)

    assert all(map(kept, ("Codes work", "asked for codes", "code field", "Unknown codes")))
    assert not kept("work. Nothing")  # half in the headline, half below it


def test_a_note_needs_a_changed_file_and_words_of_one_of_its_lines():
    notes = [
        {
            "file": "src/a.py",
            "line": "raise UnknownCode",
            "what": "Stops on a bad code.",
            "refs": ["f1"],
        },
        {"file": "src/c.py", "line": "x = 1", "what": "Not changed.", "refs": ["f1"]},
        {"file": "src/b.py", "line": " ", "what": "No words.", "refs": ["f1"]},
        {"file": "src/b.py", "line": "y = 2", "what": "No facts.", "refs": ["f99"]},
    ]
    result = validate(spec(notes=notes), FACTS)
    assert [n.file for n in result.spec.notes] == ["src/a.py"]
    assert len([d for d in result.dropped if d.path.startswith("notes")]) == 3


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "malformed",
        "wrong_file",
        "binary",
        "failed",
        "duplicate",
        "other_ref",
        "implicit",
        "ambiguous",
    ],
)
def test_only_an_edit_of_the_named_hunk_can_focus_an_inner_box(case):
    facts = copy.deepcopy(FACTS)
    facts["files"][0].update(
        binary=case == "binary", hunks=["abc"] * (2 if case == "duplicate" else 1)
    )
    facts["facts"][0].update(
        kind="edit",
        data={"failed": case == "failed"},
        refs=[
            {"type": "file", "id": "src/a.py"},
            {
                "type": "hunk",
                "id": "abc",
                "detail": "src/b.py" if case == "wrong_file" else "src/a.py",
            },
        ],
    )
    focus = 42 if case == "malformed" else {"file": "src/a.py", "hunk": "abc"}
    box = node(1, refs=["f2" if case == "other_ref" else "f1"], files=["src/a.py"])
    if case == "ambiguous":
        facts["files"][0]["hunks"].append("def")
    if case not in ("implicit", "ambiguous"):
        box["focus"] = focus
    inside = {
        "type": "graph",
        "nodes": [box, node(2)],
        "edges": [{"source": "n1", "target": "n2", "refs": ["f1"]}],
    }
    block = {"type": "chain", "steps": [node(3) | {"inside": inside}]}
    result = validate({"narrative": SAY, "block": block}, facts)
    kept = result.spec.block.steps[0].inside.nodes[0]
    assert kept.files == ["src/a.py"]
    assert bool(kept.focus) == (case in ("valid", "implicit"))
    if case not in ("valid", "implicit", "ambiguous"):
        assert [d.path for d in result.dropped] == ["block.steps[0].inside.nodes[0].focus"]


def test_a_parts_inside_is_checked_like_the_home_picture():
    def inside(**edge):
        return {"type": "graph", "nodes": [node(1), node(2), node(3, refs=["f99"])],
                "edges": [{"source": "n1", "target": "n2", "refs": ["f1"]} | edge]}  # fmt: skip

    def part(name, **more):
        return {"name": name, "after": "Now.", "refs": ["f1"], "inside": inside()} | more

    call = {"id": "m", "title": "asks", "sender": "A", "receiver": "B", "refs": ["f1"],
            "files": ["src/a.py"]}  # fmt: skip
    names = ["A", "B", "C", "D"]
    parts = [part("A"), part("B", inside=inside(refs=["f99"])), part("Nobody"), part("C"),
             part("D"), part("A")]  # fmt: skip
    block = {"type": "sequence", "participants": names, "messages": [call], "parts": parts}
    checked = validate({"narrative": SAY, "block": block}, FACTS)
    kept = checked.spec.block.parts
    assert [(p.name, bool(p.inside)) for p in kept] == [
        ("A", True), ("B", False), ("C", True), ("D", False)]  # fmt: skip
    assert [n.id for n in kept[0].inside.nodes] == ["n1", "n2"]
    paths = [d.path for d in checked.dropped]
    assert paths[:2] == ["block.parts[2]", "block.parts[5]"]  # no such participant, a second A
    assert "block.parts[0].inside.nodes[2]" in paths
    assert "block.parts[1].inside" in paths and "block.parts[3].inside" in paths
