import base64
import csv
import json
import shutil
import uuid
from unittest.mock import patch
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.pcb.manufacture import CHUNK, MODEL_LAYERS, audit, export_package


def _test_root(case):
    # Inherit the parent ACL on Windows. Python 3.13's mode 0700 can
    # exclude the restricted process token from its own temporary folder.
    root = Path(tempfile.gettempdir()) / ("mfg-" + uuid.uuid4().hex)
    root.mkdir()
    case.addCleanup(shutil.rmtree, root)
    return root


class ManufactureTest(unittest.TestCase):
    def setUp(self):
        self.root = _test_root(self)
        bom = Path(__file__).resolve().parents[1] / "hardware/DF-Pill/bom-headers.csv"
        with bom.open(encoding="utf-8-sig") as stream:
            self.refs = list(csv.DictReader(stream))
        layers = ["GTL", "GBL", "GTS", "GBS", "GTO", "GBO", "GTP", "GKO", "DRL"]
        with zipfile.ZipFile(self.root / "STM32-Routed_Gerber.zip", "w") as z:
            for layer in layers:
                if layer == "GKO":
                    content = "X0Y0\nX25Y0\nX25Y40\nX0Y40\n"
                elif layer == "DRL":
                    content = "M48\nT1C0.3\nT2C0.8\nT3C0.9144\nT4C1.0\n%\n"
                    content += "T1\n" + "X1Y1\n" * 21 + "T2\n" + "X1Y1\n" * 9
                    content += "T3\n" + "X1Y1\n" * 6 + "T4\n" + "X1Y1\n" * 10 + "M30\n"
                else:
                    content = "X0Y0*\n"
                z.writestr("board." + layer, content)
        with (self.root / "STM32-Routed_BOM.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Ref", "MPN", "LCSC", "Qty"])
            for row in self.refs:
                writer.writerow([row["Ref"], row["MPN"], row["LCSC"], row["Qty"]])
        with (self.root / "STM32-Routed_CPL.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Ref", "Layer", "SMD"])
            for row in self.refs:
                writer.writerow([row["Ref"], "T", "Yes" if row["Ref"] not in {"J1", "J2", "J3", "J4"} else "No"])
        products = "\n".join("PRODUCT('" + r["Ref"] + "~part', '', '')" for r in self.refs)
        (self.root / "STM32-Routed.step").write_text("ISO-10303-21;\n" + products + "\nEND-ISO-10303-21;\n")

    def test_audit(self):
        result = audit(self.root)
        self.assertTrue(result["pass"])
        self.assertEqual(result["components"], 14)

    def routed(self):
        self.archive = self.root / "STM32-Routed_Gerber.zip"
        with zipfile.ZipFile(self.archive) as z:
            self.files = {name: z.read(name).decode() for name in z.namelist()}
        self.files["board.GKO"] = "%FSLAX45Y45*%X0Y0D02*X2500000Y0D01*X25.0Y4000000D01*"
        self.main = "Drill_PTH_Through.DRL"
        self.files[self.main] = self.files.pop("board.DRL")
        self.files["Drill_PTH_Through_Via.DRL"] = "T1C0.3\nT1\n" + "X1Y1\n"*21
        self.write_zip(self.files)
        self.bom = self.root / "STM32-Routed_BOM.csv"
        self.cpl = self.root / "STM32-Routed_CPL.csv"
        self.step = self.root / "STM32-Routed.step"
        groups = {}
        for row in self.refs:
            groups.setdefault((row["MPN"], row["LCSC"]), []).append(row["Ref"])
        with self.bom.open("w", encoding="utf-16-le", newline="") as stream:
            writer = csv.writer(stream, dialect="excel-tab")
            writer.writerow(["Designator", "Manufacturer Part", "Supplier Part", "Quantity"])
            for (mpn, code), names in groups.items():
                writer.writerow([",".join(names), mpn, code, len(names)])
        self.cpl.write_text(self.cpl.read_text().replace(",", "\t"), encoding="utf-16-le")

    def write_zip(self, files):
        with zipfile.ZipFile(self.archive, "w") as z:
            for name, content in files.items():
                z.writestr(name, content)

    def test_real_formats(self):
        self.routed()
        result = audit(self.root)
        self.assertEqual(result["gerber"]["boardMm"], [25, 40])
        self.assertEqual(result["gerber"]["holes"], 46)
        self.assertEqual(result["bom"], {"components": 14, "quantity": 14})
        self.assertEqual(result["cpl"], {"top": 14, "smd": 10, "th": 4})

    def test_gerber_errors(self):
        self.routed()
        for name, before, after, error in [
            ("board.GTL", "", "", "缺少层"),
            ("board.GKO", "4000000", "3900000", "板框尺寸"),
            (self.main, "X1Y1", "", "主钻孔数量"),
            (self.main, "0.9144", "0.95", "孔径档位"),
        ]:
            with self.subTest(error=error):
                files = self.files.copy()
                if before:
                    files[name] = files[name].replace(before, after, 1)
                else:
                    del files[name]
                self.write_zip(files)
                with self.assertRaisesRegex(ValueError, error):
                    audit(self.root)

    def test_component_errors(self):
        self.routed()
        for path, before, after, error in [
            (self.bom, "C1591\t4", "C1591\t3", "数量与位号"),
            (self.bom, "C1591", "C1592", "立创编号"),
            (self.bom, "C1,C2", "C1,C1", "重复"),
            (self.cpl, "\tT\t", "\tB\t", "非顶层"),
            (self.cpl, "Yes", "No", "SMD"),
            (self.step, "END-ISO-10303-21;", "", "头尾"),
            (self.step, "U2~", "U3~", "缺少器件 U2"),
        ]:
            with self.subTest(error=error):
                encoding = "utf-8" if path == self.step else "utf-16-le"
                original = path.read_text(encoding=encoding)
                path.write_text(original.replace(before, after, 1), encoding=encoding)
                with self.assertRaisesRegex(ValueError, error):
                    audit(self.root)
                path.write_text(original, encoding=encoding)

    @patch("src.pcb.manufacture.time.sleep")
    @patch("src.parts.lcsc.Editor")
    def test_export_package(self, editor, sleep):
        self.routed()
        source = self.root / "src"
        source.mkdir()
        project = source / "board.eprj3"
        project.write_text('{"profile":{"pcbs":{"pcb":{}}}}')
        out = self.root / "out"
        client = editor.return_value
        data = self.step.read_bytes()
        data = data.replace(b"END-ISO", b" "*CHUNK + b"END-ISO")
        exports = []
        chunks = []
        payload = None

        def run(code, **kwargs):
            nonlocal payload
            if "openDocument" in code:
                self.assertIn("activateDocument", code)
                self.assertIn("waitForDocumentReady", code)
                self.assertEqual(kwargs["page"], "pcb")
                return client.run.call_count > 1
            if "arrayBuffer" in code:
                self.assertIsNone(payload)
                params = kwargs["params"]
                exports.append((kwargs["method"], params))
                ext = params[1] if len(params) > 1 else "zip"
                path = self.root / (params[0] + "." + ext)
                payload = data if ext == "step" else path.read_bytes() if path.exists() else b"file"
                return len(payload)
            if "delete globalThis.__mfg_stash" in code:
                payload = None
                return
            self.assertIn("btoa", code)
            start, end = kwargs["start"], kwargs["end"]
            chunks.append((start, end))
            return base64.b64encode(payload[start:end]).decode()

        client.run.side_effect = run
        self.assertTrue(export_package(source, out, "eda")["pass"])
        sleep.assert_called_once()
        client.close.assert_called_once()
        self.assertIsNone(payload)
        self.assertEqual(chunks[-2:], [(0, CHUNK), (CHUNK, len(data))])
        self.assertEqual((out / self.step.name).read_bytes(), data)
        self.assertEqual(len(list(out.iterdir())), 8)
        self.assertEqual([method for method, _ in exports], [
            "getGerberFile", "getBomFile", "getBomFile", "getPickAndPlaceFile",
            "getPickAndPlaceFile", "getInteractiveBomFile", "getPcbInfoFile", "get3DFile"])
        self.assertEqual(exports[4][1], ["STM32-Routed_CPL", "xlsx", "mm"])
        self.assertEqual(exports[-1][1][-2:], ["Outfit", False])
        client.run.side_effect = [True, 10, ValueError("RPC"), None]
        with self.assertRaisesRegex(ValueError, "RPC"):
            export_package(source, self.root / "failed", "eda")
        self.assertIn("delete globalThis.__mfg_stash", client.run.call_args.args[0])
        self.assertEqual(client.close.call_count, 2)


class ProjectManufactureTest(unittest.TestCase):
    def setUp(self):
        self.root = _test_root(self)
        self.source = self.root / "source"
        (self.source / "pcb").mkdir(parents=True)
        self.project = self.source / "demo.eprj3"
        self.project.write_text('{"profile":{"pcbs":{"abc":{}}}}')
        self.pcb = self.source / "pcb/abc.epcb2"
        records = [
            ("DOCHEAD", {"docType": "PCB", "uuid": "abc"}),
            ("META", {"title": "Demo"}),
            ("POLY", {"layerId": 11, "path": ["R", 0, 0, 1000, 500]}),
            ("COMPONENT", {"layerId": 1, "attrs": {"Designator": "R1", "Supplier Part": "C1"}}),
            ("COMPONENT", {"layerId": 2, "attrs": {"Designator": "J1"}}),
            ("LAYER", {"layerId": 15, "layerType": "SIGNAL"}),
            ("LAYER", {"layerId": 16, "layerType": "SIGNAL"}),
        ]
        self.pcb.write_text("".join(json.dumps(dict(type=k, id=str(i))) + "||" +
                                     json.dumps(v) + "|\n" for i, (k, v) in enumerate(records)))
        self.files = {"board."+ext: "G04 layer*" for ext in
                      "GTL GBL GTS GBS GTO GBO GTP GBP G1 G2".split()}
        self.files.update({
            "board.GKO": "%FSLAX45Y45*%X0Y0D02*X2540000Y1270000D01*",
            "Drill_PTH_Through.DRL": "T1C0.3\nT1\nX1Y1\nX2Y2\n",
            "Drill_PTH_Through_Via.DRL": "T1C0.3\nT1\nX1Y1\n",
            "Drill_NPTH_Through.DRL": "T2C1.0\nT2\nX3Y3G85X4Y4\n",
        })
        self.write_layers()
        self.bom = self.root / "Demo_BOM.csv"
        self.bom.write_text("Designator,MPN,LCSC,Quantity\nR1,res,C1,1\nJ1,,,1\n")
        self.cpl = self.root / "Demo_CPL.csv"
        self.cpl.write_text("Designator,Layer,SMD,Mid X,Mid Y\nR1,Top,Yes,1mm,2mm\nJ1,Bottom,Yes,26,3\n")
        self.step = self.root / "Demo.step"
        self.step.write_text("ISO-10303-21;\nPRODUCT('R1~res')\nPRODUCT('J1~usb')\nEND-ISO-10303-21;")

    def write_layers(self):
        with zipfile.ZipFile(self.root / "Demo_Gerber.zip", "w") as z:
            for name, data in self.files.items():
                z.writestr(name, data)

    def test_project(self):
        result = audit(self.root, project=self.source, board="Demo")
        g = result["gerber"]
        self.assertEqual((g["copperLayers"], g["holes"], g["pth"], g["npth"]), (4, 3, 2, 1))
        self.assertTrue(g["hasSlots"])
        self.assertEqual(g["diametersMm"]["pth"], {"0.3": 2})
        self.assertEqual(result["bom"]["missingLcsc"], ["J1"])
        self.assertEqual(result["bom"]["missingMpn"], ["J1"])
        self.assertEqual(result["cpl"]["outOfBounds"], ["J1"])
        self.assertEqual(result["step"]["present"], ["J1", "R1"])
        self.assertEqual(result["step"]["missing"], [])

    def test_layers(self):
        del self.files["board.G2"]
        self.write_layers()
        with self.assertRaisesRegex(ValueError, "缺少层.*G2"):
            audit(self.root, project=self.project)
        self.files["board.GL2"] = self.files.pop("board.G1")
        self.files["board.GL3"] = "layer"
        self.write_layers()
        self.assertTrue(audit(self.root, project=self.project)["pass"])
        self.files["board.GKO"] = "X0Y0*X25Y12.7*"
        self.write_layers()
        with self.assertRaisesRegex(ValueError, "板框尺寸"):
            audit(self.root, project=self.project)

    def test_two_layers(self):
        self.pcb.write_text("\n".join(self.pcb.read_text().splitlines()[:-2]))
        for ext in ("G1", "G2"):
            del self.files["board."+ext]
        self.write_layers()
        self.assertEqual(audit(self.root, project=self.project)["gerber"]["copperLayers"], 2)

    def test_reference_and_optional_files(self):
        reference = self.root / "reference.csv"
        reference.write_bytes(self.bom.read_bytes())
        self.assertTrue(audit(self.root, reference, project=self.project)["pass"])
        reference.write_text(self.bom.read_text().replace("res,", "other,"))
        with self.assertRaisesRegex(ValueError, "型号"):
            audit(self.root, reference, project=self.project)
        for name in ("PcbInfo.txt", "Demo_OBJ.zip"):
            path = self.root / name
            path.touch()
            with self.assertRaisesRegex(ValueError, "文件为空"):
                audit(self.root, project=self.project)
            path.write_bytes(b"file")

    def test_bottom_paste_and_tolerance(self):
        self.files["board.GKO"] = "X0Y0*X25.45Y12.65*"
        self.write_layers()
        self.assertTrue(audit(self.root, project=self.project)["pass"])
        del self.files["board.GBP"]
        self.write_layers()
        with self.assertRaisesRegex(ValueError, "GBP"):
            audit(self.root, project=self.project)

    def test_errors(self):
        for path, before, after, error in [
            (self.bom, "J1,,,1", "", "BOM"),
            (self.bom, "C1", "C2", "立创编号"),
            (self.cpl, "J1,Bottom,Yes,26,3", "", "CPL"),
            (self.cpl, "Bottom", "Top", "Layer"),
            (self.step, "J1~", "J10~", "STEP 缺少器件 J1"),
        ]:
            with self.subTest(error=error):
                original = path.read_text()
                path.write_text(original.replace(before, after))
                with self.assertRaisesRegex(ValueError, error):
                    audit(self.root, project=self.project)
                path.write_text(original)

    @patch("src.pcb.manufacture.download")
    @patch("src.parts.lcsc.Editor")
    def test_custom_export(self, editor, download):
        def save(client, path, method, *args):
            source = self.root / path.name.replace("Custom", "Demo")
            path.write_bytes(source.read_bytes() if source.exists() else b"file")

        download.side_effect = save
        out = self.root / "out"
        result = export_package(self.source, out, "mock", project=self.project, board="abc",
                                prefix="Custom", include_obj=True)
        self.assertEqual(result["obj"]["file"], "Custom_OBJ.zip")
        self.assertEqual(result["pcbInfo"]["bytes"], 4)
        self.assertEqual(download.call_args.args[2:], ("get3DFile", "Custom", "obj", MODEL_LAYERS, "Parts", False))
        coverage = json.loads((out / "model3d-coverage.json").read_text())
        self.assertEqual(coverage["step"]["present"], ["J1", "R1"])

    def test_negative_y_cpl_and_allow_missing_step(self):
        self.cpl.write_text("Designator,Layer,SMD,Mid X,Mid Y\nR1,Top,Yes,1mm,-2mm\nJ1,Bottom,Yes,26,-3\n")
        self.step.write_text("ISO-10303-21;\nPRODUCT('R1~res')\nEND-ISO-10303-21;")
        result = audit(self.root, project=self.project, allow_missing_step=True)
        self.assertTrue(result["pass"])
        self.assertEqual(result["cpl"]["outOfBounds"], ["J1"])
        self.assertEqual(result["step"]["present"], ["R1"])
        self.assertEqual(result["step"]["missing"], ["J1"])
        self.assertFalse(result["step"]["complete"])
        self.assertTrue(any("J1" in w for w in result["warnings"]))


if __name__ == "__main__":
    unittest.main()
