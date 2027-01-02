import base64
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from test_shrink_resolve import fixture
from src.parts.builtin_catalog import builtin_catalog
from src.parts.shrink import _catalog, analyze_shrink, load_replacements, resolve_shrink
from src.project.pipeline import pipeline
from src.views.report import generate_report


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir())/uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree,self.root)
        self.out = self.root/'report.html'

    def library(self):
        self.src = fixture(self.root/'source',True)
        self.lib = self.root/'library'
        fixture(self.lib,False)
        path = self.lib/'sch/Main/Parts.esch2'
        text = path.read_text('utf8').replace('"C1"','"C25744"').replace('"C2"','"C1546"')
        path.write_text(text.replace('MnewR7','0402WGF1002TCE').replace('MnewC1','0402CG101J500NT'),'utf8')

    def test_rules(self):
        from src.parts.builtin_catalog import builtin_compact_chips, builtin_leds
        rules = builtin_catalog()['rules']
        self.assertGreaterEqual(len(rules),110)
        self.assertEqual(len(_catalog(Path('builtin'))[1]),len(rules))
        for key in ('value','lcsc','mpn'):
            self.assertEqual(len({r[key] for r in rules}),len(rules))
        for r in rules:
            self.assertEqual(r['targetPackage'],'0402')
            self.assertRegex(r['lcsc'],r'^C[0-9]+$')
            self.assertRegex(r['mpn'],r'^[A-Z0-9._/-]+$')
        rules[0].clear()
        self.assertTrue(builtin_catalog()['rules'][0])
        leds = builtin_leds()
        self.assertTrue({'red','green','blue','yellow','white'} <= leds.keys())
        chips = builtin_compact_chips()
        self.assertGreaterEqual(len(chips),8)

    def test_resolve(self):
        self.library()
        plan = analyze_shrink(self.src,include_review=True)
        for i,opts in enumerate([dict(catalog='builtin'),dict(builtin_catalog=True)]):
            result = resolve_shrink(plan,out=self.root/str(i),library_project=self.lib,partial=True,**opts)
            self.assertEqual(result['unresolvedRefs'],['U1'])
            items = load_replacements(result)
            self.assertEqual(items['R7']['resolvedLcsc'],'C25744')
            self.assertEqual(items['C1']['resolvedLcsc'],'C1546')

    def test_override(self):
        src = fixture(self.root/'source',True)
        lib = self.root/'lib'
        fixture(lib,False)
        custom = dict(refs={'C1':dict(lcsc='C2')},
                      rules=[dict(targetPackage='0402',value='10K',lcsc='C1')])
        self.assertEqual(len(_catalog(custom,use_builtin=True)[1]),len(builtin_catalog()['rules']))
        result = resolve_shrink(analyze_shrink(src,include_review=True),custom,self.root/'resolved',
                                builtin_catalog=True,partial=True,library_project=lib)
        self.assertEqual(result['summary']['approvedCount'],2)

    def test_pipeline(self):
        self.library()
        for i,opts in enumerate([dict(catalog='builtin'),dict(builtinCatalog=True)]):
            folder = self.root/str(i)
            cfg = dict(prune=dict(dropRefs=['U1']),defaultMechanical=True,build={},report=True,
                       shrink=dict(libraryProject=str(self.lib),partial=True,includeReview=True,**opts))
            result = pipeline(self.src,folder,cfg)
            self.assertEqual(result['exitCode'],0,result)
            self.assertEqual(result['stages']['report'],'passed')
            self.assertEqual(Path(result['reportHtml']),folder/'report.html')
            html = (folder/'report.html').read_text('utf8')
            for value in ('C25744','C1546','位号装配图','布局图','4 × M2'):
                self.assertIn(value,html)

    def test_partial(self):
        result = generate_report(self.out,title='A & B',inspect={'componentCount':8})
        self.assertEqual(result['bytes'],self.out.stat().st_size)
        html = self.out.read_text('utf8')
        self.assertIn('A &amp; B',html)
        self.assertIn('未提供',html)
        self.assertNotIn('100%',html.split('</style>')[1])
        with self.assertRaises(FileExistsError):
            generate_report(self.out)
        generate_report(self.out,overwrite=True)

    def test_discovery_and_security(self):
        inputs = {
            'inspect.json':dict(boardName='<script>X</script>',componentCount=4,boardMm=dict(width=40,height=20)),
            'reduced/shrink_plan.json':dict(droppedModules=['模块甲'],keptRefs=['A','B'],droppedRefs=['D','E'],
                                            warnings=['<img onerror="bad">']),
            'resolved/resolved-replacements.json':dict(items=[dict(ref='A',resolvedLcsc='C12345',resolvedMpn='MODEL')]),
            'layout.json':dict(sizeMm=[20,20],constraints=dict(mechanical=dict(screw='M2',cornerRadiusMm=2))),
            'project/build.json':dict(componentCount=2,stackup=dict(targetLayers=6,stackupCode='STACK',nominalThicknessMm=1.6),
                silkscreen=dict(placed=2),schDrcPassed=True,routed=True,connectionErrors=0,otherDrcErrors={'Clearance Error':11},
                wireAudit=dict(neckDownCount=7,widthViolations=['bad width']),tracksByLayer={'L15':12},
                trackCount=321,viaCount=47,rightAngleCount=0,pourSource='ground'),
            'mfg/export.json':{'pass':True,'gerber':dict(copperLayers=6,layers=['layer.GTL'],holes=72),
                'bom':dict(missingLcsc=['NO_CODE'],missingMpn=['NO_MPN']),'cpl':dict(outOfBounds=['OFF_BOARD']),
                'step':dict(components=2,present=['A'],missing=['NO_MODEL'])}}
        for name,value in inputs.items():
            path = self.root/name
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(value),'utf8')
        for name in ('preview.svg','project/assembly.svg'):
            (self.root/name).write_text('<svg onload="evil"><script>evil</script><rect onclick="evil"/>'
                                        '<image href="https://evil"/></svg>','utf8')
        result = generate_report(self.out,pipeline_dir=self.root)
        self.assertEqual(len(result['sections']),7)
        html = self.out.read_text('utf8')
        for value in ("default-src 'none'; style-src 'unsafe-inline'; img-src data:",'&lt;script&gt;',
                      '&lt;img','50.0%','模块甲','C12345','MODEL','2/2','100%','STACK','6 层','321 / 47',
                      'Clearance Error','11','bad width','L15','ground','layer.GTL','72','NO_CODE','NO_MPN',
                      'OFF_BOARD','NO_MODEL','1/2','需复核','实物打样'):
            self.assertIn(value,html)
        self.assertNotRegex(html,r'<script|https?://')
        images = re.findall('base64,([^"]+)',html)
        self.assertEqual(len(images),2)
        for payload in images:
            raw = base64.b64decode(payload)
            ET.fromstring(raw)
            self.assertNotIn(b'evil',raw)
            self.assertNotIn(b'script',raw)

    def test_bad_svg(self):
        path = self.root/'bad.svg'
        path.write_text('<svg>','utf8')
        with self.assertRaises(ET.ParseError):
            generate_report(self.out,preview_svg=path)
        self.assertFalse(self.out.exists())
