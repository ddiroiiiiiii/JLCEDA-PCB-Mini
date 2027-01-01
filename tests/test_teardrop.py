import unittest

from shapely.geometry import Polygon, box

from src.project.outline import parse_path
from src.project.teardrop import apply_teardrops_to_rows, generate_teardrops

LINE = dict(id='L', net='A', layerId=1, width=6, startX=0, startY=0, endX=100, endY=0)
VIA = dict(id='V', netName='A', x=0, y=0, diameter=20, holeDiameter=10)
PAD = dict(id='P', net='A', layerId=12, x=100, y=0, width=24, height=20, angle=30)


class DropTests(unittest.TestCase):
    def test_both_ends(self):
        result = generate_teardrops([LINE, LINE], [VIA], [PAD])
        self.assertEqual((result['viaCount'], result['padCount'], result['count']), (1, 1, 2))
        for header, value in result['records']:
            self.assertEqual(header['type'], 'TEARDROP')
            self.assertEqual(len(header['id']), 16)
            self.assertEqual(value['path'][:2], value['path'][-2:])
            points = parse_path(value['path'])[0]
            self.assertEqual(len(points), 11)
            self.assertTrue(Polygon(points).is_valid)
            self.assertTrue(all(v == round(v, 4) for p in points for v in p))
        self.assertFalse(generate_teardrops([LINE], [VIA], [PAD],
                                            existing_teardrops=result['records'])['count'])

    def test_foreign_obstacles(self):
        for lines, vias, pads in [
            ([dict(LINE, net='X', startY=10, endY=10)], [], []),
            ([], [dict(VIA, x=20, netName='X')], []),
            ([], [], [dict(PAD, x=16, net='X')])]:
            result = generate_teardrops([LINE]+lines, [VIA]+vias, pads)
            self.assertEqual(result['skippedClearance'], 1)
            self.assertEqual(result['count'], 0)

    def test_shorter_retry(self):
        result = generate_teardrops([LINE], [VIA], [], board_polygon_mil=box(-20, -20, 24, 20))
        self.assertEqual(result['count'], 1)
        self.assertTrue(box(-14, -14, 18, 14).covers(Polygon(parse_path(result['records'][0][1]['path'])[0])))

    def test_ineligible(self):
        for change in (dict(width=18), dict(endX=3), dict(startX=12), dict(net=''), dict(layerId=11)):
            self.assertFalse(generate_teardrops([dict(LINE, **change)], [VIA], [])['records'])
        self.assertFalse(generate_teardrops([LINE], [], [dict(PAD, layerId=2)])['count'])

    def test_native_rows(self):
        rows = [(dict(type='LINE', id='L'), LINE),
                (dict(type='VIA', id='V'), dict(centerX=0, centerY=0, viaDiameter=20, netName='A')),
                (dict(type='PAD', id='P'), dict(centerX=100, centerY=0, netName='A', layerId=1,
                                                defaultPad=dict(width=20, height=20, padType='ELLIPSE'))),
                (dict(type='POLY'), dict(layerId=11, path=['R', -30, 30, 160, 60, 0, 0]))]
        self.assertEqual(apply_teardrops_to_rows(rows)['count'], 2)
        self.assertFalse(apply_teardrops_to_rows(rows)['count'])
        self.assertEqual(len(rows), 6)

    def test_inset_and_layer(self):
        other = dict(PAD, net='X', layerId=2, x=10)
        self.assertEqual(generate_teardrops([LINE], [VIA], [other])['count'], 1)
        self.assertFalse(generate_teardrops([LINE], [VIA], [], board_polygon_mil=box(0, 0, 100, 100))['count'])

    def test_irregular_pad_obstacle(self):
        rows = [(dict(type='LINE', id='L'), LINE),
                (dict(type='PAD', id='U'), dict(centerX=10, centerY=0, layerId=1, netName='X',
                                                defaultPad=dict(padType='POLYGON',
                                                                path=[8, -2, 'L', 16, -2, 12, 3, 8, -2])))]
        pad = dict(PAD, x=0)
        self.assertEqual(apply_teardrops_to_rows(rows, pads=[pad])['skippedClearance'], 1)
        self.assertEqual(len(rows), 2)

    def test_diameter_threshold(self):
        self.assertEqual(generate_teardrops([dict(LINE, width=16.9)], [VIA], [])['count'], 1)
        self.assertEqual(generate_teardrops([dict(LINE, width=17)], [VIA], [])['count'], 0)
