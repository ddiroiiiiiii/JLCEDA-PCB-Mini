import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from src.project.fit import constraints, fit_project, validate, conflict
from src.project.geometry import read_geometry, transform, footprint


def synthetic(path):
    rows = []
    def add(kind, key, **value):
        rows.append(json.dumps(dict(type=kind,id=key))+'||'+json.dumps(value)+'|\n')
    add('DOCHEAD','f',docType='FOOTPRINT',uuid='fp')
    add('FILL','shape',layerId=48,path=[[-50,25,'L',50,25,50,-25,-50,-25]])
    for n,x in enumerate((-40,40),1):
        add('PAD',str(n),layerId=1,num=str(n),centerX=x,centerY=0,
            defaultPad=dict(width=40,height=20,padType='RECT'))
    add('DOCHEAD','b',docType='PCB',uuid='board')
    add('POLY','outline',layerId=11,path=['R',0,0,500,400])
    for r in ('R1','R2','R3','R4'):
        add('COMPONENT',r,x=100,y=-100,layerId=1,angle=0,
            attrs={'Designator':r,'Footprint':'fp'})
        for n in ('1','2'):
            add('PAD_NET',json.dumps(['PAD_NET',r,n,n]),padNet='A' if n=='1' else 'GND')
    path.write_text(''.join(rows))


class FitTest(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name)/'sample.epru'
        synthetic(self.path)
        self.board,self.parts = read_geometry(self.path)

    def test_envelopes(self):
        g = self.parts['R1']['geometry']
        self.assertEqual(g['body'],(-1.27,-.635,1.27,.635))
        self.assertEqual(g['box'],(-1.524,-.635,1.524,.635))
        self.assertEqual(transform((-1,-2,3,4),5,6,90),(3,3,9,7))
        with self.assertRaises(ValueError):
            footprint([])

    def test_deterministic(self):
        config = dict(size=[10,9],fixed={'R1':[2,2,90]},keepouts=[[5,1,7,4]])
        a = fit_project(self.path,config)
        self.assertEqual(a,fit_project(self.path,config))
        self.assertTrue(a['feasible'])
        best = a['candidates'][0]
        self.assertEqual(best['poses']['R1'],(2,2,90))
        self.assertEqual(len(best['poses']),4)
        self.assertFalse(any(conflict(rect,(5,1,7,4),.2) for rect in best['boxes'].values()))
        self.assertFalse(fit_project(self.path,config,check_only=True)['feasible'])

    def test_limits(self):
        self.assertFalse(fit_project(self.path,dict(size=[1,1]))['feasible'])
        self.assertFalse(fit_project(self.path,dict(maxHeight=1))['feasible'])
        heights = dict.fromkeys(self.parts,1)
        self.assertTrue(fit_project(self.path,dict(maxHeight=1,heights=heights))['feasible'])
        heights['R2']=2
        self.assertFalse(fit_project(self.path,dict(maxHeight=1,heights=heights))['feasible'])

    def test_overhang_does_not_exempt_pads(self):
        config = dict(fixed={'R1':[1,3,0]},overhang=['R1'])
        d = fit_project(self.path,config)
        self.assertFalse(d['feasible'])
        self.assertIn(['R1','焊盘超出板边净距'],d['candidates'][0]['issues'])

    def test_boundary(self):
        self.assertFalse(conflict((0,0,1,1),(1.2,0,3,2),.2))
        self.assertTrue(conflict((0,0,1,1),(1.199,0,3,2),.2))
        c = constraints(dict(rotations=[90]),self.parts,[10,10])
        errors,_ = validate(self.parts,c,{'R1':(3,3,0)})
        self.assertIn(['R1','不允许的旋转角度'],errors)

    def test_reject_bad_input(self):
        for raw in [{'gap':-1},{'edge':float('inf')},{'height':4},{'rotations':[45]},
                    {'fixed':{'U1':[0,0,0]}},{'keepouts':[[2,2,1,1]]},{'size':[True,3]}]:
            with self.assertRaises(ValueError):
                fit_project(self.path,raw)
        with self.assertRaises(ValueError):
            fit_project(self.path,{},dict(keptRefs=['R1'],originalBoardMm={}))

    def test_plan(self):
        from src.project.inspect import inspect_project
        shrink = dict(sourceId=inspect_project(self.path)['sourceId'],keptRefs=['R1','R2'],originalBoardMm=self.board,targetSizeMm=[8,5])
        result = fit_project(self.path,{},shrink)
        self.assertEqual(result['sizeMm'],(8,5))
        self.assertEqual(result['componentCount'],2)

    def test_cli(self):
        def run(*args):
            return subprocess.run([sys.executable,'-B','pcb_mini.py','fit',self.path,*args],
                                  capture_output=True,text=True)
        target = self.path.with_suffix('.json')
        self.assertEqual(run('--check-only').returncode,1)
        self.assertEqual(run('--out',target).returncode,0)
        before = target.read_bytes()
        self.assertEqual(run('--out',target).returncode,2)
        self.assertEqual(before,target.read_bytes())

    def test_arbitrary_names_and_sizes(self):
        for count in (1,3,7):
            lines = self.path.read_text().splitlines()
            template = [s for s in lines if 'R1' in s]
            header = [s for s in lines if not any(r in s for r in ('R1','R2','R3','R4'))]
            refs = [f'SENSOR|{i}' for i in range(count)]
            sample = self.path.with_name(f'{count}.epru')
            sample.write_text('\n'.join(header+[s.replace('R1',r) for r in refs for s in template]))
            d = fit_project(sample,{'size':[16,12]})
            self.assertTrue(d['feasible'])
            self.assertEqual(set(d['candidates'][0]['poses']),set(refs))

    def test_pin_wirelength(self):
        from src.project.optimize import hpwl, pin_offsets
        off = pin_offsets(self.parts)
        # Both pins on net A face inward after R2 is turned.
        self.assertAlmostEqual(hpwl(off,{'R1':(0,0,180),'R2':(5,0,0)}),5-80*.0254)
        self.assertEqual(hpwl(off,{'R1':(0,0,0),'R2':(5,0,0)}),5)
        d = fit_project(self.path,{})
        by_name = {a['method']:a for a in d['candidates']}
        improved = [a for k,a in by_name.items() if k.endswith('+refine')]
        self.assertTrue(improved)
        for a in improved:
            self.assertEqual(a['issues'],[])
            self.assertLess(a['hpwlMm'],by_name[a['method'].split('+')[0]]['hpwlMm'])
