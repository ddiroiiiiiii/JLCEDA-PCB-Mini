import json
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from test_build import row
from src.parts.lcsc import empty_project
from src.parts.sync3d import sync_docs_3d, sync_project_3d
from src.project.build import build_project, documents
from src.project.fit import fit_project


def make_project(folder):
    project, _ = empty_project(folder)
    dev_overseas = {
        'Supplier Part': 'C131337',
        'Manufacturer Part': 'B2B-PH-K-S',
        '3D Model': '5cc63648eb1041ff813a836ee0942c91',
        '3D Model Title': 'CONN-TH_PH2.00-LI-2P',
        '3D Model Transform': '236,181,0,180,0,0,0,23,-137',
        'Symbol': 'sym1',
        'Footprint': 'fp1',
    }
    dev_domestic = {
        'Supplier Part': 'C907991',
        'Manufacturer Part': 'C0805',
        '3D Model': '8c88e81f49c6409b980720ec8953afb6|0819f05c4eef4c71ace90d822a990e87',
        '3D Model Title': 'C0805_L2.0-W1.3-H1.3',
        '3D Model Transform': '78,51,0,0,0,0,0,0,0',
        'Symbol': 'sym2',
        'Footprint': 'fp2',
    }
    dev_missing = {
        'Supplier Part': 'C2041716',
        'Manufacturer Part': '2.2uH',
        'Symbol': 'sym3',
        'Footprint': 'fp3',
    }
    libs = [
        row('DOCHEAD', 'dev1', docType='DEVICE', uuid='dev1'),
        row('META', 'META', attributes=dev_overseas),
        row('DOCHEAD', 'dev2', docType='DEVICE', uuid='dev2'),
        row('META', 'META', attributes=dev_domestic),
        row('DOCHEAD', 'dev3', docType='DEVICE', uuid='dev3'),
        row('META', 'META', attributes=dev_missing),
        row('DOCHEAD', 'sym1', docType='SYMBOL', uuid='sym1'),
        row('PART', 'p1', BBOX=[-20, -20, 20, 20]),
        row('PIN', 'pin1', partId='p1', x=-20, y=0, rotation=0, yAxisDirection='up'),
        row('ATTR', 'np1', parentId='pin1', key='Pin Number', value='1'),
        row('DOCHEAD', 'fp1', docType='FOOTPRINT', uuid='fp1'),
        row('FILL', 'body1', layerId=48, path=[[-20, 20, 'L', 20, 20, 20, -20, -20, -20]]),
        row('PAD', 'pad1', num='1', layerId=1, centerX=0, centerY=0,
            defaultPad=dict(width=12, height=12, padType='RECT')),
    ]
    (folder / 'pcb').mkdir()
    (folder / 'pcb/PCB1.epcb2').write_text(''.join(libs + [
        row('DOCHEAD', 'b', docType='PCB', uuid='board'),
        row('POLY', 'outline', layerId=11, path=['R', 0, 0, 1000, 600]),
        row('COMPONENT', 'c1', x=200, y=-100, layerId=1, angle=0, deviceUuid='dev1', footprintUuid='fp1',
            attrs=dict(Designator='CN1', Device='dev1', Footprint='fp1', **{'Unique ID': 'id1'})),
        row('PAD_NET', json.dumps(['PAD_NET', 'c1', '1', 'pad1']), padNet='N1'),
    ]), encoding='utf-8')
    with (folder / 'sch/Main/Parts.esch2').open('a', encoding='utf-8') as f:
        f.writelines(libs)
    return project


class Sync3DTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.proj = make_project(self.root / 'proj')

    def test_sync_project_3d_overseas_and_missing(self):
        queried = []

        def fake_lookup(codes, eda):
            queried.extend(codes)
            return {
                'C131337': {
                    'model': '8f6597c354734a188d803e769ef5de47|0819f05c4eef4c71ace90d822a990e87',
                    'title': 'CONN-TH_B2B-PH-K-S',
                    'transform': '232,177,0,0,0,0,0,22,-133',
                    'mpn': 'B2B-PH-K-S',
                }
            }

        res = sync_project_3d(self.proj, 'mock-eda', lookup=fake_lookup)
        # Domestic C907991 already has |libraryUuid, so only C131337 and missing C2041716 are queried.
        self.assertEqual(queried, ['C131337', 'C2041716'])
        self.assertEqual(res['updatedCodes'], ['C131337'])
        self.assertEqual(res['stillMissing3dCodes'], ['C2041716'])
        self.assertEqual(res['updatedDevices'], 2)  # once in PCB, once in SCH

        docs = documents(self.proj.parent)
        meta1 = next(v for h, v in docs['DEVICE', 'dev1'] if h['type'] == 'META')['attributes']
        self.assertEqual(meta1['3D Model'], '8f6597c354734a188d803e769ef5de47|0819f05c4eef4c71ace90d822a990e87')
        self.assertEqual(meta1['3D Model Title'], 'CONN-TH_B2B-PH-K-S')
        self.assertEqual(meta1['3D Model Transform'], '232,177,0,0,0,0,0,22,-133')

    def test_sync_preserves_transform_when_title_same(self):
        docs = documents(self.proj.parent)
        res = sync_docs_3d(docs, 'mock-eda', lookup=lambda codes, eda: {
            'C131337': {
                'model': 'newuuid|0819f05c4eef4c71ace90d822a990e87',
                'title': 'CONN-TH_PH2.00-LI-2P',  # identical title
                'transform': '999,999,0,0,0,0,0,0,0',
                'mpn': 'B2B-PH-K-S',
            }
        })
        self.assertEqual(res['updatedDevices'], 1)
        meta1 = next(v for h, v in docs['DEVICE', 'dev1'] if h['type'] == 'META')['attributes']
        self.assertEqual(meta1['3D Model'], 'newuuid|0819f05c4eef4c71ace90d822a990e87')
        # Keeps original transform because title matched.
        self.assertEqual(meta1['3D Model Transform'], '236,181,0,180,0,0,0,23,-137')

    def test_build_sync_3d_requires_eda(self):
        layout = fit_project(self.proj, {})
        with self.assertRaisesRegex(ValueError, '--sync-3d 需要 --eda'):
            build_project(self.proj, layout, self.root / 'out', no_schematic=True, sync_3d=True)

    def test_sync_updates_sch_page_attr_rows_and_aligns_pcb_stale_attrs(self):
        # Add a SCH_PAGE component whose 3D Model lives on separate ATTR rows (as in real .esch2 files),
        # plus stale PCB-only custom attributes (Standardization Check & datasheet param) absent from SCH.
        sch_path = self.proj.parent / 'sch/Main/Parts.esch2'
        sch_lines = sch_path.read_text(encoding='utf-8').splitlines(keepends=True)
        insert_at = next(i + 1 for i, ln in enumerate(sch_lines) if '"CANVAS"' in ln)
        comp_lines = [
            row('COMPONENT', 'sc1', partId='p1', x=100, y=100, rotation=0, isMirror=False, yAxisDirection='up', attrs={}),
            row('ATTR', 'sa1', parentId='sc1', key='Designator', value='CN1'),
            row('ATTR', 'sa2', parentId='sc1', key='Unique ID', value='id1'),
            row('ATTR', 'sa3', parentId='sc1', key='Device', value='dev1'),
            row('ATTR', 'sa4', parentId='sc1', key='Symbol', value='sym1'),
            row('ATTR', 'sa5', parentId='sc1', key='3D Model', value='5cc63648eb1041ff813a836ee0942c91'),
            row('ATTR', 'sa6', parentId='sc1', key='3D Model Title', value='CONN-TH_PH2.00-LI-2P'),
            row('ATTR', 'sa7', parentId='sc1', key='3D Model Transform', value='236,181,0,180,0,0,0,23,-137'),
        ]
        sch_path.write_text(''.join(sch_lines[:insert_at] + comp_lines + sch_lines[insert_at:]), encoding='utf-8')
        pcb_path = self.proj.parent / 'pcb/PCB1.epcb2'
        pcb_text = pcb_path.read_text(encoding='utf-8').replace(
            '"Unique ID":"id1"',
            '"Unique ID":"id1","Standardization Check":"true","Noise density(eN)":"3.5nV"',
        )
        pcb_path.write_text(pcb_text, encoding='utf-8')

        fake = lambda codes, eda: {
            'C131337': {
                'model': '8f6597c354734a188d803e769ef5de47|0819f05c4eef4c71ace90d822a990e87',
                'title': 'CONN-TH_B2B-PH-K-S',
                'transform': '232,177,0,0,0,0,0,22,-133',
                'mpn': 'B2B-PH-K-S',
            }
        }
        res = sync_project_3d(self.proj, 'mock-eda', lookup=fake)
        self.assertGreaterEqual(res['updatedInstances'], 1)
        sch_docs = documents(sch_path)
        sch_page = next(rows for (k, _), rows in sch_docs.items() if k == 'SCH_PAGE')
        attr_vals = {v['key']: v['value'] for h, v in sch_page if h['type'] == 'ATTR' and v.get('parentId') == 'sc1'}
        self.assertEqual(attr_vals['3D Model'], '8f6597c354734a188d803e769ef5de47|0819f05c4eef4c71ace90d822a990e87')
        self.assertEqual(attr_vals['3D Model Title'], 'CONN-TH_B2B-PH-K-S')
        self.assertEqual(attr_vals['3D Model Transform'], '232,177,0,0,0,0,0,22,-133')

        # Build with redraw and confirm PCB-only stale attrs are stripped while 3D attrs stay aligned.
        layout = fit_project(self.proj, {})
        out_dir = self.root / 'built'
        build_project(self.proj, layout, out_dir, redraw=True)
        built_pcb = next(rows for (k, _), rows in documents(out_dir / 'pcb/PCB1.epcb2').items() if k == 'PCB')
        comp_attrs = next(v['attrs'] for h, v in built_pcb if h['type'] == 'COMPONENT')
        self.assertNotIn('Standardization Check', comp_attrs)
        self.assertNotIn('Noise density(eN)', comp_attrs)
