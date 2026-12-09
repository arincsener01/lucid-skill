"""NAR-49: what luseit writes itself comes in the run's language, from one table
(luseit/i18n.py). English is what it always said; a Turkish run has no English luseit text left."""

import json
import re
from pathlib import Path

import pytest
from rich.console import Console
from test_language import turkish_refactor
from test_runlist import SPECS
from test_verify import CLAIMS, facts_with

from lucid_skill import i18n
from lucid_skill.hub import false_claims
from lucid_skill.i18n import EN, TR, code, tr
from lucid_skill.narrator.verify import Claim, Verification, rule_claims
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


def test_the_reasons_of_a_rule_claim_are_in_the_runs_language():
    said = "Hatayı düzelttim. Testler geçti (5 test)."
    [c] = rule_claims(said, facts_with(said, "passed"), "tr")
    assert c.verdict == "backed" and c.why.startswith("Son test çalıştırması geçti")
    [c] = rule_claims(said, facts_with(said, "failed"), "tr")
    assert c.why.startswith("Son test çalıştırması geçmedi")
    [c] = rule_claims(said, facts_with(said, None), "tr")
    assert c.why == "Bu run'da hiç test çalışmadı."
    [c] = rule_claims("All tests pass.", facts_with("All tests pass.", None))
    assert c.why == "No test run in this run."  # as before


def test_what_the_agent_said_and_the_facts_contradict_is_a_flag_in_the_runs_language():
    claims = Verification(claims=[Claim(text="Testler geçti.", verdict="contradicted", refs=["f2"],
                                        why="Son çalıştırma geçmedi.")])  # fmt: skip
    [flag] = false_claims(claims, "tr")
    assert flag.text == "Ajan “Testler geçti.” dedi — Son çalıştırma geçmedi."
    assert false_claims(claims)[0].text.startswith("The agent said “Testler geçti.”")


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


# --- cards and dialogs -------------------------------------------------------------------


# --- the screens -------------------------------------------------------------------------

# English luseit text that must not be left on a Turkish screen: every text of the table that
# differs between the languages, long enough not to be a chance match inside a file name.
ENGLISH = sorted(
    {EN[k].strip() for k in EN if TR[k] != EN[k] and len(EN[k].strip()) >= 9 and "{" not in EN[k]}
)


def as_text(content) -> str:
    if isinstance(content, str):
        return content
    if hasattr(content, "plain"):
        return content.plain
    console = Console(width=200, color_system=None)  # a Rich table, as the header is
    with console.capture() as out:
        console.print(content)
    return out.get()


def english_left(text: str) -> list[str]:
    return [e for e in ENGLISH if e in text]


async def narrated_in_turkish(tmp_path, language="auto"):
    """The claude_refactor case with a Turkish prompt, narrated and checked."""
    spec = json.loads((SPECS / "refactor_spec.json").read_text(encoding="utf-8"))
    reply = json.dumps(spec | ({"language": "tr"} if language == "auto" else {}))
    hub, _ = turkish_refactor(tmp_path, [reply, CLAIMS], language)
    await hub.narrate()  # the run ended: its narration, then the check of its claims
    return hub


FULL = {
    "narrative": {"text": "Stok artık sıfırın altına düşmüyor.", "refs": ["f1"]},
    "why": {"text": "Eksi stok siparişleri bozuyordu.", "refs": ["f1"]},
    "impact": [{"area": "api", "text": "remove() artık ValueError fırlatıyor.", "refs": ["f1"]}],
    "flags": [{"kind": "unverified_assumption", "text": "Formun testi yok.", "refs": ["f1"]}],
    "block": {"type": "before_after",
              "before": [{"id": "n1", "kind": "changed", "title": "Eski kural", "refs": ["f1"]}],
              "after": [{"id": "n2", "kind": "new", "title": "Yeni kural", "refs": ["f1"]}]},
}  # fmt: skip
