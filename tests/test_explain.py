"""Prose that cannot change the decision it describes.

The point of this module is not that a model writes nicely; it is that nothing
a model writes reaches a reader without being checked against the numbers it
was given. So most of what is tested here is the check: that it passes the
deterministic rendering in every language, that it catches a moved figure, an
invented one, a treatment nobody chose and a caveat quietly dropped, and that
the whole path degrades to a complete report when there is no API at all.
"""
from __future__ import annotations

import pytest

from smartroad.pci.engine import rate
from smartroad.pci.from_detections import (FrameAssessment, Quantity,
                                           pci_from_quantities)
from smartroad.repair import explain as ex
from smartroad.repair.explain import (CAVEAT_TEXT, ENV_API_KEY, ENV_BASE_URL,
                                      ENV_MODEL, LANGUAGES, RUNG_LABEL, brief,
                                      explain, render, verify)
from smartroad.repair.plan import compare
from smartroad.repair.recommend import BY_KEY, Caveat, recommend


def graded(pci: float) -> FrameAssessment:
    return FrameAssessment(pci, rate(pci)[0], 0.0, 0, 500.0, [], [], {})


def cracked() -> FrameAssessment:
    return pci_from_quantities([
        Quantity("alligator_cracking", "medium", 14.0, "area", 14.0, 4),
        Quantity("longitudinal_transverse_cracking", "medium", 9.0, "linear", 9.0, 11),
    ], 120.0)


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    """No test may depend on a key that happens to be in the environment."""
    for name in (ENV_BASE_URL, ENV_API_KEY, ENV_MODEL):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def provider(monkeypatch):
    for name, value in ((ENV_BASE_URL, "https://example.invalid/v1"),
                        (ENV_API_KEY, "k"), (ENV_MODEL, "m")):
        monkeypatch.setenv(name, value)


# ------------------------------------------------------------------- brief

def test_brief_rejects_a_language_it_cannot_write():
    with pytest.raises(ValueError, match="language must be one of"):
        brief(recommend(graded(40.0)), lang="de")


def test_brief_carries_the_decision_and_its_sources():
    b = brief(recommend(cracked()), lang="en")
    assert b["condition"]["pci"] > 0
    assert b["treatment"]["key"] in BY_KEY
    assert "Mathew" in b["treatment"]["gain_basis"]
    assert "Soataliyev" in b["treatment"]["cost_basis"]


def test_a_road_needing_nothing_carries_no_gain_to_misread():
    b = brief(recommend(graded(95.0)), lang="en")
    assert b["treatment"]["key"] == "none"
    assert "gain_points" not in b["treatment"]


def test_only_distresses_that_drive_the_decision_reach_the_writer():
    b = brief(recommend(cracked()), lang="en")
    assert b["found"] and all(f["deduct"] > 2.0 for f in b["found"])


def test_the_brief_carries_the_astm_sentence_so_the_model_need_not_know_it():
    b = brief(recommend(cracked()), lang="en")
    assert any(f["astm_says"].startswith("X1.") for f in b["found"])


def test_the_plan_carries_the_threshold_it_counts_years_against():
    r = recommend(graded(45.0))
    b = brief(r, lang="en", strategies=compare(45.0, recommended=r.rung, years=10))
    assert b["plan"]["threshold_pci"] == pytest.approx(50.1, abs=0.1)
    assert "3.3" in b["plan"]["threshold_basis"]


# ------------------------------------------------------------ translation

@pytest.mark.parametrize("lang", LANGUAGES)
def test_the_treatment_is_named_in_the_readers_language(lang):
    b = brief(recommend(graded(45.0)), lang=lang)
    assert b["treatment"]["label"] == RUNG_LABEL[b["treatment"]["key"]][lang]


@pytest.mark.parametrize("lang", ("uz", "ru"))
def test_caveats_are_not_left_in_english(lang):
    b = brief(recommend(cracked()), lang=lang)
    assert b["caveats"]
    for text in b["caveats"]:
        assert "the detector" not in text
        assert "block cracking" not in text


def test_every_caveat_the_engine_raises_has_both_translations():
    """A caveat added upstream without translations would reach an Uzbek
    report in English, which is the defect this pins."""
    raised = set()
    for pci in (10.0, 45.0, 95.0):
        for a in (graded(pci), cracked()):
            raised |= {c.key for c in recommend(a, pci=pci).caveats}
    for key in raised:
        assert key in CAVEAT_TEXT, f"{key} has no translation"
        assert set(CAVEAT_TEXT[key]) >= {"uz", "ru"}


def test_an_untranslated_caveat_is_carried_in_english_not_dropped():
    """Losing a caveat overstates the measurement; showing it in the wrong
    language merely reads badly."""
    r = recommend(cracked(), extra_caveats=["the camera height was estimated"])
    assert any("camera height" in c for c in brief(r, lang="uz")["caveats"])


def test_a_caller_supplied_caveat_becomes_a_keyed_one():
    r = recommend(graded(40.0), extra_caveats=["something else"])
    assert all(isinstance(c, Caveat) for c in r.caveats)


# ------------------------------------------------------- the check itself

@pytest.mark.parametrize("pci", (12.0, 33.0, 48.2, 62.0, 75.0, 92.0))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_the_deterministic_rendering_always_passes_its_own_check(pci, lang):
    """The invariant the whole design rests on. If the template cannot satisfy
    the verifier, the verifier is wrong, and every model reply would be
    discarded for reasons that have nothing to do with the model."""
    r = recommend(graded(pci))
    b = brief(r, lang=lang, strategies=compare(pci, recommended=r.rung, years=10))
    assert verify(b, render(b)) == []


def test_it_catches_a_figure_that_moved():
    b = brief(recommend(cracked()), lang="uz")
    tampered = render(b).replace(str(b["condition"]["pci"]), "99.9")
    problems = verify(b, tampered)
    assert any("missing" in p for p in problems)
    assert any("not in the brief" in p for p in problems)


def test_it_catches_a_figure_that_was_invented():
    b = brief(recommend(cracked()), lang="en")
    text = render(b) + "\nThe road was resurfaced in 2019."
    assert any("not in the brief" in p for p in verify(b, text))


def test_it_tolerates_a_small_number_that_could_be_a_list_marker():
    """Ordinals and a stray "1" are formatting, not claims about the road."""
    b = brief(recommend(cracked()), lang="en")
    assert verify(b, render(b) + "\n1. and finally, in summary.") == []


def test_it_catches_a_treatment_nobody_chose():
    b = brief(recommend(cracked()), lang="uz")
    text = render(b) + "\nMukammal ta'mirlash ham kerak bo'ladi."
    assert any("not chosen" in p for p in verify(b, text))


def test_it_does_not_confuse_a_label_inside_the_chosen_work_description():
    """"joriy ta'mirlash" is carried out by "yamoqlash va yuzani qoplash",
    which contains the label of the rung below it. That is the brief's own
    wording and must not read as naming another treatment."""
    b = brief(recommend(graded(30.0)), lang="uz")
    assert b["treatment"]["key"] == "patching_slurry_seal"
    assert RUNG_LABEL["pothole_patching"]["uz"] in b["treatment"]["work"]
    assert verify(b, render(b)) == []


def test_it_catches_caveats_that_were_dropped():
    b = brief(recommend(cracked()), lang="en")
    assert any("caveats dropped" in p
               for p in verify(b, render(b).split("**Caveats")[0]))


def test_it_rejects_something_too_short_to_be_a_report():
    b = brief(recommend(cracked()), lang="en")
    assert verify(b, "PCI 48.2.") == ["the reply is too short to be a report"]


def test_a_comma_decimal_is_the_same_number_as_a_point_decimal():
    b = brief(recommend(cracked()), lang="ru")
    assert verify(b, render(b).replace(".", ",")) == []


# ------------------------------------------------------------- explain()

def test_without_a_provider_it_returns_a_complete_report_and_says_why():
    text, note = explain(recommend(cracked()), lang="uz")
    assert note["source"] == "template"
    assert ENV_BASE_URL in note["reason"]
    assert "PCI" in text and len(text) > 200


def test_it_can_be_told_not_to_use_a_model_at_all(provider):
    _, note = explain(recommend(cracked()), use_llm=False)
    assert note == {"source": "template", "brief": note["brief"],
                    "reason": "not requested"}


def test_a_provider_failure_is_never_the_readers_problem(provider, monkeypatch):
    def boom(*a, **k):
        raise OSError("connection reset")
    monkeypatch.setattr(ex, "_post", boom)
    text, note = explain(recommend(cracked()), lang="uz")
    assert note["source"] == "template"
    assert "connection reset" in note["reason"]
    assert "PCI" in text


def test_a_reply_that_fails_the_check_is_discarded_and_recorded(provider, monkeypatch):
    monkeypatch.setattr(ex, "_post", lambda *a, **k:
                        "Bu yo'lda PCI 91.7 va mukammal ta'mirlash zarur, "
                        "boshqa hech qanday cheklov yo'q, ish 2019-yilda qilingan.")
    text, note = explain(recommend(cracked()), lang="uz")
    assert note["source"] == "template"
    assert note["reason"] == "the reply did not survive verification"
    assert note["problems"]
    assert "91.7" in note["discarded"]
    assert "91.7" not in text


def test_a_reply_that_passes_the_check_is_what_the_reader_gets(provider, monkeypatch):
    holder = {}

    def echo(base, key, model, messages, timeout):
        holder["system"] = messages[0]["content"]
        return render(brief(recommend(cracked()), lang="uz"))

    monkeypatch.setattr(ex, "_post", echo)
    text, note = explain(recommend(cracked()), lang="uz")
    assert note["source"] == "llm" and note["model"] == "m"
    assert "Never state a number that is not in the JSON" in holder["system"]
    assert "Uzbek" in holder["system"]


def test_the_provenance_always_carries_the_brief_it_was_written_from():
    _, note = explain(recommend(cracked()), lang="en")
    assert note["brief"]["treatment"]["key"] in BY_KEY


@pytest.mark.parametrize("lang", ("uz", "ru"))
def test_strategy_names_are_not_left_in_english(lang):
    r = recommend(graded(45.0))
    b = brief(r, lang=lang, strategies=compare(45.0, recommended=r.rung, years=10))
    for s in b["plan"]["strategies"]:
        assert s["name"] not in ("do nothing", "treat now", "treat when required")


def test_every_strategy_compare_returns_has_a_translation():
    """A strategy added to `compare` without one would reach an Uzbek report in
    English, the same defect the caveats had."""
    from smartroad.repair.explain import STRATEGY_LABEL
    assert set(compare(50.0, years=5)) <= set(STRATEGY_LABEL)
    for labels in STRATEGY_LABEL.values():
        assert set(labels) >= set(LANGUAGES)
