import unittest
from pathlib import Path
from pcb_space import read_json
from review import review, render

BASE = Path(__file__).resolve().parents[1]/"examples"


class Selection(unittest.TestCase):
    def setUp(self):
        self.cfg = read_json(BASE/"select.json")
        self.data = read_json(BASE/"notch.json")

    def test_classification(self):
        rows = review(self.data, self.cfg)[0][3]
        self.assertEqual([r[2] for r in rows], ["同封装候选","改焊盘","调整接线","待核实","排除"])
        self.assertEqual(rows[1][5], 16)

    def test_limit(self):
        self.cfg["selection"]["limit_mm"] = 0.75
        rows = review(self.data, self.cfg)[0][3]
        self.assertEqual(rows[0][1], "M3")
        self.assertEqual(sum(r[2]=="排除" for r in rows), 3)

    def test_evidence(self):
        self.cfg["selection"]["catalog"]["M1"].pop("source")
        self.assertIn("缺少规格来源", render(review(self.data, self.cfg)))

class Layout(unittest.TestCase):
    def setUp(self):
        self.cfg = read_json(BASE/"layout.json")
        self.data = read_json(BASE/"notch.json")

    def test_clearance(self):
        original, options = review(self.data, self.cfg)
        self.assertIn(["C1","U1","冲突"], original[3])
        self.assertTrue(any("H1" in r[0] for r in original[3]))
        self.assertEqual(len(options[3]), 3)

    def test_locked(self):
        self.data["components"][1]["locked"] = True
        with self.assertRaises(ValueError):
            review(self.data, self.cfg)

    def test_infeasible(self):
        self.cfg["layout"]["radius_mm"] = .25
        self.assertFalse(review(self.data, self.cfg)[1][3])

    def test_attached(self):
        self.cfg["layout"]["zones"] = [{"name":"开盖","owner":"C1","box":[5,4,7,6]}]
        self.assertIn(["开盖","U1","冲突"], review(self.data, self.cfg)[0][3])
