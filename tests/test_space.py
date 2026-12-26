import unittest
from pathlib import Path

from src.space.pcb_space import analyze, placements, read_json, MIL
from src.views.space_report import render

BASE = Path(__file__).resolve().parents[1] / "tests"/"fixtures"


class SpaceTests(unittest.TestCase):
    def setUp(self):
        self.d = read_json(BASE / "notch.json")
        self.rows = placements(BASE / "notch.csv")

    def test_notch_crossed_without_outside_corners(self):
        r = analyze(self.d, self.rows)
        self.assertEqual(r["outside"], 1)
        self.assertAlmostEqual(r["area"], 450000 * MIL**2)
        self.assertAlmostEqual(r["parts"][2]["outside"], 10000 * MIL**2)
        self.assertEqual(r["parts"][2]["footprint"], "FPC-DEMO")

    def test_overlap_union_and_opposite_faces(self):
        r = analyze(self.d)
        self.assertEqual(r["pairs"], 1)
        self.assertAlmostEqual(r["parts"][0]["overlaps"]["C1"], 800 * MIL**2)
        self.assertAlmostEqual(r["coverage"]["T"], (40000+3200-800)/450000)
        self.assertAlmostEqual(r["coverage"]["B"], (30000-10000+7200)/450000)
        self.assertEqual(r["parts"][0]["footprint"], "未知")

    def test_touch(self):
        self.d["components"][1]["bbox"]["minX"] = 350
        self.assertEqual(analyze(self.d)["pairs"], 0)

    def test_mismatched_table(self):
        for key, bad in (("Ref X", "123mm"), ("Ref Y", "220mil"),
                         ("Layer", "B"), ("Rotation", "90")):
            rows = placements(BASE / "notch.csv")
            rows["U1"][key] = bad
            with self.assertRaises(ValueError):
                analyze(self.d, rows)

    def test_invalid_contour(self):
        self.d["outline"]["points"] = [[0,0],[10,10],[0,10],[10,0]]
        with self.assertRaises(ValueError):
            analyze(self.d)

    def test_incomplete_capture(self):
        self.d["components"][0]["availability"] = {"bbox":"unknown"}
        with self.assertRaises(ValueError):
            analyze(self.d)

    def test_missing_side(self):
        self.d["components"] = self.d["components"][:1]
        r = analyze(self.d)
        self.assertEqual(r["coverage"]["B"], 0)
        self.assertEqual(r["pairs"] + r["outside"], 0)

    def test_duplicate(self):
        self.d["components"].append(self.d["components"][0])
        with self.assertRaises(ValueError):
            analyze(self.d)

    def test_safe_html(self):
        self.d["components"][0]["designator"] = "<script>x</script>"
        html = render(analyze(self.d))
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual(html.count("<svg "), 2)
        for i in range(4):
            self.assertIn(f'href="#p{i}"', html)
            self.assertIn(f'id="p{i}"', html)
