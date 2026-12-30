import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from test_project_fit import synthetic
from src.project.pipeline import pipeline


class PipelineTest(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.src = Path(t.name)/'test project.epru'
        self.out = self.src.parent/'run 1'
        synthetic(self.src)
        self.raw = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(),self.raw)

    def test_layout_only(self):
        result = pipeline(self.src,self.out,{})
        self.assertEqual(result['exitCode'],0)
        self.assertEqual(result['stages']['traces'],'skipped')
        self.assertFalse((self.out/'audit.json').exists())
        ElementTree.parse(self.out/'preview.svg')

    def test_pruning_routing_and_compare(self):
        config = dict(prune=dict(dropRefs=['R2']),constraints=dict(size=[10,10]),
                      routing=dict(nets=['A'],rules=dict(layers=2),compare=True))
        result = pipeline(self.src,self.out,config)
        self.assertEqual(result['exitCode'],0,result)
        self.assertEqual(result['componentCount'],3)
        self.assertTrue(result['warnings'])
        self.assertEqual(result['omitted'],['GND'])
        self.assertEqual(result['stages']['audit'],'passed')
        self.assertTrue((self.out/'reduced/pruned_bom.csv').exists())
        for name in result['artifacts']:
            self.assertTrue((self.out/name).is_file(),name)

    def test_layout_failure(self):
        result = pipeline(self.src,self.out,dict(constraints=dict(size=[1,1]),routing={}))
        self.assertEqual(result['failedStage'],'fit')
        self.assertEqual(result['exitCode'],1)
        self.assertEqual(result['stages']['traces'],'skipped')
        self.assertTrue((self.out/'layout.json').exists())
        self.assertFalse((self.out/'preview.svg').exists())

    def test_diagnostic_preview(self):
        result = pipeline(self.src,self.out,dict(routing=dict(nets=['A'],rules=dict(
                          limits={'A':{'maxLengthMm':.1}}))))
        self.assertEqual(result['failedStage'],'audit')
        self.assertEqual(result['exitCode'],1)
        self.assertIn('布线复验未通过',(self.out/'preview.svg').read_text())

    def test_bad_prune_keeps_inspection(self):
        result = pipeline(self.src,self.out,dict(prune=dict(dropRefs=['missing'])))
        self.assertEqual(result['exitCode'],2)
        self.assertEqual(result['failedStage'],'prune')
        self.assertTrue((self.out/'inspect.json').exists())
        self.assertFalse((self.out/'layout.json').exists())

    def test_bad_settings(self):
        for cfg in [dict(checkOnly='false'),dict(prune=dict(dropRefs='R1')),dict(unknown={}),
                    dict(routing=dict(nets=[])),dict(routing=dict(compare=True,candidate=2))]:
            with self.assertRaises(ValueError):
                pipeline(self.src,self.out,cfg)
            self.assertFalse(self.out.exists())

    def test_cli(self):
        cfg = self.src.with_suffix('.json')
        cfg.write_text('{"routing":{"nets":["A"]}}')
        args = [sys.executable,'-B','pcb_mini.py','pipeline',self.src,'--config',cfg,'--out',self.out]
        result = subprocess.run(args,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout)
        before = (self.out/'summary.json').read_bytes()
        self.assertEqual(json.loads(result.stdout)['sourceId'],json.loads(before)['sourceId'])
        self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
        self.assertEqual((self.out/'summary.json').read_bytes(),before)
