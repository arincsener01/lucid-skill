"""The render spec: what the narrator returns and the page draws. Every item carries refs to
fact ids (facts.json); validate.py drops what is not backed by them.
"""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Refs = list[str]  # fact ids: f1, f2, ...


class Sentence(BaseModel):
    text: str
    refs: Refs


class ImpactLine(BaseModel):
    area: Literal["users", "api", "data", "ops", "risk"]
    text: str
    refs: Refs
    # Ids of screenshot facts: how the screen looked before the run and after it (NAR-81).
    shot_before: str = ""
    shot_after: str = ""
    # A top-level graph/chain node id or sequence participant name, in the spec.
    part: str = ""


class Flag(BaseModel):
    kind: Literal[
        "out_of_scope", "unverified_assumption", "irreversible", "plan_mismatch", "false_claim"
    ]
    text: str
    refs: Refs


class CodeFocus(BaseModel):
    file: str
    hunk: str


class Node(BaseModel):
    focus: CodeFocus | None = None
    id: str
    title: str
    sub: str = ""
    kind: Literal["new", "changed", "same", "cause", "fix", "proof"]
    refs: Refs
    files: list[str] = []  # changed files it points at
    # one level down (NAR-79): what this part did before the run and does now, in plain words
    before: str = ""
    after: str = ""
    inside: "Graph | None" = None  # how the part works, where the home picture does not show it


class BeforeAfter(BaseModel):
    """A refactor: the shape before and after."""

    type: Literal["before_after"]
    before: list[Node]
    after: list[Node]


class Chain(BaseModel):
    """A bug fix: cause → fix → proof."""

    type: Literal["chain"]
    steps: list[Node]


class Source(BaseModel):
    title: str
    url: str | None = None
    stance: Literal["supports", "limits", "contradicts"]
    refs: Refs


class Verdict(BaseModel):
    label: Literal["true", "false", "conditionally_true", "unknown"]
    text: str
    refs: Refs


class Sources(BaseModel):
    """Research or a fact check: what each source says, and the verdict."""

    type: Literal["sources"]
    items: list[Source]
    verdict: Verdict


class TreeNode(BaseModel):
    """A folder (children) or a file (no children). A file needs fact refs or a changed file."""

    title: str
    refs: Refs = []
    files: list[str] = []
    badges: dict[str, int] = {}  # ChangeMix counts: behavior, moved, added, test
    children: list["TreeNode"] = []


class Tree(BaseModel):
    """A multi-file feature: the changed files by folder."""

    type: Literal["tree"]
    root: TreeNode


class Row(BaseModel):
    cells: list[str]
    refs: Refs


class Table(BaseModel):
    """A dependency upgrade or a config change: before and after side by side."""

    type: Literal["table"]
    columns: list[str]
    rows: list[Row]


class TimelineItem(BaseModel):
    title: str
    sub: str = ""
    refs: Refs


class Timeline(BaseModel):
    """A long operation or a migration: its steps in time."""

    type: Literal["timeline"]
    items: list[TimelineItem]


class Call(BaseModel):
    """One message of a sequence: who asks whom for what. A reply is drawn dashed."""

    focus: CodeFocus | None = None
    id: str
    title: str  # the arrow's label
    sender: str
    receiver: str
    reply: bool = False
    refs: Refs
    files: list[str] = []  # changed files it points at


class Part(BaseModel):
    """What a sequence's participant opens: a Node's words and inside, under the same name."""

    focus: CodeFocus | None = None
    name: str  # one of the participants
    before: str = ""
    after: str = ""
    inside: "Graph | None" = None
    refs: Refs
    files: list[str] = []


class Sequence(BaseModel):
    """A feature that adds a request path: the parts that talk, and what they say, in order.
    Read from the agent's edits, not from a run of the code."""

    type: Literal["sequence"]
    participants: list[str]
    messages: list[Call]
    parts: list[Part] = []


class GraphNode(Node):
    """A part of the code in a graph. `plain` when it is neither new nor changed."""

    kind: Literal["new", "changed", "same", "cause", "fix", "proof", "plain"] = "plain"
    shape: Literal["box", "rounded", "decision"] = "box"
    group: str | None = None  # the id of the group it sits in


class Edge(BaseModel):
    """How one part relates to another: calls, checks, moved into. Backed by facts."""

    source: str  # a node id
    target: str
    label: str = ""
    style: Literal["solid", "dashed"] = "solid"  # dashed: moved, or not a call at run time
    refs: Refs


class Group(BaseModel):
    """A frame around nodes (BEFORE / AFTER, a module); inside at most one other group."""

    id: str
    title: str
    parent: str | None = None


class Graph(BaseModel):
    """Parts and how they relate, when the relations are what the reader needs."""

    type: Literal["graph"]
    direction: Literal["TD", "LR"] = "TD"
    nodes: list[GraphNode]
    edges: list[Edge] = []
    groups: list[Group] = []


class NoPicture(BaseModel):
    """The narrator's choice: this change reads better as text. Not the same as no block
    yet (null), where the last picture stays."""

    type: Literal["none"]


Block = Annotated[
    BeforeAfter | Chain | Sources | Tree | Table | Timeline | Sequence | Graph | NoPicture,
    Field(discriminator="type"),
]


def named_parts(block: Block | None) -> list[tuple[str, list[tuple[list[str], Refs]]]]:
    """The top-level parts a reader can reach by name, in drawing order, and their sources."""
    if isinstance(block, (Graph, Chain)):
        nodes = block.nodes if isinstance(block, Graph) else block.steps
        return [(n.id, [(n.files, n.refs)]) for n in nodes]
    if isinstance(block, Sequence):
        told = {p.name: p for p in block.parts}
        return [
            (name, [(p.files, p.refs)] if (p := told.get(name)) else [
                (m.files, m.refs) for m in block.messages if name in (m.sender, m.receiver)
            ])
            for name in block.participants
        ]  # fmt: skip
    return []


class Mark(BaseModel):
    """A phrase of the page's text drawn by hand, one meaning per kind: underline =
    proof, circle = look at this, strike = not true, bracket = never said. ("box" = your decision
    comes from the flags, never from here.) Its view is chosen from its refs by the page."""

    text: str  # copied from one sentence of narrative, why, impact or a flag
    kind: Literal["underline", "circle", "strike", "bracket"]
    refs: Refs


class Note(BaseModel):
    """A changed block of a file told in words, one level below its lines (NAR-80). `line` is a
    few words copied from one added or removed line: the page opens the note on that block."""

    file: str
    line: str
    what: str
    why: str = ""  # the agent's own reason: the page shows it as not checked
    refs: Refs


class RenderSpec(BaseModel):
    narrative: Sentence
    why: Sentence | None = None  # what was asked and why, one line; null for a chain (its cause)
    impact: list[ImpactLine] = []
    flags: list[Flag] = []
    block: Block | None = None
    marks: list[Mark] = []
    notes: list[Note] = []
    # Ids of irreversible_action facts the user asked for, by the agent's word: the page tells
    # them as done, not as a decision.
    asked: list[str] = []
    tracked_mid_run: bool = False
    # What the narrator would have drawn with a part luseit lacks. Logged, never shown: it
    # tells which part to build next.
    wish: str = ""
    # The language the narrator wrote in ("tr"); "" when it did not say. Set on a run's first
    # narration and kept for the run (narrator/live.py).
    language: str = ""


LANGUAGE = re.compile(r"[a-z]{2,3}(-[a-z0-9]{2,8})*")


def language_code(raw) -> str:
    """A language code as luseit keeps it ("tr", "pt-br"), or "" for anything else."""
    code = str(raw or "").strip().lower().replace("_", "-")
    return code if LANGUAGE.fullmatch(code) else ""
