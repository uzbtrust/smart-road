#!/usr/bin/env python3
"""Turn each source's native annotations into the one CSV shape everything reads.

`smartroad/data/build_yolo.py` has named this file since it was written and it
did not exist, so the reproducibility claim in `docs/TRAIN_RESULTS.md` -- that
the dataset rebuilds from `DATA/manifests/` -- was true only of the one
manifest that happened to be committed. This is that file.

THE SHAPE. One row per annotated instance, columns:

    relpath      image path, relative to DATA/ (not the repository root)
    filename     basename, for joining against a source's own index
    astm_class   a key from smartroad.pci.astm, or "not_a_pci_distress"
    source_code  whatever the source called it, kept so a mapping can be audited
    xmin ymin xmax ymax        pixel box, absent for image-level sources
    label_type   "bbox" | "image-class"
    severity     where the source records one, else empty

WHAT IS VERIFIED AND WHAT IS NOT. This matters more than usual, because three
of the five sources are not in the repository -- they are 4.7 GB and gitignored
-- so their readers cannot be run here.

  qoplama_tashkent   VERIFIED. Raw data is on disk and the reader was run
                     against it.
  rdd2022            MAPPING VERIFIED, WALK UNRUN. Every (source_code ->
                     astm_class) pair below was recovered from the committed
                     rdd2022.csv, so the translation is exactly the one that
                     produced it, including the typo'd D0w0 and the three
                     free-text "Block crack" rows. The directory walk follows
                     RDD2022's published layout and has not been executed.
  rdd2018_japan      WALK UNRUN. Same VOC reader, different layout.
  attain_tehran      NOT WRITTEN. Its on-disk layout is not documented
  svrdd_streetview   anywhere in this repository and neither dataset is here to
                     look at. Guessing at a directory structure produces code
                     that reads as though someone checked. Whoever has the data
                     should add the reader; `--check` will tell them whether it
                     reproduces the committed manifest.

`--check` regenerates without writing and diffs against what is committed. It
is how you find out that a raw directory has changed under you, which is not
hypothetical: see the note this run produced in docs/QOPLAMA_AUDIT.md.
"""
from __future__ import annotations

import argparse
import csv
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

DATA = Path(__file__).resolve().parent
MANIFESTS = DATA / "manifests"
RAW = DATA / "raw"

FIELDS = ["relpath", "filename", "astm_class", "source_code",
          "xmin", "ymin", "xmax", "ymax", "label_type", "severity"]

#: RDD damage code -> ASTM key. Recovered from the committed rdd2022.csv rather
#: than from the RDD papers, so it records what was actually done, including
#: the parts that were not tidy. D43 (crosswalk blur), D44 (white line blur)
#: and D50 (manhole) are real annotations that are not pavement distresses;
#: they become `marking_manhole` in build_yolo, which is why the model has a
#: name for the things most often mistaken for a patch.
RDD_TO_ASTM: dict[str, str] = {
    "D00": "longitudinal_transverse_cracking",
    "D01": "longitudinal_transverse_cracking",
    "D0w0": "longitudinal_transverse_cracking",   # a typo in the source XML
    "D10": "longitudinal_transverse_cracking",
    "D11": "longitudinal_transverse_cracking",
    "D20": "alligator_cracking",
    "D40": "potholes",
    "D43": "not_a_pci_distress",
    "D44": "not_a_pci_distress",
    "D50": "not_a_pci_distress",
    "Repair": "patching",
    "Block crack": "block_cracking",
}

#: QOPLAMA ships one folder per ASTM distress, named in English and Uzbek, and
#: the names are not clean: some carry a leading "+", one lost its closing
#: bracket. Matching on the normalised English half rather than the literal
#: folder name means a re-export with different decoration still reads.
QOPLAMA_TO_ASTM: dict[str, str] = {
    "alligator_cracking": "alligator_cracking",
    "block_cracking": "block_cracking",
    "bleeding": "bleeding",
    "bumps_and_sags": "bumps_and_sags",
    "corrugation": "corrugation",
    "edge_cracking": "edge_cracking",
    "longitudinal_transverse_cracking": "longitudinal_transverse_cracking",
    "patching": "patching",
    "polished_aggregate": "polished_aggregate",
    "potholes": "potholes",
    "rutting": "rutting",
    "weatheringraveling": "weathering_raveling",
    "weathering_raveling": "weathering_raveling",
}

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def normalise_folder(name: str) -> str:
    """The English distress name inside a QOPLAMA folder label.

    "+ Longitudinal &Transverse Cracking(Bo'ylama va kondalang yoriqlar)"
    becomes "longitudinal_transverse_cracking". The Uzbek half is in brackets
    and is dropped; an unclosed bracket, which one folder has, is why this
    splits on the opening one and never looks for its partner.
    """
    english = name.split("(")[0]
    english = english.strip().strip("+").strip()
    out = []
    for ch in english.lower():
        out.append(ch if ch.isalnum() else "_")
    return "_".join(part for part in "".join(out).split("_") if part)


# ------------------------------------------------------------------ readers

def read_qoplama(root: Path) -> list[dict]:
    """Folder-per-class, no boxes. One row per image."""
    rows: list[dict] = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        key = normalise_folder(folder.name)
        astm = QOPLAMA_TO_ASTM.get(key)
        if astm is None:
            print(f"  ! unmapped folder {folder.name!r} (as {key!r})", file=sys.stderr)
            continue
        for image in sorted(folder.rglob("*")):
            if image.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            rows.append({
                "relpath": image.relative_to(DATA).as_posix(),
                "filename": image.name,
                "astm_class": astm,
                "source_code": folder.name,
                "xmin": "", "ymin": "", "xmax": "", "ymax": "",
                "label_type": "image-class",
                "severity": "",
            })
    return rows


def read_voc(root: Path, image_dir: str, annotation_dir: str) -> list[dict]:
    """Pascal VOC XML, which is what both RDD releases ship.

    The walk is driven from the annotations rather than the images: an image
    with no XML has nothing to contribute, and an XML naming an image that is
    not there is a broken source worth hearing about.
    """
    rows: list[dict] = []
    missing = 0
    for xml in sorted(root.rglob(f"{annotation_dir}/*.xml")):
        images = xml.parent.parent / image_dir
        image = images / f"{xml.stem}.jpg"
        if not image.exists():
            missing += 1
            continue
        try:
            tree = ET.parse(xml)
        except ET.ParseError as exc:
            print(f"  ! {xml}: {exc}", file=sys.stderr)
            continue
        for obj in tree.getroot().findall("object"):
            code = (obj.findtext("name") or "").strip()
            box = obj.find("bndbox")
            if box is None:
                continue
            rows.append({
                "relpath": image.relative_to(DATA).as_posix(),
                "filename": image.name,
                "astm_class": RDD_TO_ASTM.get(code, "unmapped"),
                "source_code": code,
                "xmin": box.findtext("xmin", ""), "ymin": box.findtext("ymin", ""),
                "xmax": box.findtext("xmax", ""), "ymax": box.findtext("ymax", ""),
                "label_type": "bbox",
                "severity": "",
            })
    if missing:
        print(f"  ! {missing} annotations name an image that is not there",
              file=sys.stderr)
    return rows


SOURCES: dict[str, dict] = {
    "qoplama_tashkent": {
        "read": lambda: read_qoplama(RAW / "qoplama_tashkent"),
        "root": RAW / "qoplama_tashkent",
        "status": "verified against the data on disk",
    },
    "rdd2022": {
        "read": lambda: read_voc(RAW / "rdd2022", "images", "annotations/xmls"),
        "root": RAW / "rdd2022",
        "status": "mapping verified against the committed manifest; walk unrun",
    },
    "rdd2018_japan": {
        "read": lambda: read_voc(RAW / "rdd2018_japan", "JPEGImages", "Annotations"),
        "root": RAW / "rdd2018_japan",
        "status": "walk unrun; the raw data is not in this repository",
    },
}

#: Named so `--all` reports them rather than silently producing four manifests
#: where there should be five. See the module docstring.
NOT_WRITTEN = {
    "attain_tehran": "layout undocumented and the data is not here to look at",
    "svrdd_streetview": "layout undocumented and the data is not here to look at",
}


# ------------------------------------------------------------------- driving

def write(source: str, rows: list[dict]) -> Path:
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    path = MANIFESTS / f"{source}.csv"
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def summarise(rows: list[dict]) -> str:
    by_class: dict[str, int] = {}
    for row in rows:
        by_class[row["astm_class"]] = by_class.get(row["astm_class"], 0) + 1
    images = len({row["relpath"] for row in rows})
    parts = ", ".join(f"{k} {v}" for k, v in sorted(by_class.items(),
                                                    key=lambda kv: -kv[1]))
    return f"{len(rows)} instances over {images} images — {parts}"


def check(source: str, rows: list[dict]) -> bool:
    """Compare a freshly read source against what is committed.

    Reports on images rather than on rows, because a raw directory that has
    lost half its files is the failure this is for and it shows up as images
    that the manifest lists and the disk no longer has.
    """
    path = MANIFESTS / f"{source}.csv"
    if not path.exists():
        print(f"  no committed manifest to compare against")
        return False
    with path.open() as fh:
        committed = list(csv.DictReader(fh))

    was = {r["relpath"] for r in committed}
    now = {r["relpath"] for r in rows}
    gone, added = was - now, now - was
    print(f"  committed {len(committed)} rows over {len(was)} images")
    print(f"  on disk   {len(rows)} rows over {len(now)} images")
    if not gone and not added:
        print("  identical")
        return True
    if gone:
        print(f"  ! {len(gone)} images in the manifest are no longer on disk")
        for name in sorted(gone)[:3]:
            print(f"      {name}")
    if added:
        print(f"  + {len(added)} images on disk are not in the manifest")
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", choices=sorted(SOURCES),
                    help="build one; default is every source whose raw data is present")
    ap.add_argument("--check", action="store_true",
                    help="compare against the committed manifest, write nothing")
    args = ap.parse_args()

    wanted = [args.source] if args.source else sorted(SOURCES)
    built = 0
    for name in wanted:
        spec = SOURCES[name]
        print(f"\n{name}  ({spec['status']})")
        if not spec["root"].exists():
            print(f"  skipped: {spec['root'].relative_to(DATA)} is not here")
            continue
        rows = spec["read"]()
        if not rows:
            print("  no rows read")
            continue
        print(f"  {summarise(rows)}")
        if args.check:
            check(name, rows)
        else:
            print(f"  written to {write(name, rows).relative_to(DATA)}")
            built += 1

    if not args.source:
        for name, why in sorted(NOT_WRITTEN.items()):
            print(f"\n{name}\n  no reader: {why}")
    if not args.check:
        print(f"\n{built} manifest(s) written, "
              f"{len(NOT_WRITTEN)} source(s) still without a reader")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
