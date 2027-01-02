import unittest

from shapely.geometry import LineString, Point, Polygon, box

from src.project.outline import parse_path
from src.project.teardrop import apply_teardrops_to_rows, generate_teardrops

LINE = dict(id='L', net='A', layerId=1, width=6, startX=0, startY=0, endX=100, endY=0)
VIA = dict(id='V', netName='A', x=0, y=0, diameter=20, holeDiameter=10)
PAD = dict(id='P', net='A', layerId=12, x=100, y=0, width=24, height=20, angle=30)


class DropTests(unittest.TestCase):
    def test_inner_via_stub(self):
        self.assertEqual(generate_teardrops([dict(LINE, endX=-8.35)], [VIA], [])['count'], 0)

    def test_short_exit_before_elbow(self):
        vertical = dict(LINE, endX=0, endY=-17.72)
        bend = dict(LINE, id='B', startY=-17.72, endX=-20, endY=-37.72)
        result = generate_teardrops([vertical, bend], [VIA], [])
        self.assertEqual(result['count'], 1)
        drop = result['records'][0][1]
        self.assertEqual(drop['refs'], ['V', 'L'])
        points = parse_path(drop['path'])[0]
        self.assertGreaterEqual(min(y for x, y in points), -15.5)
        # Recover the axial control from the midpoint of the quadratic.
        control = -2*points[2][1] + (points[0][1] + points[4][1])/2
        self.assertAlmostEqual(control, ((100-2.82**2)**.5 + 15.02)/2, places=3)

    def test_off_center_dogleg(self):
        stub = dict(LINE, endX=-5.91)
        exit_line = dict(LINE, id='B', startX=-5.91, endX=-5.91, endY=60)
        self.assertEqual(generate_teardrops([stub, exit_line], [VIA], [])['count'], 0)

    def test_grid_offset_tip_inside_track(self):
        line = dict(LINE, startY=.8, endX=60, endY=.8)
        result = generate_teardrops([line], [VIA], [])
        self.assertEqual(result['count'], 1)
        tips = parse_path(result['records'][0][1]['path'])[0][4:6]
        copper = LineString([(0, .8), (60, .8)]).buffer(3-.02)
        self.assertTrue(all(copper.contains(Point(p)) for p in tips))
        self.assertEqual([tuple(p) for p in tips], [(21, 3.62), (21, -2.02)])

    def test_buried_rectangular_pad_stub(self):
        pad = dict(PAD, x=0, width=60, height=12, angle=0)
        self.assertEqual(generate_teardrops([dict(LINE, endX=32)], [], [pad])['count'], 0)

    def test_split_straight_run(self):
        stub = dict(LINE, endX=12)
        continuation = dict(LINE, id='B', startX=60, endX=12)
        result = generate_teardrops([stub, continuation], [VIA], [])
        self.assertEqual(result['count'], 1)
        self.assertEqual(parse_path(result['records'][0][1]['path'])[0][4][0], 21)
        for change in (dict(layerId=2), dict(width=5), dict(endX=12.1)):
            lines = [stub, dict(continuation, **change)]
            self.assertEqual(generate_teardrops(lines, [VIA], [])['count'], 0)

    def test_split_straight_inside_via_no_duplicate(self):
        stub = dict(LINE, endX=5.91)
        continuation = dict(LINE, id='B', startX=5.91, endX=40)
        result = generate_teardrops([stub, continuation], [VIA], [])
        self.assertEqual(result['count'], 1)
        self.assertEqual(parse_path(result['records'][0][1]['path'])[0][4][0], 21)

    def test_nearly_straight_run_retries_when_tip_leaves_copper(self):
        stub = dict(LINE, endX=12)
        continuation = dict(LINE, id='B', startX=12, endX=60, endY=1.44)
        result = generate_teardrops([stub, continuation], [VIA], [])
        self.assertEqual(result['count'], 1)
        self.assertEqual(parse_path(result['records'][0][1]['path'])[0][4][0], 17.15)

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
