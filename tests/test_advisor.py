import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zipfile

from src.project.advisor import analyze_board, discover_projects, evaluate_plan, execute_plan


def synthetic(root, with_resistor=False):
    (root / 'pcb').mkdir(parents=True)
    path = root / 'sample.eprj3'
    path.write_text('{"name":"Demo"}', encoding='utf8')
    rows = []

    def add(kind, key, **fields):
        rows.append(json.dumps(dict(type=kind, id=key)) + '||' + json.dumps(fields) + '|\n')

    add('DOCHEAD', 'f', docType='FOOTPRINT', uuid='fp')
    add('FILL', 'shape', layerId=48, path=[[-80, 60, 'L', 80, 60, 80, -60, -80, -60]])
    for pin, x in enumerate((-60, 60), 1):
        add('PAD', str(pin), layerId=1, num=str(pin), centerX=x, centerY=0,
            defaultPad=dict(width=30, height=20, padType='RECT'))
    add('DOCHEAD', 'b', docType='PCB', uuid='board')
    add('POLY', 'outline', layerId=11, path=['R', 0, 0, 1200, 1000])
    components = [
        ('U1', 'STM32', 300, -300, ['TX', 'GND']),
        ('LED1', 'LED', 300, -650, ['TX', 'GND']),
        ('USB1', 'TYPE-C', 800, -300, ['USB_D+', 'USB_D-']),
        ('U2', 'CH340', 800, -650, ['USB_D+', 'USB_D-']),
    ]
    if with_resistor:
        components.append(('R1', '10K', 500, -500, ['USB_D+', 'GND']))
    for ref, mpn, x, y, nets in components:
        add('COMPONENT', ref, x=x, y=y, layerId=1, angle=0,
            attrs={'Designator': ref, 'Footprint': 'fp', 'Manufacturer Part': mpn})
        for pin, net in enumerate(nets, 1):
            add('PAD_NET', json.dumps(['PAD_NET', ref, str(pin), str(pin)]), padNet=net)
    (root / 'pcb' / 'board.epcb2').write_text(''.join(rows), encoding='utf8')
    return path


class AdvisorTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / ('advisor-test-' + uuid.uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.src = synthetic(self.root / 'hardware' / 'demo')

    def test_discovery(self):
        for name in ('temp', '.venv', 'tests', 'node_modules'):
            (self.root / name).mkdir()
            (self.root / name / 'ignore.epru').touch()
        with zipfile.ZipFile(self.root / 'backup.epro2', 'w') as archive:
            archive.write(self.src.parent / 'pcb' / 'board.epcb2', 'demo.epru')
        projects = discover_projects(self.root)
        self.assertEqual([x['kind'] for x in projects], ['eprj3', 'epro2'])
        self.assertEqual(projects[0]['group'], '公开示例')
        self.assertEqual(Path(projects[0]['absPath']), self.src.resolve())

    def test_analysis(self):
        data = analyze_board(self.src, 'board')
        modules = {m['id']: m for m in data['modules']}
        core = modules['mcu_core']
        self.assertEqual(core['tier'], 'essential')
        self.assertFalse(core['removable'])
        self.assertEqual(core['areaMm2'], 12.39)
        self.assertEqual(core['maxPartMm'], [4.064, 3.048])
        self.assertEqual(core['pinCount'], 2)
        self.assertEqual(modules['usb_interface']['tier'], 'interface')
        self.assertEqual(modules['led_rgb']['tier'], 'optional')
        self.assertTrue(modules['led_rgb']['suggestedPrune'])
        self.assertFalse(any(m['defaultDrop'] for m in modules.values()))
        summary = data['essentialSummary']
        self.assertEqual(summary['essentialMinAreaMm2'], 24.8)
        self.assertEqual(summary['recommendedSquareMm'], 10)
        self.assertTrue(data['usbLinks'])
        json.dumps(data, allow_nan=False)

    def test_quick(self):
        result = evaluate_plan(self.src, dict(targetSize=[24, 20], candidate=999, sweepNearby=False))
        self.assertTrue(result['ok'], result['risks'])
        self.assertGreater(result['metrics']['layoutSuccessRatePct'], 0)
        self.assertIn('<svg', result['previewSvg'])
        routing = result['metrics']['routing']
        self.assertEqual(routing['totalNets'], 4)
        self.assertEqual(routing['mode'], 'quick')
        self.assertEqual(routing['routedNets'] + len(routing['unrouted']), 4)
        self.assertEqual(result['selectedCandidate'], 0)
        json.dumps(result, allow_nan=False)

    def test_full_pipeline_round_trip(self):
        for layers in (1, 2):
            with self.subTest(layers=layers):
                plan = evaluate_plan(self.src, dict(routeMode='full', routeLayers=layers,
                                                     infer=False, sweepNearby=False, focusNet='TX'))
                routing = plan['metrics']['routing']
                self.assertEqual(routing['omitted'], [])
                self.assertEqual(plan['config']['routing']['repairs'], 2 if layers == 2 else 0)
                out = self.root / f'full-{layers}'
                result = execute_plan(self.src, dict(outDir=out, config=plan['config']))
                self.assertIn('audit.json', result['artifacts'], result['summary'])
                self.assertEqual(result['summary']['missingLinks'], routing['missingLinks'])
                self.assertEqual(result['ok'], routing['passed'])

    def test_small(self):
        result = evaluate_plan(self.src, dict(targetSize=[5, 5]))
        self.assertEqual(result['status'], 'impossible')
        self.assertIn('area_overflow', [r['code'] for r in result['risks']])
        self.assertEqual(len(result['nearbySizes']), 4)
        self.assertEqual(result['metrics']['usableAreaMm2'], 16)

    def test_prune(self):
        opts = dict(dropModules=['led_rgb'], routeMode='none', sweepNearby=False)
        result = evaluate_plan(self.src, opts)
        self.assertEqual(result['shrink']['droppedRefs'], ['LED1'])
        self.assertIn('<svg', result['previewSvg'])
        opts['dropModules'] = ['usb_uart_bridge']
        for allow, level in [(False, 'error'), (True, 'warn')]:
            result = evaluate_plan(self.src, dict(opts, allowUsbDisconnect=allow))
            self.assertIn((level, 'usb_disconnect'), [(r['level'], r['code']) for r in result['risks']])
            self.assertIs(result['config']['prune']['allowUsbDisconnect'], allow)

    def test_auto_cleanup_and_keep_override(self):
        src = synthetic(self.root / 'cleanup', with_resistor=True)
        opts = dict(dropRefs=['USB1', 'U2'], routeMode='none', sweepNearby=False)
        cut = evaluate_plan(src, opts)
        self.assertIn('R1', cut['autoCleaned'])
        kept = evaluate_plan(src, dict(opts, keepRefs=['R1']))
        self.assertIn('R1', kept['shrink']['keptRefs'])
        self.assertFalse(kept['autoCleaned'])

    def test_mechanical(self):
        mechanical = dict(cornerRadiusMm=2.0, mountingHoles='M1.6')
        result = evaluate_plan(self.src, dict(mechanical=mechanical, routeMode='none', sweepNearby=False))
        self.assertTrue(result['ok'], result['risks'])
        self.assertEqual(result['config']['constraints']['mechanical'],
                         dict(cornerRadiusMm=2.0, screw='M1.6'))
        self.assertIn('<svg', result['previewSvg'])

    def test_execute(self):
        out = self.root / 'result'
        result = execute_plan(self.src, dict(outDir=out, routeMode='none'))
        self.assertTrue(result['ok'], result)
        for name in ('config.json', 'inspect.json', 'layout.json', 'preview.svg', 'summary.json'):
            self.assertIn(name, result['artifacts'])
            self.assertTrue((out / name).is_file())
        for invalid in (' ', out, self.src.parent / 'new'):
            with self.assertRaises(ValueError):
                execute_plan(self.src, dict(outDir=invalid))

    @patch('src.project.build.build_project', return_value={})
    def test_build_gate(self, build):
        execute_plan(self.src, dict(outDir=self.root / 'fail', config={'constraints': {'size': [5, 5]}},
                                    runBuild=True))
        build.assert_not_called()
        execute_plan(self.src, dict(outDir=self.root / 'ok', config={}, runBuild=True))
        build.assert_called_once()
