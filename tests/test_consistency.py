import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from zipfile import ZipFile
from src.schematic.consistency import inspect_project, value_key, export

SAMPLE=Path(__file__).resolve().parents[1]/"tests"/"fixtures"/"audit.epru"


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.f=self.root/"sample.epru"
        self.text=SAMPLE.read_text(encoding="utf8")

    def run_text(self,text):
        self.f.write_text(text,encoding="utf8")
        return inspect_project(self.f)

    def test_mismatch(self):
        a,b=inspect_project(SAMPLE)
        self.assertEqual({r[0] for r in a[3]},{"C1"})
        self.assertEqual(b[3][1][1],"已比字段相符")
        self.assertIn("实例与库值",[r[1] for r in a[3]])

    def test_unit(self):
        self.assertEqual(value_key("1 μF"),value_key("1000 nF"))
        self.assertNotEqual(value_key("1mF"),value_key("1MF"))

    def test_link(self):
        with self.assertRaises(ValueError):
            self.run_text(self.text.replace('"schematic": "S"','"schematic": "Z"'))

    def test_duplicate(self):
        self.assertIn("位号重复",str(self.run_text(self.text.replace('"Designator": "C2"','"Designator": "C1"'))))

    def test_missing(self):
        rows=self.run_text(self.text.replace('"Unique ID":','"unused":'))[1][3]
        self.assertEqual(rows[1][1],"待核实")

    def test_one_side(self):
        self.assertIn("仅原理图",str(self.run_text("\n".join(self.text.splitlines()[:-1]))))

    def test_archive(self):
        f=self.root/"demo.epro2"
        with ZipFile(f,"w") as z:
            z.writestr("board.epru",self.text)
        self.assertEqual(inspect_project(f),inspect_project(SAMPLE))
        with ZipFile(f,"a") as z:
            z.writestr("other.epru",self.text)
        with self.assertRaises(ValueError):
            inspect_project(f)

    def test_no_overwrite(self):
        with self.assertRaises(FileExistsError):
            export(SAMPLE,self.root)

    def test_export_html(self):
        out=self.root/"audit_out"
        msg,files=export(SAMPLE,out)
        self.assertIn("2 个位号",msg)
        html=files[0].read_text(encoding="utf8")
        self.assertIn("Content-Security-Policy",html)
        self.assertIn("器件一致性",html)
        self.assertTrue((out/"consistency.json").is_file())
