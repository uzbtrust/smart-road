"""The manifest builder: does it read the folder names it will actually meet,
and does its RDD mapping still agree with the manifest already committed.

Neither question is about clever code. They are about a source whose folder
names are decorated by hand and a translation table recovered from a file
rather than from a paper -- both of which drift silently and are only caught
by being asserted.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from smartroad.pci.astm import ASPHALT_DISTRESSES

import importlib.util

_spec = importlib.util.spec_from_file_location(
    "build_manifests", Path(__file__).resolve().parents[1] / "DATA" / "build_manifests.py")
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)

MANIFEST = Path(__file__).resolve().parents[1] / "DATA" / "manifests" / "rdd2022.csv"


# --------------------------------------------------------- folder normalising

@pytest.mark.parametrize("folder,expected", [
    ("+ Alligator Cracking(to'rsimon yoriqlar)+", "alligator_cracking"),
    ("+ Block Cracking(bloksimon yoriqlar", "block_cracking"),
    ("+ Longitudinal &Transverse Cracking(Bo'ylama va kondalang yoriqlar)",
     "longitudinal_transverse_cracking"),
    ("+ WeatheringRaveling (tishlashish k)", "weatheringraveling"),
    ("Bleeding(bitumni ajralib qolishi)", "bleeding"),
    ("Polished Aggregate(toshlarning chiqib qolishi)", "polished_aggregate"),
    ("Rutting(g'ildirak izi)", "rutting"),
])
def test_it_reads_through_the_decoration_on_a_folder_name(folder, expected):
    assert bm.normalise_folder(folder) == expected


def test_an_unclosed_bracket_does_not_swallow_the_name():
    """One folder lost its closing bracket in whatever export produced it.
    Splitting on the opening one and never looking for its partner is why."""
    assert bm.normalise_folder("+ Block Cracking(bloksimon yoriqlar") == \
        bm.normalise_folder("Block Cracking(bloksimon yoriqlar)")


def test_every_folder_the_dataset_ships_has_a_mapping():
    """The twelve folder names observed on disk, spelled as they are spelled.
    A re-export that renames one fails here rather than silently dropping a
    distress from the coverage report."""
    observed = [
        "+ Alligator Cracking(to'rsimon yoriqlar)+",
        "+ Block Cracking(bloksimon yoriqlar",
        "+ Bumps and Sags(bo'rtma va chokmalar)",
        "+ Edge Cracking(chetki yoriqlar)",
        "+ Longitudinal &Transverse Cracking(Bo'ylama va kondalang yoriqlar)",
        "+ Patching(yamoq)",
        "+ WeatheringRaveling (tishlashish k)",
        "Bleeding(bitumni ajralib qolishi)",
        "Corrugation(To'lqinsimon g'adir-budurlik)",
        "Polished Aggregate(toshlarning chiqib qolishi)",
        "Potholes(chuqurchalar)",
        "Rutting(g'ildirak izi)",
    ]
    for folder in observed:
        key = bm.normalise_folder(folder)
        assert key in bm.QOPLAMA_TO_ASTM, f"{folder!r} normalises to {key!r}"


def test_every_mapped_class_is_a_distress_astm_knows():
    known = set(ASPHALT_DISTRESSES) | {"weathering_raveling", "patching",
                                       "not_a_pci_distress"}
    for astm in set(bm.QOPLAMA_TO_ASTM.values()) | set(bm.RDD_TO_ASTM.values()):
        assert astm in known, f"{astm!r} is not a distress this project grades"


# ------------------------------------------------------------- the RDD table

@pytest.mark.skipif(not MANIFEST.exists(), reason="rdd2022.csv not present")
def test_the_rdd_table_still_agrees_with_the_manifest_it_came_from():
    """Recovered from the committed manifest rather than from the RDD papers,
    so it records what was actually done. If the manifest is ever rebuilt and
    this table was not the one used, the two disagree here."""
    with MANIFEST.open() as fh:
        pairs = {(row["rdd_code"], row["astm_class"]) for row in csv.DictReader(fh)}
    for code, astm in sorted(pairs):
        assert bm.RDD_TO_ASTM.get(code) == astm, \
            f"{code!r} maps to {bm.RDD_TO_ASTM.get(code)!r}, manifest says {astm!r}"


@pytest.mark.skipif(not MANIFEST.exists(), reason="rdd2022.csv not present")
def test_the_table_carries_nothing_the_manifest_never_used():
    with MANIFEST.open() as fh:
        used = {row["rdd_code"] for row in csv.DictReader(fh)}
    assert set(bm.RDD_TO_ASTM) == used


def test_the_typo_in_the_source_xml_is_carried_deliberately():
    """One RDD annotation says D0w0. It is a typo for D00 and it is mapped
    rather than dropped, because dropping it loses a real box."""
    assert bm.RDD_TO_ASTM["D0w0"] == bm.RDD_TO_ASTM["D00"]


# ---------------------------------------------------------------- the shape

def test_sources_without_a_reader_are_named_not_omitted():
    """Four manifests where there should be five is a thing to notice."""
    assert set(bm.NOT_WRITTEN) == {"attain_tehran", "svrdd_streetview"}
    assert all(why for why in bm.NOT_WRITTEN.values())


def test_every_reader_declares_whether_it_has_been_run():
    for name, spec in bm.SOURCES.items():
        assert spec["status"], f"{name} does not say whether it was verified"


def test_the_column_order_is_the_one_the_readers_write():
    rows = bm.read_qoplama(bm.RAW / "qoplama_tashkent") if (
        bm.RAW / "qoplama_tashkent").exists() else []
    for row in rows[:5]:
        assert list(row) == bm.FIELDS
