import random
import subprocess
import time
from pathlib import Path

import pytest

from lucid_skill.git.baseline import take
from lucid_skill.git.classify import Counts, classify
from lucid_skill.git.diff import FileChange, Hunk, diff

GOLDEN = Path(__file__).parent / "golden"
FUNC = """def unit_price(book, member=False):
    price = book.price
    if member:
        price = price * 0.9
    if book.stock >= 10:
        price = price * 0.95
    return round(price, 2)
"""
OTHER = """def describe(book):
    title = book.title.strip()
    return f"{title} by {book.author}"
"""


def git(repo, *args) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())


@pytest.fixture
def repo(tmp_path):
    def make(files: dict[str, str]) -> tuple[Path, object]:
        for name, text in files.items():
            write(tmp_path / name, text)
        git(tmp_path, "init", "-q")
        git(tmp_path, "add", ".")
        git(tmp_path, "commit", "-qm", "init")
        return tmp_path, take(tmp_path, "k")

    return make


def test_golden_refactor_matches_hand_count(tmp_path):
    # tests/golden/claude_refactor/notes.md: 21 lines, 10 moved (47.6%).
    r = tmp_path / "r"
    git(tmp_path, "clone", "-q", str(GOLDEN / "claude_refactor" / "repo.bundle"), str(r))
    git(r, "checkout", "-q", "start")
    base = take(r, "k")
    git(r, "checkout", "-q", "end")
    mix = classify(diff(r, base))
    assert abs(mix.total.moved / mix.total.total - 10 / 21) <= 0.05
    assert mix.total == Counts(behavior=6, moved=10, added=2, test=3)
    [block] = mix.moved
    assert (block.from_path, block.to_path, block.lines, block.identical) == (
        "src/shelf/inventory.py",
        "src/shelf/pricing.py",
        5,
        True,
    )


def test_move_within_a_file(repo):
    r, base = repo({"shop.py": FUNC + "\n\n" + OTHER})
    write(r / "shop.py", OTHER + "\n\n" + FUNC)
    mix = classify(diff(r, base))
    [block] = mix.moved
    assert block.from_path == block.to_path == "shop.py" and block.identical
    assert mix.total.behavior == 0 and mix.total.moved == 2 * block.lines


def test_move_across_files(repo):
    r, base = repo({"shop.py": OTHER + "\n\n" + FUNC, "pricing.py": "TAX = 0.2\n"})
    write(r / "shop.py", OTHER)
    write(r / "pricing.py", "TAX = 0.2\n\n\n" + FUNC)
    mix = classify(diff(r, base))
    [block] = mix.moved
    assert (block.from_path, block.to_path, block.lines, block.identical) == (
        "shop.py",
        "pricing.py",
        7,
        True,
    )
    assert block.from_range == (6, 12) and block.to_range == (4, 10)
    assert mix.files["shop.py"] == Counts(moved=7)
    assert mix.files["pricing.py"] == Counts(moved=7)


def test_one_edited_line_in_a_moved_block(repo):
    r, base = repo({"shop.py": OTHER + "\n\n" + FUNC, "pricing.py": "TAX = 0.2\n"})
    write(r / "shop.py", OTHER)
    write(r / "pricing.py", "TAX = 0.2\n\n\n" + FUNC.replace("0.9\n", "0.85\n"))
    changes = diff(r, base)
    mix = classify(changes)
    [block] = mix.moved
    assert not block.identical and block.lines == 7
    assert mix.total == Counts(moved=12, behavior=2)
    behavior = [
        (op, text.strip())
        for c in changes
        for h in c.hunks
        for (op, text), kind in zip(h.lines, mix.kinds[h.hunk_id], strict=True)
        if kind == "behavior"
    ]
    assert sorted(behavior) == [("+", "price = price * 0.85"), ("-", "price = price * 0.9")]


TS_FUNC = """function unitPrice(book, member) {
  let price = book.price;
  if (member) {
    price = price * 0.9;
  }
  return Math.round(price * 100) / 100;
}
"""


def test_reindented_block_is_moved(repo):
    r, base = repo({"shop.ts": TS_FUNC})
    body = "".join("  " + line if line.strip() else line for line in TS_FUNC.splitlines(True))
    write(r / "shop.ts", "export namespace Pricing {\n" + body + "}\n")
    mix = classify(diff(r, base))
    [block] = mix.moved
    assert block.identical and block.reindented and block.lines == 4
    # git keeps the inner "  }" as context, so the return line moves alone (under 3 lines)
    assert mix.total == Counts(moved=8, behavior=4)


def test_python_reindent_where_it_stood_is_behavior(repo):
    # Indentation is syntax: out of the `if`, account deletion now runs for everyone.
    before = (
        "def close_account(user):\n"
        "    if user.is_admin:\n"
        '        log_admin_action(user, "close")\n'
        "        revoke_all_tokens(user.account_id)\n"
        "        delete_account_data(user.account_id)\n"
        "        notify_billing_service(user.account_id)\n"
        "    return True\n"
    )
    after = before.replace("        revoke", "    revoke").replace("        delete", "    delete")
    after = after.replace("        notify", "    notify")
    r, base = repo({"accounts.py": before})
    write(r / "accounts.py", after)
    mix = classify(diff(r, base))
    assert mix.moved == [] and mix.total == Counts(behavior=6)


def test_python_code_moved_elsewhere_may_change_indentation(repo):
    r, base = repo(
        {
            "shop.py": "class Shop:\n    pass\n\n\nclass Pricing:\n"
            + "".join("    " + line if line.strip() else line for line in FUNC.splitlines(True)),
            "pricing.py": "TAX = 0.2\n",
        }
    )
    write(r / "shop.py", "class Shop:\n    pass\n")
    write(r / "pricing.py", "TAX = 0.2\n\n\n" + FUNC)
    [block] = classify(diff(r, base)).moved
    assert block.identical and block.reindented and block.to_path == "pricing.py"


def test_edit_where_it_stood_is_not_a_fuzzy_move(repo):
    # Seen in rich: a return value rewritten in place came out as "moved with edits".
    before = (
        "def split(text, before, pos, style, control):\n"
        "    return (\n"
        "        _Segment(before, style, control),\n"
        "        _Segment(text[pos:], style, control),\n"
        "    )\n"
    )
    after = before.replace("_Segment(before,", '_Segment(before[:pos] + " ",')
    after = after.replace("text[pos:]", '" " + text[pos + 1 :]')
    r, base = repo({"segment.py": before})
    write(r / "segment.py", after)
    mix = classify(diff(r, base))
    assert mix.moved == [] and mix.total == Counts(behavior=4)


def test_lock_files_have_no_moves(repo):
    entry = (
        '[[package]]\nname = "{name}"\nversion = "{v}"\n'
        'source = {{ registry = "https://pypi.org/simple" }}\n'
        'sdist = {{ url = "https://files.example/{name}-{v}.tar.gz", hash = "sha256:{h}" }}\n\n'
    )
    old = entry.format(name="click", v="8.1.7", h="aa") + entry.format(
        name="rich", v="13.0", h="bb"
    )
    new = entry.format(name="click", v="8.1.8", h="cc") + entry.format(
        name="rich", v="13.0", h="bb"
    )
    r, base = repo({"uv.lock": old})
    write(r / "uv.lock", new)
    mix = classify(diff(r, base))
    assert mix.moved == [] and mix.total.moved == 0


def test_short_and_trivial_runs_are_not_moves(repo):
    r, base = repo({"a.py": "x = 1\n}\n}\n}\n", "b.py": "y = 2\n"})
    write(r / "a.py", "x = 1\n")
    write(r / "b.py", "y = 2\n}\n}\n}\n")
    mix = classify(diff(r, base))
    assert mix.moved == [] and mix.total == Counts(behavior=6)


def test_test_files_and_new_files(repo):
    r, base = repo({"src/a.py": "a = 1\n"})
    write(r / "tests/test_a.py", "def test_a():\n    assert True\n")
    write(r / "src/b.py", "b = 2\n\nc = 3\n")
    mix = classify(diff(r, base))
    assert mix.files["tests/test_a.py"] == Counts(test=2)
    assert mix.files["src/b.py"] == Counts(added=2)  # the blank line is not counted
    assert mix.for_paths(["src/b.py", "tests/test_a.py", "missing.py"]) == Counts(added=2, test=2)


@pytest.mark.benchmark
def test_5000_line_diff_classifies_under_200ms():
    rnd = random.Random(7)
    old = [f"    value_{i} = compute(item, {i}) + offset_{i % 97}" for i in range(2500)]
    chunks = [old[i : i + 50] for i in range(0, 2500, 50)]
    rnd.shuffle(chunks)
    new = [line for chunk in chunks[:25] for line in chunk]
    new += [f"    other_{i} = fresh(item, {i})" for i in range(1250)]

    def change(path, op, lines):
        h = Hunk(
            hunk_id=path,
            path=path,
            old_start=1,
            old_len=len(lines) if op == "-" else 0,
            new_start=1,
            new_len=len(lines) if op == "+" else 0,
            header="@@",
            lines=[(op, t) for t in lines],
        )
        return FileChange(path=path, hunks=[h])

    changes = [change("old.py", "-", old), change("new.py", "+", new)]
    start = time.perf_counter()
    mix = classify(changes)
    elapsed = time.perf_counter() - start
    assert mix.total.total == 5000 and mix.total.moved == 2 * 1250
    assert elapsed < 0.2, f"{elapsed * 1000:.0f} ms"


def test_debug_mix_cli(repo):
    from typer.testing import CliRunner

    from lucid_skill.cli import app

    r, _ = repo({"shop.py": OTHER + "\n\n" + FUNC, "pricing.py": "TAX = 0.2\n"})
    write(r / "shop.py", OTHER)
    write(r / "pricing.py", "TAX = 0.2\n\n\n" + FUNC)
    out = CliRunner().invoke(app, ["debug", "mix", "--repo", str(r)])
    assert out.exit_code == 0, out.output
    assert "7 lines moved from shop.py:6-12 to pricing.py:4-10, identical" in out.output


def test_method_turned_into_a_function_is_moved_with_edits(repo):
    # Seen live: Claude moved Inventory.report to report.py, self -> inventory, and changed
    # one separator; no 3 lines in a row stayed the same.
    method = """    def report(self) -> str:
        lines = []
        for book in sorted(self.books.values(), key=lambda b: b.title):
            lines.append(f"{book.title} ({book.isbn}): {book.stock} x {book.price}")
        lines.append(f"Total: {self.total_value()}")
        return "\\n".join(lines)
"""
    r, base = repo({"inventory.py": "class Inventory:\n    books = {}\n\n" + method})
    write(
        r / "inventory.py",
        "class Inventory:\n    books = {}\n\n    def report(self) -> str:\n"
        "        return report(self)\n",
    )
    write(
        r / "report.py",
        method.replace("    def report(self)", "def report(inventory)")
        .replace("self.", "inventory.")
        .replace("): {book.stock}", ") - {book.stock}")
        .replace("\n    ", "\n"),
    )
    mix = classify(diff(r, base))
    [block] = mix.moved
    assert (block.from_path, block.to_path, block.identical) == ("inventory.py", "report.py", False)
    assert mix.files["report.py"] == Counts(moved=2, behavior=3, added=1)
    assert mix.files["inventory.py"] == Counts(moved=2, behavior=4)


def test_unrelated_code_is_not_a_fuzzy_move(repo):
    r, base = repo(
        {"a.py": "def total(xs):\n    s = 0\n    for x in xs:\n        s += x\n    return s\n"}
    )
    write(r / "a.py", "")
    write(r / "b.py", "class Config:\n    name = 'app'\n    debug = False\n    port = 8080\n")
    mix = classify(diff(r, base))
    assert mix.moved == [] and mix.total.moved == 0


@pytest.mark.benchmark
def test_5000_lines_in_many_similar_stretches_under_200ms():
    # Worst case for the second pass: 100 removed and 100 added stretches, no 3-line anchor,
    # all sharing a line and looking alike.
    def stretch(tag, n, op):
        lines = [
            f"    result_{tag}_{i} = handler_{tag}.process(item_{i}, mode={i % 5})"
            for i in range(n)
        ]
        lines[n // 2] = "    return None"
        return lines

    def change(path, op, lines):
        h = Hunk(
            hunk_id=path,
            path=path,
            old_start=1,
            old_len=0,
            new_start=1,
            new_len=0,
            header="@@",
            lines=[(op, t) for t in lines],
        )
        return FileChange(path=path, hunks=[h])

    changes = []
    for k in range(100):
        sep = [(" ", "context")]
        rem = change(f"old{k}.py", "-", stretch(f"a{k}", 25, "-"))
        add = change(f"new{k}.py", "+", stretch(f"b{k}", 25, "+"))
        rem.hunks[0].lines += sep
        add.hunks[0].lines += sep
        changes += [rem, add]
    start = time.perf_counter()
    mix = classify(changes)
    elapsed = time.perf_counter() - start
    assert mix.total.total == 5000
    assert elapsed < 0.2, f"{elapsed * 1000:.0f} ms"


def test_yaml_block_moved_under_another_key_is_behavior(repo):
    # Seen in typer: workflow-wide permissions moved under one job. git keeps a line in
    # between as context, so the two sides are not one replacement, but it is a scope change.
    before = (
        "name: Deploy\n"
        "permissions:\n  deployments: write\n  issues: write\n  pull-requests: write\n"
        "jobs:\n  deploy:\n    runs-on: ubuntu-latest\n"
    )
    after = (
        "name: Deploy\n"
        "jobs:\n  deploy:\n"
        "    permissions:\n      deployments: write\n      issues: write\n"
        "      pull-requests: write\n"
        "    runs-on: ubuntu-latest\n"
    )
    r, base = repo({"deploy.yml": before})
    write(r / "deploy.yml", after)
    mix = classify(diff(r, base))
    assert mix.moved == [] and mix.total.moved == 0


def test_yaml_blocks_in_two_files_are_not_fuzzy_moves(repo):
    # Seen in typer: each workflow's permissions edited; pass 2 paired them across files.
    deploy = (
        "on: push\npermissions:\n  deployments: write\n  issues: write\n  pull-requests: write\n"
    )
    issues = "on: issues\npermissions:\n  issues: write\n  pull-requests: write\n"
    r, base = repo({"deploy.yml": deploy, "issues.yml": issues})
    write(r / "deploy.yml", deploy.replace("  deployments: write\n", "  statuses: write\n"))
    write(r / "issues.yml", issues.replace("  pull-requests: write\n", "  contents: read\n"))
    assert classify(diff(r, base)).moved == []
