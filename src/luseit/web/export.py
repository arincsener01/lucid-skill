"""One run as a file to share (LS-13): the run page itself, with its scripts, styles, fonts and
data inside, so it opens from disk without luseit. What the page draws stays plain text there,
as on the server; the session token is never in it."""

import base64
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from luseit.i18n import tr
from luseit.privacy import redact, redact_diff

STATIC = Path(__file__).parent / "static"
SCRIPT = re.compile(r'\s*<script type="module" crossorigin src="(/assets/[^"]+)"></script>')
STYLE = re.compile(r'\s*<link rel="stylesheet" crossorigin href="(/assets/[^"]+)">')
ASSET = re.compile(r"/assets/[\w.-]+")
# Nothing leaves the file: no request to any server, nor a script from elsewhere.
POLICY = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
          "font-src data:; img-src data:")  # fmt: skip


def masked(page: dict, diffs: dict[str, dict]) -> tuple[dict, dict]:
    return redact(page), redact(
        {
            path: {**diff, "lines": list(redact_diff(path, diff["lines"]))}
            if "lines" in diff
            else diff
            for path, diff in diffs.items()
        }
    )


def run_file(page: dict, diffs: dict[str, dict]) -> dict:
    """The run as data to commit with the work (`.luseit/`), for a page drawn elsewhere (a PR's
    Artifacts tab). Masked as the page is; no screenshots: their pixels cannot be masked."""
    page, diffs = masked(page, diffs)
    for view in page["views"].values():
        for r in view.get("rows", []) if view.get("kind") == "impact" else []:
            for shot in r.get("shots") or []:
                if shot["src"]:
                    shot["src"], shot["caption"] = "", tr(page["language"], "page.shot.local")
    return {"page": page, "diffs": diffs}


def page_file(page: dict, diffs: dict[str, dict], static: Path = STATIC) -> str:
    page, diffs = masked(page, diffs)
    html = (static / "index.html").read_text(encoding="utf-8")
    script, style = SCRIPT.search(html), STYLE.search(html)
    if not (script and style):
        raise RuntimeError("luseit's page is not built: its index.html names no script or style")
    js, css = _read(static, script[1]), _read(static, style[1])
    css = ASSET.sub(lambda m: _data_url(static, m[0]), css)
    elk = ""
    if any(v.get("kind") == "diagram" for v in page.get("views", {}).values()):  # 1.6 MB
        found = re.search(r'"(/assets/elk[\w.-]+\.js)"', js)
        elk = f"<script>{_script(_read(static, found[1]))}</script>\n" if found else ""
    # In a JSON script "<" never ends it: `</script>` in the agent's words stays text.
    data = json.dumps({"page": page, "diffs": diffs}, ensure_ascii=False).replace("<", "\\u003c")
    head = (
        f'<meta http-equiv="Content-Security-Policy" content="{POLICY}" />\n'
        f"<title>{_text(page.get('headline') or 'luseit')} · luseit</title>\n"
        f"<style>{css}</style>\n{elk}"
        f'<script id="luseit-run" type="application/json">{data}</script>\n'
        f'<script type="module">{_script(js)}</script>\n'
    )
    html = SCRIPT.sub("", STYLE.sub("", re.sub(r"\s*<title>.*?</title>", "", html)))
    return html.replace("</head>", head + "</head>", 1)


def _read(static: Path, url: str) -> str:
    return (static / url.lstrip("/")).read_text(encoding="utf-8")


def _data_url(static: Path, url: str) -> str:
    kind = {"woff2": "font/woff2", "svg": "image/svg+xml", "png": "image/png"}
    data = base64.b64encode((static / url.lstrip("/")).read_bytes()).decode()
    return f"data:{kind.get(url.rsplit('.', 1)[-1], 'application/octet-stream')};base64,{data}"


def _script(code: str) -> str:
    """A script inlined: `</script` would end it early."""
    return code.replace("</script", "<\\/script")


def _text(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Shown when nothing is addressed: the run; an address opens its view. No script is left to run.
STILL_STYLE = ("<style>.v{display:none}.v:target{display:block}"
               "#page:not(:has(.v:target))>#luseit-home{display:block}</style>")  # fmt: skip
BROWSERS = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome",
            "msedge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"]  # fmt: skip


def static_page(html: str) -> str:
    """The page drawn once by a headless browser, every view in it, with its scripts taken out:
    for a place that runs none (a PR's Artifacts tab). Needs Chrome, Chromium or Edge."""
    browser = next((b for b in map(shutil.which, BROWSERS) if b), None)
    if not browser:
        raise RuntimeError("--static needs Chrome, Chromium or Edge to draw the page")
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(html, encoding="utf-8")
        dom = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", f"--user-data-dir={Path(tmp) / 'profile'}",
             "--window-size=900,1200", "--virtual-time-budget=20000", "--dump-dom",
             page.as_uri() + "?static"],
            capture_output=True, check=True, timeout=120,
        ).stdout.decode("utf-8")  # fmt: skip
    if 'id="luseit-home"' not in dom:
        raise RuntimeError("the browser did not draw the page")
    dom = re.sub(r"<script\b.*?</script>", "", dom, flags=re.S)
    return "<!DOCTYPE html>\n" + dom.replace("</head>", STILL_STYLE + "</head>", 1)
