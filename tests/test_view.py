import unittest
from src.views.board_view import overlay


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.board = {"parts":[dict(ref="J1",side="B",x=10,y=5)]}
        self.rows = [["J1","B",-1,0,9,5]]
        self.sections = [
            ["自动布局对比","固定左边 · 目标",[],[]],
            ["缩板对照","",[],[["居中",1,19],["固定左边",0,18]]],
            ["平移清单","",[],self.rows],
        ]

    def test_plan(self):
        self.assertEqual(overlay(self.board,self.sections),((0,18),{("J1","B"):(-1,0)}))

    def test_plain(self):
        self.assertEqual(overlay(self.board,[]),(None,{}))

    def test_no_candidate(self):
        self.rows.clear()
        self.assertEqual(overlay(self.board,self.sections),((0,18),{}))

    def test_stale(self):
        self.rows[0][4] = 12
        with self.assertRaises(ValueError):
            overlay(self.board,self.sections)

    def test_wrong_side(self):
        self.rows[0][1] = "T"
        with self.assertRaises(ValueError):
            overlay(self.board,self.sections)
