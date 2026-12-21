"""Nothing is drawn without evidence. Whatever the narrator returns, only items whose refs
point at existing facts (and whose files really changed) reach the screen; the rest is
dropped with a reason. An invalid narrative sends the whole spec to the fallback view.

Facts come as the facts.json dict (luseit facts), or the stable part of it
(expected_facts.json): only fact ids, URLs and file paths are read here.
"""

import re

from pydantic import BaseModel, TypeAdapter, ValidationError

from luseit.render.fallback import fallback, proof_runs
from luseit.render.spec import (
    Block,
    CodeFocus,
    Flag,
    ImpactLine,
    Mark,
    Note,
    RenderSpec,
    Sentence,
    TreeNode,
    language_code,
    named_parts,
)

MAX_SENTENCES, MAX_CHARS = 3, 360
MAX_IMPACT, MAX_FLAGS = 4, 3
MAX_MARKS = 2  # more and the page gets busy
MAX_SHOTS, MAX_SHOT_KB = 4, 1536  # pictures make the file heavy
MAX_NOTES = 5  # the blocks worth a sentence; the rest read as lines
MAX_NODES = 5  # a big change is grouped by purpose, not by file; opening a node shows the rest
MAX_PARTICIPANTS, MAX_CALLS = 4, 8  # a sequence that still fits a terminal
MAX_GRAPH_NODES, MAX_EDGES, MAX_DEPTH = 8, 12, 2  # a graph that still reads in a terminal
MAX_INSIDE = 2  # parts drawn from the inside: the ones with branches worth following
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
BLOCK = TypeAdapter(Block)


class Dropped(BaseModel):
    path: str  # where in the spec: "impact[2]", "block.steps[1]"
    reason: str


class Validated(BaseModel):
    spec: RenderSpec
    dropped: list[Dropped]
    fallback: bool  # the narrative was invalid: this is the fallback view
    wish: str = ""  # taken out of the spec: logged, never shown


class Evidence:
    def __init__(self, facts: dict):
        self.ids = {f["id"] for f in facts.get("facts", [])}
        self.proof = proof_runs(facts)  # what an underline may rest on
        self.files = {
            p for f in facts.get("files", []) for p in (f["path"], f.get("old_path")) if p
        }
        self.urls = {
            r["id"] for f in facts.get("facts", []) for r in f.get("refs", []) if r["type"] == "url"
        } | {f.get("data", {}).get("url") for f in facts.get("facts", [])} - {None}
        self.fact_files = {  # fact id -> the changed files it touched
            f["id"]: {r["id"] for r in f.get("refs", []) if r["type"] == "file"} & self.files
            for f in facts.get("facts", [])
        }
        self.edit_files = {
            f["id"]: self.fact_files[f["id"]]
            for f in facts.get("facts", [])
            if f["kind"] == "edit" and not (f.get("data") or {}).get("failed")
        }

        self.hunks = {
            f["path"]: f.get("hunks", []) for f in facts.get("files", []) if not f.get("binary")
        }
        self.edit_hunks = {
            f["id"]: {(r.get("detail"), r["id"]) for r in f.get("refs", []) if r["type"] == "hunk"}
            for f in facts.get("facts", [])
            if f["id"] in self.edit_files
        }

    def backs_focus(self, focus: CodeFocus, files: list, refs: list) -> bool:
        path, hunk = focus.file, focus.hunk
        return (
            (not files or path in files)
            and self.hunks.get(path, []).count(hunk) == 1
            and any(
                path in self.edit_files.get(r, ()) and (path, hunk) in self.edit_hunks[r]
                for r in refs
                if isinstance(r, str)
            )
        )

    def reach_files(self, refs: list[str]) -> bool:
        return any(self.fact_files.get(r) for r in refs)

    def unique_focus(self, files: list, refs: list) -> CodeFocus | None:
        paths = set(files) or {p for r in refs for p in self.fact_files.get(r, ())}
        if len(paths) != 1:
            return None
        path = paths.pop()
        hunks = self.hunks.get(path, [])
        if len(hunks) == 1:
            focus = CodeFocus(file=path, hunk=hunks[0])
            if self.backs_focus(focus, files, refs):
                return focus
        return None


def validate(raw: dict, facts: dict, language: str = "en") -> Validated:
    ev, dropped = Evidence(facts), []
    wish = str(raw.get("wish") or "").strip().strip("\"'").strip()[:200]  # '""' is no wish

    def drop(path: str, reason: str) -> None:
        dropped.append(Dropped(path=path, reason=reason))

    narrative = _narrative(raw.get("narrative"), ev, drop)
    if narrative is None:
        return Validated(spec=fallback(facts, language), dropped=dropped, fallback=True, wish=wish)

    impact_indices: list[int] = []
    impact = _items(raw.get("impact"), ImpactLine, "impact", MAX_IMPACT, ev, drop, impact_indices)
    _shots(impact, facts, drop, impact_indices)
    flags = _items(raw.get("flags"), Flag, "flags", MAX_FLAGS, ev, drop)
    block = _block(raw.get("block"), ev, drop, MAX_NODES)
    _insides(block, ev, drop)
    _impact_parts(impact, block, ev, drop, impact_indices)
    why = _why(raw.get("why"), block, ev, drop)
    spec = RenderSpec(
        narrative=narrative,
        why=why,
        impact=impact,
        flags=flags,
        block=block,
        marks=_marks(raw.get("marks"), narrative, why, impact, flags, ev, drop),
        notes=_notes(raw.get("notes"), ev, drop),
        asked=_asked(raw.get("asked"), facts, drop),
        tracked_mid_run=bool(facts.get("tracked_mid_run")),  # from the facts, not the model
        language=language_code(raw.get("language")),
    )
    return Validated(spec=spec, dropped=dropped, fallback=False, wish=wish)


def _narrative(raw, ev: Evidence, drop) -> Sentence | None:
    try:
        s = Sentence.model_validate(raw)
    except ValidationError as e:
        drop("narrative", f"invalid: {_err(e)}")
        return None
    if reason := _refs_problem(s.refs, ev):
        drop("narrative", reason)
        return None
    sentences = SENTENCE_END.split(s.text.strip())
    if len(sentences) > MAX_SENTENCES:
        s.text = " ".join(sentences[:MAX_SENTENCES])
        cut = " ".join(sentences[MAX_SENTENCES:])
        drop("narrative", f"cut to {MAX_SENTENCES} sentences: {cut!r}")
    if len(s.text) > MAX_CHARS:
        drop("narrative", f"{len(s.text)} characters, limit {MAX_CHARS}")
        return None
    if not s.text:
        drop("narrative", "empty")
        return None
    return s


def _why(raw, block, ev: Evidence, drop) -> Sentence | None:
    if raw is None:
        return None
    try:
        s = Sentence.model_validate(raw)
    except ValidationError as e:
        drop("why", f"invalid: {_err(e)}")
        return None
    reason = _refs_problem(s.refs, ev)
    if not reason and block is not None and block.type == "chain":
        reason = "a chain's cause box says why"
    if not reason and not s.text.strip():
        reason = "empty"
    if reason:
        drop("why", reason)
        return None
    return s


def same_words(a: str, b: str) -> bool:
    """The whole text, whatever its case and punctuation. Never a part of it: "tests fail" is
    in "No tests fail" and means the opposite."""
    words = re.findall(r"\w+", a.casefold())
    return bool(words) and words == re.findall(r"\w+", b.casefold())


def _marks(raw, narrative, why, impact, flags, ev: Evidence, drop) -> list[Mark]:
    """Marks on phrases one sentence of the page's text really holds, backed by facts; an
    underline (proof) only on a run that passed, a bracket (never said) only on an assumption
    flag. A strike waits for the claims: the page checks it (web/page.py)."""
    texts = SENTENCE_END.split(narrative.text)  # the page splits it into headline and result
    texts += [why.text] if why else []
    texts += [m.text for m in impact] + [f.text for f in flags if f.kind == "out_of_scope"]
    unsaid = [f.text for f in flags if f.kind == "unverified_assumption"]
    kept: list[Mark] = []
    for i, item in enumerate(raw or []):
        path = f"marks[{i}]"
        try:
            m = Mark.model_validate(item)
        except ValidationError as e:
            drop(path, f"invalid: {_err(e)}")
            continue
        reason = _refs_problem(m.refs, ev)
        if not reason and (not m.text.strip() or not any(m.text in t for t in texts)):
            reason = "no sentence on the page holds this phrase"
        if not reason and m.kind == "underline" and not ev.proof & set(m.refs):
            reason = "an underline is proof: it needs a test or build run that still passes"
        if not reason and m.kind == "bracket" and not any(same_words(m.text, t) for t in unsaid):
            reason = "a bracket needs an unverified_assumption flag in the same words"
        if not reason and len(kept) >= MAX_MARKS:
            reason = f"over the limit of {MAX_MARKS}"
        if reason:
            drop(path, reason)
        else:
            kept.append(m)
    return kept


def _items(raw, model, name: str, limit: int, ev: Evidence, drop,
           indices: list[int] | None = None) -> list:  # fmt: skip
    kept = []
    for i, item in enumerate(raw or []):
        path = f"{name}[{i}]"
        if (
            model is ImpactLine
            and isinstance(item, dict)
            and not isinstance(item.get("part", ""), str)
        ):
            drop(f"{path}.part", "expected a part id or participant name")
            item = {**item, "part": ""}
        try:
            obj = model.model_validate(item)
        except ValidationError as e:
            drop(path, f"invalid: {_err(e)}")
            continue
        if reason := _refs_problem(obj.refs, ev):
            drop(path, reason)
        elif len(kept) >= limit:
            drop(path, f"over the limit of {limit}")
        else:
            kept.append(obj)
            if indices is not None:
                indices.append(i)
    return kept


def _shots(impact: list[ImpactLine], facts: dict, drop, indices: list[int]) -> None:
    """Only pictures the log holds, light enough, and at most MAX_SHOTS on the page."""
    shots = {f["id"]: f for f in facts.get("facts", []) if f.get("kind") == "screenshot"}
    kept = 0
    for i, line in zip(indices, impact, strict=True):
        for side in ("shot_before", "shot_after"):
            fid = getattr(line, side)
            if not fid:
                continue
            fact = shots.get(fid)
            reason = (
                f"{fid} is not a screenshot fact" if fact is None
                else f"{fid} is {fact['data'].get('kb')} KB, limit {MAX_SHOT_KB}"
                if (fact["data"].get("kb") or 0) > MAX_SHOT_KB
                else f"over the limit of {MAX_SHOTS} pictures" if kept >= MAX_SHOTS
                else None
            )  # fmt: skip
            if reason:
                drop(f"impact[{i}].{side}", reason)
                setattr(line, side, "")
            else:
                kept += 1


def _impact_parts(impact: list[ImpactLine], block, ev: Evidence, drop, indices: list[int]) -> None:
    """A link needs an unambiguous surviving part and a shared edit of a file it reaches."""
    parts = named_parts(block)
    for i, line in zip(indices, impact, strict=True):
        if not line.part:
            continue
        matches = [behind for name, behind in parts if name == line.part]
        if len(matches) != 1:
            reason = "no unique top-level part with that id or participant name"
        else:
            # Use the same explicit-files-first rule as the page's opener. A general
            # prompt or a test shared by several parts cannot establish the relationship.
            shared_edit = any(
                ev.edit_files.get(r, set()) & (set(files) if files else ev.fact_files[r])
                for files, refs in matches[0] for r in refs if r in line.refs
            )  # fmt: skip
            reason = "" if shared_edit else "part and impact need a shared edit of the part's files"
        if reason:
            drop(f"impact[{i}].part", reason)
            line.part = ""


def _asked(raw, facts: dict, drop) -> list[str]:
    """Done irreversible actions only: one waiting on approval is still the user's call."""
    acts = [f for f in facts.get("facts", []) if f.get("kind") == "irreversible_action"]
    done = {f["id"] for f in acts if not f.get("data", {}).get("pending")}
    kept = []
    for fid in raw if isinstance(raw, list) else []:
        if fid in done:
            kept.append(fid)
        else:
            drop(f"asked[{fid}]", "not a done irreversible action")
    return kept


def _notes(raw, ev: Evidence, drop) -> list[Note]:
    """Notes on files this run changed; which block holds each one's line is checked against
    the diff when the page is written (report.with_notes)."""
    out = []
    for n in _items(raw, Note, "notes", MAX_NOTES, ev, drop):
        if reason := _files_problem([n.file], ev):
            drop(f"notes[{n.file}]", reason)
        elif len(n.line.strip()) < 3:
            drop(f"notes[{n.file}]", "line: copy a few words of one changed line")
        else:
            out.append(n)
    return out


def _clean_focus(raw, ev: Evidence, drop, path="block"):
    """Discard bad optional targets before Pydantic can reject their enclosing picture."""
    if not isinstance(raw, dict):
        return raw
    clean = raw.copy()
    for key in ("nodes", "steps", "before", "after", "parts", "messages"):
        if not isinstance(raw.get(key), list):
            continue
        clean[key] = raw[key].copy()
        for i, item in enumerate(raw[key]):
            if not isinstance(item, dict):
                continue
            here = f"{path}.{key}[{i}]"
            node = clean[key][i] = item.copy()
            if path == "block" and "inside" in node:
                node["inside"] = _clean_focus(node["inside"], ev, drop, here + ".inside")
            if node.get("focus") is None:
                files, refs = node.get("files", []), node.get("refs", [])
                if (
                    path != "block"
                    and isinstance(files, list)
                    and isinstance(refs, list)
                    and all(isinstance(x, str) for x in files + refs)
                    and (target := ev.unique_focus(files, refs))
                ):
                    node["focus"] = target.model_dump()
                continue
            try:
                focus = CodeFocus.model_validate(node["focus"])
            except ValidationError:
                reason = "expected file and hunk"
            else:
                refs, files = node.get("refs"), node.get("files", [])
                if (
                    isinstance(refs, list)
                    and isinstance(files, list)
                    and ev.backs_focus(focus, files, refs)
                ):
                    continue
                reason = "no unique changed hunk backed by this part's edits"
            drop(here + ".focus", reason)
            del node["focus"]
    return clean


def _block(raw, ev: Evidence, drop, max_nodes: int):
    if raw is None:
        return None
    try:
        block = BLOCK.validate_python(_clean_focus(raw, ev, drop))
    except ValidationError as e:
        drop("block", f"invalid: {_err(e)}")
        return None
    limit = {"sequence": MAX_CALLS, "graph": MAX_GRAPH_NODES}.get(block.type, max_nodes)
    budget = [limit]

    def keep(items: list, path: str, width: int | None = None, grouped: bool = False,
             check=None) -> list:  # fmt: skip
        out = []
        for i, node in enumerate(items):
            here = f"{path}[{i}]"
            reason = (check(node) if check else None) or _refs_problem(node.refs, ev)
            reason = reason or _files_problem(getattr(node, "files", []), ev)
            if not reason and grouped and not (node.files or ev.reach_files(node.refs)):
                reason = "a group needs its files: enter on it must reach them"
            if not reason and (url := _url_problem(getattr(node, "url", None), ev)):
                drop(f"{here}.url", url)  # the source is backed; only its link is not
                node = node.model_copy(update={"url": None})
            if width is not None and len(node.cells) != width:
                reason = f"{len(node.cells)} cells for {width} columns"
            if reason:
                drop(here, reason)
            elif budget[0] <= 0:
                drop(here, f"over the limit of {limit} per block")
            else:
                budget[0] -= 1
                out.append(node)
        return out

    t = block.type
    if t == "none":
        return block
    if t == "sequence":
        if len(block.participants) > MAX_PARTICIPANTS:
            drop("block", f"{len(block.participants)} participants, limit {MAX_PARTICIPANTS}")
            return None
        parts = set(block.participants)

        def between(m) -> str | None:
            ok = {m.sender, m.receiver} <= parts and m.sender != m.receiver
            return None if ok else f"{m.sender} → {m.receiver}: not two participants"

        # Every arrow must reach a file the agent changed: the flow is read from its edits.
        block.messages = keep(block.messages, "block.messages", grouped=True, check=between)
        block.parts = _parts(block.parts, parts, ev, drop)
        empty = not block.messages
    elif t == "graph":
        empty = not _graph(block, keep, ev, drop)
    elif t == "before_after":
        block.before, block.after = (
            keep(block.before, "block.before", grouped=True),
            keep(block.after, "block.after", grouped=True),
        )
        empty = not (block.before or block.after)
    elif t == "chain":
        block.steps = keep(block.steps, "block.steps")
        empty = not block.steps
    elif t == "sources":
        if reason := _refs_problem(block.verdict.refs, ev):
            drop("block.verdict", reason)
            drop("block", "a sources block needs its verdict")
            return None
        block.items = keep(block.items, "block.items")
        empty = not block.items
    elif t == "table":
        block.rows = keep(block.rows, "block.rows", width=len(block.columns))
        empty = not block.rows
    elif t == "timeline":
        block.items = keep(block.items, "block.items")
        empty = not block.items
    else:  # tree
        block.root = _tree(block.root, "block.root", ev, drop, budget, max_nodes)
        empty = block.root is None
    if empty:
        drop("block", "nothing left after dropping")
        return None
    return block


def _parts(parts: list, names: set[str], ev: Evidence, drop) -> list:
    """What a sequence's participants open: backed like a box, at most one each."""
    kept: dict = {}
    for i, p in enumerate(parts):
        reason = _refs_problem(p.refs, ev) or _files_problem(p.files, ev)
        if p.name not in names:
            reason = f"{p.name}: not a participant"
        elif p.name in kept:
            reason = f"a second part named {p.name}"
        if reason:
            drop(f"block.parts[{i}]", reason)
        else:
            kept[p.name] = p
    return list(kept.values())


def _insides(block, ev: Evidence, drop) -> None:
    """A part's inside is checked like the home picture's graph, and has none of its own: its
    boxes open the code."""
    kept = 0
    for name in ("steps", "before", "after", "nodes", "parts"):
        for i, part in enumerate(getattr(block, name, [])):
            if getattr(part, "inside", None) is None:
                continue
            path = f"block.{name}[{i}].inside"
            if kept >= MAX_INSIDE:
                drop(path, f"over the limit of {MAX_INSIDE} parts drawn from the inside")
                part.inside = None
                continue
            part.inside = _block(
                part.inside, ev, lambda p, why, path=path: drop(path + p[len("block") :], why), 0
            )
            if part.inside and not part.inside.edges:
                drop(path, "no edges left: nothing to follow")
                part.inside = None
            kept += part.inside is not None


def _graph(block, keep, ev: Evidence, drop) -> bool:
    """Nodes as any box; then groups that hold together; then edges between kept nodes.
    False when no node is left."""
    seen: set[str] = set()

    def once(node) -> str | None:
        if node.id in seen:
            return f"a second node with id {node.id}"
        seen.add(node.id)
        return None

    block.nodes = keep(block.nodes, "block.nodes", check=once)
    groups = {g.id: g for g in block.groups}
    kept: list = []
    for i, g in enumerate(block.groups):
        depth, up, chain = 1, g.parent, {g.id}
        while up is not None and up in groups and up not in chain:
            chain.add(up)
            depth, up = depth + 1, groups[up].parent
        if up is not None:  # a parent that does not exist, or a loop
            reason = "its parent group loops back to it" if up in chain else f"no group {up}"
        elif depth > MAX_DEPTH:
            reason = f"{depth} levels of groups, limit {MAX_DEPTH}"
        else:
            kept.append(g)
            continue
        drop(f"block.groups[{i}]", reason)
    ids = {g.id for g in kept}
    block.groups = [g for g in kept if g.parent is None or g.parent in ids]
    ids = {g.id for g in block.groups}
    for i, n in enumerate(block.nodes):
        if n.group is not None and n.group not in ids:
            drop(f"block.nodes[{i}].group", f"no group {n.group}")
            n.group = None
    nodes, edges, pairs = {n.id for n in block.nodes}, [], set()
    for i, e in enumerate(block.edges):
        here = f"block.edges[{i}]"
        missing = [x for x in (e.source, e.target) if x not in nodes]
        if missing:
            reason = f"no node {', '.join(missing)}"
        elif e.source == e.target:
            reason = "an edge from a node to itself"
        elif (e.source, e.target, e.label) in pairs:
            reason = "the same edge twice"
        else:
            reason = _refs_problem(e.refs, ev)
        if reason is None and len(edges) >= MAX_EDGES:
            reason = f"over the limit of {MAX_EDGES} edges"
        if reason:
            drop(here, reason)
        else:
            pairs.add((e.source, e.target, e.label))
            edges.append(e)
    block.edges = edges
    return bool(block.nodes)


def _tree(
    node: TreeNode, path: str, ev: Evidence, drop, budget: list[int], max_nodes: int
) -> TreeNode | None:
    """A folder keeps the children that survive; a file needs fact refs or a changed file."""
    if node.children:
        kids = [
            k
            for i, c in enumerate(node.children)
            if (k := _tree(c, f"{path}.children[{i}]", ev, drop, budget, max_nodes)) is not None
        ]
        node.children = kids
        return node if kids else None
    problem = (_refs_problem(node.refs, ev) if node.refs else None) or _files_problem(
        node.files, ev
    )
    if problem or not (node.refs or node.files):
        drop(path, problem or "a file node needs fact refs or a changed file")
        return None
    if budget[0] <= 0:
        drop(path, f"over the limit of {max_nodes} per block")
        return None
    budget[0] -= 1
    return node


def _refs_problem(refs: list[str], ev: Evidence) -> str | None:
    if not refs:
        return "no refs: nothing backs it"
    unknown = [r for r in refs if r not in ev.ids]
    return f"unknown fact id {', '.join(unknown)}" if unknown else None


def _files_problem(files: list[str], ev: Evidence) -> str | None:
    unchanged = [f for f in files if f not in ev.files]
    return f"file {', '.join(unchanged)} did not change in this run" if unchanged else None


def _url_problem(url: str | None, ev: Evidence) -> str | None:
    return f"url {url} was not fetched in this run" if url and url not in ev.urls else None


def _err(e: ValidationError) -> str:
    first = e.errors()[0]
    where = ".".join(str(p) for p in first["loc"])
    return f"{where}: {first['msg']}" if where else first["msg"]
