import json
import unittest
from pathlib import Path

from pcb_mini import check


class Checks(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "examples/demo.json"
        self.data = json.loads(path.read_text(encoding="utf-8-sig"))

    def test_baseline(self):
        self.assertEqual(check(self.data), [])

    def test_shrink(self):
        self.assertEqual(check(self.data, [18, 18], 2.5),
                         ["J1 超出右板边 1 mm", "J1 超高 0.3 mm"])

    def test_touch(self):
        self.assertEqual(check(self.data, [19, 16], 2.8), [])

    def test_unknown(self):
        del self.data["parts"][0]["height_mm"]
        self.assertEqual(check(self.data), ["U1 高度未知，需补充"])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            check(self.data, [float("nan"), 20])
