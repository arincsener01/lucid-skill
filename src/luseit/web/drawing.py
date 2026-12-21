"""A block as the page draws it: boxes, arrows and frames, or a sequence's parts and calls.

Plain data: the page lays it out and draws it, and prints every text as text. luseit's own ids
(n0, g0, ...) stand in for the model's, which could hold anything. What a part opens is decided
by `opens` (web/page.py), from the files and facts behind it, never from its title.
"""

from collections.abc import Callable

from luseit.render.spec import TreeNode, named_parts

MAX_LABEL = 120  # a verdict's sentence can be long; the page wraps it

# (key, title, what is behind it: files and fact refs each, may it open a test run instead,
# a part's own words one level down: its sub, before and after, and how it works inside)
# -> the view it opens, or None when there is nothing to open
Opens = Callable[..., str | None]


def drawing(block, opens: Opens) -> dict | None:
    """None when the block has no picture: no block, `none`, a table (it already is one)."""
    t = block.type if block is not None else None
    if t == "sequence":
        return _sequence(block, opens)
    if t == "graph":
        return _graph(block, opens)
    if t in ("chain", "timeline"):
        steps = block.steps if t == "chain" else block.items
        nodes = [_node(f"n{i}", s, opens) for i, s in enumerate(steps)]
        edges = [_edge(f"n{i - 1}", f"n{i}") for i in range(1, len(steps))]
        return _boxes("TD", nodes, edges)
    if t == "before_after":
        nodes, groups = [], []
        for side in ("before", "after"):
            if parts := getattr(block, side):
                groups.append({"id": side, "title": side.upper(), "parent": None})
                nodes += [_node(f"{side}{i}", n, opens, side) for i, n in enumerate(parts)]
        edges = [_edge("before", "after")] if len(groups) == 2 else []
        return _boxes("LR", nodes, edges, groups)
    if t == "sources":
        v = block.verdict
        verdict = {**_node("v", v, opens, title=v.text), "shape": "rounded"}
        verdict["tag"] = v.label.replace("_", " ").upper()
        nodes = [verdict, *(_node(f"s{i}", s, opens) for i, s in enumerate(block.items))]
        edges = [_edge(f"s{i}", "v", s.stance) for i, s in enumerate(block.items)]
        return _boxes("LR", nodes, edges)
    if t == "tree":
        nodes, edges, top = [], [], None
        # The model's tree names what its parts make up: drawn, or they are loose boxes (LS-18).
        # luseit's own folder tree starts at ".", the repository: not worth a box.
        if block.root.title.strip() not in ("", ".") and block.root.children:
            top = "n0"
            nodes.append(_node(top, block.root, opens))
        _tree(block.root, top, opens, nodes, edges)
        return _boxes("LR", nodes, edges) if nodes else None
    return None


def part_views(block, picture: dict | None) -> dict[str, str]:
    """Map spec names to the view ids the corresponding drawn boxes actually open."""
    parts = named_parts(block)
    if not parts or picture is None:
        return {}
    names = [name for name, _ in parts]
    boxes = picture["parts"] if block.type == "sequence" else picture["nodes"]
    return {
        name: box["view"] for name, box in zip(names, boxes, strict=True)
        if names.count(name) == 1 and box["view"]
    }  # fmt: skip


def _boxes(direction: str, nodes: list, edges: list, groups: list | None = None) -> dict:
    return {"type": "graph", "direction": direction, "nodes": nodes, "edges": edges,
            "groups": groups or []}  # fmt: skip


def _node(id: str, part, opens: Opens, group: str | None = None, title: str = "") -> dict:
    kind = getattr(part, "kind", "plain")
    title = one_line(title or part.title)
    return {
        "id": id,
        "title": title,
        "tag": kind.upper() if kind in ("cause", "fix", "proof") else "",
        "kind": kind,
        "shape": getattr(part, "shape", "box"),
        "group": group,
        "view": opens(
            id,
            title,
            [(getattr(part, "files", []), part.refs)],
            True,
            tuple(getattr(part, k, "") for k in ("sub", "before", "after")),
            getattr(part, "inside", None),
            focus=getattr(part, "focus", None),
        ),
    }


def one_line(text) -> str:
    out = " ".join(str(text or "").split())
    return out if len(out) <= MAX_LABEL else out[: MAX_LABEL - 1] + "…"


def _edge(source: str, target: str, label: str = "", dashed: bool = False) -> dict:
    return {"source": source, "target": target, "label": one_line(label), "dashed": dashed}


def _graph(block, opens: Opens) -> dict:
    gid = {g.id: f"g{i}" for i, g in enumerate(block.groups)}
    nid = {n.id: f"n{i}" for i, n in enumerate(block.nodes)}
    return _boxes(
        block.direction,
        [_node(nid[n.id], n, opens, gid.get(n.group)) for n in block.nodes],
        [_edge(nid[e.source], nid[e.target], e.label, e.style == "dashed") for e in block.edges],
        [
            {"id": gid[g.id], "title": one_line(g.title), "parent": gid.get(g.parent)}
            for g in block.groups
        ],
    )


def _tree(node: TreeNode, parent: str | None, opens: Opens, nodes: list, edges: list) -> None:
    """Each node as a box, joined to the one it is under: `parent`, when that one is drawn."""
    for child in node.children:
        me = f"n{len(nodes)}"
        title = f"{child.title}/" if child.children else child.title
        nodes.append(_node(me, child, opens, title=title))
        if parent is not None:
            edges.append(_edge(parent, me))
        _tree(child, me, opens, nodes, edges)


def _sequence(block, opens: Opens) -> dict:
    """A part opens what `parts` says of it; only a name, what its calls and answers reach."""
    parts, told = [], {p.name: p for p in block.parts}
    for i, (name, mine) in enumerate(named_parts(block)):
        title = one_line(name)
        words, inside = ("", "", ""), None
        if p := told.get(name):
            words, inside = ("", p.before, p.after), p.inside
        view = opens(f"p{i}", title, mine, False, words, inside, focus=p.focus if p else None)
        parts.append({"title": title, "view": view})
    at = {name: i for i, name in enumerate(block.participants)}
    calls = [
        {
            "from": at[m.sender],
            "to": at[m.receiver],
            "title": one_line(m.title),
            "reply": m.reply,
            "view": opens(f"c{i}", one_line(m.title), [(m.files, m.refs)], False, focus=m.focus),
        }
        for i, m in enumerate(block.messages)
    ]
    return {"type": "sequence", "parts": parts, "calls": calls}
