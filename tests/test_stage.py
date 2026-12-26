from pathlib import Path
BASE = Path(__file__).resolve().parent/'fixtures'
import unittest
from src.parts.selection import builtin, compare, selection


class CatalogTests(unittest.TestCase):
    def test_limits(self):
        c = builtin()
        self.assertEqual(len(c), 9)
        self.assertEqual(compare(c["CL10A475KP8NNNC"], c["CL05A475KP5NRNC"], .65)[0],"改焊盘")
        self.assertEqual(compare(c["CL10A106KP8NNNC"], c["CL05A106MP9NUB3"], 1)[0],"排除")
        self.assertIn("额定电压",compare(c["CL05A105KA5NQNC"],c["CL03A105MQ3NSNC"],1)[1])

    def test_smaller(self):
        b = {"parts":[dict(device="CL10B104KB8NNNC", area=3, ref="C", footprint="0603")]}
        rows = selection(b,dict(builtin=True,limit_mm=1,smaller_only=True))[0][3]
        self.assertTrue(all(row[5]>0 for row in rows))
        self.assertEqual(rows[0][1], "CL05B104KB5NNNC")

class LayoutViewTests(unittest.TestCase):
    def test_views(self):
        from pathlib import Path
        from src.views.review import render, review, read_json
        root = Path(__file__).resolve().parents[1]/"tests"/"fixtures"
        raw, cfg = [read_json(root/f) for f in ("notch.json","layout.json")]
        cfg["layout"]["zones"][0]["name"] = "<H1>"
        page = render(review(raw,cfg),raw,cfg)
        self.assertEqual(page.count("<svg "),4)
        self.assertIn("&lt;H1&gt;",page)
        cfg["layout"]["radius_mm"] = .25
        self.assertEqual(render(review(raw,cfg),raw,cfg).count("<svg "),1)

class PathsTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from src.views.review import read_json
        root = Path(__file__).resolve().parents[1]/"tests"/"fixtures"
        self.board = read_json(root/"branches.json")
        self.cfg = read_json(root/"paths.json")

    def row(self):
        from src.views.review import review
        return review(self.board,self.cfg)[0][3][0]

    def test_branch(self):
        self.assertEqual(self.row()[2::2],[12.192,13.208])
        self.assertEqual(self.row()[-1],1.016)

    def test_unknown(self):
        del self.board["copper"]["vias"]
        self.assertIsNone(self.row()[-1])

    def test_disconnected(self):
        self.board["copper"]["lines"][0]["endX"] -= 2
        self.assertIsNone(self.row()[-1])

    def test_broken_series(self):
        self.cfg["paths"][0]["positive"][2]="R2.2"
        self.assertIsNone(self.row()[-1])

    def test_via(self):
        self.board["copper"]["vias"].append({"net":"P"})
        self.assertIsNone(self.row()[2])

class DesktopTests(unittest.TestCase):
    def test_desktop_runner(self):
        from src.views.desktop import compute
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as folder:
            out=Path(folder)/"result"
            _, files = compute("快照",dict(snapshot=BASE/"notch.json",sheet=BASE/"notch.csv",
                                        config=BASE/"layout.json"),out)
            self.assertEqual(len(files),2)
            self.assertTrue(all(p.exists() for p in files))
            self.assertIn("平移前后对照", files[1].read_text(encoding="utf8"))
            with self.assertRaises(FileExistsError):
                compute("快照",dict(snapshot=BASE/"notch.json"),out)

    def test_invalid_limit(self):
        from src.views.desktop import compute
        from pathlib import Path
        with self.assertRaises(ValueError):
            compute("快照",dict(limit="nan"),Path("."))

class OverrideTests(unittest.TestCase):
    def check_result(self, name, **kwargs):
        from src.views.desktop import compute, read_json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as folder:
            out = Path(folder)/"result"
            compute("快照",dict(snapshot=BASE/"notch.json",config=BASE/name,**kwargs),out)
            return read_json(out/"review.json")

    def test_radius(self):
        self.assertEqual(self.check_result("layout.json",radius=".25")[1][3],[])

    def test_limit(self):
        self.assertEqual(self.check_result("select.json",limit=".75")[0][3][0][1],"M3")

    def test_incompatible(self):
        with self.assertRaises(ValueError):
            self.check_result("select.json",radius="3")
