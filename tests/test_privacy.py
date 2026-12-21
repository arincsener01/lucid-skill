import json
import re

import pytest

from luseit.privacy import MASK, redact
from luseit.web.export import page_file


@pytest.mark.parametrize(
    "text",
    [
        "api_key=privateValue",
        "Authorization: Bearer privateValue",
        "Authorization: Basic privateValue",
        "Cookie: user=one; session=privateValue",
        "https://alice:privateValue@db.example.org",
        "https://example.org/?access_token=privateValue&limit=10",
        '{"password":"privateValue with spaces"}',
        "deploy --token privateValue",
        "export AWS_SECRET_ACCESS_KEY=privateValue",
        "ghp_privateValue01234567890123456789",
        "-----BEGIN PRIVATE KEY-----\nprivateValue\n-----END PRIVATE KEY-----",
        r"C:\Users\privateValue\repo",
        "/home/privateValue/repo",
    ],
)
def test_mask_common_credentials(text):
    result = redact({"summary": text, "data": {"clientSecret": "privateValue"}})
    assert "privateValue" not in str(result)
    assert MASK in result["summary"]


def test_export_masks_title_and_diff_without_moving_hunks():
    path = "/home/privateValue/repo/app.py"
    page = {"headline": "password=privateValue", "views": {"file:" + path: {"file": path}}}
    lines = [
        ("+", "-----BEGIN PRIVATE KEY-----"),
        ("+", "privateValue"),
        ("+", "-----END PRIVATE KEY-----"),
        ("+", "return total"),
    ]
    html = page_file(page, {path: {"lines": lines, "hunks": {"h": {"start": 3, "end": 4}}}})
    assert "privateValue" not in html
    payload = json.loads(
        re.search(r'id="luseit-run" type="application/json">(.*?)</script>', html)[1]
    )
    view = payload["page"]["views"]["file:" + redact(path)]
    diff = payload["diffs"][view["file"]]
    assert diff["lines"][diff["hunks"]["h"]["start"]] == ["+", "return total"]
    assert page["headline"] == "password=privateValue"


def test_private_config_and_email_do_not_leak_in_report():
    html = page_file(
        {"headline": "privateValue@example.org"},
        {"config/.env.local": {"lines": [("+", "CUSTOM=privateValue")]}},
    )
    assert "privateValue" not in html


def test_keys_masked_alike_are_both_kept():
    result = redact({"/home/alice/a.py": 1, "/home/bob/a.py": 2})
    assert sorted(result.values()) == [1, 2]
    assert "alice" not in str(result) and "bob" not in str(result)
