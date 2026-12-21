"""A block as the page draws it (web/drawing.py): every part of the spec, under luseit's own
ids, each with what it opens."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from luseit.render.spec import Block, RenderSpec
from luseit.web.drawing import drawing, part_views

SPECS = Path(__file__).parent / "render"

PICTURES = {  # spec file -> its block type; each one has a picture
    "bugfix_spec.json": "chain",
    "refactor_spec.json": "before_after",
    "research_spec.json": "sources",
    "timeline_spec.json": "timeline",
    "sequence_spec.json": "sequence",
    "graph_spec.json": "graph",
}


def spec_of(name: str) -> RenderSpec:
    return RenderSpec.model_validate(json.loads((SPECS / name).read_text("utf-8")))


def titles(block) -> list[str]:
    """What the terminal draws for each node of the block, in its own words."""
    t = block.type
    if t == "chain":
        return [n.title for n in block.steps]
    if t == "before_after":
        return [n.title for n in [*block.before, *block.after]]
    if t == "sequence":
        return [*block.participants, *(m.title for m in block.messages)]
    if t == "timeline":
        return [i.title for i in block.items]
    if t == "sources":
        return [*(s.title for s in block.items), block.verdict.text]
    if t == "graph":
        return [*(n.title for n in block.nodes), *(g.title for g in block.groups),
                *(e.label for e in block.edges if e.label)]  # fmt: skip
    raise AssertionError(t)


def opens(key, title, behind, tests, words=("", "", ""), inside=None, focus=None):
    return f"part:{key}" if any(files for files, _ in behind) else None


def block(**raw):
    return TypeAdapter(Block).validate_python(raw)


def test_part_names_resolve_to_the_drawn_view_not_the_models_id():
    graph = block(type="graph", nodes=[
        {"id": "arbitrary-name", "title": "A", "refs": ["f1"], "files": ["a.py"]},
        {"id": "without-view", "title": "B", "refs": ["f1"]},
    ])  # fmt: skip
    assert part_views(graph, drawing(graph, opens)) == {"arbitrary-name": "part:n0"}
    sequence = block(type="sequence", participants=["Form", "API"], messages=[
        {"id": "m", "title": "asks", "sender": "Form", "receiver": "API",
         "files": ["a.py"], "refs": ["f1"]},
    ])  # fmt: skip
    assert part_views(sequence, drawing(sequence, opens)) == {
        "Form": "part:p0", "API": "part:p1",
    }  # fmt: skip


def drawn(d: dict) -> list[str]:
    if d["type"] == "sequence":
        return [x["title"] for x in (*d["parts"], *d["calls"])]
    labels = [e["label"] for e in d["edges"] if e["label"]]
    return [x["title"] for x in (*d["nodes"], *d["groups"])] + labels


@pytest.mark.parametrize("name", PICTURES)
def test_every_part_the_terminal_draws_is_in_the_drawing(name):
    b = spec_of(name).block
    d = drawing(b, opens)
    assert set(titles(b)) <= set(drawn(d))
    if d["type"] == "graph":  # every end of an arrow, and every frame, is there
        groups = {g["id"] for g in d["groups"]}
        ids = {n["id"] for n in d["nodes"]} | groups
        assert {x for e in d["edges"] for x in (e["source"], e["target"])} <= ids
        assert {n["group"] for n in d["nodes"]} | {g["parent"] for g in d["groups"]} <= {
            None,
            *groups,
        }


def test_a_tables_rows_and_no_picture_draw_nothing():
    assert drawing(None, opens) is None
    assert drawing(block(type="none"), opens) is None
    assert drawing(block(type="table", columns=["a"], rows=[]), opens) is None
    assert drawing(block(type="tree", root={"title": "."}), opens) is None


def tree(root: str, *leaves: str):
    kids = [{"title": t, "files": [f"{t}.py"], "refs": ["f1"]} for t in leaves]
    return block(type="tree", root={"title": root, "children": kids})


def test_a_trees_root_is_drawn_and_holds_its_parts():
    # LS-18: the model's tree is a root and up to 5 leaves; without the root they were loose boxes
    d = drawing(tree("Saving a run as a file", "export", "server"), opens)
    root, *parts = d["nodes"]
    assert root["title"] == "Saving a run as a file" and root["view"] is None  # no file to open
    assert [p["title"] for p in parts] == ["export", "server"]
    joined = {(e["source"], e["target"]) for e in d["edges"]}
    assert joined == {(root["id"], p["id"]) for p in parts}


def test_a_folder_trees_root_is_still_left_out():
    d = drawing(tree(".", "src"), opens)  # luseit's own, without the model: "." is the repo
    assert [n["title"] for n in d["nodes"]] == ["src"] and d["edges"] == []


def test_a_part_of_a_sequence_opens_what_its_calls_reach_and_a_lone_one_nothing():
    def call(id, sender, receiver, files, refs):
        return {"id": id, "title": id, "sender": sender, "receiver": receiver,
                "files": files, "refs": refs}  # fmt: skip

    seen = {}

    def record(key, title, behind, tests, words=("", "", ""), inside=None, focus=None):
        seen[key] = behind
        assert not tests  # only a changed file is worth a click here
        return opens(key, title, behind, tests)

    d = drawing(
        block(
            type="sequence",
            participants=["Form", "API", "Nobody"],
            messages=[
                call("asks", "Form", "API", ["form.py"], ["f1"]),
                call("answers", "API", "Form", [], ["f2"]) | {"reply": True},
            ],
        ),
        record,
    )
    assert seen["p0"] == seen["p1"] == [(["form.py"], ["f1"]), ([], ["f2"])]
    assert [p["view"] for p in d["parts"]] == ["part:p0", "part:p1", None]
    assert [(c["from"], c["to"], c["reply"], c["view"]) for c in d["calls"]] == [
        (0, 1, False, "part:c0"),
        (1, 0, True, None),
    ]


def test_titles_are_plain_text_on_one_line_and_ids_are_luseits_own():
    odd = '<img src=x onerror=alert(1)>\n "quoted" #1;'
    node = {"id": "n0); drop", "title": odd, "kind": "new", "refs": ["f1"]}
    d = drawing(block(type="graph", nodes=[node]), opens)
    assert d["nodes"][0]["id"] == "n0"
    assert d["nodes"][0]["title"] == '<img src=x onerror=alert(1)> "quoted" #1;'
    long = drawing(block(type="chain", steps=[node | {"title": "x" * 500}]), opens)
    assert len(long["nodes"][0]["title"]) == 120


def test_a_participant_opens_its_own_words_and_inside_when_parts_tells_them():
    seen = {}

    def record(key, title, behind, tests, words=("", "", ""), inside=None, focus=None):
        seen[key] = (behind, words, inside and inside.type)

    inside = {"type": "graph", "nodes": [{"id": "a", "title": "A", "refs": ["f1"]}]}
    part = {"name": "API", "after": "Takes a code.", "inside": inside, "refs": ["f2"],
            "files": ["api.py"]}  # fmt: skip
    drawing(
        block(type="sequence", participants=["Form", "API"], parts=[part],
              messages=[{"id": "m", "title": "asks", "sender": "Form", "receiver": "API",
                         "files": ["form.py"], "refs": ["f1"]}]),
        record,
    )  # fmt: skip
    assert seen["p0"] == ([(["form.py"], ["f1"])], ("", "", ""), None)
    assert seen["p1"] == ([(["api.py"], ["f2"])], ("", "", "Takes a code."), "graph")
