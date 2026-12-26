import unittest
from copy import deepcopy
from pathlib import Path
from src.views.review import review, render, read_json

BASE = Path(__file__).resolve().parents[1]/"tests"/"fixtures"


class OptimizerTest(unittest.TestCase):
    def setUp(self):
        self.data = read_json(BASE/"movable.json")
        self.cfg = read_json(BASE/"optimize.json")
        self.opt = self.cfg["optimize"]

    def test_coupled_move(self):
        snapshot = deepcopy(self.data)
        sections = review(self.data,self.cfg)
        metrics,moves,nets = sections[-3:]
        self.assertEqual(metrics[3][0][1:4],[2,1,0])
        self.assertEqual(metrics[3][1][1:4],[0,0,0])
        self.assertEqual([r[2:4] for r in moves[3]],[[-1.0,0],[.5,0]])
        self.assertEqual([r[-1] for r in nets[3]],[-1.5,-1.5])
        self.assertEqual(self.data,snapshot)
        self.assertIn("器件位置变化",render(sections,self.data,self.cfg))

    def test_short_radius(self):
        self.opt["radius_mm"]=.5
        sections=review(self.data,self.cfg)
        self.assertEqual(len(sections[-3][3]),1)
        self.assertEqual(sections[-2][3],[])
        self.assertIn("未找到",sections[-3][1])

    def test_lock(self):
        self.data["components"][0]["locked"]=True
        with self.assertRaises(ValueError):
            review(self.data,self.cfg)

    def test_protected_interface(self):
        self.opt.update(movable=["R1"],follow={})
        result=review(self.data,self.cfg)
        self.assertEqual(result[-3][3][1][1],1)
        self.assertEqual(len(result[-2][3]),1)

    def test_attached_overlap(self):
        self.opt["zones"]=[{"box":[16,9,18,11],"side":"T"}]
        self.assertFalse(review(self.data,self.cfg)[-2][3])
        self.opt["zones"][0]["side"]="B"
        self.assertTrue(review(self.data,self.cfg)[-2][3])

    def test_unknown_pad(self):
        self.data["components"][0]["availability"]={"pads":"unknown"}
        with self.assertRaises(ValueError):
            review(self.data,self.cfg)

    def test_ambiguous_net(self):
        self.data["components"][0]["pads"][0]["netAmbiguous"]=True
        self.assertIn("J1.1",review(self.data,self.cfg)[-1][1])

    def test_empty_list(self):
        self.opt.update(movable=[],follow={})
        self.assertIn("全部固定",review(self.data,self.cfg)[-3][1])

    def test_fixed_conflict(self):
        self.opt["zones"]=[{"box":[1,9,6,12],"side":"T"}]
        self.assertEqual(review(self.data,self.cfg)[-2][3],[])

    def test_shift_invariant(self):
        self.cfg["shrink"]["width_mm"]=20
        self.assertFalse(review(self.data,self.cfg)[-2][3])

    def test_invalid_grid(self):
        self.opt["step_mm"]=.001
        with self.assertRaises(ValueError):
            review(self.data,self.cfg)
