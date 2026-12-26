import unittest
from pathlib import Path
from src.space.pcb_space import read_json
from src.views.review import review, render

BASE = Path(__file__).resolve().parents[1]/"tests"/"fixtures"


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

class Network(unittest.TestCase):
    def setUp(self):
        self.cfg = read_json(BASE/"nets.json")
        self.data = read_json(BASE/"traces.json")

    def test_reversal(self):
        pins, tracks, pair = review(self.data, self.cfg)
        self.assertEqual([r[-1] for r in pins[3]], ["一致","错配","错配","一致","待核实"])
        self.assertIn("缺口", tracks[3][0][-2])
        self.assertEqual(tracks[3][1][-3], "H1")
        self.assertEqual(pair[3][0][2:], [.508,.25,"超限"])

    def test_ambiguous(self):
        self.data["components"][0]["pads"][0]["netAmbiguous"] = True
        self.assertEqual(review(self.data, self.cfg)[0][3][0][-1],"待核实")

    def test_missing(self):
        del self.data["copper"]
        self.assertEqual(review(self.data, self.cfg)[2][3][0][-1],"待复核")

    def test_arc(self):
        self.data["copper"]["arcs"] = [{"net":"DP"}]
        self.assertIsNone(review(self.data, self.cfg)[2][3][0][2])

    def test_missing_pin(self):
        self.cfg["fpc"]["expected"]["6"] = "RESET"
        self.assertEqual(review(self.data, self.cfg)[0][3][-1][-1],"缺脚")

class Reproduction(unittest.TestCase):
    def test_variants(self):
        def scenarios():
            notch = read_json(BASE/"notch.json")
            traces = read_json(BASE/"traces.json")
            spec = read_json(BASE/"select.json")
            yield "01-selection", review(notch,spec)
            spec["selection"]["limit_mm"] = .75
            yield "02-height", review(notch,spec)
            plan = read_json(BASE/"layout.json")
            yield "03-layout", review(notch,plan)
            plan["layout"]["radius_mm"] = .25
            yield "04-radius", review(notch,plan)
            nets = read_json(BASE/"nets.json")
            yield "05-signals", review(traces,nets)
            nets["fpc"]["expected"].update({"2":"SCL","3":"SDA"})
            yield "06-pinmap", review(traces,nets)
        a,b,c,d,e,f = [sections for name,sections in scenarios()]
        self.assertEqual(a[0][3][0][1], "M1")
        self.assertEqual(b[0][3][0][1], "M3")
        self.assertEqual(c[1][3][0][1:3], [.75,-1.25])
        self.assertFalse(d[1][3])
        self.assertEqual(sum(p[-1]=="错配" for p in e[0][3]), 2)
        self.assertFalse(any(p[-1]=="错配" for p in f[0][3]))
        self.assertEqual(e[2], f[2])
