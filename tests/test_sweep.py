import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.project.sweep import sizes,sweep
from src.project.pipeline import pipeline
from test_project_fit import synthetic


class SweepTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)/'board.epru'
        synthetic(self.src)
        self.out = self.src.parent/'sweep'

    def test_exact_ranges(self):
        self.assertEqual(sizes(width=['1.1','1.3','.1'],height=[2,2,1]),[(1.1,2),(1.2,2),(1.3,2)])
        self.assertEqual(sizes([(3,5),(5,3),(3.0,5)]),[(3,5),(5,3)])
        for args in [dict(explicit=[(0,1)]),dict(explicit=[(1,'nan')]),
                     dict(width=[1,2,0],height=[1,2,1]),dict(width=[1,20,1],height=[1,20,1]),
                     dict(width=[1,2,1],explicit=[(1,2)])]:
            with self.assertRaises(ValueError):
                sizes(**args)

    def test_rank_and_csv(self):
        d = sweep(self.src,self.out,{},[(13,13),(1,1),(9,8)])
        self.assertEqual(d['bestFit']['areaMm2'],72)
        self.assertIsNone(d['bestRouted'])
        with (self.out/'cases.csv').open(encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([row['fit'] for row in rows],['failed','passed','passed'])
        self.assertTrue((self.out/d['bestFit']['folder']/'preview.svg').is_file())
        with self.assertRaises(FileExistsError):
            sweep(self.src,self.out,{},[(8,8)])

    def test_routing_failure_distinct_from_placement(self):
        d = sweep(self.src,self.out,dict(routing=dict(nets=['A'],rules=dict(
                  limits={'A':{'maxLengthMm':.1}}))),[(10,10),(11,11)],first=True)
        self.assertEqual(d['evaluated'],2)
        self.assertEqual(d['exitCode'],1)
        self.assertIsNotNone(d['bestFit'])
        self.assertIsNone(d['bestRouted'])

    def test_first_and_omitted(self):
        d = sweep(self.src,self.out,dict(routing=dict(nets=['A'])),[(1,1),(10,10),(11,11)],first=True)
        self.assertEqual(d['exitCode'],0)
        self.assertEqual(d['remaining'],1)
        self.assertEqual(d['omitted'],['GND'])
        self.assertEqual(d['bestRouted']['folder'],'case-0002')

    def test_bad_constraints(self):
        with self.assertRaisesRegex(ValueError,'constraints.size'):
            sweep(self.src,self.out,dict(constraints=dict(size=[2,2])),[(8,8)])
        self.assertFalse(self.out.exists())
        result = sweep(self.src,self.out,dict(prune=dict(dropRefs=['BAD'])),[(1,1),(2,2)])
        self.assertEqual(result['exitCode'],2)
        self.assertEqual(result['evaluated'],1)

    def test_detect_change(self):
        def edited(*args):
            self.src.write_text(self.src.read_text().replace('R1','X1'))
            return pipeline(*args)
        with patch('src.project.sweep.pipeline',side_effect=edited):
            result = sweep(self.src,self.out,{},[(8,8),(9,9)])
        self.assertEqual(result['exitCode'],2)
        self.assertIn('变化',result['cases'][0]['error'])
        self.assertIsNone(result['bestFit'])

    def test_cli(self):
        cmd = [sys.executable,'-B','pcb_mini.py','sweep',self.src,'--out',self.out,
               '--width','9','10','1','--height','9','10','1','--first']
        p = subprocess.run(cmd,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['requested'],4)
        self.assertEqual(json.loads((self.out/'sweep.json').read_text())['evaluated'],1)
