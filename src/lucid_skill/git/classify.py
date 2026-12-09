"""Where to look: each changed line is test, moved, added (a new file) or behavior.

In that order: a line in a test file is test even when it moved. Blank lines are not
counted. Counts add up per file, per box (any group of files) and per run.
"""

from collections.abc import Iterable

from pydantic import BaseModel

from lucid_skill.git.diff import FileChange
from lucid_skill.git.moves import MovedBlock, find_moves
from lucid_skill.plan.keywords import TEST_PATH

KINDS = ("behavior", "moved", "added", "test")


class Counts(BaseModel):
    behavior: int = 0
    moved: int = 0
    added: int = 0
    test: int = 0

    def __add__(self, other: "Counts") -> "Counts":
        return Counts(**{k: getattr(self, k) + getattr(other, k) for k in KINDS})

    @property
    def total(self) -> int:
        return sum(getattr(self, k) for k in KINDS)


class ChangeMix(BaseModel):
    total: Counts
    files: dict[str, Counts]
    moved: list[MovedBlock]
    kinds: dict[str, list[str | None]]  # hunk_id -> kind of each line; None: context, blank

    def for_paths(self, paths: Iterable[str]) -> Counts:
        """A box's counts: the sum over its files."""
        return sum((self.files.get(p, Counts()) for p in paths), Counts())


def classify(changes: list[FileChange]) -> ChangeMix:
    blocks, moved, edited = find_moves(changes)
    files, kinds = {}, {}
    for c in changes:
        counts = files[c.path] = Counts()
        is_test = bool(TEST_PATH.search(c.path))
        for h in c.hunks:
            line_kinds = kinds[h.hunk_id] = []
            for i, (op, text) in enumerate(h.lines):
                if op == " " or not text.strip():
                    kind = None
                elif is_test:
                    kind = "test"
                elif (h.hunk_id, i) in moved:
                    kind = "moved"
                elif c.status == "A" and (h.hunk_id, i) not in edited:
                    kind = "added"
                else:
                    kind = "behavior"
                line_kinds.append(kind)
                if kind:
                    setattr(counts, kind, getattr(counts, kind) + 1)
    return ChangeMix(total=sum(files.values(), Counts()), files=files, moved=blocks, kinds=kinds)
