import json
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid
from xml.etree import ElementTree

from src.parts.shrink import analyze_shrink, load_replacements
from src.project.fit import fit_project
from src.project.pipeline import pipeline
from src.project.sweep import sweep
from src.project.traces import audit_traces, plan_traces
from src.views.preview import render


class ShrinkTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.src = self.root / 'sample.eprj3'
        self.src.write_text('{}', encoding='utf8')
        (self.root / 'pcb').mkdir()
        self.footprints = []
        self.components = []

    def part(self, ref, package, value='', mpn='', net='A', size=(2, 1.25), count=2, other='GND'):
        def add(rows, kind, key, **data):
            rows.append(json.dumps(dict(type=kind, id=key)) + '||' + json.dumps(data) + '|\n')

        fp = 'fp-' + ref
        x, y = (v / .0508 for v in size)
        add(self.footprints, 'DOCHEAD', fp, docType='FOOTPRINT', uuid=fp)
        add(self.footprints, 'FILL', 'body', layerId=48, path=[[-x,y,'L',x,y,x,-y,-x,-y]])
        add(self.components, 'COMPONENT', ref, x=100, y=-100, layerId=1, angle=0,
            attrs={'Designator': ref, 'Footprint': fp, 'Supplier Footprint': package,
                   'Value': value, 'Manufacturer Part': mpn})
        for i in range(count):
            pin = str(i + 1)
            add(self.footprints, 'PAD', pin, layerId=1, num=pin,
                centerX=(2*i-count+1)*x/count, centerY=0,
                defaultPad=dict(width=20, height=20, padType='RECT'))
            add(self.components, 'PAD_NET', json.dumps(['PAD_NET', ref, pin, pin]),
                padNet=net if i == 0 else other)

    def analyze(self, **options):
        board = ['{"type":"DOCHEAD","id":"b"}||{"docType":"PCB","uuid":"board"}|\n',
                 '{"type":"POLY","id":"outline"}||{"layerId":11,"path":["R",0,0,500,400]}|\n']
        (self.root / 'pcb/sample.epcb2').write_text(
            ''.join(self.footprints + board + self.components), encoding='utf8')
        return analyze_shrink(self.src, **options)

    def test_classification(self):
        protected = [
            ('U1', 'QFN', '', 'STM32F103'), ('U2', '0805', '68mΩ 0.5W'),
            ('R1', '0805', '68mΩ 0.5W'), ('C1', '0805', '22µF'),
            ('L1', '0805', '15uH'), ('U3', 'POWER', '2.2uH'),
            ('C2', '0201', '10pF'), ('R2', '0805', '?'),
            ('J1', 'IPEX', '', '', 'MATCH'), ('C3', '0603', '10pF', '', 'MATCH'),
            ('U4', '0805', '68mΩ'), ('U5', 'R1206', '10Ω 1/2W'),
            ('U6', '0805', '', 'BLM21'), ('U7', 'QFN-2.54', '', '', 'A', (2, 2)),
        ]
        safe = [('R3', '0805', '10k'), ('R4', '0603', '47Ω'), ('C4', '0805', '100nF'),
                ('C5', '0603', '1µF'), ('LED1', '0603', 'RED'), ('R5', '0805', '0Ω', '', 'A', (2, 1.25), 2, 'B')]
        review = [
            ('R6', '0805', '0Ω', '', 'VCC'), ('C6', '0805', '4.7µF'),
            ('SW1', '6x6', '', '', 'A', (6, 6), 4),
            ('J2', 'HDR-2.54mm', '', '', 'A', (5.08, 2.54)),
            ('U8', '插件,P=5mm', '', '', 'A', (10, 8)),
            ('U9', '插件,P=2.54mm', '', 'PZ254', 'A', (5.08, 2.54)),
            ('U10', 'SOT-223', '', 'AMS1117', 'A', (6, 6), 3),
            ('D1', 'SOD-123', '', '', 'A', (3, 2)),
            ('U11', 'P=5.0mm', '', 'JL301', 'A', (10, 8)),
        ]
        groups = dict(protected=protected, safe=safe, review=review, keep=[('R7', '0402', '10k')])
        for rows in groups.values():
            for row in rows:
                self.part(*row)
        items = {p['ref']: p for p in self.analyze()['items']}
        for status, rows in groups.items():
            for ref, *_ in rows:
                with self.subTest(ref=ref):
                    item = items[ref]
                    self.assertEqual(item['status'], status, item['reason'])
                    self.assertEqual(item['approved'], status == 'safe')
        for ref in ('U2', 'U4', 'U5'):
            self.assertEqual(items[ref]['reason'], '采样、低阻或高功率电阻')
        for ref in ('U3', 'U6'):
            self.assertIn('电感或磁珠', items[ref]['reason'])
        for ref in ('U8', 'U9', 'U11'):
            self.assertGreater(items[ref]['savedAreaMm2'], 0)

    def test_identity_and_protection(self):
        self.part('U1', '0805', '68mΩ')
        data = self.analyze()
        for key, arg in [('sourceId', 'expected_source_id'), ('boardUuid', 'expected_board_uuid')]:
            with self.assertRaisesRegex(ValueError, key):
                load_replacements(data, **{arg: 'other'})
        item = data['items'][0]
        item['approved'] = True
        for override, reason in [(False, ''), (False, 'checked'), (True, ' ')]:
            item.update(overrideProtection=override, overrideReason=reason)
            with self.assertRaisesRegex(ValueError, 'protected'):
                load_replacements(data)
        item.update(overrideProtection=True, overrideReason='已复核功耗')
        self.assertIn('U1', load_replacements(data))

    def test_compact_board(self):
        for ref in ('R1', 'R2'):
            self.part(ref, '1206', '10k', size=(3.2, 1.6))
        data = self.analyze()
        path = self.root / 'replacements.json'
        path.write_text(json.dumps(data), encoding='utf8')
        size = [3, 4]
        constraints = dict(size=size, fixed={'R1': [1.5, 1, 0], 'R2': [1.5, 3, 0]})
        self.assertFalse(fit_project(self.src, constraints)['feasible'])
        layout = fit_project(self.src, constraints, replacements=path)
        self.assertTrue(layout['feasible'])
        self.assertEqual(layout['replacedRefs'], ['R1', 'R2'])
        self.assertTrue(layout['replacementsId'])
        routes = plan_traces(self.src, layout, replacements=path)
        self.assertTrue(routes['traces'])
        self.assertTrue(routes['audit']['passed'])
        self.assertTrue(audit_traces(self.src, layout, routes, replacements=path)['passed'])
        svg = render(self.src, layout, routes, replacements=path)
        self.assertEqual(ElementTree.fromstring(svg).tag, '{http://www.w3.org/2000/svg}svg')
        wrong = self.analyze(target_passive='0603')
        for func, args in [(plan_traces, ()), (audit_traces, (routes,))]:
            with self.assertRaises(ValueError):
                func(self.src, layout, *args, replacements=wrong)

        config = dict(replacements=str(path), constraints=dict(fixed=constraints['fixed']),
                      routing=dict(nets=['A', 'GND']))
        result = pipeline(self.src, self.root / 'run', dict(config, constraints=constraints))
        self.assertEqual(result['exitCode'], 0, result)
        self.assertEqual(result['stages']['audit'], 'passed')
        report = sweep(self.src, self.root / 'sweep', config, [tuple(size)])
        self.assertIsNotNone(report['bestRouted'])
