import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_build import row
from src.project.fit import fit_project
from src.project.recommend import extract_option, main, recommend_sizes


def _board_epru(path: Path, *, layers: int = 2, width_mil: int = 1300, height_mil: int = 1100):
    rows = [
        row('DOCHEAD', 'f_ic', docType='FOOTPRINT', uuid='fp_ic'),
        row('FILL', 's_ic', layerId=48, path=[[-90, 90, 'L', 90, 90, 90, -90, -90, -90]]),
        *[row('PAD', f'ip{i}', layerId=1, num=str(i), centerX=-60 + 40 * (i - 1), centerY=85,
              defaultPad=dict(width=18, height=28, padType='RECT')) for i in range(1, 5)],
        row('DOCHEAD', 'f_rc', docType='FOOTPRINT', uuid='fp_rc'),
        row('FILL', 's_rc', layerId=48, path=[[-25, 14, 'L', 25, 14, 25, -14, -25, -14]]),
        row('PAD', 'p1', layerId=1, num='1', centerX=-20, centerY=0,
            defaultPad=dict(width=18, height=20, padType='RECT')),
        row('PAD', 'p2', layerId=1, num='2', centerX=20, centerY=0,
            defaultPad=dict(width=18, height=20, padType='RECT')),
        row('DOCHEAD', 'b', docType='PCB', uuid='board1'),
        row('META', 'META', title='PCB1'),
        row('LAYER', 'l1', layerId=1, layerType='SIGNAL', use=True),
        row('LAYER', 'l2', layerId=2, layerType='SIGNAL', use=True),
    ]
    if layers >= 4:
        rows.extend([
            row('LAYER', 'l15', layerId=15, layerType='SIGNAL', use=True),
            row('LAYER', 'l16', layerId=16, layerType='SIGNAL', use=True),
        ])
    if layers >= 6:
        rows.extend([
            row('LAYER', 'l17', layerId=17, layerType='SIGNAL', use=True),
            row('LAYER', 'l18', layerId=18, layerType='SIGNAL', use=True),
        ])
    rows.append(row('POLY', 'outline', layerId=11, path=['R', 0, 0, width_mil, -height_mil]))
    rows.append(row('COMPONENT', 'U1', x=500, y=-450, layerId=1, angle=0,
                    attrs={'Designator': 'U1', 'Footprint': 'fp_ic', 'Value': 'MCU'}))
    for i, net in enumerate(('VCC3V3', 'SIG1', 'SIG2', 'GND'), 1):
        rows.append(row('PAD_NET', json.dumps(['PAD_NET', 'U1', str(i), f'ip{i}']), padNet=net))

    positions = [(320, -250), (680, -250), (320, -650), (680, -650), (500, -220), (500, -720)]
    for idx, (x, y) in enumerate(positions, 1):
        ref = f'C{idx}' if idx <= 4 else f'R{idx - 4}'
        rows.append(row('COMPONENT', ref, x=x, y=y, layerId=1, angle=0,
                        attrs={'Designator': ref, 'Footprint': 'fp_rc', 'Value': '100nF' if idx <= 4 else '10k'}))
        net1 = 'VCC3V3' if idx <= 4 else f'SIG{idx - 4}'
        rows.append(row('PAD_NET', json.dumps(['PAD_NET', ref, '1', 'p1']), padNet=net1))
        rows.append(row('PAD_NET', json.dumps(['PAD_NET', ref, '2', 'p2']), padNet='GND'))
    path.write_text(''.join(rows), encoding='utf-8')


class RecommendTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / 'board2l.epru'
        _board_epru(self.src, layers=2)

    def test_recommend_two_tracks_and_extract_round_trip(self):
        report = recommend_sizes(self.src, max_evals=10)
        self.assertEqual(report['sourceLayers'], 2)
        self.assertEqual(report['upgradedLayers'], 4)
        self.assertTrue(report['keepLayers'])
        self.assertTrue(report['upgradeLayers'])
        self.assertIn('不升层方案', report['markdown'])
        self.assertIn('+2 层升层方案', report['markdown'])

        for o in report['keepLayers']:
            self.assertTrue(o['id'].startswith('2L-'))
            self.assertEqual(o['targetLayers'], 2)
            self.assertEqual(o['flippedCount'], 0)
            self.assertGreater(o['reductionPct'], 0.0)
            self.assertEqual(o['buildFlags'], [])

        for o in report['upgradeLayers']:
            self.assertTrue(o['id'].startswith('4L-'))
            self.assertEqual(o['targetLayers'], 4)
            self.assertEqual(o['buildFlags'], ['--target-layers', '4', '--adaptive-width'])

        # Extract constraints from a recommended option and verify fit_project passes
        first_id = report['upgradeLayers'][0]['id']
        rec_json = self.root / 'recommend.json'
        c_out = self.root / 'selected_constraints.json'
        self.assertEqual(main([str(self.src), '--max-evals', '8', '--out', str(rec_json)]), 0)
        self.assertEqual(main(['--from-report', str(rec_json), '--select', first_id,
                               '--constraints-out', str(c_out)]), 0)
        loaded_c = json.loads(c_out.read_text(encoding='utf-8'))
        fit_res = fit_project(self.src, loaded_c)
        self.assertTrue(fit_res['feasible'])
        self.assertEqual(loaded_c['mechanical'], {'cornerRadiusMm': 2.0, 'screw': 'M2'})

    def test_six_layer_ceiling_and_errors(self):
        src6 = self.root / 'board6l.epru'
        _board_epru(src6, layers=6)
        report = recommend_sizes(src6, max_evals=8)
        self.assertEqual((report['sourceLayers'], report['upgradedLayers']), (6, 6))
        for o in report['upgradeLayers']:
            self.assertTrue(o['id'].startswith('6L-DS-'))
            self.assertEqual(o['buildFlags'], ['--adaptive-width'])

        with self.assertRaises(ValueError):
            extract_option(report, 'NON_EXISTENT')
        with self.assertRaises(ValueError):
            recommend_sizes(self.src, gap=0.05)
