import base64
import io
import json
import math
from itertools import combinations
import zipfile
from unittest.mock import patch
from xml.etree import ElementTree as ET
import tempfile
import unittest
from pathlib import Path

from src.space.enclosure import (check_enclosure, export_shell_stl, load_obj, main,
                                 render_svg, shell_boxes, verify_shell_clearance)


class EnclosureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.obj = self.root / "board.obj"
        lines = ["o BOARD", "v 0 0 0", "v 25 0 0", "v 25 -40 0", "v 0 -40 0"]
        lines.append("f 1 2 3 4")
        groups = {"J1": (-.45, 1.55, 3, 23), "J3": (-.45, 1.55, 29, 35),
                  "J4": (24.45, 25.45, 5, 11), "J2": (24.45, 25.45, 17, 35)}
        for ref, (lo, hi, ylo, yhi) in groups.items():
            lines += [f"o {ref}", f"v {lo} {-ylo} 2", f"v {hi} {-ylo} 2",
                      f"v {lo} {-yhi} 2", f"v {hi} {-yhi} 2",
                      f"v {lo-4 if ref in ('J1','J3') else hi+4.45} {-ylo} -2",
                      f"v {lo-4.45 if ref in ('J1','J3') else hi+4.45} {-yhi} -2",
                      "f -6 -5 -3 -4", "f -2 -1 -6"]
        self.obj.write_text("\n".join(lines), encoding="utf-8")
        self.spec = Path(__file__).resolve().parents[1] / "hardware/DF-Pill/enclosure.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_obj_check_and_preview(self):
        report = check_enclosure(self.obj, self.spec)
        self.assertTrue(report["pass"])
        self.assertEqual(report["heightMm"]["bareTrimmedHeight"], 3.6)
        self.assertAlmostEqual(min(report["checks"][1]["value"].values()), .55)
        svg = self.root / "preview.svg"
        render_svg(report, svg)
        self.assertIn("内腔高度 5.00 mm", svg.read_text())

    def test_zip_and_failures(self):
        archive = self.root / "model.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.write(self.obj, "nested/model.obj")
        self.assertEqual(load_obj(archive)["vertexCount"], load_obj(self.obj)["vertexCount"])
        self.assertFalse(check_enclosure(self.obj, self.spec, untrimmed=True)["pass"])
        narrow = json.loads(self.spec.read_text())
        narrow["cavity"]["width"] = 25.5
        spec = self.root / "narrow.json"
        spec.write_text(json.dumps(narrow))
        self.assertFalse(check_enclosure(self.obj, spec)["pass"])


    def routed(self):
        lines = ["g default"]

        def box(material, x, right, y, end, z, top):
            lines.append("usemtl " + material)
            for level in (z, top):
                for a, b in ((x, y), (right, y), (right, end), (x, end)):
                    lines.append(f"v {a} {-b} {level}")
            lines.extend(["f -8 -7 -6 -5", "f -4 -3 -2 -1", "f -8 -7 -3 -4"])

        box("a", 0, 25, 0, 40, -1.15, -.05)
        box("b", 0, 25, 2.6, 35.9, -.05, 0)
        for i, x in enumerate((5, 6, 18, 19, 9)):
            box(str(i), x, x+1, 17, 22, 0, 1.6)
        for left, lo, hi, dz in [(True, 3, 23, 0), (True, 29, 35, -.2),
                                 (False, 5, 11, -.2), (False, 17, 35, 0)]:
            x = -.45 if left else 23.45
            box("m1", x, x+2, lo, hi, dz, dz+2)
            box("m2", -4.45 if left else 24, 1 if left else 29.45,
                lo+.5, hi-.5, dz-2.8, dz+1.25)
        box("m3", 24, 25, 34, 34.075, 2, 2.075)
        self.obj.write_text("\n".join(lines))

    def test_routed(self):
        self.routed()
        report = check_enclosure(self.obj, self.spec)
        self.assertTrue(report["pass"], report["checks"])
        e, h = report["enclosureMm"], report["heightMm"]
        self.assertEqual(e["bareBoardPinWidth"], 33.9)
        self.assertEqual(e["matingCableWidthReference"], 45.9)
        self.assertEqual([h[k] for k in ("topMax", "bareTrimmedHeight", "cavityUsedTrimmed",
                                         "topClearance", "untrimmedTailBelowPcb")],
                         [2, 3.6, 3.8, 1.2, 1.7])
        for ref, ys in dict(J1=[3, 23], J2=[17, 35], J3=[29, 35], J4=[5, 11]).items():
            header = report["headers"][ref]
            self.assertEqual(header["yRange"], ys)
            self.assertAlmostEqual(header["plasticHeight"], 2)
            self.assertAlmostEqual(header["tailBelowPlastic"], 2.8)
        svg = self.root / "model.svg"
        render_svg(report, svg)
        root = ET.parse(svg).getroot()
        _, _, width, height = map(float, root.get("viewBox").split())
        for node in root.iter():
            for axis, size, limit in (("x", "width", width), ("y", "height", height)):
                for suffix in ("", "1", "2"):
                    start = float(node.get(axis+suffix, 0))
                    self.assertGreaterEqual(start, 0)
                    self.assertLessEqual(start + float(node.get(size, 0)), limit)

    def test_shared_material_and_custom_dimensions(self):
        self.routed()
        self.obj.write_text(self.obj.read_text().replace("usemtl m3", "usemtl m1"))
        spec = json.loads(self.spec.read_text())
        spec["wallThickness"] = 2
        spec["matingPlug"]["plugDepth"] = 7
        path = self.root / "custom.json"
        path.write_text(json.dumps(spec))
        report = check_enclosure(self.obj, path)
        self.assertEqual(report["heightMm"]["topMax"], 2)
        e = report["enclosureMm"]
        self.assertEqual([e["outerWidth"], e["outerLength"], e["outerHeight"]], [31, 46, 9])
        self.assertEqual(e["matingCableWidthReference"], 47.9)

    def test_shared_resistor_lettering(self):
        self.routed()
        lines = self.obj.read_text().split("usemtl m3")[0]
        self.obj.write_text(lines + """usemtl mtl9
v 5 -19 0.44
v 8 -22 0.44
v 6 -21 0.44
f -3 -2 -1
v 24 -17 0.75
v 25 -17.005 2.075
v 24 -17 2.075
f -3 -2 -1
""")
        report = check_enclosure(self.obj, self.spec)
        h = report["heightMm"]
        self.assertEqual([h[k] for k in ("topMax", "bareTrimmedHeight", "cavityUsedTrimmed",
                                         "topClearance")], [2, 3.6, 3.8, 1.2])
        path = self.root / "fit.svg"
        render_svg(report, path)
        self.assertIn("顶部净空 1.20 mm", path.read_text())
        self.assertIn("裸板总高 3.60 mm", path.read_text())

    def test_solids_and_windows(self):
        self.routed()
        spec = json.loads(self.spec.read_text())
        boxes = shell_boxes(spec)
        headers = check_enclosure(self.obj, self.spec)["headers"]
        self.assertTrue(verify_shell_clearance(boxes, headers, spec))
        stands = [b for name, b in boxes if name.startswith("standoff")]
        self.assertEqual(len(stands), 4)
        for b in stands:
            self.assertAlmostEqual(b[5]-b[2], .7)
        for (_, a), (_, b) in combinations(boxes, 2):
            self.assertTrue(any(min(a[i+3], b[i+3]) <= max(a[i], b[i]) for i in range(3)))
        for w in spec["windows"]:
            x = -2 if w["side"] == "left" else 27
            y = 1 - (w["yMin"]+w["yMax"])/2
            for dy, z, solid in [(0, -.21, True), (0, -.19, False), (0, 2.29, False),
                                 (0, 2.31, True), ((w["yMax"]-w["yMin"])/2+.01, 1, True)]:
                self.assertEqual(any(a < x < d and b < y+dy < e and c < z < f
                                     for _, (a,b,c,d,e,f) in boxes), solid)

    def test_stl(self):
        self.routed()
        for lid, height in [(True, 8), (False, 6.5)]:
            path = self.root / f"{lid}.stl"
            args = ["--obj", str(self.obj), "--enclosure", str(self.spec), "--shell-stl", str(path)]
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                main(args + ([] if lid else ["--open-top"]))
            stats = json.loads(out.getvalue())["shellStl"]
            self.assertEqual(stats["outerMm"], [30, 45, height])
            self.assertEqual(stats["includeLid"], lid)
            text = path.read_text("ascii")
            self.assertTrue(text.startswith("solid DF-Pill-Header-SlimShell-v1"))
            vertices = []
            for line in text.splitlines():
                fields = line.split()
                if fields[0] == "facet":
                    normal = list(map(float, fields[2:]))
                    self.assertEqual(math.hypot(*normal), 1)
                elif fields[0] == "vertex":
                    vertices.append(list(map(float, fields[1:])))
                    if len(vertices) % 3 == 0:
                        a, b, c = vertices[-3:]
                        u, v = [[q[i]-a[i] for i in range(3)] for q in (b, c)]
                        cross = [u[i-2]*v[i-1]-u[i-1]*v[i-2] for i in range(3)]
                        self.assertGreater(sum(x*y for x, y in zip(normal, cross)), 0)
            self.assertEqual(len(vertices), stats["triangles"]*3)
            self.assertEqual(stats["triangles"], stats["boxCount"]*12)
            self.assertEqual([(min(v), max(v)) for v in zip(*vertices)],
                             [(-2.5, 27.5), (-42.5, 2.5), (-3.3, 4.7 if lid else 3.2)])
            with self.assertRaisesRegex(ValueError, "已存在"):
                export_shell_stl(self.spec, path)
            self.assertEqual(path.read_text(), text)

    def test_interference(self):
        self.routed()
        path = self.root / "shell.json"
        for check in ("bottomTailClearance", "pcbInCavity", "windowAlignment", "topClearance"):
            with self.subTest(check=check):
                spec = json.loads(self.spec.read_text())
                if check == "pcbInCavity":
                    spec["cavity"]["width"] = 25.5
                elif check == "windowAlignment":
                    spec["windows"][0]["yMin"] += 2
                elif check == "topClearance":
                    spec["cavity"]["height"] = 4
                path.write_text(json.dumps(spec))
                result = check_enclosure(self.obj, path, untrimmed=check == "bottomTailClearance")
                self.assertFalse(result["pass"])
                failed = [c["name"] for c in result["checks"] if not c["pass"]]
                self.assertIn(check, failed)
                if check in ("pcbInCavity", "windowAlignment"):
                    self.assertIn("shellSolidClearance", failed)

    @patch("src.parts.lcsc.Editor")
    def test_online(self, editor):
        self.routed()
        source = self.root / "src"
        source.mkdir()
        project = source / "board.eprj3"
        project.write_text('{"profile":{"pcbs":{"pcb":{}}}}')
        args = ["--source", str(source), "--eda", "test-eda", "--enclosure", str(self.spec)]
        for extra in ([], ["--out", str(source / "out")], ["--out", str(self.root)]):
            with self.assertRaisesRegex(ValueError, "--out"):
                main(args + extra)
        editor.assert_not_called()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.write(self.obj, "board.obj")
        client = editor.return_value
        payload = buf.getvalue()
        client.run.side_effect = [True, ["model"]*14, len(payload),
                                  base64.b64encode(payload).decode(), None]
        out = self.root / "out"
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            main(args + ["--out", str(out)])
        self.assertEqual(json.loads(stdout.getvalue())["components"], 14)
        self.assertEqual((out / "STM32-Routed-obj.zip").read_bytes(), payload)
        editor.assert_called_once_with("test-eda")
        client.open.assert_called_once_with(project)
        self.assertIn("getState_Model3D", client.run.call_args_list[1].args[0])
        self.assertEqual(client.run.call_args_list[2].kwargs["params"][-2:], ["Parts", False])
        client.close.assert_called_once()
        client.run.side_effect = [True, ["model"]*13 + [""]]
        with self.assertRaisesRegex(ValueError, "3D"):
            main(args + ["--out", str(self.root / "missing")])
        self.assertEqual(client.close.call_count, 2)


if __name__ == "__main__":
    unittest.main()
