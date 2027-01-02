import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from src.project.build import build_project, verify_parts
from src.project.fit import fit_project
from src.project.geometry import (collect_geometry_warnings, footprint,
                                  is_through_hole, project_geometry, vertices)
from src.project.infer import infer_constraints
from src.project.inspect import board_outline, inspect_project
from src.project.prune import prune_project
from src.project.traces import inputs as trace_inputs


def _row(kind, ident, data, ticket=1):
    return json.dumps(dict(type=kind, id=ident, ticket=ticket)) + '||' + json.dumps(data) + '|\n'


def _basic_board_rows():
    rows = [
        _row('DOCHEAD', 'h', dict(docType='FOOTPRINT', uuid='fp_r')),
        _row('FILL', 'b', dict(layerId=48, path=['R', -30, 15, 60, 30, 0, 0])),
        _row('PAD', 'p1', dict(layerId=1, num='1', centerX=-20, centerY=0,
                               plated=True, defaultPad=dict(width=20, height=20, padType='RECT'))),
        _row('PAD', 'p2', dict(layerId=1, num='2', centerX=20, centerY=0,
                               plated=True, defaultPad=dict(width=20, height=20, padType='RECT'))),
        _row('DOCHEAD', 'h', dict(docType='FOOTPRINT', uuid='fp_u')),
        _row('FILL', 'bu', dict(layerId=48, path=['R', -60, 60, 120, 120, 0, 0])),
        _row('PAD', 'u1', dict(layerId=1, num='1', centerX=-40, centerY=0,
                               plated=True, defaultPad=dict(width=20, height=20, padType='RECT'))),
        _row('PAD', 'u2', dict(layerId=1, num='2', centerX=40, centerY=0,
                               plated=True, defaultPad=dict(width=20, height=20, padType='RECT'))),
        _row('PAD', 'u3', dict(layerId=1, num='3', centerX=0, centerY=40,
                               plated=True, defaultPad=dict(width=20, height=20, padType='RECT'))),
        _row('PAD', 'u4', dict(layerId=1, num='4', centerX=0, centerY=-40,
                               plated=True, defaultPad=dict(width=20, height=20, padType='RECT'))),
    ]
    return rows


class DirtyEpro2Test(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_duplicate_pin_blank_pad_net_compatible_and_real_conflict_rejected(self):
        # One duplicate pad on pin 4 has 'GND', another has '' (both orders tested)
        rows = _basic_board_rows() + [
            _row('DOCHEAD', 'h', dict(docType='PCB', uuid='board')),
            _row('POLY', 'outline', dict(layerId=11, path=['R', 0, 0, 800, 600, 0, 0])),
            _row('COMPONENT', 'u_id', dict(x=250, y=-250, layerId=1, angle=0,
                                           attrs={'Designator': 'U1', 'Footprint': 'fp_u',
                                                  'Manufacturer Part': 'STM32F103'})),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '1', 'u1']), dict(padNet='3V3')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '2', 'u2']), dict(padNet='SIG')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '3', 'u3a']), dict(padNet='')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '3', 'u3b']), dict(padNet='GND')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '4', 'u4a']), dict(padNet='GND')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '4', 'u4b']), dict(padNet='')),
            _row('COMPONENT', 'r_id', dict(x=550, y=-250, layerId=1, angle=0,
                                           attrs={'Designator': 'R1', 'Footprint': 'fp_r'})),
            _row('PAD_NET', json.dumps(['PAD_NET', 'r_id', '1', 'p1']), dict(padNet='3V3')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'r_id', '2', 'p2']), dict(padNet='SIG')),
        ]
        src = self.root / 'dup_blank.epru'
        src.write_text(''.join(rows), encoding='utf8')
        report = inspect_project(src)
        parts = {p['ref']: p for p in report['components']}
        self.assertEqual(parts['U1']['pinNets']['3'], 'GND')
        self.assertEqual(parts['U1']['pinNets']['4'], 'GND')
        self.assertEqual(len(report['warnings']), 2)
        self.assertTrue(any('U1.3' in w and 'GND' in w for w in report['warnings']))
        self.assertTrue(any('U1.4' in w and 'GND' in w for w in report['warnings']))

        # Native verify_parts also tolerates {net, ''} duplicate pads
        verify_parts(
            [dict(designator='U1', x=250, y=-250, rotation=0, pads=[
                dict(padNumber='1', net='3V3'), dict(padNumber='2', net='SIG'),
                dict(padNumber='3', net=''), dict(padNumber='3', net='GND'),
                dict(padNumber='4', net='GND'), dict(padNumber='4', net=''),
            ])],
            {'U1': (250 * 0.0254, 250 * 0.0254, 0)},
            {'U1': {'1': '3V3', '2': 'SIG', '3': 'GND', '4': 'GND'}},
            native=True,
        )

        # Distinct non-empty nets on the same pin MUST still raise a hard conflict error
        conflict_rows = rows + [
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '1', 'u1_short']), dict(padNet='5V')),
        ]
        bad = self.root / 'dup_conflict.epru'
        bad.write_text(''.join(conflict_rows), encoding='utf8')
        with self.assertRaisesRegex(ValueError, '焊盘网络冲突'):
            inspect_project(bad)

        with self.assertRaisesRegex(ValueError, '原生焊盘网络冲突'):
            verify_parts(
                [dict(designator='U1', x=0, y=0, rotation=0, pads=[
                    dict(padNumber='1', net='3V3'), dict(padNumber='1', net='5V'),
                ])],
                {'U1': (0, 0, 0)},
                {'U1': {'1': '3V3'}},
                native=True,
            )

    def test_pure_mechanical_hole_footprint_end_to_end(self):
        # Mirrors PIANO-H7 SCREW1: HOLE only, no 48-layer outline and no PAD
        rows = _basic_board_rows() + [
            _row('DOCHEAD', 'h', dict(docType='FOOTPRINT', uuid='fp_screw')),
            _row('HOLE', 'h1', dict(centerX=0, centerY=0, diameter=120)),
            _row('DOCHEAD', 'h', dict(docType='PCB', uuid='board')),
            _row('POLY', 'outline', dict(layerId=11, path=['R', 0, 0, 1000, 800, 0, 0])),
            _row('COMPONENT', 'u_id', dict(x=350, y=-350, layerId=1, angle=0,
                                           attrs={'Designator': 'U1', 'Footprint': 'fp_u',
                                                  'Manufacturer Part': 'STM32F103'})),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '1', 'u1']), dict(padNet='3V3')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '2', 'u2']), dict(padNet='SIG')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '3', 'u3']), dict(padNet='GND')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '4', 'u4']), dict(padNet='GND')),
            _row('COMPONENT', 'r_id', dict(x=650, y=-350, layerId=1, angle=0,
                                           attrs={'Designator': 'R1', 'Footprint': 'fp_r'})),
            _row('PAD_NET', json.dumps(['PAD_NET', 'r_id', '1', 'p1']), dict(padNet='3V3')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'r_id', '2', 'p2']), dict(padNet='SIG')),
            _row('COMPONENT', 's_id', dict(x=150, y=-150, layerId=1, angle=0,
                                           footprintUuid='fp_screw',
                                           attrs={'Designator': 'SCREW1'})),
        ]
        src = self.root / 'piano_like.epro2'
        with ZipFile(src, 'w') as z:
            z.writestr('project2.json', '{"title":"piano-like"}')
            z.writestr('main.epru', ''.join(rows))

        report = inspect_project(src)
        parts = {p['ref']: p for p in report['components']}
        self.assertTrue(parts['SCREW1']['nonElectrical'])
        self.assertEqual(parts['SCREW1']['footprint'], 'fp_screw')

        _, gparts, _, _ = project_geometry(src)
        sg = gparts['SCREW1']['geometry']
        self.assertTrue(sg['mechanicalOnly'])
        self.assertEqual(sg['fallbackOutline'], 'hole')
        self.assertEqual(sg['pads'], [])
        self.assertTrue(is_through_hole(sg))
        self.assertAlmostEqual(sg['box'][2] - sg['box'][0], 120 * 0.0254, places=4)
        self.assertTrue(any('SCREW1' in w for w in collect_geometry_warnings(gparts)))

        # Prune, infer, fit, traces.inputs, and build all succeed cleanly
        pruned = prune_project(src, self.root / 'pruned')
        self.assertIn('SCREW1', pruned['keptRefs'])
        self.assertTrue(any('SCREW1' in w for w in pruned['warnings']))

        inferred = infer_constraints(src)
        self.assertTrue(any('SCREW1' in w for w in inferred['warnings']))

        layout = fit_project(src, dict(size=[22, 18], gap=0.5))
        self.assertTrue(layout['feasible'])
        self.assertTrue(any('SCREW1' in w for w in layout['warnings']))

        c, pads, _ = trace_inputs(src, layout, 0)
        self.assertEqual(len(c['slots']), 1)  # SCREW1 hole kept as routing slot obstacle
        self.assertTrue(all(p['ref'] != 'SCREW1' for p in pads))

        built = build_project(src, layout, self.root / 'built', no_schematic=True)
        self.assertEqual(built['componentCount'], 3)

    def test_footprint_fallbacks_and_curved_48_outlines(self):
        # 1) Pad-only footprint missing layer 48 outline
        g_pad_only = footprint([
            ('PAD', '1', dict(layerId=1, num='1', centerX=-20, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='RECT'))),
            ('PAD', '2', dict(layerId=1, num='2', centerX=20, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='ROUND'))),
        ])
        self.assertEqual(g_pad_only['fallbackOutline'], 'pads')
        self.assertNotIn('mechanicalOnly', g_pad_only)
        self.assertEqual(g_pad_only['body'], g_pad_only['padBox'])

        # 1b) Pad + silkscreen footprint missing layer 48 (like community header/USB-C footprints)
        g_pad_silk = footprint([
            ('POLY', 's', dict(layerId=3, width=6, path=['R', -50, 50, 100, 100, 0, 0])),
            ('PAD', '1', dict(layerId=1, num='1', centerX=-20, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='RECT'))),
            ('PAD', '2', dict(layerId=1, num='2', centerX=20, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='RECT'))),
        ])
        self.assertEqual(g_pad_silk['fallbackOutline'], 'silkscreen')
        self.assertGreater(g_pad_silk['body'][3] - g_pad_silk['body'][1],
                           g_pad_silk['padBox'][3] - g_pad_silk['padBox'][1])

        # 2) Silkscreen-only logo/fiducial footprint (LINE records on layer 3)
        g_silk = footprint([
            ('LINE', 'l1', dict(layerId=3, startX=-40, startY=20, endX=40, endY=20, width=6)),
            ('LINE', 'l2', dict(layerId=3, startX=-40, startY=-20, endX=40, endY=-20, width=6)),
        ])
        self.assertTrue(g_silk['mechanicalOnly'])
        self.assertEqual(g_silk['fallbackOutline'], 'silkscreen')
        self.assertGreater(g_silk['box'][2] - g_silk['box'][0], 2.0)

        # 3) Curved / CIRCLE / LINE / rounded-R layer 48 outlines
        g_circle = footprint([
            ('POLY', 'c', dict(layerId=48, path=['CIRCLE', 0, 0, 100])),
            ('PAD', '1', dict(layerId=1, num='1', centerX=0, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='CIRCLE'))),
        ])
        self.assertNotIn('fallbackOutline', g_circle)
        self.assertAlmostEqual(g_circle['body'][2] - g_circle['body'][0], 200 * 0.0254, places=4)

        g_arc = footprint([
            ('POLY', 'a', dict(layerId=48, path=[-50, 50, 'L', 50, 50, 'ARC', -90, 50, -50, 'L', -50, -50, -50, 50])),
            ('PAD', '1', dict(layerId=1, num='1', centerX=0, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='RECT'))),
        ])
        self.assertNotIn('fallbackOutline', g_arc)
        self.assertGreater(g_arc['body'][2] - g_arc['body'][0], 100 * 0.0254)

        g_lines = footprint([
            ('LINE', 'e1', dict(layerId=48, startX=-50, startY=30, endX=50, endY=30)),
            ('LINE', 'e2', dict(layerId=48, startX=-50, startY=-30, endX=50, endY=-30)),
            ('PAD', '1', dict(layerId=1, num='1', centerX=0, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='RECT'))),
        ])
        self.assertNotIn('fallbackOutline', g_lines)
        self.assertAlmostEqual(g_lines['body'][3] - g_lines['body'][1], 60 * 0.0254, places=4)

        g_round_r = footprint([
            ('FILL', 'r', dict(layerId=48, path=['R', -50, 30, 100, 60, 0, 10])),
            ('PAD', '1', dict(layerId=1, num='1', centerX=0, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='RECT'))),
        ])
        self.assertAlmostEqual(g_round_r['body'][2] - g_round_r['body'][0], 100 * 0.0254, places=4)
        with self.assertRaisesRegex(ValueError, '暂不支持旋转或圆角矩形封装'):
            vertices(['R', -50, 30, 100, 60, 45, 0])

        # 4) specialPad per-layer union bounding box
        g_special = footprint([
            ('FILL', 'r', dict(layerId=48, path=['R', -50, 50, 100, 100, 0, 0])),
            ('PAD', '1', dict(layerId=12, num='1', centerX=0, centerY=0,
                              defaultPad=dict(width=20, height=20, padType='ELLIPSE'),
                              specialPad=[dict(layerId=2, padType='ELLIPSE', width=40, height=40)])),
        ])
        self.assertAlmostEqual(g_special['pads'][0]['width'], 40 * 0.0254, places=4)

        # 5) Completely empty footprint still raises
        with self.assertRaisesRegex(ValueError, '缺少 48 层外形或焊盘'):
            footprint([])

    def test_board_outline_quirks(self):
        # 1) Zero-length degenerate line + duplicate edge + microscopic 0.008mm (0.3 mil) gap
        doc = [
            ('LINE', 'deg', dict(layerId=11, startX=0, startY=0, endX=0, endY=0)),
            ('LINE', 'e1', dict(layerId=11, startX=0, startY=0, endX=400, endY=0)),
            ('LINE', 'e1_dup', dict(layerId=11, startX=400, startY=0, endX=0, endY=0)),
            ('LINE', 'e2', dict(layerId=11, startX=400.3, startY=0, endX=400, endY=-300)),
            ('LINE', 'e3', dict(layerId=11, startX=400, startY=-300, endX=0, endY=-300)),
            ('LINE', 'e4', dict(layerId=11, startX=0, startY=-300, endX=0, endY=0)),
        ]
        b = board_outline(doc)
        self.assertNotIn('outlineError', b)
        self.assertAlmostEqual(b['height'], 300 * 0.0254, places=3)

        # 2) Rounded rectangle board outline ['R', 0, 0, 500, 400, 0, 50]
        b_rr = board_outline([('POLY', 'rr', dict(layerId=11, path=['R', 0, 0, 500, 400, 0, 50]))])
        self.assertNotIn('outlineError', b_rr)
        self.assertAlmostEqual(b_rr['width'], 500 * 0.0254, places=3)
        self.assertIn('profile', b_rr)

        # 3) Circular board outline ['CIRCLE', 500, -500, 500]
        b_circ = board_outline([('POLY', 'cc', dict(layerId=11, path=['CIRCLE', 500, -500, 500]))])
        self.assertNotIn('outlineError', b_circ)
        self.assertAlmostEqual(b_circ['width'], 1000 * 0.0254, places=3)
        self.assertAlmostEqual(b_circ['height'], 1000 * 0.0254, places=3)
        self.assertAlmostEqual(b_circ['profile']['areaMm2'], 3.14159265 * (500 * 0.0254) ** 2, delta=0.5)

    def test_broken_multipin_electrical_part_without_nets_still_rejected(self):
        rows = _basic_board_rows() + [
            _row('DOCHEAD', 'h', dict(docType='PCB', uuid='board')),
            _row('POLY', 'outline', dict(layerId=11, path=['R', 0, 0, 800, 600, 0, 0])),
            _row('COMPONENT', 'u_id', dict(x=250, y=-250, layerId=1, angle=0,
                                           attrs={'Designator': 'U1', 'Footprint': 'fp_u',
                                                  'Manufacturer Part': 'STM32F103'})),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '1', 'u1']), dict(padNet='3V3')),
            _row('PAD_NET', json.dumps(['PAD_NET', 'u_id', '2', 'u2']), dict(padNet='GND')),
            _row('COMPONENT', 'r_id', dict(x=550, y=-250, layerId=1, angle=0,
                                           attrs={'Designator': 'R1', 'Footprint': 'fp_r'})),
        ]
        src = self.root / 'missing_nets.epru'
        src.write_text(''.join(rows), encoding='utf8')
        report = inspect_project(src)
        parts = {p['ref']: p for p in report['components']}
        self.assertFalse(parts['R1'].get('nonElectrical', False))
        with self.assertRaisesRegex(ValueError, '缺少焊盘网络 R1'):
            prune_project(src, self.root / 'pruned_bad')


if __name__ == '__main__':
    unittest.main()
