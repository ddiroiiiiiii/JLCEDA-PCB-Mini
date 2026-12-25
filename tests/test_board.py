import json
import unittest
from pathlib import Path
from verify_board import verify

BASE = Path(__file__).resolve().parents[1]/"hardware"/"DF-Pill"


class CompactBoard(unittest.TestCase):
    def test_pin_map(self):
        pins, gap, edge = verify(BASE/"mini.kicad_pcb")
        original = json.loads((BASE/"baseline.json").read_text())[3]
        ports = {
            "J1": "+3V3 GND NRST BOOT0 PB7 PB6 PA14 PA13 GND +3V3",
            "J2": "GND PA3 PA4 PA5 PA6 PA7 PB0 PB1 +3V3",
            "J3": "PA0 PA1 PA2",
            "J4": "PA10 PA9 GND",
        }
        for ref, nets in ports.items():
            for i, net in enumerate(nets.split(),1):
                self.assertEqual(pins[f"{ref}.{i}"], net)
                if net.startswith("P"):
                    cpu = next(p for p in original[net] if p.startswith("U2."))
                    self.assertEqual(pins[cpu],net)
        self.assertGreaterEqual(gap,.1999)
        self.assertGreaterEqual(edge,.5999)
        for i in (1,9,24,36,48):
            self.assertEqual(pins[f"U2.{i}"],"+3V3")
        for i in (8,23,35,47):
            self.assertEqual(pins[f"U2.{i}"],"GND")
