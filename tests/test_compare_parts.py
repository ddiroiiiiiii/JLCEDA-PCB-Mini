import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from src.parts.compare import compare_parts, template


class CompareTest(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.bom = self.root/'bom.csv'
        self.catalog = self.root/'alternatives.csv'
        self.bom.write_text('Ref,Value,MPN,Qty,Width_mm,Length_mm,Pinout\n'
                            'CAP7,100nF,A,1,1,2,AB\nModule|A,,B,1,,,IO\nD1,,D,0,,,\n')
        self.header = 'Ref,Value,MPN,LCSC,Width_mm,Length_mm,MaxHeight_mm,Voltage_V,Pinout\n'
        self.data = ('CAP7,100nF,X,C101,0.5,1,0.6,25,AB\n'
                     'CAP7,100nF,Y,C102,0.5,1,0.5,16,AB\n'
                     'CAP7,100nF,Z,C103,0.4,1,0.4,6.3,AB\n'
                     'Module|A,,B,C201,2,3,0.8,12,IO\n')
        self.catalog.write_text(self.header+self.data)
        self.config = dict(all=dict(match=['Pinout'],max={'MaxHeight_mm':.8}),
                           refs={'CAP7':dict(min={'Voltage_V':16})})

    def test_matching(self):
        d = compare_parts(self.bom,self.catalog,self.config)
        self.assertEqual(d['matchedCount'],2)
        cap = d['parts']['CAP7']
        self.assertEqual(cap['matched'],['C102','C101'])
        self.assertEqual(cap['areaReductionPercent'],75)
        self.assertEqual(cap['alternatives'][2]['status'],'rejected')
        self.assertEqual(d['parts']['Module|A']['matchField'],'MPN')
        self.assertIsNone(d['parts']['Module|A']['areaReductionPercent'])

    def test_missing_data(self):
        self.catalog.write_text(self.header+'CAP7,100nF,X,C109,1,1,,,AB\n')
        d = compare_parts(self.bom,self.catalog,self.config)
        self.assertEqual(d['unresolved'],['CAP7','Module|A'])
        x = d['parts']['CAP7']['alternatives'][0]
        self.assertEqual(x['status'],'unknown')
        self.assertEqual(x['missing'],['MaxHeight_mm','Voltage_V'])

    def test_mismatch(self):
        self.catalog.write_text(self.header+self.data.replace(',100nF,',',100NF,').replace(',,B,',',,C,'))
        self.assertEqual(compare_parts(self.bom,self.catalog)['matchedCount'],0)

    def test_constraints(self):
        self.config['all']['equal']={'Pinout':'IO'}
        self.assertEqual(compare_parts(self.bom,self.catalog,self.config)['unresolved'],['CAP7'])
        for config in [dict(refs={'r':{}}),dict(all={'bad':{}}),dict(all={'min':{'X':'nan'}})]:
            with self.assertRaises(ValueError):
                compare_parts(self.bom,self.catalog,config)

    def test_invalid_catalog(self):
        for text in [self.data+self.data,self.data.replace('0.6','-1'),self.data.replace('0.6','Infinity'),
                     self.data.replace('CAP7','U404'),self.data+',\n']:
            self.catalog.write_text(self.header+text)
            with self.assertRaises(ValueError):
                compare_parts(self.bom,self.catalog)

    def test_template(self):
        target = self.root/'template.csv'
        self.assertEqual(template(self.bom,target),2)
        with target.open(encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]['Pinout'],'AB')
        self.assertEqual(rows[1]['Width_mm'],'')
        with self.assertRaises(FileExistsError):
            template(self.bom,target)

    def test_cli(self):
        out = self.root/'output.json'
        def run(*args):
            return subprocess.run([sys.executable,'-B','pcb_mini.py','compare-parts','--bom',self.bom,
                                   '--catalog',self.catalog,*args],text=True,capture_output=True)
        self.assertEqual(run('--out',out).returncode,0)
        self.assertEqual(json.loads(out.read_text())['matchedCount'],2)
        self.assertEqual(run('--out',out).returncode,2)
        self.catalog.write_text(self.header)
        self.assertEqual(run().returncode,1)
