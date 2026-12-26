import csv
import unittest
from pathlib import Path

from src.pcb.place import PLACEMENT, audit, df_pill_pins, mil, validate_pins


class PlacementTest(unittest.TestCase):
    def setUp(self):
        self.nets = {}
        for key, net in df_pill_pins().items():
            r, n = key.split(".")
            self.nets.setdefault(r, {})[n] = net or ""
        self.parts = []
        with (Path(__file__).resolve().parents[1]/"hardware/DF-Pill/bom-headers.csv").open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                ref = row["Ref"]
                x,y,rotation = PLACEMENT[ref]
                self.parts.append(dict(designator=ref, x=mil(x), y=-mil(y), rotation=rotation,
                    supplierId=row["LCSC"],model3D={"uuid":"test"},
                    pads=[dict(padNumber=n, net=v) for n,v in self.nets[ref].items()]))
        self.outline = [{"layer":11,"polygon":{"polygon":["R",0,0,mil(25),mil(40),0,0]}}]

    def test_expected_disconnects(self):
        validate_pins(self.nets)
        drc = [{"name":"Connection Error","list":[{"list":[{}]*71}]}]
        self.assertEqual(audit((self.parts,drc,self.outline),self.nets),71)

    def test_reject_mirrored_header(self):
        next(c for c in self.parts if c["designator"]=="J1")["rotation"] = 90
        with self.assertRaises(ValueError):
            audit((self.parts,[],self.outline),self.nets)

    def test_reject_netlist_error(self):
        with self.assertRaises(ValueError):
            audit((self.parts,[{"name":"Netlist Error"}],self.outline),self.nets)

    def test_reject_swapped_uart(self):
        self.nets["J4"]["1"], self.nets["J4"]["2"] = self.nets["J4"]["2"], self.nets["J4"]["1"]
        with self.assertRaises(ValueError):
            validate_pins(self.nets)
        with self.assertRaises(ValueError):
            audit((self.parts,[],self.outline),self.nets)
