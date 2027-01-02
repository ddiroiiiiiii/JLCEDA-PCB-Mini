import math
import unittest
from time import perf_counter

from shapely.geometry import LineString, Point, box

from src.project.drc_repair import plan_repairs
from src.project.teardrop import SpatialObstacles, _clear, apply_teardrops_to_rows

VIA = dict(id='v', x=20, y=0, diameter=20, holeDiameter=12, net='A')
PAD = dict(id='p', x=0, y=0, width=12, height=12, layerId=1, net='B', angle=0)
LINE = dict(id='l', startX=20, startY=0, endX=100, endY=0, layerId=1, width=6, netName='A')
AUDIT = dict(widthViolations=[dict(index=0, net='A', widthMil=6, targetMil=20)])


def finding(name, obj='v', blocker='p', param=None):
    data = dict(obj1=blocker, obj2=obj, clearance=1.1811 if name == 'Hole to Hole' else .5984,
                minDistance=.4876)
    item = dict(name='detail', explanation=dict(errData=data, param=param or {}))
    return [dict(name='Spacing', list=[dict(name=name, list=[item])])]


class RepairTests(unittest.TestCase):
    def test_index_matches_raw_clearance(self):
        items = [('A', 1, Point(0, 0), 2), ('B', 12, Point(40, 0), 30),
                 ('', 2, box(-5, -1, -2, 1), 0)]
        index = SpatialObstacles(items)
        for layer in (1, 2, 12, 17):
            for net in ('', 'A', 'B'):
                for x in (-2, 0, 3, 3.000001, 10):
                    args = (Point(x, 0), 1, net, layer)
                    self.assertEqual(_clear(*args, index, 6), _clear(*args, items, 6))

    def test_dense_clearance_runtime(self):
        lines, vias, pads, jobs = [], [], [], []
        for i in range(150):
            y, net = i*60, f'N{i}'
            vias.append(dict(VIA, id=f'v{i}', net=net, y=y))
            if i < 4:
                pads.append(dict(PAD, id=f'p{i}', y=y))
                jobs.extend(finding('SMD Pad to Via', f'v{i}', f'p{i}'))
            for j in range(10):
                lines.append(dict(LINE, id=f'l{i}-{j}', netName=net,
                                  startX=20+80*j, endX=100+80*j, startY=y, endY=y,
                                  layerId=(1, 2, 15, 16, 17, 18)[i % 6]))
        rows = [(dict(type=kind, id=o['id']), o)
                for kind, objects in [('LINE', lines), ('VIA', vias)] for o in objects]
        start = perf_counter()
        repairs = plan_repairs(jobs, lines, vias, pads)
        tapers = apply_teardrops_to_rows(rows)
        elapsed = perf_counter() - start
        self.assertEqual(len(repairs['moveVias']), 4)
        self.assertEqual(tapers['viaCount'], 150)
        self.assertLess(elapsed, 3.0)

    def test_tight_corridor_far_end(self):
        via = dict(VIA, x=21.7)
        wall = dict(PAD, id='wall', x=46, height=200)
        line = dict(LINE, startX=21.7, endX=171.7, layerId=17)
        other = dict(line, id='other', netName='B', startX=160, startY=12.2, endY=12.2)
        jobs = finding('SMD Pad to Via', param=dict(minDistance='5.7mil'))
        result = plan_repairs(jobs, [line, other], [via], [dict(PAD, height=200), wall])
        action, = result['moveVias']
        self.assertGreaterEqual(action['newX']-16, 6.5)
        self.assertGreaterEqual(46-action['newX']-16, 6.5)
        updated, = action['updatedLines']
        self.assertEqual(updated['startX'], action['newX'])
        self.assertEqual(updated['endX'], 171.7)
        self.assertFalse(result['unresolved'])

    def test_collapsed_stub(self):
        stub = dict(LINE, startX=21.7, endX=23.5)
        jobs = finding('SMD Pad to Via', param=dict(minDistance='5.7mil'))
        result = plan_repairs(jobs, [stub], [dict(VIA, x=21.7)], [PAD], wire_audit=AUDIT)
        self.assertEqual(result['moveVias'][0]['updatedLines'], [dict(id='l', remove=True)])
        self.assertFalse(result['widenLines'])
        self.assertEqual(stub['endX'], 23.5)

    def test_layer_drop(self):
        jobs = [dict(explanation=dict(param=dict(type='DifferentPairLengthError',
                     shouldBe='10mil'), errData=dict(net_P='A', net_N='B')))]
        short = dict(LINE, startX=0, endX=37)
        long = dict(LINE, id='b', startX=0, endX=237, startY=-70, endY=-70, netName='B')
        # Top-only barriers leave the endpoints open to through vias.
        walls = [dict(LINE, id=str(y), startX=16, endX=21, startY=y, endY=y,
                      netName='C') for y in (-15, 15)]
        slot = dict(id='slot', x=0, y=55, holeWidth=14, holeHeight=24, layerId=12)
        board = box(-60, -150, 270, 150)
        profile = dict(layerPlan=[dict(id=i) for i in (1, 15, 16, 17, 18, 2)],
                       classes=[dict(nets=['A'], layers=[1, 16, 17])])
        result = plan_repairs(jobs, [short, long, *walls], [], [slot],
                              profile=profile, board_polygon_mil=board)
        self.assertFalse(result['unresolved'])
        self.assertEqual(result['summary']['addVias'], 2)
        first, second = result['addVias']
        self.assertGreaterEqual(math.dist((first['x'], first['y']), (second['x'], second['y'])), 32)
        hole = LineString([(0, 50), (0, 60)])

        def axis(s):
            return LineString([(s['startX'], s['startY']), (s['endX'], s['endY'])])

        for v in result['addVias']:
            point = Point(v['x'], v['y'])
            self.assertEqual((v['net'], v['diameter'], v['holeDiameter']), ('A', 24, 12))
            self.assertGreaterEqual(point.distance(hole)-7-6, 12.3)
            self.assertGreaterEqual(point.distance(hole)-7-12, 6.5)
            self.assertTrue(board.buffer(-18.5).covers(point))
            for wall in [long, *walls]:
                self.assertGreaterEqual(point.distance(axis(wall))-15, 6.5)
        action, = result['replaceLines']
        parts = action['newSegments']
        self.assertEqual(action['removeId'], 'l')
        self.assertIn(16, [s['layerId'] for s in parts])
        last = (0, 0)
        for s in parts:
            self.assertIn(s['layerId'], (1, 16, 17))
            self.assertEqual(axis(s).coords[0], last)
            last = axis(s).coords[-1]
            self.assertTrue(board.buffer(-9.5).covers(axis(s)))
            self.assertGreaterEqual(axis(s).distance(hole)-10, 6.5)
            if s['layerId'] == 1:
                for wall in [long, *walls]:
                    self.assertGreaterEqual(axis(s).distance(axis(wall))-6, 6.5)
        self.assertEqual(last, (37, 0))
        residual = 237-sum(axis(s).length for s in parts)
        self.assertTrue(0 <= residual <= 10)

    def test_offset_drop_avoids_drill_and_same_net_pad(self):
        jobs = [dict(explanation=dict(param=dict(type='DifferentPairLengthError',
                     width='200mil', shouldBe='10mil'),
                     errData=dict(net_P='A', net_N='B', value_P=22, value_N=222)))]
        short = dict(LINE, startX=0, endX=22)
        pad = dict(PAD, layerId=16, net='A', x=11, y=65, width=130, height=14)
        # At (-12, 12) the annulus clears this hole but the drills are only 12 mil apart.
        hole = dict(id='hole', x=-12, y=-12, holeDiameter=12, layerId=12)
        via = dict(VIA, x=150, diameter=18, net='C')
        profile = dict(layerPlan=[dict(id=i) for i in (1, 16, 17)])
        result = plan_repairs(jobs, [short], [via], [pad, hole], profile=profile,
                              board_polygon_mil=box(-60, -32, 180, 150))
        self.assertFalse(result['unresolved'])
        self.assertEqual(len(result['addVias']), 2)
        for v in result['addVias']:
            self.assertEqual(v['diameter'], 18)
            self.assertGreaterEqual(math.dist((v['x'], v['y']), (-12, -12))-12, 12.3)
        parts = result['replaceLines'][0]['newSegments']
        self.assertEqual([s['layerId'] for s in parts], [1, 17, 17, 17, 17, 17, 1])
        for v, s in zip(result['addVias'], (parts[0], parts[-2])):
            self.assertEqual((s['endX'], s['endY']), (v['x'], v['y']))
        length = sum(math.hypot(s['endX']-s['startX'], s['endY']-s['startY']) for s in parts)
        self.assertTrue(212 <= length <= 222)

    def check_compact_drop(self, lines, span, original, partial=False, vias=()):
        jobs = [dict(explanation=dict(param=dict(type='DifferentPairLengthError',
                     width='200mil', shouldBe='10mil'),
                     errData=dict(net_P='A', net_N='B', value_P=original,
                                  value_N=original+200)))]
        walls = [dict(LINE, id=str(y), startX=14, endX=21, startY=y, endY=y,
                      netName='C', width=4) for y in (-18, 24)]
        board = box(-36, -20, span+36, 65)
        options = dict(clearance_mil=4, margin_mil=.5, board_polygon_mil=board)
        if partial:
            first = plan_repairs(jobs, lines+walls, [], [], **options)
            self.assertGreater(first['unresolved'][0]['remainingMil'], 10)
            self.assertLess(first['unresolved'][0]['remainingMil'], 200)
            self.assertEqual(len(first['replaceLines'][0]['newSegments']), 3)
        result = plan_repairs(jobs, lines+walls, vias, [], profile=dict(
            layerPlan=[dict(id=1), dict(id=16)]), **options)
        self.assertFalse(result['unresolved'])
        self.assertEqual(len(result['addVias']), 2)
        actions = result['replaceLines']
        self.assertCountEqual([r['removeId'] for r in actions], [s['id'] for s in lines])
        self.assertTrue(all(not r['newSegments'] for r in actions[1:]))
        parts = actions[0]['newSegments']
        self.assertEqual({s['layerId'] for s in parts}, {16})
        self.assertGreaterEqual(len(parts), 13)
        total = 0
        last = (0, 0)
        for s in parts:
            self.assertNotIn('id', s)
            self.assertEqual((s['startX'], s['startY']), last)
            end = (s['endX'], s['endY'])
            self.assertTrue(board.buffer(-7.5).covers(LineString([last, end])))
            if vias:
                self.assertTrue(box(-17, 0, 53, 60).covers(LineString([last, end])))
            total += math.dist(last, end)
            last = end
        self.assertEqual(last, (span, 0))
        self.assertTrue(0 <= original+200-total <= 10)

    def test_drop_short_chain_under_ceiling(self):
        y = math.sqrt(15**2-10.5**2)
        points = [(0, 0), (10.5, y), (25.5, y), (36, 0)]
        lines = [dict(LINE, id=str(i), startX=x, startY=y, endX=u, endY=v, width=4)
                 for i, ((x, y), (u, v)) in enumerate(zip(points, points[1:]))]
        self.check_compact_drop(lines, 36, 45)

    def test_drop_in_70_by_60_window(self):
        y = math.sqrt(15**2-10.5**2)
        points = [(0, 0), (10.5, y), (25.5, y), (36, 0)]
        lines = [dict(LINE, id=str(i), startX=x, startY=y, endX=u, endY=v, width=3)
                 for i, ((x, y), (u, v)) in enumerate(zip(points, points[1:]))]
        via = dict(VIA, x=-25, y=-8, diameter=10, holeDiameter=5, net='C')
        self.check_compact_drop(lines, 36, 45, vias=[via])

    def test_drop_splices_partial_meander(self):
        self.check_compact_drop([dict(LINE, startX=0, endX=35, width=4)], 35, 35, True)

    def test_shared_elbow(self):
        lines = [dict(LINE, startX=-70, endX=0, startY=13.9, endY=13.9),
                 dict(LINE, id='k', startX=.2, startY=13.9, endX=60, endY=73.7)]
        jobs = finding('SMD Pad to Track', 'l') + finding('SMD Pad to Track', 'k')
        result = plan_repairs(jobs, lines, [], [PAD])
        self.assertFalse(result['unresolved'])
        left, right = [a['newSegments'][0] for a in result['replaceLines']]
        self.assertEqual((left['endX'], left['endY']), (right['startX'], right['startY']))
        self.assertGreaterEqual(left['endY'], 16.5)
        self.assertEqual(lines[0]['endY'], 13.9)
        for pads, vias in [([PAD, dict(PAD, id='pin', net='A', y=14)], []),
                           ([PAD], [dict(VIA, x=0, y=14)])]:
            self.assertFalse(plan_repairs(jobs, lines, vias, pads)['replaceLines'])

    def check_pair(self, lengths, skew, board, pads):
        lines = [dict(LINE, id=str(i), startX=sum(lengths[:i]), endX=sum(lengths[:i+1]),
                      netName='USB_DP') for i, length in enumerate(lengths)]
        lines.append(dict(LINE, id='minus', startX=0, endX=sum(lengths)+skew,
                          startY=-40, endY=-40, netName='USB_DM'))
        exp = dict(param=dict(type='DifferentPairLengthError', width='215.9mil', shouldBe='<=10mil'),
                   errData=dict(net_P='USB_DP', net_N='USB_DM', value_P=29.296, value_N=50.883))
        jobs = [dict(name='Differential Pair Error', list=[dict(items=[dict(explanation=exp)])])]
        result = plan_repairs(jobs, lines, [], pads, board_polygon_mil=board)
        self.assertFalse(result['unresolved'])
        self.assertEqual(len(result['replaceLines']), len(lengths))
        axes = []
        last = (0, 0)
        for action in result['replaceLines']:
            for part in action['newSegments']:
                self.assertEqual(last, (part['startX'], part['startY']))
                end = part['endX'], part['endY']
                axis = LineString([last, end])
                self.assertTrue(board.buffer(-9).covers(axis))
                for pad in pads:
                    x, y = pad['x'], pad['y']
                    self.assertGreaterEqual(axis.distance(box(x-6, y-6, x+6, y+6)), 10.5)
                for other in axes[:-1]:
                    self.assertGreaterEqual(axis.distance(other), 12.5)
                axes.append(axis)
                last = end
        self.assertEqual(last, (sum(lengths), 0))
        self.assertLessEqual(abs(sum(axis.length for axis in axes)-sum(lengths)-skew), 4.5)
        return len(axes)

    def test_single_fold(self):
        self.assertEqual(self.check_pair([150], 75, box(-20, -60, 250, 80), []), 9)

    def test_short_ramps_and_board_inset(self):
        self.assertEqual(self.check_pair([45], 13, box(-20, -60, 100, 20), []), 3)
        board = [(0, -12), (120, -12), (120, 12), (0, 12)]
        result = plan_repairs([], [LINE], [], [], wire_audit=AUDIT, board_polygon_mil=board)
        self.assertTrue(result['unresolved'])
        self.assertFalse(result['replaceLines'] or result['widenLines'])

    def test_fine_pitch_fanout_stepped_widening_and_audit_convergence(self):
        from src.project import wiring
        # 55 mil +5V trace at 5 mil running alongside a full fine-pitch row of foreign GND pads at y=16 mil
        # (foreign pad edges at y=11 mil -> with gap=6.5 mil, trace half <= 4.5 -> max safe width = 9 mil)
        line = dict(id='fp1', startX=0.0, startY=0.0, endX=55.0, endY=0.0, layerId=2, width=5.0, netName='+5V')
        pads = [
            dict(id='p_pwr', net='+5V', layerId=2, x=0.0, y=0.0, width=10.0, height=10.0, angle=0),
            dict(id='p_gnd1', net='GND', layerId=2, x=12.0, y=16.0, width=10.0, height=10.0, angle=0),
            dict(id='p_gnd2', net='GND', layerId=2, x=28.0, y=16.0, width=10.0, height=10.0, angle=0),
            dict(id='p_gnd3', net='GND', layerId=2, x=44.0, y=16.0, width=10.0, height=10.0, angle=0),
        ]
        profile = dict(adaptiveWidth=True, trackMinMil=5.0, defaultsMil=dict(spacing=6.0),
                       widthBasis={'+5V': dict(widthMil=12.0, reason='power')}, pairs=[])
        # Round 1: 5 mil can safely widen (to 9 mil), so audit flags widthViolation
        wa1 = wiring.audit([line], profile, pads=pads, clearance_mil=6.0)
        self.assertFalse(wa1['passed'])
        actions = plan_repairs([], [line], [], pads, wire_audit=wa1, clearance_mil=6.0)
        self.assertEqual(len(actions['widenLines']), 1)
        new_w = actions['widenLines'][0]['newWidth']
        self.assertGreater(new_w, 5.0)
        self.assertLess(new_w, 12.0)
        # Round 2: at maximized safe width (9 mil), +1 mil (10 mil) violates foreign pad clearance -> audit passes!
        widened = dict(line, width=new_w)
        wa2 = wiring.audit([widened], profile, pads=pads, clearance_mil=6.0)
        self.assertTrue(wa2['passed'])
        self.assertEqual(wa2['widthViolations'], [])
        self.assertEqual(wa2['neckDownSegments'][0]['reason'], 'fine_pitch_pad_fanout_clearance_limit')

    def test_pair_width_fallback_and_blocked_route(self):
        exp = dict(param=dict(type='DifferentPairLengthError', width='75mil', shouldBe='<=10mil'),
                   errData=dict(net_P='B', net_N='A', value_P=50.883, value_N=29.296))
        jobs = [dict(explanation=exp)]
        result = plan_repairs(jobs, [LINE], [], [])
        self.assertFalse(result['unresolved'])
        parts = result['replaceLines'][0]['newSegments']
        self.assertAlmostEqual(sum(math.hypot(s['endX']-s['startX'], s['endY']-s['startY'])
                                   for s in parts), 155)
        result = plan_repairs(jobs, [LINE], [], [], board_polygon_mil=box(0, -9, 120, 9))
        self.assertTrue(result['unresolved'])
        self.assertFalse(result['replaceLines'])

    def test_partial_multi_fold(self):
        self.assertGreater(self.check_pair([140, 140], 220, box(-20, -60, 490, 59),
                                           [dict(PAD, x=190, y=45)]), 18)

    def test_slot_same_net(self):
        slot = dict(PAD, net='A', holeWidth=10, holeHeight=40, angle=90, layerId=12)
        via = dict(VIA, x=30)
        result = plan_repairs(finding('Hole to Hole'), [], [via], [slot])
        action = result['moveVias'][0]
        self.assertGreaterEqual(math.dist((action['newX'], action['newY']), (15, 0)), 24.311)
        self.assertEqual(via['x'], 30)

    def test_two_vias(self):
        result = plan_repairs(finding('Hole to Hole', blocker='b'), [], [VIA, dict(VIA, id='b', x=0)], [])
        self.assertEqual(result['summary']['moveVias'], 1)
        self.assertFalse(result['unresolved'])

    def test_via_reattaches(self):
        param = dict(minDistance='4mil', shouldBe='>= 8mil')
        second = dict(LINE, id='k', layerId=2, startX=60, endX=20.4)
        action = plan_repairs(finding('SMD Pad to Via', param=param), [LINE, second], [VIA], [PAD])['moveVias'][0]
        self.assertAlmostEqual(action['newX'], 25.5, places=3)
        self.assertEqual(action['updatedLines'][0]['startX'], action['newX'])
        self.assertEqual(action['updatedLines'][1]['endX'], action['newX'])
        self.assertEqual(LINE['startX'], 20)

    def test_unsafe_attached_line(self):
        wall = dict(PAD, id='wall', x=60, height=100)
        result = plan_repairs(finding('SMD Pad to Via'), [LINE], [VIA], [PAD, wall])
        self.assertFalse(result['moveVias'])
        self.assertTrue(result['unresolved'])

    def test_detour(self):
        line = dict(LINE, startX=-50, endX=50, startY=14, endY=14)
        result = plan_repairs(finding('SMD Pad to Track', 'l'), [line], [], [PAD])
        parts = result['replaceLines'][0]['newSegments']
        self.assertEqual(len(parts), 3)
        last = (-50, 14)
        for part in parts:
            self.assertEqual(last, (part['startX'], part['startY']))
            end = part['endX'], part['endY']
            self.assertGreaterEqual(LineString([last, end]).distance(box(-6, -6, 6, 6)), 10.5)
            last = end
        self.assertEqual(last, (50, 14))

    def test_pinned_conflict(self):
        line = dict(LINE, startX=0)
        result = plan_repairs(finding('SMD Pad to Track', 'l'), [line], [], [PAD])
        self.assertTrue(result['unresolved'])
        self.assertFalse(result['replaceLines'])

    def test_widen(self):
        pad = dict(PAD, x=40, layerId=2)
        result = plan_repairs([], [LINE], [], [pad], wire_audit=AUDIT)
        self.assertEqual(result['widenLines'], [dict(id='l', oldWidth=6, newWidth=20)])

    def test_neck(self):
        pad = dict(PAD, x=20, y=17)
        result = plan_repairs([], [LINE], [], [pad], wire_audit=AUDIT)
        narrow, wide = result['replaceLines'][0]['newSegments']
        self.assertLessEqual(narrow['endX']-20, 35)
        self.assertEqual(narrow['endX'], wide['startX'])
        self.assertEqual((narrow['width'], wide['width']), (6, 20))

    def test_blocked_widen(self):
        result = plan_repairs([], [LINE], [], [dict(PAD, x=60, y=17)], wire_audit=AUDIT)
        self.assertEqual(result['summary']['unresolved'], 1)
        self.assertFalse(result['widenLines'] or result['replaceLines'])

    def test_missing_objects(self):
        result = plan_repairs(finding('Hole to Hole'), [], [], [], wire_audit=AUDIT)
        self.assertEqual(len(result['unresolved']), 2)

    def test_locked_attachment(self):
        result = plan_repairs(finding('SMD Pad to Via'), [dict(LINE, locked=True)], [VIA], [PAD])
        self.assertFalse(result['moveVias'])
        self.assertEqual(len(result['unresolved']), 1)

    def test_unplated_slot(self):
        slot = dict(id='p', x=0, y=0, layerId=12, holeWidth=12, holeHeight=36)
        result = plan_repairs(finding('Hole to Hole'), [], [VIA], [slot])
        action = result['moveVias'][0]
        self.assertGreaterEqual(action['newX'], 25.31)

    def test_foreign_track_limits_width(self):
        other = dict(LINE, id='b', netName='B', startY=16, endY=16)
        result = plan_repairs([], [LINE, other], [], [], wire_audit=AUDIT)
        self.assertTrue(result['unresolved'])
        self.assertFalse(result['widenLines'] or result['replaceLines'])
