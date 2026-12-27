import base64
import csv
from unittest.mock import patch
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.pcb.manufacture import CHUNK, audit, export_package


class ManufactureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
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

    def tearDown(self):
        self.tmp.cleanup()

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


if __name__ == "__main__":
    unittest.main()
