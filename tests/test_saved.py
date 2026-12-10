"""A run saved as one file (LS-13): it opens without luseit, the agent's words stay plain
text, and the session token is never in it."""

import json
import re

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
