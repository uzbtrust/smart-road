"""Turn detector output into an ASTM D6433 PCI for the road surface in view.

This is the join between the two halves of the project. The detector says
*what* and *where in the image*; ASTM needs *how much*, as a percentage of the
inspected area, in the units its curves were drawn in. Getting from one to the
other is where the assumptions live, so they are all in this module and all
stated.

What is assumed, and what each assumption costs
-----------------------------------------------
*Ground area comes from inverse perspective mapping.* Every detection's area is
integrated over its rows rather than taken at its centre, because a box 200 px
tall spans a large change in scale. Area goes as the square of the camera
height, so a 10 % error in that measurement is a 21 % error in every density and
therefore in the deduct value.

*Severity is measured where it can be, assumed where it cannot.* The detector
has no severity head — the training data carried no consistent L/M/H labels —
so a severity has to be supplied. But for cracks ASTM's own criterion is width,
and width is measurable from the same frame the box came from. Pass `image` and
every width-graded crack close enough to resolve the 10 mm boundary is graded
from its own measurement; everything else falls back to the supplied severity.
The count of each is returned, because "42 measured, 3 assumed" and "0 measured,
45 assumed" are very different claims about the same PCI.

*A bounding box is not the distress.* A diagonal crack fills a small fraction of
its box. For linear distresses the box diagonal is used as the length rather
than its area, which is closer but still an estimate. For area distresses the
box area is used directly and will over-report.

*One frame is not a sample unit.* ASTM's asphalt sample unit is 2500 ± 1000 sq
ft (232 ± 93 m²); a single frame usually sees less. The result is therefore a
reading for the visible surface, useful for comparison across frames, not a
certified sample-unit PCI. Aggregating frames into real sample units needs
frame-to-frame deduplication, which is a survey-level concern, not this one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

from ..geometry.ipm import Camera
from ..measure.width import WIDTH_GRADED, measure_width, severity_from_width
from .astm import unit_of
from .engine import DEDUCT_FLOOR, MAX_DEDUCTS, allowable_deduct_count, \
    corrected_deduct_value, deduct_value, rate
from .from_survey import SQ_M_PER_EQUIVALENT_POTHOLE, imperial_density

#: Detector class name -> ASTM D6433 distress key. `marking_manhole` has no
#: entry: road markings and manhole covers are not pavement distresses. They are
#: detected because they are the things most often mistaken for one, and they
#: are excluded here rather than quietly inflating the deduct total.
CLASS_TO_DISTRESS: dict[str, str] = {
    "longitudinal_transverse_crack": "longitudinal_transverse_cracking",
    "alligator_crack": "alligator_cracking",
    "block_crack": "block_cracking",
    "patching": "patching_and_utility_cut_patching",
    "pothole": "potholes",
    "weathering_raveling": "weathering",
    "lane_shoulder_drop_off": "lane_shoulder_drop_off",
}


@dataclass(frozen=True)
class Quantity:
    """How much of one distress was seen, in metric units."""

    distress: str
    severity: str
    amount: float            # m2, m, or a count of equivalent potholes
    unit: str                # "area" | "linear" | "count"
    density_pct: float
    detections: int

    @property
    def label(self) -> str:
        return f"{self.distress} ({self.severity})"


@dataclass(frozen=True)
class FrameAssessment:
    pci: float
    rating: str
    max_cdv: float
    q: int
    inspected_area_m2: float
    quantities: list[Quantity]
    deduct_values: list[float]
    excluded: dict[str, int]
    #: How each detection's severity was arrived at: {"measured": n, "assumed": n}.
    #: Empty where no image was supplied and so nothing could be measured.
    severity_source: dict[str, int] = field(default_factory=dict)

    @property
    def measured_fraction(self) -> float:
        """Share of detections whose severity came from a measurement."""
        total = sum(self.severity_source.values())
        return 0.0 if not total else self.severity_source.get("measured", 0) / total

    def summary(self) -> str:
        return (f"PCI {self.pci:.1f} ({self.rating}) over "
                f"{self.inspected_area_m2:.0f} m2, max CDV {self.max_cdv:.1f} from q={self.q}")


def _box_ground_area_m2(cam: Camera, x1: float, y1: float, x2: float, y2: float,
                        near_m: float, far_m: float) -> float:
    """Ground area of an image-space box, integrating scale down its rows."""
    row_far, row_near = cam.usable_row_range(near_m, far_m)
    lo = max(y1, row_far)
    hi = min(y2, row_near)
    if hi <= lo:
        return 0.0
    rows = np.arange(math.floor(lo), math.ceil(hi), dtype=float)
    if rows.size == 0:
        return 0.0
    per_row = np.nan_to_num(cam.pixel_area_m2(rows), nan=0.0, posinf=0.0)
    return float(per_row.sum() * max(0.0, x2 - x1))


def _box_ground_length_m(cam: Camera, x1: float, y1: float, x2: float, y2: float,
                         near_m: float, far_m: float) -> float:
    """Ground length of a box's diagonal -- the usual stand-in for a crack."""
    row_far, row_near = cam.usable_row_range(near_m, far_m)
    ya = min(max(y1, row_far), row_near)
    yb = min(max(y2, row_far), row_near)
    if yb <= ya:
        return 0.0
    (xa, za), (xb, zb) = (cam.ground_from_pixel(x1, ya), cam.ground_from_pixel(x2, yb))
    if not all(np.isfinite(v) for v in (xa, za, xb, zb)):
        return 0.0
    return float(math.hypot(float(xb) - float(xa), float(zb) - float(za)))


def inspected_area_m2(cam: Camera, roi: tuple[int, int, int, int] | None = None,
                      near_m: float = 3.0, far_m: float = 15.0) -> float:
    """Ground area of the region the detector actually searched."""
    x0, y0, x1, y1 = roi if roi else (0, 0, cam.width, cam.height)
    return _box_ground_area_m2(cam, x0, y0, x1, y1, near_m, far_m)


def quantify(detections: Sequence, camera: Camera, *, severity: str,
             class_names: dict[int, str], roi: tuple[int, int, int, int] | None = None,
             near_m: float = 3.0, far_m: float = 15.0,
             image=None, severities: Sequence[str | None] | None = None
             ) -> tuple[list[Quantity], float, dict[str, int], dict[str, int]]:
    """Group detections into per-distress-and-severity quantities and densities.

    Returns the quantities, the inspected ground area, a count of what was
    excluded and why, and a count of how the severities were arrived at. An
    empty exclusion report and a full one produce very different PCIs, and so
    do a measured severity and an assumed one, so the caller can see both.

    Pass `image` -- the full frame the boxes were detected in -- to measure
    severity instead of assuming it. Or pass `severities`, a list parallel to
    `detections` from `measure_severities`, when the same detections are
    quantified more than once: a survey grades each frame against several
    chainage slices, and measuring the same crack once per slice costs the same
    work again and needs the pixels kept alive to do it. Grouping is by (distress, severity) rather
    than by distress alone, because with measurement the same distress can now
    appear at two severities in one frame, and ASTM 9.1 totals quantities of
    the same type *and* severity before taking a density. Two severities of one
    distress are two deducts, which is the standard's intent and not an
    artefact of measuring.
    """
    area_m2 = inspected_area_m2(camera, roi, near_m, far_m)
    if area_m2 <= 0:
        raise ValueError("the inspected region has no ground area; check camera pitch and roi")

    totals: dict[tuple[str, str], float] = {}
    counts: dict[tuple[str, str], int] = {}
    excluded: dict[str, int] = {}
    source: dict[str, int] = {}

    if severities is not None and len(severities) != len(detections):
        raise ValueError(f"severities has {len(severities)} entries for "
                         f"{len(detections)} detections")

    for i, det in enumerate(detections):
        name = class_names.get(det.class_id, str(det.class_id))
        distress = CLASS_TO_DISTRESS.get(name)
        if distress is None:
            excluded[name] = excluded.get(name, 0) + 1
            continue

        unit = unit_of(distress)
        if unit == "linear":
            amount = _box_ground_length_m(camera, det.x1, det.y1, det.x2, det.y2, near_m, far_m)
        else:
            amount = _box_ground_area_m2(camera, det.x1, det.y1, det.x2, det.y2, near_m, far_m)
        if amount <= 0:
            excluded["outside measurable band"] = excluded.get("outside measurable band", 0) + 1
            continue
        if unit == "count":
            # ASTM X1.17.1.2: a large pothole counts as several.
            amount = max(1.0, amount / SQ_M_PER_EQUIVALENT_POTHOLE)

        # Whether it was measured is a fact about the measurement, not about
        # whether the answer differs from the assumption: a measured "low" on a
        # frame assumed low is still a measured one, and comparing the strings
        # would book it as an assumption.
        measured = (severities[i] if severities is not None
                    else _severity_of(distress, det, camera, image))
        origin = "assumed" if measured is None else "measured"
        source[origin] = source.get(origin, 0) + 1
        sev = measured or severity

        key = (distress, sev)
        totals[key] = totals.get(key, 0.0) + amount
        counts[key] = counts.get(key, 0) + 1

    quantities = [
        Quantity(distress=d, severity=sev, amount=a, unit=unit_of(d),
                 density_pct=a / area_m2 * 100.0, detections=counts[(d, sev)])
        for (d, sev), a in sorted(totals.items())
    ]
    return quantities, area_m2, excluded, source


def measure_severities(detections: Sequence, camera: Camera, *,
                       class_names: dict[int, str], image) -> list[str | None]:
    """Measure each detection's severity once, for reuse across slices.

    Returns a list parallel to `detections`, None where the severity could not
    be measured. Hand it back to `quantify` as `severities=`.

    This exists because of memory, not tidiness. A survey quantifies one frame
    against every chainage slice it touches, and doing the measurement inside
    `quantify` would mean holding all the decoded frames until the last slice
    is graded -- 1.4 GB for a two-kilometre street. Measuring at detection time
    and keeping three strings per frame instead costs nothing.
    """
    out: list[str | None] = []
    for det in detections:
        name = class_names.get(det.class_id, str(det.class_id))
        distress = CLASS_TO_DISTRESS.get(name)
        out.append(None if distress is None
                   else _severity_of(distress, det, camera, image))
    return out


def _severity_of(distress: str, det, camera: Camera, image) -> str | None:
    """ASTM's severity for one detection, measured, or None if it cannot be.

    None is the common answer and not a failure. It means one of: no image was
    supplied; ASTM does not grade this distress by width (alligator by pattern,
    potholes by depth); the box holds nothing crack-like, which a false
    positive or a shadow would also produce; or the crack is too far away for
    10 mm to span the three pixels the measurement needs. Every one of those is
    a reason to fall back to the caller's severity rather than to invent one.
    """
    if image is None or distress not in WIDTH_GRADED:
        return None
    width = measure_width(image, (det.x1, det.y1, det.x2, det.y2), camera)
    return None if width is None else severity_from_width(distress, width)


def pci_from_detections(detections: Sequence, camera: Camera, *, severity: str,
                        class_names: dict[int, str],
                        roi: tuple[int, int, int, int] | None = None,
                        near_m: float = 3.0, far_m: float = 15.0,
                        image=None) -> FrameAssessment:
    """PCI for the road surface visible in one frame.

    `severity` is the fallback for every detection whose severity cannot be
    measured, which without `image` is all of them. Run it at "low" and at
    "high" to see the range the answer really sits in; the closer
    `measured_fraction` is to 1, the narrower that range actually is.
    """
    if severity not in ("low", "medium", "high"):
        raise ValueError(f"severity must be low, medium or high, got {severity!r}")

    quantities, area_m2, excluded, source = quantify(
        detections, camera, severity=severity, class_names=class_names,
        roi=roi, near_m=near_m, far_m=far_m, image=image)
    return pci_from_quantities(quantities, area_m2, excluded, source)


def pci_from_quantities(quantities: Sequence[Quantity], area_m2: float,
                        excluded: dict[str, int] | None = None,
                        severity_source: dict[str, int] | None = None) -> FrameAssessment:
    """Run ASTM's deduct arithmetic over quantities that are already metric.

    Split out from `pci_from_detections` because a road section aggregates
    quantities from many frames before grading them, and the correction
    iteration must not exist twice: two copies drift, and the one nobody is
    looking at is the one that ends up in a report.
    """
    excluded = excluded or {}
    severity_source = severity_source or {}
    deducts = sorted(
        (deduct_value(q.distress, q.severity, imperial_density(q.density_pct, q.distress))
         for q in quantities if q.density_pct > 0),
        reverse=True,
    )[:MAX_DEDUCTS]

    if not deducts:
        return FrameAssessment(100.0, rate(100.0)[0], 0.0, 0, area_m2,
                               list(quantities), [], excluded, severity_source)

    m = allowable_deduct_count(deducts[0])
    whole = int(m)
    kept = deducts[:whole]
    if m - whole > 0 and len(deducts) > whole:
        kept.append(deducts[whole] * (m - whole))

    q = sum(1 for dv in kept if dv > DEDUCT_FLOOR)
    if q <= 1:
        cdv = min(sum(kept), 100.0)
    else:
        cdv = max(
            corrected_deduct_value(sum(kept[:qi] + [min(d, DEDUCT_FLOOR) for d in kept[qi:]]), qi)
            for qi in range(1, q + 1)
        )
    pci = max(0.0, 100.0 - cdv)
    return FrameAssessment(pci, rate(pci)[0], cdv, q, area_m2,
                           list(quantities), deducts, excluded, severity_source)
