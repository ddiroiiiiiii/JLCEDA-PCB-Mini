import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.project.fit import fit_project
from src.project.traces import inputs,plan_traces,audit_traces
from src.project.sweep import sweep
from test_project_fit import synthetic


class RelativePositionTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)/'test.epru'
        synthetic(self.src)

    def test_fixed_and_relative(self):
        cfg = dict(size=[20,15],fixed={'R1':[3,3,0]},
                   anchors={'R2':dict(right=3,bottom=4,angle=90),'R3':dict(centerX=-1,centerY=1)})
        result = fit_project(self.src,cfg)
        self.assertTrue(result['feasible'])
        self.assertEqual(set(result['constraints']['fixed']),{'R1'})
        for cand in result['candidates']:
            if not cand['issues']:
                self.assertEqual(cand['poses']['R1'],(3,3,0))
                self.assertEqual(cand['poses']['R2'],(17,11,90))
                self.assertEqual(cand['poses']['R3'],(9,8.5,0))
        self.assertEqual(cfg['fixed'],{'R1':[3,3,0]})

    def test_rotated_pin_as_datum(self):
        cfg = dict(size=[15,10],anchors={'R1':dict(pin=1,right=3,top=3,angle=90)})
        layout = fit_project(self.src,cfg)
        self.assertTrue(layout['feasible'])
        reloaded = json.loads(json.dumps(layout))
        c,pads,_ = inputs(self.src,reloaded,0)
        self.assertEqual(c['fixed']['R1'],(12,1.984,90))
        self.assertEqual(next(p['xy'] for p in pads if p['ref']=='R1' and p['pin']=='1'),(12,3))
        report = plan_traces(self.src,reloaded,selected=['A'])
        self.assertEqual(audit_traces(self.src,layout,report),report['audit'])
        reloaded['candidates'][0]['poses']['R1'][0] -= .01
        with self.assertRaisesRegex(ValueError,'固定锚点'):
            inputs(self.src,reloaded,0)

    def test_source_distances(self):
        cfg = dict(size=[16,14],anchors={'R1':dict(pin='2',right='source',bottom='source',angle=180)})
        layout = fit_project(self.src,cfg)
        _,pads,_ = inputs(self.src,layout,0)
        xy = next(p['xy'] for p in pads if p['ref']=='R1' and p['pin']=='2')
        self.assertEqual(xy,(6.856,6.38))

    def test_reject_incomplete_or_conflicting(self):
        for rule in [dict(right=2),dict(left=1,right=2,bottom=2),
                     dict(left=1,top=2,pin='9'),dict(top=True,left=1),dict(x=2,y=2)]:
            with self.assertRaises(ValueError):
                fit_project(self.src,dict(anchors={'R1':rule}))
        with self.assertRaises(ValueError):
            fit_project(self.src,dict(fixed={'R1':[3,4,0]},anchors={'R1':dict(left=3,top=4)}))

    def test_sweep_recomputes_each_size(self):
        out = self.src.parent/'scan'
        cfg = dict(constraints=dict(anchors={'R1':dict(right=3,centerY=0)}))
        result = sweep(self.src,out,cfg,[(13,11),(14,12)])
        for row in result['cases']:
            layout = json.loads((out/row['folder']/'layout.json').read_text())
            actual = layout['candidates'][0]['poses']['R1']
            self.assertEqual(actual,[row['widthMm']-3,row['heightMm']/2,0])

    def test_pad_check_remains_active(self):
        cfg = dict(overhang=['R1'],anchors={'R1':dict(left=.2,top=3)})
        result = fit_project(self.src,cfg)
        self.assertFalse(result['feasible'])
        self.assertIn(['R1','焊盘超出板边净距'],result['candidates'][0]['issues'])
