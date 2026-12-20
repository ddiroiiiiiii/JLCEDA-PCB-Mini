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
