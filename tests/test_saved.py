"""A run saved as one file (LS-13): it opens without luseit, the agent's words stay plain
text, and the session token is never in it."""

import json
import re

from test_web import PORT, TOKEN, client, hub, runs, sign_in  # noqa: F401  (fixtures)
from typer.testing import CliRunner

from lucid_skill.cli import app
from lucid_skill.git.diff import FileChange, Hunk
from lucid_skill.web.export import POLICY, page_file

EVIL = '</script><script>alert(1)</script><img src=x onerror="alert(2)">'


def saved(text: str) -> dict:
    """The data the saved page reads, as the browser would parse it."""
    found = re.search(r'<script id="luseit-run" type="application/json">(.*?)</script>', text)
    assert found, "no data in the file"
    return json.loads(found[1])


def test_the_file_needs_nothing_from_anywhere():
    page = {"headline": "Fixed it", "views": {}, "run": {"id": "agent-1#2"}}
    text = page_file(page, {})
    assert not re.search(r'(src|href)="/|url\(/', text)  # every script, style and font inside
    assert "url(data:font/woff2;base64," in text
    assert f'content="{POLICY}"' in text and "connect-src" not in POLICY  # default-src 'none'
    assert len(text) < 500_000  # no picture: no elkjs (1.6 MB)


def test_elk_comes_only_with_a_picture():
    picture = {"map": {"kind": "diagram", "drawing": {}, "illustration": ""}}
    plain, drawn = page_file({"views": {}}, {}), page_file({"views": picture}, {})
    assert len(drawn) - len(plain) > 1_000_000  # elkjs, 1.6 MB
    assert drawn.count("<script>") - plain.count("<script>") == 1  # elkjs, a classic script


def test_the_agents_words_stay_text():
    page = {"headline": EVIL, "summary": EVIL, "views": {}}
    text = page_file(page, {"a.py": {"path": "a.py", "lines": [["+", EVIL]], "cut": 0}})
    assert EVIL not in text and "<img" not in text.split("<title>")[1].split("</title>")[0]
    data = saved(text)
    assert data["page"]["summary"] == EVIL and data["diffs"]["a.py"]["lines"] == [["+", EVIL]]
    # the data ends at its own </script>: nothing of the agent's runs as a script
    assert text.count("</script>") == 2  # the data's and the page's own: none of the agent's


def a_change(path: str = "a.py") -> FileChange:
    hunk = Hunk(
        hunk_id="h", path=path, old_start=0, old_len=0, new_start=1, new_len=1,
        header="@@ -0,0 +1 @@", lines=[("+", "print(1)")],
    )  # fmt: skip
    return FileChange(path=path, status="A", added=1, hunks=[hunk])


def test_the_server_saves_the_page_with_its_diffs(client, hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(hub, "_changes", lambda run, extra: [a_change()])
    run_id = hub.runs("log-1")[0].run_id
    assert client.get(runs(run_id, "/export")).status_code == 401  # not signed in
    sign_in(client)
    answer = client.get(runs(run_id, "/export"))
    assert answer.status_code == 200
    name = run_id.replace("#", "-")
    assert answer.headers["content-disposition"] == f'attachment; filename="{name}.html"'
    data = saved(answer.text)
    assert data["page"]["run"]["id"] == run_id
    assert data["diffs"]["a.py"]["lines"] == [[" ", "@@ -0,0 +1 @@"], ["+", "print(1)"]]
    assert TOKEN not in answer.text and f"luseit_{PORT}" not in answer.text
    assert client.get(runs("nope", "/export")).status_code == 404


def test_export_writes_the_file_named_after_the_run(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("lucid_skill.cli._server", lambda: ("http://127.0.0.1:1/", False))
    monkeypatch.setattr("lucid_skill.web.server.call", lambda m, p: (200, {"run": {"id": "agent-2#7"}}))
    asked = []
    monkeypatch.setattr(
        "lucid_skill.web.server.call_raw",
        lambda m, p, timeout: asked.append(p) or (200, b"<!doctype html>saved"),
    )
    result = CliRunner().invoke(app, ["export"])
    assert result.exit_code == 0, result.output
    assert asked == ["/api/runs/agent-2%237/export"]  # latest, as the server named it
    assert (tmp_path / "agent-2-7.html").read_bytes() == b"<!doctype html>saved"


def test_export_of_no_such_run_says_so(monkeypatch):
    monkeypatch.setattr("lucid_skill.cli._server", lambda: ("http://127.0.0.1:1/", False))
    monkeypatch.setattr("lucid_skill.web.server.call", lambda m, p: (404, {}))
    result = CliRunner().invoke(app, ["export", "agent-9#1"])
    assert result.exit_code == 1 and "No run agent-9#1" in result.output
