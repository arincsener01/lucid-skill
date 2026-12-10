"""NAR-49: what luseit writes itself comes in the run's language, from one table
(luseit/i18n.py). English is what it always said; a Turkish run has no English luseit text left."""

import re
from pathlib import Path

import pytest

from lucid_skill import i18n
from lucid_skill.i18n import EN, TR, code, tr
from lucid_skill.render.fallback import fallback

SRC = Path(__file__).parent.parent / "src" / "lucid_skill"


# --- the table ---------------------------------------------------------------------------


def holes(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", text))


def test_every_text_of_every_language_exists_in_english_and_the_other_way_round():
    assert set(TR) == set(EN)


@pytest.mark.parametrize("key", sorted(EN))
def test_a_translation_fills_the_same_blanks_as_the_english(key):
    assert holes(TR[key]) == holes(EN[key]), key


def test_every_key_the_code_asks_for_exists():
    """`tr(lang, "key")` with a literal key, anywhere in luseit: the table has it (or its plural
    forms). A key built with an f-string is checked where it is built, by the screens' tests."""
    asked = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        asked |= set(re.findall(r"""\btr\(\s*[\w.()"' ]+?,\s*"([\w.\-]+)"\s*[,)]""", text))
    asked.discard("key")
    assert asked, "the search found nothing: it needs updating"
    missing = [k for k in asked if k not in EN and f"{k}.other" not in EN]
    assert missing == []


def test_plurals_and_the_fallback_to_english():
    assert tr("en", "claims_n", n=1) == "1 claim"
    assert tr("en", "claims_n", n=3) == "3 claims"
    assert tr("tr", "claims_n", n=3) == "3 iddia"  # no plural after a number
    assert tr("tr", "min", n=5) == "5 dk"  # n fills a blank without picking a form
    assert tr("xx", "why") == "WHY"  # a language luseit does not have
    assert tr("tr", "why") == "NEDEN"


def test_language_codes():
    assert [code(c) for c in ("tr", "TR", "tr-TR", "pt_BR", "auto", "", None, "Turkish")] == [
        "tr", "tr", "tr", "en", "en", "en", "en", "en",
    ]  # fmt: skip
    assert i18n.SUPPORTED == ("en", "tr")


# --- the texts luseit keeps with a run ----------------------------------------------------


def test_without_a_model_the_sentence_is_in_the_runs_language():
    facts = {
        "facts": [{"id": "f1", "kind": "prompt", "summary": "", "refs": [], "data": {}}],
        "files": [{"path": "a.py", "mix": {"behavior": 3, "moved": 2}}],
    }
    assert fallback(facts, "tr").narrative.text == (
        "1 dosya değişti: 3 satır davranışı değiştiriyor, 2 taşındı."
    )
    assert fallback(facts).narrative.text == "Changed 1 file: 3 lines change behavior, 2 moved."
    assert fallback({"facts": facts["facts"], "files": []}, "tr").narrative.text == (
        "Hiçbir dosya değişmedi."
    )
