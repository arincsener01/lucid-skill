"""Code that moved rather than changed, within a file or across files. No LLM.

Lines are compared stripped (indentation and line endings ignored; blank lines skipped).
A run of 3 removed lines that reappears as added lines starts a block, which then grows
for as long as the lines keep matching. A block may contain a few edited lines (up to
MAX_GAP in a row, when matching resumes after them): it is then moved_with_edits
(identical=False) and those edited lines stay behavior changes, even in a new file.
A second pass catches blocks edited too densely for a 3-line anchor (see _align).

Not moves: code re-indented within one Python or YAML file, where indentation
decides which block the code belongs to (out of an `if`: a behavior change); a second-pass
match where it stood (an in-place edit); anything in lock files (version bumps look alike).
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from pydantic import BaseModel

from lucid_skill.git.diff import FileChange

WINDOW = 3
MIN_WINDOW_CHARS = 20  # "}", "end", "else:" in a row are not moved code
MAX_GAP = 2
MAX_CANDIDATES = 20  # repetitive code: enough to find the longest match
SIMILAR_LINE = 0.6  # shared words: "self.books" -> "inventory.books" is the same line, edited
FUZZY_CANDIDATES = 5  # removed stretches lined up with each added one, most shared lines first
SIMILAR_BLOCK = 0.6
INDENT_SYNTAX = re.compile(r"\.(py|pyi|pyw|ya?ml)$", re.IGNORECASE)
YAML = re.compile(r"\.ya?ml$", re.IGNORECASE)
LOCK_FILE = re.compile(
    r"(^|/)([^/]+\.lock|package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|go\.sum)$"
)


class MovedBlock(BaseModel):
    from_path: str
    from_range: tuple[int, int]  # first and last line, old side
    to_path: str
    to_range: tuple[int, int]  # first and last line, new side
    lines: int  # lines on the new side, edited ones included
    identical: bool  # False: moved_with_edits
    reindented: bool = False  # its indentation changed


@dataclass(frozen=True)
class Line:
    path: str
    hunk_id: str
    index: int  # position in hunk.lines
    lineno: int
    norm: str
    words: frozenset[str]
    lead: str  # indentation
    group: tuple[str, int]  # removed and added lines with the same group replace each other


def runs(changes: list[FileChange], op: str) -> list[list[Line]]:
    """Removed ("-") or added ("+") lines in stretches no context line interrupts."""
    out = []
    for c in changes:
        if LOCK_FILE.search(c.path):
            continue
        path = (c.old_path or c.path) if op == "-" else c.path
        for h in c.hunks:
            old, new, run, context = h.old_start, h.new_start, [], 0
            for i, (o, text) in enumerate(h.lines):
                if o == op and text.strip():
                    lineno, norm = old if op == "-" else new, text.strip()
                    words = frozenset(re.findall(r"\w+", norm))
                    lead = text[: len(text) - len(text.lstrip())]
                    group = (h.hunk_id, context)
                    run.append(Line(path, h.hunk_id, i, lineno, norm, words, lead, group))
                elif o == " ":
                    context += 1
                    if run:
                        out.append(run)
                        run = []
                old += o != "+"
                new += o != "-"
            if run:
                out.append(run)
    return out


def find_moves(
    changes: list[FileChange],
) -> tuple[list[MovedBlock], set[tuple[str, int]], set[tuple[str, int]]]:
    """Moved blocks; the (hunk_id, line index) of the lines they moved unchanged; and of the
    lines edited inside them."""
    removed, added = runs(changes, "-"), runs(changes, "+")
    index: dict[tuple[str, ...], list[tuple[int, int]]] = defaultdict(list)
    for ri, run in enumerate(removed):
        for j in range(len(run) - WINDOW + 1):
            if key := _window(run, j):
                index[key].append((ri, j))
    used: dict[int, set[int]] = defaultdict(set)  # removed stretch -> lines already matched
    hit: set[int] = set()  # added stretches with a block
    blocks, out = [], (set(), set())
    for add in added:
        i = 0
        while i <= len(add) - WINDOW:
            best = None
            for ri, j in index.get(_window(add, i), [])[:MAX_CANDIDATES]:
                if any(j + d in used[ri] for d in range(WINDOW)):
                    continue
                match = _extend(add, i, removed[ri], j, used[ri])
                if _scope_change(add, removed[ri], match[0]):
                    continue
                if best is None or len(match[0]) > len(best[1][0]):
                    best = (ri, match)
            if best is None:
                i += 1
                continue
            ri, match = best
            used[ri] |= {r for _, r in match[0]} | set(match[2])
            hit.add(id(add))
            blocks.append(_record(out, add, removed[ri], *match))
            i = max([a for a, _ in match[0]] + match[1]) + 1
    # Moved with too many edits for a 3-line anchor, like a method turned into a function
    # (self -> inventory on every other line): line up stretches pass 1 left untouched.
    # A block needs a line kept as it was, so only stretches sharing one are lined up.
    free = defaultdict(set)
    for ri, rem in enumerate(removed):
        if not used[ri] and len(rem) >= WINDOW:
            for line in rem:
                free[line.norm].add(ri)
    for add in added:
        # YAML blocks look alike across files (a `permissions:` in every workflow).
        if id(add) in hit or len(add) < WINDOW or YAML.search(add[0].path):
            continue
        shared = Counter(
            ri
            for norm in {x.norm for x in add}
            for ri in free.get(norm, ())
            if removed[ri][0].group != add[0].group  # where it stood: an edit, not a move
        )
        best = None
        for ri, _ in shared.most_common(FUZZY_CANDIDATES):
            if used[ri] or not (match := _align(add, removed[ri])):
                continue
            if not _scope_change(add, removed[ri], match[1]):
                if best is None or match[0] > best[1][0]:
                    best = (ri, match)
        if best:
            ri, (_, *match) = best
            used[ri] |= set(range(len(removed[ri])))
            blocks.append(_record(out, add, removed[ri], *match))
    return blocks, *out


def _record(out, add, rem, pairs, edits_a, edits_r) -> MovedBlock:
    moved, edited = out
    moved |= {(add[a].hunk_id, add[a].index) for a, _ in pairs}
    moved |= {(rem[r].hunk_id, rem[r].index) for _, r in pairs}
    edited |= {(add[a].hunk_id, add[a].index) for a in edits_a}
    edited |= {(rem[r].hunk_id, rem[r].index) for r in edits_r}
    a_idx = [a for a, _ in pairs] + edits_a
    r_idx = [r for _, r in pairs] + edits_r
    return MovedBlock(
        from_path=rem[r_idx[0]].path,
        from_range=(rem[min(r_idx)].lineno, rem[max(r_idx)].lineno),
        to_path=add[a_idx[0]].path,
        to_range=(add[min(a_idx)].lineno, add[max(a_idx)].lineno),
        lines=len(a_idx),
        identical=not (edits_a or edits_r),
        reindented=any(add[a].lead != rem[r].lead for a, r in pairs),
    )


def _scope_change(add, rem, pairs) -> bool:
    """Re-indented within one file where indentation is syntax: it may now belong to another
    block (out of an `if`, under another job). Moved to another file, it is still a move."""
    a, r = pairs[0]
    return bool(
        add[a].path == rem[r].path
        and INDENT_SYNTAX.search(add[a].path)
        and any(add[x].lead != rem[y].lead for x, y in pairs)
    )


def _align(add: list[Line], rem: list[Line]) -> tuple[int, list, list[int], list[int]] | None:
    """Line the two stretches up; a block when, over the span they share, at least
    SIMILAR_BLOCK of the lines are the same or nearly (SIMILAR_LINE) and some are the same."""
    a_norm, r_norm = [x.norm for x in add], [x.norm for x in rem]
    sm = SequenceMatcher(None, r_norm, a_norm, autojunk=False)
    pairs, similar = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            pairs += zip(range(j1, j2), range(i1, i2), strict=True)
        elif tag == "replace":
            similar += [
                (a, r)
                for a, r in zip(range(j1, j2), range(i1, i2), strict=False)
                if _jaccard(add[a].words, rem[r].words) >= SIMILAR_LINE
            ]
    matched = sorted(pairs + similar)
    if not pairs or len(matched) < WINDOW:
        return None
    if sum(len(a_norm[a]) for a, _ in matched) < 2 * MIN_WINDOW_CHARS:
        return None
    a_lo, a_hi = matched[0][0], matched[-1][0]
    r_lo, r_hi = min(r for _, r in matched), max(r for _, r in matched)
    if len(matched) < SIMILAR_BLOCK * max(a_hi - a_lo + 1, r_hi - r_lo + 1):
        return None
    paired_a, paired_r = {a for a, _ in pairs}, {r for _, r in pairs}
    edits_a = [a for a in range(a_lo, a_hi + 1) if a not in paired_a]
    edits_r = [r for r in range(r_lo, r_hi + 1) if r not in paired_r]
    return len(matched), pairs, edits_a, edits_r


def _window(run: list[Line], j: int) -> tuple[str, ...] | None:
    key = tuple(line.norm for line in run[j : j + WINDOW])
    return key if sum(map(len, key)) >= MIN_WINDOW_CHARS else None


def _extend(add, a, rem, r, used) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    pairs, edits_a, edits_r = [], [], []
    while True:
        while a < len(add) and r < len(rem) and r not in used and add[a].norm == rem[r].norm:
            pairs.append((a, r))
            a, r = a + 1, r + 1
        gap = _resume(add, a, rem, r, used)
        if gap is None:
            return pairs, edits_a, edits_r
        edits_a += range(a, a + gap[0])
        edits_r += range(r, r + gap[1])
        a, r = a + gap[0], r + gap[1]


def _resume(add, a, rem, r, used) -> tuple[int, int] | None:
    """Smallest skip (added lines, removed lines) after which matching goes on: for 2 lines,
    or for the last line of both stretches."""
    gaps = sorted(
        ((da, dr) for da in range(MAX_GAP + 1) for dr in range(MAX_GAP + 1) if da or dr),
        key=sum,
    )
    for da, dr in gaps:
        x, y = a + da, r + dr
        n = 2 if x + 2 <= len(add) and y + 2 <= len(rem) else 1
        if x + n > len(add) or y + n > len(rem):
            continue
        if n == 1 and (x + 1 < len(add) or y + 1 < len(rem)):
            continue
        if all(add[x + k].norm == rem[y + k].norm and y + k not in used for k in range(n)):
            return da, dr
    return None


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0
