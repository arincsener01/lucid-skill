"""What the agent reads to write its spec, and the flags the facts add to it.

Moved from luseit 1c24ef0: gist, with_fact_flags, _input (here facts_input) and their
constants from narrator/live.py; function_name and DEFINITION from narrator/explain.py.
The narrator itself (model calls, debounce, spec store) did not come: the agent writes the spec.
"""

import re

from luseit.git.diff import FileChange, Hunk
from luseit.render.fallback import fact_flags
from luseit.render.spec import RenderSpec
from luseit.render.validate import MAX_FLAGS

FACT_FLAGS = ("irreversible", "plan_mismatch", "false_claim")  # lucid's own, never the model's
DEFINITION = re.compile(r"\b(?:def|function|func|fn)\s+([A-Za-z_]\w*)")
CALL = re.compile(r"(?<![\w.])([A-Za-z_][\w.]*)\s*\(")
NOT_CALLS = {  # words a "name(" can be without being a call to another part
    "if", "for", "while", "return", "elif", "and", "or", "not", "in", "print", "len", "str",
    "int", "float", "list", "dict", "set", "tuple", "bool", "range", "isinstance", "super",
    "def", "function", "func", "fn", "class", "lambda", "assert", "raise", "with", "await",
    "switch", "catch", "typeof", "new", "self", "this", "round", "sum", "min", "max", "abs",
    "sorted", "reversed", "enumerate", "zip", "map", "filter", "any", "all", "open", "repr",
    "getattr", "setattr", "hasattr", "type", "format", "join", "append", "get", "items",
}  # fmt: skip
MAX_NAMES = 6  # per file and per list: what the edits did, in a line, not the diff


def function_name(h: Hunk) -> str | None:
    """The function a hunk changes: one it defines, else the nearest one above its first
    change (in the context lines, then in git's header)."""
    for op, text in h.lines:
        if op != " " and (m := DEFINITION.search(text)):
            return m[1]
    name = m[1] if (m := DEFINITION.search(h.header)) else None
    for op, text in h.lines:
        if op != " ":
            break
        if m := DEFINITION.search(text):
            name = m[1]
    return name


def gist(change: FileChange) -> dict:
    """What a file's edits did, in names: the functions they change, the ones they define,
    and the names their added lines now call that no removed line called. Read from the diff,
    so the agent can tell how parts link without reading the code again.
    shortcut: a regex over lines, not a parser; a name called in a string or a comment counts,
    so the skill treats these as hints next to the facts, never as facts alone."""
    added = [t for h in change.hunks for op, t in h.lines if op == "+"]
    removed = [t for h in change.hunks for op, t in h.lines if op == "-"]
    defines = list(dict.fromkeys(m[1] for t in added if (m := DEFINITION.search(t))))
    gone = {m[1] for t in removed for m in CALL.finditer(t)}
    calls = [
        name
        for name in dict.fromkeys(m[1] for t in added for m in CALL.finditer(t))
        if name not in gone and name.split(".")[-1] not in NOT_CALLS and name not in defines
    ]
    changes = [n for n in dict.fromkeys(filter(None, map(function_name, change.hunks)))
               if n not in defines]  # fmt: skip
    out = {"defines": defines, "changes": changes, "now_calls": calls}
    return {k: v[:MAX_NAMES] for k, v in out.items() if v}


def facts_input(facts: dict, new, language: str = "auto",
                changes: list[FileChange] = ()) -> dict:  # fmt: skip
    """luseit's narrator input without previous_spec: the agent writes the spec once."""
    plan = facts.get("plan") or {}
    gists = {c.path: g for c in changes if (g := gist(c))}
    hunks = {}
    remaining = 60
    for c in changes:
        if remaining and c.hunks and not c.binary:
            hunks[c.path] = [
                {"id": h.hunk_id, "symbol": function_name(h), "new_start": h.new_start}
                for h in c.hunks[: min(12, remaining)]
            ]
            remaining -= len(hunks[c.path])
    return {
        "prompt": facts["prompt"],
        "language": language,
        "tracked_mid_run": facts["tracked_mid_run"],
        "new_facts": [
            f.model_dump(mode="json", include={"id", "kind", "summary", "refs", "data"})
            for f in new
        ],
        "run": {
            "state": facts["run"]["state"],
            "mix": facts["mix"],
            "files": [
                {k: f[k] for k in ("path", "old_path", "status", "added", "removed", "mix")}
                | ({"edits": gists[f["path"]]} if f["path"] in gists else {})
                | ({"hunks": hunks[f["path"]]} if f["path"] in hunks else {})
                for f in facts["files"]
            ],
            "plan": [
                {"id": s["step_id"], "text": s["text"], "status": s["status"]}
                for s in plan.get("plan", {}).get("steps", [])
            ],
        },
    }


def with_fact_flags(spec: RenderSpec, facts: dict) -> RenderSpec:
    own = fact_flags(facts["facts"])
    model = [f for f in spec.flags if f.kind not in FACT_FLAGS]
    return spec.model_copy(
        update={"flags": (own + model)[:MAX_FLAGS], "tracked_mid_run": facts["tracked_mid_run"]}
    )
