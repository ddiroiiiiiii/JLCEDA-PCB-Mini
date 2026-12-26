import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.views.desktop import compute
from src.space.pcb_space import read_json, analyze
from src.space.shrink import evaluate, picture
from src.views.review import review

ROOT = Path(__file__).resolve().parents[1]/"tests"/"fixtures"


class Trim(unittest.TestCase):
    def setUp(self):
        self.raw = read_json(ROOT/"compact.json")

    def run_trim(self,width=18):
        return evaluate(self.raw,analyze(self.raw),{"width_mm":width})

    def test_inventory(self):
        result = self.run_trim()
        self.assertAlmostEqual(result["span"],19.365)
        self.assertEqual(result["plans"][0]["counts"],[2,1,1,1])
        self.assertEqual(result["plans"][1]["counts"],[1,2,0,0])
        self.assertAlmostEqual(result["plans"][0]["area"],360)
        self.assertEqual(result["plans"][1]["hits"][0][3],"外伸增加")
        self.assertAlmostEqual(result["plans"][1]["hits"][0][-1],2*160*.0254)

    def test_original(self):
        for p in self.run_trim(20)["plans"]:
            self.assertEqual(p["hits"],[])

    def test_boundary(self):
        result = self.run_trim(19.365)
        self.assertFalse(result["plans"][2]["hits"])
        self.assertTrue(self.run_trim(19.364)["plans"][2]["hits"])

    def test_missing_data(self):
        del self.raw["copper"]
        del self.raw["components"][0]["pads"]
        r = self.run_trim(20)
        self.assertEqual(r["plans"][0]["counts"],[0,None,None,None])
        self.assertEqual(r["plans"][0]["status"],"资料不足")

    def test_invalid_width(self):
        for w in [21,0,True,-1,float("inf")]:
            with self.assertRaises(ValueError):
                self.run_trim(w)

    def test_notched(self):
        data=read_json(ROOT/"notch.json")
        result=evaluate(data,analyze(data),dict(width_mm=18))
        self.assertAlmostEqual(result["plans"][0]["area"],18*15.24-5.08*3.81)

    def test_escape(self):
        self.raw["components"][0]["designator"]="<script>"
        html = picture(analyze(self.raw),self.run_trim())
        self.assertNotIn("<script>",html)
        self.assertIn("&lt;script&gt;",html)
        self.assertEqual(html.count("<svg "),6)

    def test_noncentral(self):
        self.raw["components"]=self.raw["components"][2:3]
        self.raw["copper"]["lines"]=[]
        self.raw["copper"]["vias"]=[]
        r=self.run_trim(6.4)
        self.assertEqual(r["plans"][-1]["name"],"自适应")
        self.assertFalse(r["plans"][-1]["hits"])

    def test_desktop(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)/"result"
            _,files = compute("快照",dict(snapshot=ROOT/"compact.json",width="18"),dest)
            self.assertEqual(files[0].name,"review.html")
            outcomes=read_json(dest/"review.json")
            self.assertEqual(outcomes[0][3][0][4],"10.00%")
            self.assertEqual(outcomes[1][3][0][0],"居中")

    def test_split(self):
        self.raw["outline"]["points"]=[[0,0],[800,0],[800,100],[100,100],
                                       [100,700],[800,700],[800,800],[0,800]]
        self.assertFalse(self.run_trim(10)["plans"][2]["valid"])

    def test_interval(self):
        r = self.run_trim(18.3)
        self.assertEqual(r["plans"][-1]["name"],"铜线与焊盘优先")
        self.assertAlmostEqual(r["plans"][-1]["margin"],.0187)
        self.assertEqual(r["plans"][-1]["counts"][1:], [0,0,0])
        self.assertIsNone(evaluate(self.raw, analyze(self.raw),
                                   dict(width_mm=18.3,edge_mm=.02))["interval"])

    def test_invalid_margin(self):
        with self.assertRaises(ValueError):
            evaluate(self.raw,analyze(self.raw),dict(width_mm=18,edge_mm=-.1))

    def test_measured(self):
        self.raw["rules"]={"copperToEdgeMil":11.8,"measured":["copperToEdge"]}
        r=self.run_trim(19.365)
        self.assertAlmostEqual(r["edge"],.29972)
        self.assertEqual(r["plans"][2]["status"],"侧边预留不足")
        r=evaluate(self.raw,analyze(self.raw),dict(width_mm=19.365,edge_mm=0))
        self.assertEqual(r["edge"],0)

    def test_unmeasured(self):
        self.raw["rules"]={"copperToEdgeMil":22}
        self.assertEqual(self.run_trim()["edge"],0)
