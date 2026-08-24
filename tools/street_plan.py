#!/usr/bin/env python3
"""Turn a graded street into a repair plan, section by section, with a budget.

    python tools/street_plan.py --hand
    python tools/street_plan.py --baseline reports/baselines/2026-08_fullcoverage.json
    python tools/street_plan.py --hand --years 15 --budget 60 --lang uz

`section_baseline.py` says what the street is. This says what to do about it,
which is the question a road authority is actually asking, and it answers at
the level they buy: per section, priced, with the do-nothing case beside it so
the number means something.

Two sources of PCI, and the difference between them is the point:

  --hand      the professor's measured survey, direction A. Ground truth.
  --baseline  a JSON run from section_baseline.py. What the model believes.

Running both is the honest demonstration of where the product stands today.
The model reads +25 points optimistic while block cracking goes undetected, and
that gap is not academic -- it changes the treatment on real sections, which is
what the last column of the comparison shows.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from smartroad.pci.engine import rate                                  # noqa: E402
from smartroad.pci.from_detections import FrameAssessment              # noqa: E402
from smartroad.repair.explain import brief, render                     # noqa: E402
from smartroad.repair.plan import PLAN_DEFAULT_YEARS, best, compare, value_of  # noqa: E402
from smartroad.repair.recommend import NONE, PCI_REQUIRES_WORK, recommend  # noqa: E402

#: The professor's hand-computed PCI, direction A, from DATA/docs/YANGIZAMON_PCI.md.
#: Six sections of 300 m over the 1,805 m of Yangizamon street.
HAND_PCI = {1: 52.3, 2: 64.6, 3: 61.1, 4: 33.1, 5: 64.8, 6: 62.7}
SECTION_M = 300.0


def from_hand() -> list[dict]:
    return [{"index": i, "start_m": (i - 1) * SECTION_M, "end_m": i * SECTION_M,
             "pci": pci, "coverage": 1.0}
            for i, pci in sorted(HAND_PCI.items())]


def from_baseline(path: Path) -> list[dict]:
    run = json.loads(path.read_text())
    return [{"index": s["index"], "start_m": s["start_m"], "end_m": s["end_m"],
             "pci": s["pci"], "coverage": s.get("coverage", 1.0)}
            for s in run["sections"]]


def graded(pci: float) -> FrameAssessment:
    """A section carrying only its score.

    Grading from a PCI alone loses the distress mix, so the recommendation
    falls back to what the overall condition demands. That is exactly right for
    the hand survey, whose distress detail lives in a spreadsheet this tool
    does not read, and it is a real limitation for a model run, which does have
    the detail. Noted rather than hidden.
    """
    return FrameAssessment(pci, rate(pci)[0], 0.0, 0, 0.0, [], [], {})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--hand", action="store_true",
                     help="the professor's measured survey, direction A")
    src.add_argument("--baseline", type=Path,
                     help="a JSON run written by section_baseline.py")
    ap.add_argument("--years", type=int, default=PLAN_DEFAULT_YEARS)
    ap.add_argument("--budget", type=float,
                    help="cost units available for the whole street")
    ap.add_argument("--lang", default="en", choices=("uz", "ru", "en"))
    ap.add_argument("--explain", type=int, metavar="SECTION",
                    help="print the full report for one section")
    args = ap.parse_args()

    sections = from_hand() if args.hand else from_baseline(args.baseline)
    source = "hand survey (direction A)" if args.hand else args.baseline.name
    print(f"Yangizamon street — {source}, {len(sections)} sections, "
          f"{args.years}-year horizon\n")

    rows, total_now, total_untreated, spend = [], 0.0, 0.0, 0.0
    print(f"{'sec':>3} {'range':>13} {'PCI':>6} {'rating':<13} "
          f"{'treatment':<20} {'cost':>9} {'→ PCI':>7} {'do nothing':>11}")
    print("-" * 92)

    for s in sections:
        rec = recommend(graded(s["pci"]))
        plans = compare(s["pci"], recommended=rec.rung, years=args.years)
        pick = best(plans, budget=args.budget)
        nothing = plans["do_nothing"]

        cost = rec.cost_units
        cost_s = f"{cost[0]:.0f}–{cost[1]:.0f}" if cost else "—"
        print(f"{s['index']:>3} {s['start_m']:>5.0f}-{s['end_m']:<7.0f} "
              f"{s['pci']:>6.1f} {rate(s['pci'])[0]:<13} "
              f"{(rec.rung.uz_name or 'none'):<20} {cost_s:>9} "
              f"{rec.pci_after:>7.1f} {nothing.final_pci:>11.1f}")

        rows.append((s, rec, plans, pick))
        total_now += s["pci"]
        total_untreated += nothing.final_pci
        spend += (cost[0] + cost[1]) / 2 if cost else 0.0

    n = len(sections)
    print("-" * 92)
    print(f"{'':>3} {'street mean':>13} {total_now / n:>6.1f} "
          f"{rate(total_now / n)[0]:<13} {'':<20} {spend:>9.0f} "
          f"{sum(r[1].pci_after for r in rows) / n:>7.1f} "
          f"{total_untreated / n:>11.1f}")

    below = [s for s, *_ in rows if s["pci"] < PCI_REQUIRES_WORK]
    print(f"\nBelow the PCI {PCI_REQUIRES_WORK:.1f} threshold today: "
          f"{len(below)} of {n} sections"
          + (f" ({', '.join('S' + str(s['index']) for s in below)})" if below else ""))

    untreated_below = sum(1 for _, _, p, _ in rows
                          if p["do_nothing"].final_pci < PCI_REQUIRES_WORK)
    print(f"In {args.years} years with no work: {untreated_below} of {n}")

    print(f"\nWhere to spend first (mean PCI points per cost unit over "
          f"{args.years} years):")
    ranked = sorted(
        ((s, r, value_of(p["treat_now"], p["do_nothing"]))
         for s, r, p, _ in rows),
        key=lambda x: (x[2] is None, -(x[2] or 0)))
    for s, rec, v in ranked:
        if v is None:
            continue
        print(f"  S{s['index']:<2} {rec.rung.uz_name:<20} {v:6.3f}")

    if args.explain:
        match = [(s, r, p) for s, r, p, _ in rows if s["index"] == args.explain]
        if not match:
            sys.exit(f"no section {args.explain}")
        s, rec, plans = match[0]
        print(f"\n{'=' * 92}\nSection {s['index']}, "
              f"{s['start_m']:.0f}-{s['end_m']:.0f} m\n{'=' * 92}")
        print(render(brief(rec, lang=args.lang, strategies=plans,
                           where=f"Yangi Zamon, {s['start_m']:.0f}–{s['end_m']:.0f} m")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
