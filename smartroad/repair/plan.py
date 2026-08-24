"""Treat it now, treat it when the rules force you to, or do nothing.

`recommend` answers what one stretch of road needs today. It cannot answer
whether doing it today is worth more than doing it in four years, and its own
value metric is explicit that it favours rescue over prevention because a
single year cannot see the repair that prevention avoids. This module is that
missing horizon.

WHAT IS BEING MAXIMISED. Both source papers pose the same problem and both
answer it with the mean condition of the network over the planning period --
Mathew & Isaac maximise the sum of PCI across sections and years (their
equation 1), Soataliyev minimises mean IRI over T years (his 3.1), which
through this project's regression is the same objective with the sign turned
round. So `mean_pci` is the number these strategies are compared on, and total
cost is the constraint, exactly as both papers have it.

WHY DO-NOTHING IS ON THE LIST. Because it is what actually happens, and
because it is the only baseline against which a treatment's value can be
stated. A strategy that raises mean PCI by 14 points over ten years for 30
units of spend has said something; "resurfacing gains 50 points" has not, since
the road does not stay where the treatment put it.

WHAT THIS CANNOT KNOW. A treated pavement does not necessarily decline at the
rate an untreated one does -- a slurry seal buys different time than a new
wearing course, and neither source separates the two. Both are continued here
at the same rate as before, which flatters every treatment equally and
therefore does not change their ranking against each other, only the absolute
gap to doing nothing. Say so before quoting the gap.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

from smartroad.forecast.deterioration import (Point, UZBEK_PCI_PER_YEAR,
                                              decline_at_age, treatment_gain)
from smartroad.pci.engine import rate
from smartroad.repair.recommend import (BY_KEY, NONE, PCI_REQUIRES_WORK, Rung,
                                        floor_for, no_work_needed)

Model = Literal["linear", "aged"]

#: Mathew & Isaac discount future maintenance cost to present worth in their
#: equation 6. Left at zero by default so the headline figures are plain
#: money; a caller comparing "now" against "in six years" should raise it,
#: because deferring a cost is most of what waiting buys.
DEFAULT_DISCOUNT = 0.0

#: The horizon everything defaults to. Ten years because that is roughly the
#: span over which the Uzbek linear rate takes a road from Fair to Very Poor,
#: so it is long enough for doing nothing to have a visible consequence and
#: short enough that a road authority's own planning cycle covers it.
PLAN_DEFAULT_YEARS = 10


@dataclass(frozen=True)
class Intervention:
    year: int
    age_years: float
    rung: Rung
    pci_before: float
    gain: float

    @property
    def cost_units(self) -> float:
        band = self.rung.cost_units
        return 0.0 if not band else (band[0] + band[1]) / 2.0


@dataclass(frozen=True)
class Strategy:
    """One way of treating a road, priced and scored over the horizon."""

    name: str
    points: list[Point]
    interventions: list[Intervention] = field(default_factory=list)
    discount: float = DEFAULT_DISCOUNT

    @property
    def mean_pci(self) -> float:
        """The objective both papers maximise."""
        return sum(p.pci for p in self.points) / len(self.points)

    @property
    def final_pci(self) -> float:
        return self.points[-1].pci

    @property
    def worst_pci(self) -> float:
        """The lowest the road actually got, treatment years included.

        A point records the year's end state, so a year in which the road fell
        to 49 and was then repaired to 74 is stored as 74. Taking the minimum
        over the points alone would report a road that never dropped below 51
        when in fact it did -- and the whole reason the repair happened is that
        it did. The pre-treatment figure is carried on the intervention and
        counted here.
        """
        seen = [p.pci for p in self.points] + [i.pci_before for i in self.interventions]
        return min(seen)

    @property
    def cost_units(self) -> float:
        """Present worth of the spend, in Soataliyev Table 3.1 units."""
        first = self.points[0].year
        return sum(i.cost_units / (1.0 + self.discount) ** (i.year - first)
                   for i in self.interventions)

    @property
    def cost_range(self) -> tuple[float, float]:
        lo = hi = 0.0
        first = self.points[0].year
        for i in self.interventions:
            band = i.rung.cost_units
            if not band:
                continue
            d = (1.0 + self.discount) ** (i.year - first)
            lo += band[0] / d
            hi += band[1] / d
        return lo, hi

    @property
    def years_below_threshold(self) -> int:
        """Years spent below the condition Soataliyev's constraint (3.3) allows.

        The number a road authority is actually answerable for. A strategy can
        finish well and still have left the street unacceptable for six years
        on the way, and a mean hides that. Counted on the worst state the road
        was in during each year, so a year that began below the threshold
        counts even where it ended above one -- see `worst_pci`.
        """
        repaired = {i.year: i.pci_before for i in self.interventions}
        return sum(1 for p in self.points
                   if min(p.pci, repaired.get(p.year, p.pci)) < PCI_REQUIRES_WORK)

    def summary(self) -> str:
        n = len(self.interventions)
        when = ", ".join(f"{i.rung.uz_name or i.rung.key} {i.year}"
                         for i in self.interventions) or "nothing"
        return (f"{self.name}: mean PCI {self.mean_pci:.1f}, ends {self.final_pci:.1f}"
                f" ({rate(self.final_pci)[0]}), {self.cost_units:.0f} units"
                f" over {n} intervention{'s' if n != 1 else ''} [{when}]")


def _decline(model: Model, per_year: float) -> Callable[[float], float]:
    """Points lost in the year beginning at a given age, as a function of age."""
    if model == "aged":
        return decline_at_age
    return lambda _age: -per_year          # per_year is negative by convention


def _run(name: str, pci_now: float, years: int, *, start_year: int,
         age_now: float, model: Model, per_year: float, discount: float,
         treat_first: Rung | None, treat_when_required: bool) -> Strategy:
    loss = _decline(model, per_year)
    points: list[Point] = []
    interventions: list[Intervention] = []
    pci, age = float(pci_now), float(age_now)

    for i in range(years + 1):
        year = start_year + i
        rung, gain = NONE, 0.0

        if i == 0 and treat_first is not None and treat_first is not NONE:
            rung = treat_first
        elif treat_when_required and pci < PCI_REQUIRES_WORK:
            rung = floor_for(pci)

        if rung is not NONE and not no_work_needed(pci):
            gain = treatment_gain(pci, rung.key)
            if gain > 0:
                interventions.append(Intervention(year, round(age, 2), rung, pci, gain))
                pci = min(100.0, pci + gain)
                # A treatment does not make the pavement younger in the Uzbek
                # schedule -- it has no age-reset procedure, unlike Mathew &
                # Isaac's. Age keeps running, which is the conservative read.

        pci = max(0.0, min(100.0, pci))
        points.append(Point(year, round(age, 2), pci, rate(pci)[0],
                            rung.key if gain > 0 else None, gain))
        pci -= loss(age)
        age += 1.0

    return Strategy(name, points, interventions, discount)


def compare(pci_now: float, *, recommended: Rung | None = None, years: int = 10,
            start_year: int = 2026, age_now: float = 0.0,
            model: Model = "linear", per_year: float = UZBEK_PCI_PER_YEAR,
            discount: float = DEFAULT_DISCOUNT) -> dict[str, Strategy]:
    """Three strategies for one stretch of road over `years`.

    `recommended` is what :func:`recommend` chose from the distress actually
    found; leaving it None falls back to what the PCI alone demands, which is
    the right call when grading from a survey figure rather than from imagery.

    `model="aged"` uses the dissertation's age schedule and needs a real
    `age_now`. The default linear model needs nothing, which is why it is the
    default: the last resurfacing date of an Uzbek street is usually not
    recorded, and inventing one to get a prettier curve would be the worst
    thing this module could do.
    """
    if not 0.0 <= pci_now <= 100.0:
        raise ValueError(f"PCI must be within 0..100, got {pci_now}")
    if years < 1:
        raise ValueError(f"a plan needs at least one year, got {years}")
    if model not in ("linear", "aged"):
        raise ValueError(f"model must be 'linear' or 'aged', got {model!r}")

    first = recommended if recommended is not None else floor_for(pci_now)
    common = dict(start_year=start_year, age_now=age_now, model=model,
                  per_year=per_year, discount=discount)
    return {
        "do_nothing": _run("do nothing", pci_now, years, treat_first=None,
                           treat_when_required=False, **common),
        "treat_now": _run("treat now", pci_now, years, treat_first=first,
                          treat_when_required=True, **common),
        "treat_when_required": _run("treat when required", pci_now, years,
                                    treat_first=None, treat_when_required=True,
                                    **common),
    }


def value_of(strategy: Strategy, baseline: Strategy) -> float | None:
    """Mean PCI points gained per unit spent, against doing nothing.

    This is the multi-year answer to `Recommendation.points_per_unit`. It does
    not, measured, reverse that metric's preference for rescue over prevention:
    over ten years a failed road returns 0.86 mean points per unit against a
    fair road's 0.21, because the gains in Table 1 grow so much faster as
    condition falls than the costs in Table 3.1 do.

    That is a real property of the two published tables and not an artefact,
    but read what it is comparing. The denominator of the failed road's score
    is a do-nothing baseline that reaches PCI 0, so the metric rewards having
    let the road get there. Ranked on this alone, an authority would defund
    every road it is successfully keeping in good condition, and would be doing
    so on a number that improves as it does. Both papers guard against exactly
    this with a minimum-condition constraint, which is why `best` takes a floor
    and applies it before it ever looks at value.
    """
    if strategy.cost_units <= 0:
        return None
    return (strategy.mean_pci - baseline.mean_pci) / strategy.cost_units


def best(strategies: dict[str, Strategy], *, budget: float | None = None,
         floor_pci: float | None = PCI_REQUIRES_WORK) -> Strategy:
    """The strategy a road authority should pick, under its actual constraints.

    Highest mean PCI, among those that stay inside the budget and never leave
    the road below the floor. Where nothing satisfies the floor -- which is the
    normal case for a road already below it -- the constraint is dropped and
    the strategy that spends fewest years down there wins, because "no legal
    option" is not an answer anyone can act on.
    """
    options = list(strategies.values())
    if budget is not None:
        affordable = [s for s in options if s.cost_units <= budget]
        options = affordable or [min(options, key=lambda s: s.cost_units)]
    if floor_pci is not None:
        legal = [s for s in options if s.worst_pci >= floor_pci]
        if legal:
            return max(legal, key=lambda s: s.mean_pci)
        return min(options, key=lambda s: (s.years_below_threshold, -s.mean_pci))
    return max(options, key=lambda s: s.mean_pci)
