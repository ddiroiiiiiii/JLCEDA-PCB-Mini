import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.views.signoff import HARDWARE, build_report, render_html
from tests import test_enclosure, test_manufacture


class SignoffTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "report.html"

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, "pcb_mini.py", "report", "--out", self.path, *args],
                                cwd=HARDWARE.parents[1], text=True, capture_output=True)
        if not success:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("已存在", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["bytes"], self.path.stat().st_size)
        return summary, self.path.read_text(encoding="utf-8")

    def test_public(self):
        summary, html = self.cli()
        self.assertFalse(summary["has3d"] or summary["hasMfg"])
        for item in ["default-src 'none'; style-src 'unsafe-inline'; img-src data:",
                     "51.3%", "14 位号", "91 引脚", "21 网络", "20 未接脚",
                     "185 走线", "21 过孔", "9 料号", "14 颗", "C19702", "-55.7%", "4.43 µF",
                     "3.60 mm", "-1.00 mm", "30 × 45 × 8 mm", "27 × 42 × 5 mm",
                     "SWD", "data:image/svg+xml;base64,", *summary["sections"]]:
            self.assertIn(item, html)
        self.assertNotRegex(html, r'(?i)<script|(?:src|href)="https?:')
        if (HARDWARE / "preview-3d-iso.png").exists():
            self.assertIn("data:image/png;base64,", html)

    def test_escape(self):
        data = build_report()
        self.assertEqual(len(data["bom"]), 9)
        data["bom"][0]["MPN"] = '<script>alert("BOM")</script>'
        html = render_html(data)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(&quot;BOM&quot;)&lt;/script&gt;", html)

    def test_live_inputs(self):
        board = test_enclosure.EnclosureTest()
        package = test_manufacture.ManufactureTest()
        for fixture in (board, package):
            fixture.setUp()
            self.addCleanup(fixture.tearDown)
            fixture.routed()
        summary, html = self.cli("--obj", board.obj, "--mfg", package.root, "--enclosure", board.spec)
        self.assertTrue(summary["has3d"] and summary["hasMfg"])
        for item in ["shellSolidClearance", "windowAlignment", "1.20 mm", "9 层", "46 孔",
                     "CPL", "STEP", "本次 OBJ"]:
            self.assertIn(item, html)
        image = html.split('alt="外壳干涉剖面 · 本次 OBJ" src="')[1].split('"')[0]
        self.assertIn("裸板总高 3.60 mm", base64.b64decode(image.split(",")[1]).decode())

    def test_overwrite(self):
        self.path.write_text("keep")
        self.cli(success=False)
        self.assertEqual(self.path.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
