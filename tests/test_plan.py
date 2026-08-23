"""Multi-year strategies: does the plan ever spend money it cannot justify,
and does it report the years it left the road unacceptable.

The arithmetic here is simple; what is worth testing is the accounting. A plan
that hides a dip, discounts the wrong way, or picks a strategy that breaches
the constraint it was given is one that reads well in a meeting and is wrong in
the ground.
"""
from __future__ import annotations

import pytest

from smartroad.forecast.deterioration import NO_TREATMENT_ABOVE
from smartroad.repair.plan import (DEFAULT_DISCOUNT, Strategy, best, compare,
                                   value_of)
from smartroad.repair.recommend import (BY_KEY, NONE, PCI_REQUIRES_WORK,
                                        floor_for)

NAMES = ("do_nothing", "treat_now", "treat_when_required")


# ------------------------------------------------------------- the shape

def test_compare_returns_the_three_strategies():
    assert set(compare(50.0, years=5)) == set(NAMES)


def test_every_strategy_spans_the_horizon_asked_for():
    for s in compare(50.0, years=7, start_year=2026).values():
        assert len(s.points) == 8
        assert s.points[0].year == 2026 and s.points[-1].year == 2033


def test_doing_nothing_never_spends_and_never_climbs():
    s = compare(60.0, years=10)["do_nothing"]
    assert s.interventions == []
    assert s.cost_units == 0.0
    assert [p.pci for p in s.points] == sorted((p.pci for p in s.points), reverse=True)


def test_treating_now_acts_in_the_first_year():
    s = compare(45.0, years=10)["treat_now"]
    assert s.interventions
    assert s.interventions[0].year == s.points[0].year


def test_waiting_does_not_act_in_the_first_year_on_a_road_above_the_floor():
    s = compare(65.0, years=10)["treat_when_required"]
    assert all(i.year > s.points[0].year for i in s.interventions)


def test_a_good_road_is_left_alone_by_every_strategy():
    for s in compare(NO_TREATMENT_ABOVE + 5.0, years=5).values():
        assert s.interventions == []
        assert s.cost_units == 0.0


def test_a_treatment_is_never_applied_where_it_buys_nothing():
    for pci in (45.0, 60.0, 75.0, 85.0, 95.0):
        for s in compare(pci, years=12).values():
            assert all(i.gain > 0 for i in s.interventions)
            assert all(i.pci_before <= NO_TREATMENT_ABOVE for i in s.interventions)


# ------------------------------------------------------------ the metrics

def test_mean_is_over_every_year_including_the_first():
    s = compare(50.0, years=4)["do_nothing"]
    assert s.mean_pci == pytest.approx(sum(p.pci for p in s.points) / 5)


def test_worst_sees_the_dip_a_treatment_repaired():
    """The year a road falls to 49 and is lifted to 74 stores 74. Reporting
    that the road never went below 51 would be false, and it is the reason the
    money was spent."""
    s = compare(55.0, years=10)["treat_when_required"]
    assert s.interventions, "this fixture is meant to trigger a repair"
    assert s.worst_pci <= min(i.pci_before for i in s.interventions)
    assert s.worst_pci < min(p.pci for p in s.points if p.treatment)


def test_years_below_threshold_counts_the_year_of_the_repair():
    s = compare(55.0, years=10)["treat_when_required"]
    naive = sum(1 for p in s.points if p.pci < PCI_REQUIRES_WORK)
    assert s.years_below_threshold > naive


def test_years_below_threshold_is_zero_for_a_road_kept_above_it():
    s = compare(95.0, years=5)["do_nothing"]
    assert s.years_below_threshold == 0


def test_cost_range_brackets_the_midpoint_cost():
    s = compare(30.0, years=10)["treat_now"]
    lo, hi = s.cost_range
    assert lo <= s.cost_units <= hi
    assert lo < hi


def test_discounting_makes_a_later_intervention_cheaper():
    plain = compare(55.0, years=10, discount=0.0)["treat_when_required"]
    discounted = compare(55.0, years=10, discount=0.10)["treat_when_required"]
    assert discounted.interventions[0].year > discounted.points[0].year
    assert discounted.cost_units < plain.cost_units


def test_discounting_leaves_a_first_year_cost_alone():
    plain = compare(30.0, years=10, discount=0.0)["treat_now"]
    discounted = compare(30.0, years=10, discount=0.10)["treat_now"]
    assert discounted.interventions[0].cost_units == plain.interventions[0].cost_units


def test_the_default_is_undiscounted_money():
    assert DEFAULT_DISCOUNT == 0.0


# ------------------------------------------------------------- value_of

def test_value_is_none_where_nothing_was_spent():
    plans = compare(60.0, years=10)
    assert value_of(plans["do_nothing"], plans["do_nothing"]) is None


def test_value_is_the_mean_gained_over_what_was_spent():
    plans = compare(45.0, years=10)
    base, s = plans["do_nothing"], plans["treat_now"]
    assert value_of(s, base) == pytest.approx(
        (s.mean_pci - base.mean_pci) / s.cost_units)


def test_rescue_still_outranks_prevention_over_ten_years():
    """Pinned because it is the opposite of what prevention's advocates expect
    and it is what the two published tables actually say. The failed road's
    baseline is a road at PCI 0, so the metric pays for neglect -- which is
    what the floor in `best` exists to stop."""
    fair = compare(65.0, years=10)
    failed = compare(15.0, years=10)
    v_fair = value_of(fair["treat_now"], fair["do_nothing"])
    v_failed = value_of(failed["treat_now"], failed["do_nothing"])
    assert v_failed > v_fair


# ---------------------------------------------------------------- best()

def test_best_prefers_the_highest_mean_among_legal_strategies():
    plans = compare(95.0, years=5)
    assert best(plans).mean_pci == max(s.mean_pci for s in plans.values())


def test_best_will_not_pick_a_strategy_that_breaches_the_floor():
    plans = compare(75.0, years=10)
    chosen = best(plans, floor_pci=PCI_REQUIRES_WORK)
    legal = [s for s in plans.values() if s.worst_pci >= PCI_REQUIRES_WORK]
    if legal:
        assert chosen.worst_pci >= PCI_REQUIRES_WORK


def test_best_falls_back_when_no_strategy_can_satisfy_the_floor():
    """A road already below the threshold cannot be kept above it, and "no
    legal option" is not an answer anyone can act on."""
    plans = compare(12.0, years=10)
    assert all(s.worst_pci < PCI_REQUIRES_WORK for s in plans.values())
    chosen = best(plans)
    assert chosen.years_below_threshold == min(
        s.years_below_threshold for s in plans.values())


def test_best_respects_a_budget():
    plans = compare(30.0, years=10)
    chosen = best(plans, budget=1.0)
    assert chosen.cost_units <= 1.0 or chosen.cost_units == min(
        s.cost_units for s in plans.values())


def test_best_falls_back_to_the_cheapest_when_nothing_is_affordable():
    plans = compare(30.0, years=10)
    chosen = best(plans, budget=0.5)
    assert chosen.name == "do nothing"


def test_best_ignores_the_floor_when_asked_to():
    plans = compare(30.0, years=10)
    assert best(plans, floor_pci=None).mean_pci == max(
        s.mean_pci for s in plans.values())


# ------------------------------------------------------------ the models

def test_the_aged_model_declines_by_the_schedule_not_the_flat_rate():
    flat = compare(60.0, years=8, model="linear")["do_nothing"]
    aged = compare(60.0, years=8, age_now=8.0, model="aged")["do_nothing"]
    assert aged.final_pci < flat.final_pci


def test_the_recommended_rung_is_what_treat_now_applies():
    rung = BY_KEY["resurfacing"]
    s = compare(60.0, years=10, recommended=rung)["treat_now"]
    assert s.interventions[0].rung is rung


def test_without_a_recommendation_the_pci_floor_decides():
    s = compare(35.0, years=10)["treat_now"]
    assert s.interventions[0].rung is floor_for(35.0)


# ---------------------------------------------------------------- errors

def test_it_rejects_an_impossible_pci():
    with pytest.raises(ValueError, match="PCI must be within"):
        compare(120.0)


def test_it_rejects_a_plan_with_no_years_in_it():
    with pytest.raises(ValueError, match="at least one year"):
        compare(50.0, years=0)


def test_it_rejects_an_unknown_model():
    with pytest.raises(ValueError, match="model must be"):
        compare(50.0, model="markov")
