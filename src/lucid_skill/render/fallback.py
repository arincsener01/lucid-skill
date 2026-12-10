"""The view without an LLM, from facts alone: a one-line count from the ChangeMix, the changed
files by folder with their counts, and the flags the facts themselves raise. Shown when the
narrator is off, over budget, or returned an invalid narrative.
"""

from pathlib import PurePosixPath

from lucid_skill.i18n import tr
from lucid_skill.render.spec import Flag, RenderSpec, Sentence, Tree, TreeNode

KINDS = ("behavior", "moved", "added", "test")
MAX_RUNS = 3  # the latest test and build runs shown under HOW WE KNOW


def fallback(facts: dict, language: str = "en") -> RenderSpec:
    files = facts.get("files", [])
    all_facts = facts.get("facts", [])
    edits = _edits_by_file(all_facts)
    mix = {k: sum(f.get("mix", {}).get(k, 0) for f in files) for k in KINDS}
    n = len(files)
    text = (
        tr(language, "fallback.changed", n=n, behavior=mix["behavior"], moved=mix["moved"])
        if files
        else tr(language, "fallback.none")
    )
    refs = sorted({i for ids in edits.values() for i in ids}, key=_order)
    first = [all_facts[0]["id"]] if all_facts else []
    return RenderSpec(
        narrative=Sentence(text=text, refs=refs or first),
        flags=fact_flags(all_facts),
        block=Tree(type="tree", root=_tree(files, edits)) if files else None,
        tracked_mid_run=bool(facts.get("tracked_mid_run")),
    )


def _edits_by_file(facts: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in facts:
        if f["kind"] == "edit":
            for r in f.get("refs", []):
                if r["type"] == "file":
                    out.setdefault(r["id"], []).append(f["id"])
    return out


def _tree(files: list[dict], edits: dict[str, list[str]]) -> TreeNode:
    root = TreeNode(title=".")
    for f in sorted(files, key=lambda f: f["path"]):
        *folders, name = PurePosixPath(f["path"]).parts
        node = root
        for part in folders:
            node = next((c for c in node.children if c.title == part and c.children), None) or _add(
                node, TreeNode(title=part)
            )
        badges = {k: v for k, v in f.get("mix", {}).items() if v}
        _add(
            node,
            TreeNode(title=name, refs=edits.get(f["path"], []), files=[f["path"]], badges=badges),
        )
    return root


def _add(parent: TreeNode, child: TreeNode) -> TreeNode:
    parent.children.append(child)
    return child


def test_runs(facts: dict) -> list[dict]:
    """The run's latest test and build runs: what checked the work, apart from the agent."""
    runs = [f for f in facts.get("facts", []) if f["kind"] in ("test_run", "build_run")]
    return runs[-MAX_RUNS:]


def proof_runs(facts: dict) -> set[str]:
    """The test and build runs that still prove something: passed, and no later run of the
    same kind did otherwise."""
    proven: dict[str, set[str]] = {"test_run": set(), "build_run": set()}
    for f in facts.get("facts", []):
        if (ids := proven.get(f.get("kind"))) is None:
            continue
        if (f.get("data") or {}).get("status") == "passed":
            ids.add(f["id"])
        else:
            ids.clear()
    return proven["test_run"] | proven["build_run"]


def fact_flags(facts: list[dict]) -> list[Flag]:
    """Flags the facts raise by themselves, whatever the model says: irreversible actions and
    plan steps marked done without evidence."""
    flags = []
    for f in facts:
        if f["kind"] == "irreversible_action":
            flags.append(Flag(kind="irreversible", text=f["summary"], refs=[f["id"]]))
        elif f["kind"] == "plan_step_done" and f.get("data", {}).get("evidence") == "missing":
            notes = "; ".join(f["data"].get("notes", []))
            flags.append(
                Flag(kind="plan_mismatch", text=f"{f['summary']} ({notes})", refs=[f["id"]])
            )
    return flags


def _order(fact_id: str) -> int:
    return int(fact_id.lstrip("f") or 0)
