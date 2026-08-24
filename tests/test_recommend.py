"""The repair ladder: is it complete, is it sourced, and does it ever advise
spending money for nothing.

The tables in `smartroad.repair.recommend` are the product's opinion about what
a road needs, so most of what is worth testing is the tables themselves --
whether every distress has an answer, whether every answer has a published gain
and a cost, and whether the ladder is actually a ladder. A wrong number in
TREATMENT_FOR is a wrong invoice, and no amount of correct arithmetic
downstream will catch it.
"""
from __future__ import annotations

import pytest

from smartroad.forecast.deterioration import (COST_UNITS, NO_TREATMENT_ABOVE,
                                              TREATMENT_GAIN, treatment_gain)
from smartroad.pci.astm import ASPHALT_DISTRESSES
from smartroad.pci.engine import rate
from smartroad.pci.from_detections import (FrameAssessment, Quantity,
                                           pci_from_quantities)
from smartroad.repair.recommend import (BY_KEY, COST_UZS_2022, DRIVER_FLOOR,
                                        LADDER, MECHANISM, NONE,
                                        PCI_REQUIRES_WORK, PCI_WORK_POINTLESS,
                                        TREATMENT_FOR, floor_for, mechanism_of,
                                        no_work_needed, rank_by_value,
                                        recommend, severity_sensitivity,
                                        treatment_for)
from smartroad.survey.frames import GeoFrame
from smartroad.survey.sections import FrameWindow, Section, SectionAssessment

SEVERITIES = ("low", "medium", "high")


def bare(pci: float) -> FrameAssessment:
    """A graded surface with no distress recorded -- the PCI floor alone."""
    return FrameAssessment(pci, rate(pci)[0], 0.0, 0, 1000.0, [], [], {})


def graded(distress: str, severity: str, amount: float,
           area: float = 100.0) -> FrameAssessment:
    unit = ASPHALT_DISTRESSES[distress][1]
    q = Quantity(distress, severity, amount, unit, amount / area * 100.0, 1)
    return pci_from_quantities([q], area)


# --------------------------------------------------------------- the ladder

def test_ladder_ranks_are_consecutive_from_zero():
    assert [r.rank for r in LADDER] == list(range(len(LADDER)))


def test_every_rung_but_none_has_a_published_gain():
    for rung in LADDER:
        if rung is NONE:
            continue
        assert rung.key in TREATMENT_GAIN, f"{rung.key} has no Table 1 row"


def test_every_rung_but_none_has_a_cost_band_and_an_absolute():
    for rung in LADDER:
        if rung is NONE:
            continue
        assert rung.cost_key in COST_UNITS, f"{rung.key} has no Table 3.1 cost"
        assert rung.cost_key in COST_UZS_2022
        assert rung.cost_units is not None


def test_cost_rises_with_the_ladder():
    """A more intervening rung must never be cheaper than a lesser one."""
    seen = [r.cost_units for r in LADDER if r is not NONE]
    assert seen == sorted(seen), "the ladder is not ordered by cost"


def test_none_has_no_cost():
    assert NONE.cost_units is None


def test_by_key_covers_the_whole_ladder():
    assert set(BY_KEY) == {r.key for r in LADDER}


# ------------------------------------------------------- the decision tables

def test_every_asphalt_distress_has_a_treatment():
    """A distress ASTM can grade but this module cannot answer for is a hole
    the caller finds at runtime, on a real road, in front of a customer."""
    missing = sorted(set(ASPHALT_DISTRESSES) - set(TREATMENT_FOR))
    assert not missing, f"no treatment recorded for: {missing}"


def test_every_asphalt_distress_has_a_mechanism():
    missing = sorted(set(ASPHALT_DISTRESSES) - set(MECHANISM))
    assert not missing, f"no mechanism recorded for: {missing}"


def test_every_distress_answers_all_three_severities():
    for distress, by_sev in TREATMENT_FOR.items():
        assert set(by_sev) == set(SEVERITIES), f"{distress} is incomplete"


def test_every_named_treatment_is_on_the_ladder():
    for distress, by_sev in TREATMENT_FOR.items():
        for sev, key in by_sev.items():
            assert key in BY_KEY, f"{distress}/{sev} names unknown rung {key!r}"


def test_treatment_never_falls_as_severity_rises():
    """Severity is how bad it is. Worse cannot need less."""
    for distress, by_sev in TREATMENT_FOR.items():
        ranks = [BY_KEY[by_sev[s]].rank for s in SEVERITIES]
        assert ranks == sorted(ranks), f"{distress} goes backwards: {ranks}"


def test_every_mechanism_cites_an_astm_paragraph():
    for distress, (_, evidence) in MECHANISM.items():
        assert evidence.startswith("X1."), f"{distress} cites {evidence!r}"


def test_mechanism_of_rejects_the_unknown():
    with pytest.raises(KeyError, match="no mechanism recorded"):
        mechanism_of("cheese_cracking")


def test_treatment_for_rejects_a_bad_severity():
    with pytest.raises(ValueError, match="severity must be"):
        treatment_for("block_cracking", "catastrophic")


# ------------------------------------------- mechanism drives the decision

def test_load_and_climate_cracking_diverge_at_high_severity():
    """The point of the whole module: ASTM X1.5 calls alligator cracking a
    fatigue failure of the structure, X1.7 calls block cracking shrinkage and
    says it is not load-associated. At high severity one needs a new surface
    and the other needed one too -- but at low severity they must differ."""
    assert mechanism_of("alligator_cracking")[0] == "load"
    assert mechanism_of("block_cracking")[0] == "climate"
    low_load = treatment_for("alligator_cracking", "low").rank
    low_climate = treatment_for("block_cracking", "low").rank
    assert low_load > low_climate, "sealing a fatigue crack is money on top of the problem"


def test_same_density_different_mechanism_gives_a_different_answer():
    fatigue = recommend(graded("alligator_cracking", "medium", 12.0))
    shrinkage = recommend(graded("block_cracking", "medium", 12.0))
    assert fatigue.rung.rank > shrinkage.rung.rank


def test_potholes_are_patched_at_every_severity():
    """A pothole is a hole. It is filled, not sealed and not resurfaced."""
    for sev in SEVERITIES:
        assert treatment_for("potholes", sev).key == "pothole_patching"


def test_a_failing_patch_is_replaced_not_sealed():
    assert treatment_for("patching_and_utility_cut_patching", "high").key \
        == "pothole_patching"


# ----------------------------------------------------------- the thresholds

def test_thresholds_come_from_the_dissertations_own_constraints():
    """Soataliyev (3.3) IRI <= 4.5 and (3.4) IRI >= 1.5, through this project's
    own roughness regression."""
    assert PCI_REQUIRES_WORK == pytest.approx(50.1, abs=0.1)
    assert PCI_WORK_POINTLESS == pytest.approx(80.7, abs=0.1)


def test_the_two_sources_agree_on_where_maintenance_stops_paying():
    """Kerala's Table 1 records NA above PCI 80; Soataliyev's floor constraint
    lands at 80.7. Independent country, independent method, one point apart."""
    assert abs(PCI_WORK_POINTLESS - NO_TREATMENT_ABOVE) < 1.0


def test_the_two_sources_agree_on_what_each_class_of_work_buys():
    """Uzbek practice books one fixed gain per repair class (Table 3.3:
    saqlash +2, joriy +25, mukammal +50). Kerala varies it by condition. Where
    the classes correspond, the Uzbek figure must sit inside the Kerala range,
    or the two tables are describing different work."""
    pairs = [("shoulder_maintenance", 2), ("patching_slurry_seal", 25),
             ("resurfacing", 50)]
    for key, uz_gain in pairs:
        band = TREATMENT_GAIN[key].values()
        assert min(band) <= uz_gain <= max(band), f"{key} disagrees with Uzbek practice"


def test_no_work_needed_switches_at_the_kerala_threshold():
    assert not no_work_needed(NO_TREATMENT_ABOVE)
    assert no_work_needed(NO_TREATMENT_ABOVE + 0.1)


def test_floor_never_falls_as_the_road_gets_worse():
    ranks = [floor_for(p).rank for p in range(100, -1, -1)]
    assert ranks == sorted(ranks), "the floor goes backwards somewhere"


def test_a_road_between_the_thresholds_still_gets_preventive_work():
    """The economics rung. Soataliyev: a dollar spent in time saves six on the
    major repair, so 'nothing' is the wrong answer for a road at PCI 60."""
    assert floor_for(60.0).key == "shoulder_maintenance"
    assert floor_for(PCI_REQUIRES_WORK).key == "shoulder_maintenance"


def test_a_failed_road_is_resurfaced_whatever_was_detected():
    assert floor_for(10.0).key == "resurfacing"
    assert recommend(bare(10.0)).rung.key == "resurfacing"


# ------------------------------------------------------------- recommend()

def test_a_good_road_is_left_alone():
    r = recommend(bare(95.0))
    assert r.rung is NONE
    assert r.gain == 0.0
    assert r.cost_units is None
    assert "no work required" in r.summary()


def test_it_never_recommends_work_that_buys_nothing():
    """Every PCI, every distress, every severity: if a rung is named, its own
    published gain must be positive. A recommendation whose arithmetic values
    it at zero is worse than no recommendation."""
    for distress in TREATMENT_FOR:
        for sev in SEVERITIES:
            for amount in (0.5, 5.0, 30.0):
                r = recommend(graded(distress, sev, amount))
                if r.rung is not NONE:
                    assert r.gain > 0, f"{distress}/{sev}/{amount} buys nothing"


def test_the_chosen_rung_is_at_least_what_the_floor_demands():
    for pci in (5.0, 20.0, 33.1, 52.3, 65.0, 79.0):
        r = recommend(bare(pci))
        assert r.rung.rank >= floor_for(pci).rank


def test_the_chosen_rung_is_at_least_what_the_worst_distress_asks():
    a = graded("alligator_cracking", "high", 20.0)
    r = recommend(a)
    assert r.rung.rank >= treatment_for("alligator_cracking", "high").rank


def test_a_trace_of_a_distress_does_not_drive_the_decision():
    """Below ASTM's own deduct floor a distress is not what is wrong with the
    road, and must not be allowed to name the treatment."""
    r = recommend(graded("block_cracking", "low", 0.05))
    assert all(not a.drives for a in r.actions)
    assert r.driver != "block_cracking"


def test_there_is_no_such_thing_as_a_trace_of_alligator_cracking():
    """The deduct chart for alligator cracking was never drawn below 0.1 %
    density, and `deduct_value` clamps into the range it was digitised over.
    So the smallest alligator detection that exists costs the same 11.6 deduct
    points as a real one at that density -- there is no cheap false positive
    here, and a detector tuned for recall on this class buys its recall with
    the PCI."""
    tiny = graded("alligator_cracking", "high", 0.001).deduct_values[0]
    floor_of_the_chart = graded("alligator_cracking", "high", 0.1).deduct_values[0]
    assert tiny == pytest.approx(floor_of_the_chart)
    assert tiny > DRIVER_FLOOR


def test_actions_are_ordered_by_what_they_cost_the_pci():
    a = pci_from_quantities([
        Quantity("alligator_cracking", "medium", 15.0, "area", 15.0, 4),
        Quantity("weathering", "medium", 2.0, "area", 2.0, 1),
    ], 100.0)
    deducts = [x.deduct for x in recommend(a).actions]
    assert deducts == sorted(deducts, reverse=True)


def test_pci_after_is_the_gain_added_and_clamped():
    r = recommend(graded("alligator_cracking", "high", 25.0))
    assert r.pci_after == pytest.approx(min(100.0, r.pci_now + r.gain))
    assert r.rating_after == rate(r.pci_after)[0]


def test_gain_matches_the_published_table():
    r = recommend(graded("alligator_cracking", "high", 25.0))
    assert r.gain == treatment_gain(r.pci_now, r.rung.key)


def test_it_rejects_an_impossible_pci():
    with pytest.raises(ValueError, match="PCI must be within"):
        recommend(bare(50.0), pci=140.0)


def test_an_explicit_pci_overrides_the_assessment():
    a = graded("block_cracking", "low", 5.0)
    assert recommend(a, pci=20.0).pci_now == 20.0


def test_it_reads_a_section_assessment_too():
    """Frame and section assessments are different classes with the same three
    fields that matter, and a caller should not have to care which it holds."""
    frame = GeoFrame(0.0, None, 41.3, 69.2, 0.0, 8.0)
    window = FrameWindow(frame, 3.0, 8.0, 3.0, 8.0)
    section = Section(1, 0.0, 100.0, [window])
    q = Quantity("alligator_cracking", "high", 20.0, "area", 20.0, 5)
    graded_section = SectionAssessment(section, 30.0, rate(30.0)[0], 70.0, 2,
                                       100.0, [q], [70.0], {})
    r = recommend(graded_section)
    assert r.rung.key == "resurfacing"
    assert any("was actually measured" in c for c in r.caveats)


# ----------------------------------------------------------------- caveats

def test_missing_block_cracking_is_always_declared():
    """The model finds no block cracking and the hand survey put it at 46 % of
    the deduct total. Until that is fixed, every recommendation is built on a
    road that looks better than it is, and must say so."""
    r = recommend(graded("alligator_cracking", "medium", 10.0))
    assert any("block cracking" in c for c in r.caveats)


def test_a_uniform_severity_is_declared():
    r = recommend(graded("alligator_cracking", "medium", 10.0))
    assert any(c.key == "assumed_severity" for c in r.caveats)
    assert any("none could be measured" in c for c in r.caveats)


def test_a_partly_measured_frame_says_how_many():
    """The normal case with width measurement on: near cracks measured, far
    ones and the pattern-graded distresses still assumed."""
    a = pci_from_quantities(
        [Quantity("alligator_cracking", "medium", 10.0, "area", 10.0, 3),
         Quantity("longitudinal_transverse_cracking", "high", 4.0, "linear", 4.0, 1)],
        100.0, {}, {"measured": 1, "assumed": 3})
    caveats = recommend(a).caveats
    assert any(c.key == "partly_measured_severity" for c in caveats)
    assert any("1 of 4 severities were measured" in c for c in caveats)


def test_a_fully_measured_frame_says_the_control_no_longer_moves_it():
    a = pci_from_quantities(
        [Quantity("longitudinal_transverse_cracking", "high", 4.0, "linear", 4.0, 2)],
        100.0, {}, {"measured": 2})
    caveats = recommend(a).caveats
    assert any(c.key == "measured_severity" for c in caveats)
    assert not any(c.key == "assumed_severity" for c in caveats)


def test_subgrade_distress_is_declared_beyond_the_ladder():
    r = recommend(graded("swell", "high", 10.0))
    assert any("below the surface layers" in c for c in r.caveats)


def test_excluded_detections_are_declared():
    a = pci_from_quantities(
        [Quantity("alligator_cracking", "medium", 10.0, "area", 10.0, 2)],
        100.0, {"outside measurable band": 7})
    assert any("7 detections" in c for c in recommend(a).caveats)


def test_extra_caveats_are_carried_through():
    r = recommend(bare(40.0), extra_caveats=["the camera height was estimated"])
    assert "the camera height was estimated" in r.caveats


# --------------------------------------------------- severity sensitivity

def test_sensitivity_reports_a_treatment_that_moves_with_the_assumption():
    span = severity_sensitivity(
        {s: graded("block_cracking", s, 20.0) for s in SEVERITIES})
    assert not span["stable"]
    assert "changes with the assumed severity" in span["note"]
    assert set(span["treatments"]) == set(SEVERITIES)


def test_sensitivity_reports_a_treatment_that_does_not():
    """A road far enough gone that the floor decides it whatever the severity.
    This is the case a reader can act on: the answer is not a restatement of
    the assumption that had to be made."""
    span = severity_sensitivity(
        {s: graded("potholes", s, 20.0) for s in SEVERITIES})
    assert span["stable"]
    assert set(span["treatments"].values()) == {"resurfacing"}
    assert "does not decide it" in span["note"]


def test_sensitivity_reports_the_pci_range_it_spans():
    span = severity_sensitivity(
        {s: graded("alligator_cracking", s, 15.0) for s in SEVERITIES})
    low, high = span["pci_range"]
    assert low < high


# ------------------------------------------------------- value for money

def test_points_per_unit_is_the_gain_over_the_cost_midpoint():
    r = recommend(bare(45.0))
    band = r.cost_units
    assert r.points_per_unit == pytest.approx(r.gain / ((band[0] + band[1]) / 2))


def test_points_per_unit_is_none_where_nothing_is_bought():
    assert recommend(bare(95.0)).points_per_unit is None


def test_ranking_puts_the_best_value_first():
    ranked = rank_by_value([recommend(bare(p)) for p in (15.0, 45.0, 65.0, 95.0)])
    values = [r.points_per_unit for r in ranked]
    assert values == sorted(values, reverse=True)
    assert all(v is not None for v in values)


def test_ranking_drops_sections_that_need_nothing():
    ranked = rank_by_value([recommend(bare(95.0)), recommend(bare(45.0))])
    assert len(ranked) == 1


def test_rescue_beats_prevention_on_points_per_unit_this_year():
    """Worth pinning because it contradicts the argument the dissertation makes
    for prevention, and both are correct about different things.

    Table 1 and Table 3.1 together say resurfacing a failed road returns 70
    points for ~80 units, or 0.88 points per unit, while routine maintenance on
    a fair one returns 2 points for ~3 units, or 0.67. Ranked on a single
    year's spend, rescue wins. Soataliyev's dollar-saves-six argument is about
    the whole life of the pavement -- prevention's return is the expensive
    repair that never has to happen, and that return is invisible to a
    one-year metric. Anything planning more than one year must forecast, not
    rank.
    """
    fair = recommend(bare(65.0))
    failed = recommend(bare(15.0))
    assert failed.gain > fair.gain
    assert failed.points_per_unit > fair.points_per_unit


def test_a_score_with_no_distress_behind_it_says_so():
    """Grading from a spreadsheet figure is a real path -- the hand survey
    arrives that way -- and the ladder then has only the PCI floor to go on."""
    r = recommend(bare(40.0))
    assert any(c.key == "no_distress_detail" for c in r.caveats)


def test_it_does_not_blame_a_detector_that_never_ran():
    """The block-cracking caveat names the detector's blind spot. On a hand
    survey no detector was involved, and saying one missed something is a claim
    about a thing that did not happen."""
    r = recommend(bare(40.0))
    assert not any(c.key == "no_block_cracking" for c in r.caveats)


def test_a_detector_run_without_block_cracking_still_says_so():
    r = recommend(graded("alligator_cracking", "medium", 10.0))
    assert any(c.key == "no_block_cracking" for c in r.caveats)
    assert not any(c.key == "no_distress_detail" for c in r.caveats)
