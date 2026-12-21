"""Mask common credentials at the boundaries where session content is copied out."""

import re

MASK = "[REDACTED]"
_AUTH = re.compile(r"(?i)\b(bearer)([ \t]+)[A-Za-z0-9._~+/=-]+")
_COOKIE = re.compile(r"(?im)\b((?:set-)?cookie:[ \t]*)[^\r\n]+")
_USERINFO = re.compile(r"(?i)(\b[a-z][\w+.-]{0,30}://)[^/:\s@]+:[^/\s@]+@")
_KEY = (
    r"(?:[\w-]+[_-])?(?:api[_-]?key|password|passwd|secret|token|access[_-]?key"
    r"|authorization|cookie|accessToken|refreshToken|clientSecret)"
)
_FIELD = re.compile(_KEY, re.I)
_VALUE = re.compile(
    rf"""(?ix)
    (?<![\w])((?:--{_KEY}[ \t]+|{_KEY}["']?[ \t]*[:=][ \t]*)
    (?:bearer[ \t]+|basic[ \t]+)?)
    (?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^\s"'&;,<>\x60]+)
    """
)
_TOKEN = re.compile(
    r"(?<![\w])(?:gh[pousr]_[\w]{20,}|github_pat_[\w]{20,}|sk-[\w-]{16,}"
    r"|xox[baprs]-[\w-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}"
    r"|eyJ[\w-]{8,}\.[\w-]+\.[\w-]+)"
)
_HOME = re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+|/(?:home|users)/)[^/\\\r\n]+?(?=[/\\]|$)")
_EMAIL = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-z]{2,}\b")
_PEM = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S
)


def mask(text: str) -> str:
    text = _PEM.sub(MASK, text)
    text = _COOKIE.sub(r"\1" + MASK, text)
    text = _USERINFO.sub(r"\1" + MASK + "@", text)
    text = _VALUE.sub(r"\1" + MASK, text)
    text = _AUTH.sub(r"\1\2" + MASK, text)
    text = _TOKEN.sub(MASK, text)
    text = _EMAIL.sub(MASK, text)
    return _HOME.sub(r"\1" + MASK, text)


def redact(value):
    """Keep view IDs and their targets in sync, including paths used as dictionary keys."""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            safe = mask(key)
            n = 1
            while safe in result:  # two keys masked alike (two users' home dirs): keep both
                n += 1
                safe = f"{mask(key)} ({n})"
            if key == "src" and isinstance(item, str) and item.startswith("data:image/"):
                result[safe] = item
            elif _FIELD.fullmatch(key) and isinstance(item, str):
                result[safe] = MASK
            else:
                result[safe] = redact(item)
        return result
    return value


def redact_diff(path, lines):
    """PEM blocks span several diff rows. Preserve line indices for focused views."""
    hidden = False
    filename = re.split(r"[/\\]", path)[-1].lower()
    sensitive = (
        filename == ".env"
        or filename.startswith(".env.")
        or filename
        in {
            "id_rsa",
            "id_ed25519",
            ".netrc",
            ".npmrc",
            ".pypirc",
        }
    )
    for mark, line in lines:
        if _PEM.search(line):
            hidden = True
        yield mark, MASK if hidden or sensitive else line
        if hidden and "PRIVATE KEY-----" in line and "-----END " in line:
            hidden = False
