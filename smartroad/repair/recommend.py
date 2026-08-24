"""What to do about the distress that was found, and what the doing buys.

A PCI is a number. A road authority does not buy a number; it buys a decision
-- seal these cracks, patch that lane, resurface from here to there -- and a
figure it can put in a budget. This module is the step between the two, and it
is deterministic on purpose: every rung of the ladder, every threshold and
every cost comes from a published source named at the point it is used, and
nothing here is a language model's opinion. An LLM may be handed the result to
write prose around, but it never chooses the treatment.

WHERE THE DECISION COMES FROM. Three sources, each supplying the part it is
actually authoritative for.

*ASTM D6433-17, Appendix X1* gives the mechanism of each distress, and the
mechanism -- not the size of the crack -- decides what class of work is
required. X1.5: alligator cracking is "fatigue failure of the [surface] under
repeated traffic loading", and "occurs only in areas subjected" to it. X1.7:
block cracking "is caused mainly by shrinkage of the asphalt concrete and daily
temperature cycling ... It is not load-associated", and "usually indicates that
the asphalt has hardened significantly". Those two sentences are the whole
reason the same 12 % density means "reseal the surface" in one case and "the
structure underneath has failed" in the other. Sealing a fatigue crack puts
money on top of a problem that is underneath it.

*Mathew & Isaac (2014), Table 1* gives what each treatment returns, in PCI
points, by the condition it is applied to -- four treatments, expert-elicited
by Delphi. Those four are the rungs of the ladder here, because they are the
only ones in this project with a published, band-dependent gain attached.

*Soataliyev (2024)* gives the Uzbek side: Table 3.1's relative costs (routine
1-5, current 25-40, major 60-100 units), Table 3.3's absolute 2022 figures, and
-- most usefully -- the intervention thresholds its own optimiser runs under.
Equations (3.3) and (3.4) bound the network at 1.5 <= IRI <= 4.5. Through this
project's own roughness-to-PCI regression that is

    IRI 4.5  ->  PCI 50.1     below this, work is required
    IRI 1.5  ->  PCI 80.7     above this, no work is worth doing

and the upper figure lands within a point of Mathew & Isaac's own "PCI > 80:
NA" row, from an unrelated country and method. Two independent sources agreeing
on where maintenance stops paying is worth more than either alone.

THE TWO SOURCES CROSS-CHECK. Set the Uzbek repair classes against the Kerala
treatments and the numbers line up without being made to:

    saqlash            +2   vs  shoulder maintenance    +2
    joriy ta'mirlash  +25   vs  patching + slurry seal  +10..45
    mukammal          +50   vs  resurfacing             +15..80

Uzbek practice carries one fixed gain per class; Kerala varies it by condition,
which is the better model. They are used together here: Kerala for the gain,
Soataliyev for the cost and the threshold.

WHAT THIS DOES NOT KNOW. The mapping from a Kerala treatment to an Uzbek repair
class is this module's, not the dissertation's -- it cites a classification
standard for the work types but does not reproduce it, so the correspondence
below is an engineering judgement and is marked as one. Table 3.1 and Table 3.3
also disagree with each other: the ratios make a major repair 12-100x a routine
one, the absolute figures make it 750x. They are probably on different bases
(per unit vs per project) and the dissertation does not say. Both are carried,
neither is reconciled, and a caller who needs a real budget should use the
ratio and price one unit locally.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from smartroad.forecast.deterioration import (COST_UNITS, NO_TREATMENT_ABOVE,
                                              TREATMENT_GAIN, iri_from_pci,
                                              pci_from_iri, treatment_gain)
from smartroad.pci.engine import deduct_value, rate
from smartroad.pci.from_survey import imperial_density

#: Soataliyev equations (3.3) and (3.4), read back through the dissertation's
#: own roughness-to-PCI regression. Below the floor the optimiser is in breach
#: of its own constraint and must act; above the ceiling it has nothing left to
#: buy. Computed rather than written down so the two stay tied to the
#: regression they came from.
PCI_REQUIRES_WORK = pci_from_iri(4.5)          # ~50.1
PCI_WORK_POINTLESS = pci_from_iri(1.5)         # ~80.7

#: A distress contributing less than this to the deduct total is not what is
#: wrong with the road. ASTM's own DEDUCT_FLOOR is 2.0 and used for the same
#: purpose in the CDV iteration; reused here so one distress does not get to
#: drive a recommendation on a trace of itself.
DRIVER_FLOOR = 2.0


@dataclass(frozen=True)
class Rung:
    """One step on the intervention ladder.

    `key` indexes Mathew & Isaac Table 1 for the PCI gain. `uz` indexes
    Soataliyev Table 3.1 for the cost, and that pairing is this module's
    judgement -- see the module docstring.
    """

    rank: int
    key: str
    cost_key: str                 #: index into Soataliyev Table 3.1
    uz_name: str                  #: the Uzbek term a road engineer would use
    work: str

    @property
    def cost_units(self) -> tuple[float, float] | None:
        return COST_UNITS.get(self.cost_key)


#: Ordered least to most intervention. Every rung except NONE has a published
#: gain in TREATMENT_GAIN, which is what makes the ladder costable rather than
#: merely orderable.
NONE = Rung(0, "none", "", "", "no work required")
LADDER: tuple[Rung, ...] = (
    NONE,
    Rung(1, "shoulder_maintenance", "routine_maintenance", "saqlash",
         "seal cracks, clear drainage, make up the shoulder"),
    Rung(2, "pothole_patching", "current_repair", "joriy ta'mirlash",
         "patch the failed areas"),
    Rung(3, "patching_slurry_seal", "current_repair", "joriy ta'mirlash",
         "patch, then seal the surface"),
    Rung(4, "resurfacing", "major_repair", "mukammal ta'mirlash",
         "lay a new wearing course"),
)
BY_KEY: dict[str, Rung] = {r.key: r for r in LADDER}

#: Soataliyev Table 3.3, average cost per repair type in so'm, stated by its
#: author as provisional and "as of 2022". Carried for scale, not for quoting:
#: see the module docstring on why these disagree with Table 3.1's ratios.
COST_UZS_2022: dict[str, float] = {
    "routine_maintenance": 8_000_000.0,
    "current_repair": 200_000_000.0,
    "major_repair": 6_000_000_000.0,
}

#: What causes each distress, per ASTM D6433-17 Appendix X1, with the paragraph
#: that says so. This is the field that decides the treatment.
MECHANISM: dict[str, tuple[str, str]] = {
    "alligator_cracking": ("load", "X1.5: fatigue failure under repeated traffic loading"),
    "potholes": ("load", "X1.17: surface disintegration, usually from alligator cracking left to progress"),
    "rutting": ("load", "X1.15: permanent deformation in the wheel path"),
    "shoving": ("load", "X1.20: permanent displacement caused by traffic loading"),
    "block_cracking": ("climate", "X1.7: shrinkage and daily temperature cycling; not load-associated"),
    "longitudinal_transverse_cracking": ("climate", "X1.14: low-temperature shrinkage, hardened asphalt, or a poorly built joint"),
    "joint_reflection_cracking": ("climate", "X1.12: movement of the slab beneath, driven by temperature"),
    "weathering": ("surface", "X1.19: loss of binder and aggregate from the surface"),
    "raveling": ("surface", "X1.19: loss of binder and aggregate from the surface"),
    "edge_cracking": ("edge", "X1.11: traffic loading over a frost-weakened base near the pavement edge"),
    "lane_shoulder_drop_off": ("shoulder", "X1.13: shoulder erosion or settlement"),
    "patching_and_utility_cut_patching": ("repaired", "X1.16: an area already replaced; distress here is the patch failing"),
    "depression": ("subgrade", "X1.6: settlement of the layers beneath"),
    "swell": ("subgrade", "X1.18: an upward bulge from the subgrade"),
    "bumps_and_sags": ("subgrade", "X1.4: localised upward or downward movement"),
    "corrugation": ("load", "X1.5: an unstable mix displaced by traffic"),
    "slippage_cracking": ("load", "X1.17: braking or turning forces against a weak bond"),
    "bleeding": ("surface", "X1.2: excess binder drawn to the surface"),
    "polished_aggregate": ("surface", "X1.12: aggregate worn smooth by traffic"),
    "railroad_crossing": ("other", "X1.14: depression or bump at the crossing itself"),
}

#: distress -> severity -> the rung its own condition calls for.
#:
#: The pattern is the mechanism's, not a table of arbitrary choices. A
#: load-associated distress climbs fast, because at high severity the layers
#: below have failed and a surface treatment is money spent on top of the
#: problem. A climate distress climbs slowly, because the structure is intact
#: and sealing genuinely arrests it -- until the asphalt has hardened enough
#: that the whole surface, not the cracks in it, is what has aged out.
TREATMENT_FOR: dict[str, dict[str, str]] = {
    # Load: the structure is the patient.
    "alligator_cracking": {"low": "patching_slurry_seal", "medium": "patching_slurry_seal", "high": "resurfacing"},
    "potholes": {"low": "pothole_patching", "medium": "pothole_patching", "high": "pothole_patching"},
    "rutting": {"low": "patching_slurry_seal", "medium": "patching_slurry_seal", "high": "resurfacing"},
    "shoving": {"low": "patching_slurry_seal", "medium": "resurfacing", "high": "resurfacing"},
    "slippage_cracking": {"low": "patching_slurry_seal", "medium": "patching_slurry_seal", "high": "resurfacing"},
    "corrugation": {"low": "patching_slurry_seal", "medium": "resurfacing", "high": "resurfacing"},
    # Climate: the surface is the patient, and sealing works while it lasts.
    "block_cracking": {"low": "shoulder_maintenance", "medium": "patching_slurry_seal", "high": "resurfacing"},
    "longitudinal_transverse_cracking": {"low": "shoulder_maintenance", "medium": "shoulder_maintenance", "high": "patching_slurry_seal"},
    "joint_reflection_cracking": {"low": "shoulder_maintenance", "medium": "shoulder_maintenance", "high": "patching_slurry_seal"},
    # Surface: nothing structural to fix, so the answer is a new surface or none.
    "weathering": {"low": "none", "medium": "patching_slurry_seal", "high": "resurfacing"},
    "raveling": {"low": "none", "medium": "patching_slurry_seal", "high": "resurfacing"},
    "bleeding": {"low": "none", "medium": "shoulder_maintenance", "high": "patching_slurry_seal"},
    "polished_aggregate": {"low": "none", "medium": "none", "high": "patching_slurry_seal"},
    # Edge and shoulder: the cheapest rung is the right one, and the only one.
    "edge_cracking": {"low": "shoulder_maintenance", "medium": "shoulder_maintenance", "high": "patching_slurry_seal"},
    "lane_shoulder_drop_off": {"low": "shoulder_maintenance", "medium": "shoulder_maintenance", "high": "shoulder_maintenance"},
    # Subgrade: below anything this ladder reaches. Flagged, not treated.
    "depression": {"low": "patching_slurry_seal", "medium": "resurfacing", "high": "resurfacing"},
    "swell": {"low": "patching_slurry_seal", "medium": "resurfacing", "high": "resurfacing"},
    "bumps_and_sags": {"low": "shoulder_maintenance", "medium": "patching_slurry_seal", "high": "resurfacing"},
    # A failing patch is replaced, not sealed.
    "patching_and_utility_cut_patching": {"low": "none", "medium": "pothole_patching", "high": "pothole_patching"},
    "railroad_crossing": {"low": "none", "medium": "patching_slurry_seal", "high": "resurfacing"},
}

#: Mechanisms this ladder cannot actually fix. Resurfacing a swell puts a new
#: wearing course over a subgrade that will move again; the recommendation is
#: still made, because the surface does need work, but it is flagged.
BEYOND_THE_LADDER = frozenset({"subgrade"})


class Caveat(str):
    """A limitation of the recommendation, carrying why it was raised.

    A plain `str` so every existing reader keeps working, with a `key` on the
    side so a report in Uzbek can look up the Uzbek wording instead of shipping
    the English one. The key is the stable thing; the English text is one
    rendering of it and not the canonical form.
    """

    __slots__ = ("key",)

    def __new__(cls, key: str, text: str) -> "Caveat":
        self = super().__new__(cls, text)
        self.key = key
        return self


@dataclass(frozen=True)
class Action:
    """What one distress, on its own, calls for."""

    distress: str
    severity: str
    density_pct: float
    deduct: float
    mechanism: str
    evidence: str
    rung: Rung

    @property
    def drives(self) -> bool:
        """Whether this distress is big enough to decide anything."""
        return self.deduct > DRIVER_FLOOR


@dataclass(frozen=True)
class Recommendation:
    """One treatment for one stretch of road, and what it is expected to buy."""

    rung: Rung
    driver: str
    pci_now: float
    rating_now: str
    gain: float
    pci_after: float
    rating_after: str
    actions: list[Action] = field(default_factory=list)
    caveats: list[Caveat] = field(default_factory=list)

    @property
    def cost_units(self) -> tuple[float, float] | None:
        return self.rung.cost_units

    @property
    def cost_uzs_2022(self) -> float | None:
        return COST_UZS_2022.get(self.rung.cost_key)

    @property
    def points_per_unit(self) -> float | None:
        """PCI points bought per unit of cost, at the midpoint of the band.

        The number to rank sections by when this year's budget is fixed, which
        is the situation both optimisers address.

        It is a one-year metric and it systematically favours rescue over
        prevention -- resurfacing a failed road returns 0.88 points per unit
        against routine maintenance's 0.67 on a fair one, so ranking on this
        alone spends the budget on the worst roads and lets the rest fall.
        That is the opposite of Soataliyev's finding that a dollar spent in
        time saves six later, and both are right: prevention's return is the
        major repair that never happens, which no single-year ratio can see.
        For a multi-year plan, forecast the two paths and compare them; use
        this only to order work already decided on.
        """
        band = self.cost_units
        if not band or self.gain <= 0:
            return None
        return self.gain / ((band[0] + band[1]) / 2.0)

    def summary(self) -> str:
        if self.rung is NONE:
            return f"PCI {self.pci_now:.1f} ({self.rating_now}): no work required"
        cost = self.cost_units
        cost_s = f", {cost[0]:.0f}-{cost[1]:.0f} units" if cost else ""
        return (f"PCI {self.pci_now:.1f} ({self.rating_now}) -> {self.rung.work}"
                f" -> {self.pci_after:.1f} ({self.rating_after}), "
                f"+{self.gain:.0f} points{cost_s}")


def mechanism_of(distress: str) -> tuple[str, str]:
    """The cause of a distress and the ASTM paragraph that states it."""
    try:
        return MECHANISM[distress]
    except KeyError:
        raise KeyError(f"no mechanism recorded for {distress!r}; "
                       f"expected one of {sorted(MECHANISM)}") from None


def treatment_for(distress: str, severity: str) -> Rung:
    """The rung this distress calls for at this severity, ignoring the road's PCI."""
    if severity not in ("low", "medium", "high"):
        raise ValueError(f"severity must be low, medium or high, got {severity!r}")
    try:
        return BY_KEY[TREATMENT_FOR[distress][severity]]
    except KeyError:
        raise KeyError(f"no treatment recorded for {distress!r}; "
                       f"expected one of {sorted(TREATMENT_FOR)}") from None


def no_work_needed(pci: float) -> bool:
    """Whether the road is good enough that nothing on the ladder is worth doing.

    Both sources put this in the same place from opposite directions. Mathew &
    Isaac Table 1 records NA against every treatment for PCI > 80: at that
    condition the experts credited none of them with a gain. Soataliyev's
    constraint (3.4) holds the network at IRI >= 1.5, which through this
    project's regression is PCI 80.7 -- the best state his optimiser will spend
    money to reach.

    The stricter of the two is used, so this function can never recommend work
    that `treatment_gain` will then value at zero. A recommendation whose own
    arithmetic says it buys nothing is worse than no recommendation.
    """
    return pci > NO_TREATMENT_ABOVE


def floor_for(pci: float) -> Rung:
    """The least intervention the road's overall condition permits.

    Distress-by-distress reasoning can miss a road that is simply worn out: a
    surface covered in individually-modest cracking scores badly in aggregate
    while no single distress asks for more than a seal. The PCI catches that,
    and Soataliyev's own constraint (3.3) says a road below IRI 4.5 -- PCI 50 --
    is one the plan is not allowed to leave alone.

    Between that threshold and the ceiling the floor is routine maintenance
    rather than nothing, which is the one rung here chosen on economics instead
    of on condition. Soataliyev puts the case plainly: a dollar spent keeping a
    road in time saves six on the major repair it would otherwise need, and
    twenty on reconstruction. A road at PCI 60 does not need resurfacing, but
    telling its owner to do nothing is the decision that produces the road at
    PCI 30 six years later.
    """
    if no_work_needed(pci):
        return NONE
    if pci >= PCI_REQUIRES_WORK:
        return BY_KEY["shoulder_maintenance"]
    if pci >= 25.0:                      # ASTM "Poor" and above
        return BY_KEY["patching_slurry_seal"]
    return BY_KEY["resurfacing"]         # "Very Poor" and below


def _deduct_of(q: Any) -> float:
    """This distress's own deduct value, to rank it against the others."""
    if q.density_pct <= 0:
        return 0.0
    return deduct_value(q.distress, q.severity,
                        imperial_density(q.density_pct, q.distress))


def _caveats(assessment: Any, actions: Sequence[Action], rung: Rung) -> list[str]:
    """Everything about this recommendation the reader should not have to find out."""
    out: list[Caveat] = []
    source = getattr(assessment, "severity_source", None) or {}
    measured, assumed = source.get("measured", 0), source.get("assumed", 0)
    severities = {a.severity for a in actions}

    if actions and measured and assumed:
        # The normal case once width measurement is on: the near cracks are
        # measured and the far ones, and everything ASTM grades by pattern or
        # depth, still are not.
        out.append(Caveat("partly_measured_severity",
            f"{measured} of {measured + assumed} severities were measured from "
            f"crack width; the remaining {assumed} were assumed, because ASTM "
            f"grades those by pattern or depth rather than width, or because "
            f"they are too far from the camera to resolve the 10 mm boundary"))
    elif actions and measured and not assumed:
        out.append(Caveat("measured_severity",
            f"all {measured} severities were measured from crack width rather "
            f"than assumed, so the score does not move with the severity control"))
    elif len(severities) == 1 and actions:
        sev = next(iter(severities))
        out.append(Caveat("assumed_severity",
            f"every distress was graded {sev} severity because none could be "
            f"measured; the recommendation moves with that choice, so run it at "
            f"low and at high to see the range"))

    if not actions:
        # Graded from a score with no distress behind it -- a hand survey read
        # from a spreadsheet, or a section carried as a number. The ladder then
        # has only the PCI floor to go on, and saying so matters: naming the
        # detector's blind spots here would be a claim about a detector that
        # never ran.
        out.append(Caveat("no_distress_detail",
            "this was graded from a score alone, with no record of which "
            "distresses produced it, so the treatment follows the overall "
            "condition rather than the mechanism; a distress mix would sharpen it"))

    found = {a.distress for a in actions}
    if actions and "block_cracking" not in found:
        out.append(Caveat("no_block_cracking",
            "no block cracking was found; the detector has not been trained to "
            "the point of finding it, and on Yangizamon the hand survey put it "
            "at 46 % of the deduct total, so a climate-driven road can read as "
            "though it only needs sealing"))

    if any(a.mechanism in BEYOND_THE_LADDER for a in actions):
        named = sorted({a.distress for a in actions if a.mechanism in BEYOND_THE_LADDER})
        out.append(Caveat("below_the_surface",
            f"{', '.join(named)} originates below the surface layers; a new "
            f"wearing course over it will move again, so this needs a structural "
            f"investigation rather than a treatment off this ladder"))

    excluded = getattr(assessment, "excluded", None) or {}
    dropped = sum(n for k, n in excluded.items() if k != "marking_manhole")
    if dropped:
        out.append(Caveat("detections_excluded",
            f"{dropped} detections were outside the measurable band and "
            f"did not reach the recommendation"))

    section = getattr(assessment, "section", None)
    if section is not None and getattr(section, "coverage_fraction", 1.0) < 0.95:
        out.append(Caveat("partial_coverage",
            f"only {section.coverage_fraction * 100:.0f} % of this section "
            f"was actually measured; the rest is unsurveyed road, not "
            f"road known to be sound"))

    if rung is not NONE and rung.key not in TREATMENT_GAIN:
        out.append(Caveat("no_published_gain",
                          f"no published gain exists for {rung.key}"))
    return out


def recommend(assessment: Any, *, pci: float | None = None,
              extra_caveats: Iterable[str] = ()) -> Recommendation:
    """The treatment for one graded frame or section.

    Takes anything carrying `pci`, `quantities` and `excluded` -- which is both
    :class:`FrameAssessment` and :class:`SectionAssessment`, deliberately, so a
    caller does not have to care which half of the survey it is holding.

    The chosen rung is the highest of what any distress asks for and what the
    PCI floor demands, because a ladder is only useful if you climb to the top
    of what is actually wrong. `driver` records which of the two decided it.
    """
    pci_now = float(assessment.pci if pci is None else pci)
    if not 0.0 <= pci_now <= 100.0:
        raise ValueError(f"PCI must be within 0..100, got {pci_now}")

    actions = sorted(
        (Action(distress=q.distress, severity=q.severity,
                density_pct=q.density_pct, deduct=_deduct_of(q),
                mechanism=mechanism_of(q.distress)[0],
                evidence=mechanism_of(q.distress)[1],
                rung=treatment_for(q.distress, q.severity))
         for q in assessment.quantities),
        key=lambda a: a.deduct, reverse=True)

    driving = [a for a in actions if a.drives]
    worst = max(driving, key=lambda a: (a.rung.rank, a.deduct), default=None)
    floor = floor_for(pci_now)

    if no_work_needed(pci_now):
        # Checked before anything else: a road this good has no treatment with
        # a published gain, so naming one would be an instruction to spend
        # money for nothing. Distress found here is worth recording -- the
        # actions are still returned -- but it is not yet worth acting on.
        rung, driver = NONE, "PCI above the threshold where any treatment pays"
    elif worst is not None and worst.rung.rank >= floor.rank and worst.rung is not NONE:
        rung, driver = worst.rung, worst.distress
    elif floor is not NONE:
        rung, driver = floor, "overall condition"
    else:
        rung, driver = NONE, "nothing above the deduct floor"

    gain = treatment_gain(pci_now, rung.key) if rung is not NONE else 0.0
    after = min(100.0, pci_now + gain)
    return Recommendation(
        rung=rung, driver=driver, pci_now=pci_now, rating_now=rate(pci_now)[0],
        gain=gain, pci_after=after, rating_after=rate(after)[0],
        actions=actions,
        caveats=_caveats(assessment, actions, rung)
                + [c if isinstance(c, Caveat) else Caveat("caller", c)
                   for c in extra_caveats])


def severity_sensitivity(by_severity: Mapping[str, Any]) -> dict:
    """Whether the recommendation survives the severity that had to be assumed.

    The detector predicts no severity, so one is supplied and every quantity
    inherits it. That choice moves the PCI, and it can move the treatment. A
    recommendation that is the same at low and at high is one the reader can
    act on; one that swings from sealing to resurfacing is a statement about
    the assumption, not about the road, and should be presented as such.
    """
    recs = {sev: recommend(a) for sev, a in by_severity.items()}
    rungs = {r.rung.key for r in recs.values()}
    pcis = [r.pci_now for r in recs.values()]
    return {
        "recommendations": recs,
        "treatments": {sev: r.rung.key for sev, r in recs.items()},
        "stable": len(rungs) == 1,
        "pci_range": (min(pcis), max(pcis)) if pcis else (0.0, 0.0),
        "note": ("the same treatment at every severity, so the assumption does "
                 "not decide it"
                 if len(rungs) == 1 else
                 "the treatment changes with the assumed severity; measure it "
                 "before acting on this"),
    }


def rank_by_value(recommendations: Sequence[Recommendation]) -> list[Recommendation]:
    """Most PCI points per unit of cost first -- where to spend a fixed budget.

    Both source papers pose the same problem: maximise network condition
    subject to a budget. With one section this is trivia; across a network it
    is the whole decision, and it routinely favours treating a fair road cheaply
    over a failed one expensively.
    """
    return sorted(
        (r for r in recommendations if r.points_per_unit is not None),
        key=lambda r: r.points_per_unit, reverse=True)
