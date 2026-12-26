import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.parts.lcsc import requests, select, verify, check_sources, empty_project

HIT = dict(code="C8734",mpn="STM32F103C8T6",uuid="d",libraryUuid="l",
           symbol="s",footprint="f",prefix="U?")


class LibraryTests(unittest.TestCase):
    def test_bom(self):
        bom = Path(__file__).resolve().parents[1]/"hardware/DF-Pill/bom.csv"
        rows = requests([],bom)
        self.assertEqual(len(rows),10)
        self.assertEqual(len({r["code"] for r in rows}),6)
        self.assertEqual(rows[0]["ref"],"U2")

    def test_refs(self):
        items=select(requests(["c8734","C8734"]),[HIT])
        self.assertEqual([r["ref"] for r in items],["U1","U2"])

    def test_codes(self):
        for bad in ["8734","C0","STM32","C123;"]:
            with self.assertRaises(ValueError):
                requests([bad])

    def test_ambiguous_or_incomplete(self):
        for hits in [[],[HIT,HIT],[dict(HIT,symbol="")],[dict(HIT,footprint="")]]:
            with self.assertRaises(ValueError):
                select(requests(["C8734"]),hits)

    def test_conflicting_mpn(self):
        items=requests(["C8734"])
        items[0]["mpn"]="wrong"
        with self.assertRaises(ValueError):
            select(items,[HIT])

    def test_missing_pins(self):
        items=select(requests(["C8734"]),[HIT])
        with self.assertRaises(ValueError):
            verify(items,[dict(items[0],pins=[])])

    def test_untouched(self):
        with TemporaryDirectory() as d:
            folder=Path(d)/"Parts"
            empty_project(folder)
            with self.assertRaises(FileExistsError):
                empty_project(folder)
            with self.assertRaises(ValueError):
                check_sources(folder, [dict(HIT,ref="U1")])
