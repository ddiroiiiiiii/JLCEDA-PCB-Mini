from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from src.project.fit import fit_project
from src.project.geometry import read_geometry, transform
from src.project.infer import infer_constraints, merge_constraints
from src.project.pipeline import config_check, pipeline
from src.project.sweep import sweep


def source(path,items,duplicate=()):
    rows = []
    def add(kind,key,**data):
        rows.append(json.dumps(dict(type=kind,id=key))+'||'+json.dumps(data)+'|\n')

    for ref,x,y,angle,nets in items:
        add('DOCHEAD',ref,docType='FOOTPRINT',uuid=ref)
        length = 100 if ref in ('M1','J1') else 30
        add('FILL','body',layerId=48,path=['R',-length,20,2*length,40])
        if ref in duplicate:
            add('PAD','extra',num='1',layerId=1,centerX=0,centerY=15,
                defaultPad=dict(width=10,height=10,padType='RECT'))
        for i,net in enumerate(nets):
            add('PAD',str(i),num=str(i+1),layerId=1,centerX=20*i-10,centerY=0,
                defaultPad=dict(width=10,height=10,padType='RECT'))
    add('DOCHEAD','b',docType='PCB',uuid='board')
    add('POLY','outline',layerId=11,path=['R',0,0,1200,900])
    for ref,x,y,angle,nets in items:
        mpn = {'U1':'STM32','U2':'LDO','R9':'USB','C9':'HEADER'}.get(ref,'')
        add('COMPONENT',ref,x=x,y=-y,angle=angle,layerId=1,
            attrs={'Designator':ref,'Footprint':ref,'Manufacturer Part':mpn})
        for i,net in enumerate(nets,1):
            add('PAD_NET',json.dumps(['PAD_NET',ref,str(i),str(i)]),padNet=net)
    path.write_text(''.join(rows))


PORTS = [('M1',600,50,-90,['A','B']),('J1',50,450,180,['A','B']),
         ('USB1',600,850,0,['A','B']),('SW1',1150,200,0,['A','B']),
         ('J2',300,50,0,['A','B']),('J3',600,450,0,['A','B']),
         ('R9',50,200,0,['A','B']),('C9',50,300,0,['A','B'])]


class InferTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/'board.epru'
        source(self.path,PORTS)

    def test_ports(self):
        report = infer_constraints(self.path)
        c = report['constraints']
        self.assertEqual(c['overhang'],['J1','M1'])
        a = c['anchors']
        self.assertEqual(set(a),{'J1','M1','USB1','SW1','J2'})
        self.assertEqual(a['M1'],dict(centerX='source',top='source',angle=270))
        self.assertEqual(a['J1'],dict(left='source',centerY='source',angle=180))
        self.assertEqual(a['USB1']['bottom'],'source')
        self.assertLess(report['reasons']['overhang']['M1']['boxClearanceMm'],0)
        self.assertFalse(report['warnings'])
        self.assertTrue(infer_constraints(self.path,edge=1)['warnings'])

    def test_nearby(self):
        source(self.path,[('U1',400,400,0,['VDD','NRST','GND','IO']),
                          ('U2',800,400,0,['VIN','GND','VDD']),
                          ('C1',400,300,0,['VDD','GND']),('R1',400,550,0,['GND','NRST']),
                          ('C2',800,300,0,['VIN','GND']),('C3',50,50,0,['VDD','GND']),
                          ('C4',500,400,0,['GND','GND']),('R2',500,500,0,['IO','GND'])])
        report = infer_constraints(self.path)
        c = report['constraints']
        self.assertEqual(c['proximity'],[
            dict(ref='C1',pin='1',target='U1',targetPin='1',maxDistanceMm=3.54,metric='euclidean'),
            dict(ref='C2',pin='1',target='U2',targetPin='1',maxDistanceMm=3.54,metric='euclidean'),
            dict(ref='R1',pin='2',target='U1',targetPin='2',maxDistanceMm=4.81,metric='euclidean',sameSide=True)])
        self.assertEqual(report['reasons']['proximity']['R1'],dict(sourceDistanceMm=3.81,net='NRST'))
        self.assertTrue(fit_project(self.path,c)['feasible'])
        self.assertNotIn('proximity',infer_constraints(self.path,proximity_threshold=2)['constraints'])

    def test_ties_and_duplicate_pins(self):
        items = [('U2',400,500,0,['VIN','GND','VDD']),('U1',400,300,0,['VIN','GND']),
                 ('C1',400,400,0,['VIN','GND'])]
        source(self.path,items)
        self.assertEqual(infer_constraints(self.path)['constraints']['proximity'][0]['target'],'U1')
        source(self.path,items,duplicate=['U1'])
        self.assertEqual(infer_constraints(self.path)['constraints']['proximity'][0]['target'],'U2')
        source(self.path,items,duplicate=['C1'])
        self.assertNotIn('proximity',infer_constraints(self.path)['constraints'])

    def test_merge(self):
        c = infer_constraints(self.path)['constraints']
        c['proximity'] = [dict(ref='C1')]
        user = dict(fixed={'J1':[1,2,0]},anchors={'M1':None,'SW1':dict(left=3,top=4)},
                    proximity=[],edge=.3,overhang=['J1','J2'])
        before = deepcopy((c,user))
        result = merge_constraints(c,user)
        self.assertEqual((c,user),before)
        self.assertEqual(set(result['anchors']),{'SW1','USB1','J2'})
        self.assertEqual(result['anchors']['SW1'],user['anchors']['SW1'])
        self.assertEqual(result['overhang'],['J1','J2','M1'])
        self.assertEqual(result['proximity'],[])
        self.assertEqual(result['edge'],.3)
        self.assertNotIn('anchors',merge_constraints(c,dict(anchors=dict.fromkeys(c['anchors']))))

    def test_pipeline(self):
        out = self.root/'run'
        config = dict(infer=True,prune=dict(dropRefs=['J2'],autoClean=False),
                      constraints=dict(size=[26,20],anchors={'SW1':None}))
        summary = pipeline(self.path,out,config)
        self.assertEqual(summary['exitCode'],0,summary)
        self.assertIn('inferred.json',summary['artifacts'])
        inferred = json.loads((out/'inferred.json').read_text())
        self.assertNotIn('J2',inferred['constraints']['anchors'])
        self.assertIn('SW1',inferred['constraints']['anchors'])
        layout = json.loads((out/'layout.json').read_text())
        self.assertNotIn('SW1',layout['constraints']['anchors'])
        self.assertEqual(pipeline(self.path,self.root/'off',dict(infer=False,
            constraints=dict(anchors={'SW1':None})))['failedStage'],'fit')

    def test_warning(self):
        out = self.root/'warning'
        summary = pipeline(self.path,out,dict(infer={},constraints=dict(edge=1)))
        report = json.loads((out/'inferred.json').read_text())
        self.assertTrue(report['warnings'])
        self.assertTrue(set(report['warnings']).issubset(summary['warnings']))
        self.assertEqual(summary['failedStage'],'fit')

    def test_sweep(self):
        out = self.root/'scan'
        _,parts = read_geometry(self.path)
        result = sweep(self.path,out,dict(infer=dict(edgeThresholdMm=1)),[(26,20),(27,21)])
        self.assertEqual(len(result['cases']),2)
        for row in result['cases']:
            folder = out/row['folder']
            self.assertTrue((folder/'inferred.json').exists())
            layout = json.loads((folder/'layout.json').read_text())
            self.assertTrue(layout['feasible'])
            poses = layout['candidates'][0]['poses']
            self.assertEqual(poses['USB1'],[row['widthMm']/2,row['heightMm']-1.27,0])
            self.assertEqual(poses['M1'],[row['widthMm']/2,1.27,270])
            for ref in ('M1','J1'):
                l,t,r,b = transform(parts[ref]['geometry']['padBox'],*poses[ref])
                self.assertGreaterEqual(min(l,t,row['widthMm']-r,row['heightMm']-b),.2)

    def test_invalid(self):
        for cfg in (0,None,dict(unknown=1),dict(centerTolMm=True),dict(proximityFloorMm=0),
                    dict(edgeThresholdMm=-1),dict(proximityMarginMm=float('inf'))):
            with self.assertRaises(ValueError):
                config_check(dict(infer=cfg))
        for opts in (dict(edge=True),dict(proximity_floor=0),dict(center_tol=float('nan')),
                     dict(shrink={}),dict(shrink=dict(keptRefs=['M1'],sourceId='bad')),
                     dict(shrink=dict(keptRefs=['M1'],sourceId=infer_constraints(self.path)['sourceId']))):
            with self.assertRaises(ValueError):
                infer_constraints(self.path,**opts)

    def test_cli(self):
        def run(cmd,*args,code=0):
            p = subprocess.run([sys.executable,'pcb_mini.py',cmd,self.path,*args],capture_output=True,text=True)
            self.assertEqual(p.returncode,code,p.stderr)
            if not code:
                return json.loads(p.stdout)
        c = self.root/'constraints.json'
        self.assertEqual(run('infer','--out',c)['anchorCount'],5)
        self.assertTrue(run('fit','--constraints',c)['feasible'])
        before = c.read_bytes()
        run('infer','--out',c,'--full',code=2)
        self.assertEqual(c.read_bytes(),before)
        report = self.root/'report.json'
        run('infer','--board','board','--out',report,'--full')
        self.assertEqual(json.loads(report.read_text()),run('infer'))
        run('infer','--edge','nan',code=2)
        run('infer','--proximity-floor','0',code=2)
