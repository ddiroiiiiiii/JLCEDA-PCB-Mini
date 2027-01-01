import math
import unittest

from shapely.geometry import LineString, box

from src.project.diffpair import plan_diff_pairs


def route(points=None, layers=(1,), keepouts=(), extra=(), **rule):
    points = points or [(2, 5), (18, 5), (2, 6), (18, 6)]
    pads, nets = [], {}
    for i, (x, y) in enumerate(points):
        nets[i] = 'P' if i < len(points)//2 else 'N'
        pads.append(dict(pin=i, layer=1, center=(x, y), box=(x-.2, y-.2, x+.2, y+.2)))
    parts = {'A': dict(pinNets=nets, geometry=dict(pads=pads+list(extra)))}
    profile = dict(pairs=[dict(positive='P', negative='N', **rule)],
                   widthBasis={'P': dict(widthMil=7.)})
    return plan_diff_pairs(parts, {'A': (0, 0, 0)}, dict(size=(20, 20), keepouts=keepouts),
                           profile, layers)


def trace(line):
    return LineString([(line['startX'], line['startY']), (line['endX'], line['endY'])])


class PairTests(unittest.TestCase):
    def verify_pair(self, result):
        self.assertFalse(result['skipped'])
        pair = result['pairs'][0]
        groups = [[trace(l) for l in result['lines'] if l['netName'] == n] for n in 'PN']
        p, n = [sum(s.length for s in group) for group in groups]
        self.assertAlmostEqual(p, pair['lengthPosMil'])
        self.assertAlmostEqual(n, pair['lengthNegMil'])
        self.assertLessEqual(abs(p-n), 4.5)
        self.assertGreaterEqual(min(a.distance(b) for a in groups[0] for b in groups[1]), 13-1e-6)
        return pair

    def test_straight(self):
        result = route()
        self.assertGreater(self.verify_pair(result)['parallelRatio'], .85)
        self.assertTrue(all(l['width'] == 7 and l['startY'] < 0 for l in result['lines']))

    def test_serpentine(self):
        result = route([(2, 5), (18, 5), (2, 6), (17, 6)])
        self.verify_pair(result)
        self.assertGreater(sum(l['netName'] == 'N' for l in result['lines']), 5)

    def test_vertical_three_stations(self):
        result = route([(5, 18), (5, 2), (5, 9), (6, 9), (6, 18), (6, 2)])
        self.verify_pair(result)
        self.assertTrue(any(abs(l['endY']+9/.0254) < .001 for l in result['lines']))

    def test_layer_change(self):
        wall = dict(pin=8, layer=1, center=(10, 10), box=(9, 0, 11, 20))
        result = route(layers=(1, 2, 15, 16, 17, 18), extra=[wall])
        self.assertEqual(result['pairs'][0]['layerId'], 16)
        self.assertEqual(len(result['vias']), 4)
        self.assertTrue(all(v['holeDiameter'] == 12 for v in result['vias']))

    def test_bend(self):
        result = route(keepouts=[(9, 4, 11, 7)])
        self.verify_pair(result)
        for l in result['lines']:
            self.assertGreaterEqual(trace(l).distance(box(9/.0254, -7/.0254, 11/.0254, -4/.0254)), 11)

    def test_impossible(self):
        for result in (route(layers=(15, 18)), route(keepouts=[(0, 0, 20, 20)]),
                       route([(1, 1), (2, 2)]), route(minParallelRatio=1)):
            self.assertTrue(result['skipped'][0]['reason'])
            self.assertEqual(result['lines']+result['vias'], [])

    def test_mechanical_slot(self):
        pads = [dict(pin=i, layer=1, center=(x, y), box=(x-.2, y-.2, x+.2, y+.2))
                for i, (x, y) in enumerate([(2, 5), (18, 5), (2, 6), (18, 6)])]
        geometry = dict(pads=pads, slots=[([(2, 5)], 1.)])
        parts = {'A': dict(pinNets=dict(enumerate('PPNN')), geometry=geometry)}
        profile = dict(pairs=[dict(positive='P', negative='N')])
        result = plan_diff_pairs(parts, {'A': (0, 0, 0)}, dict(size=(20, 20)), profile, {1, 2})
        self.assertFalse(result['lines'] or result['vias'])
        self.assertTrue(result['skipped'])

    def test_stricter_skew(self):
        result = route([(2, 5), (18, 5), (2, 6), (17.94, 6)], skewMil=2)
        self.assertLessEqual(self.verify_pair(result)['skewMil'], .9)
