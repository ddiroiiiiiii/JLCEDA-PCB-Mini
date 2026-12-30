import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from src.project.fit import constraints, fit_project, pack, validate
from src.project.geometry import read_geometry
from src.project.sweep import sweep
from src.project.traces import audit_traces, plan_traces
from src.views.preview import render
from test_project_fit import synthetic


def rule(ref='R2',target='R1',limit=1.6,**kw):
    return dict(ref=ref,target=target,maxDistanceMm=limit,**kw)


def square(radius,*points):
    box = (-radius,-radius,radius,radius)
    pads = [dict(pin=str(i),center=pt) for i,pt in enumerate(points,1)]
    return dict(posMm=(0,0),rotation=0,pinNets={},
                geometry=dict(box=box,padBox=box,pads=pads))


class ProximityTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)/'test.epru'
        synthetic(self.src)
        self.board,self.parts = read_geometry(self.src)

    def test_supply_only(self):
        parts = {'C1':self.parts['R1'],'U1':self.parts['R2']}
        parts['C1']['pinNets'] = {'1':'VCC','2':'GND'}
        parts['U1']['pinNets'] = {'24':'VCC'}
        box = (-4,-4,4,4)
        parts['U1']['geometry'] = dict(box=box,padBox=box,pads=[dict(pin='24',center=(4,0))])
        for metric in ('euclidean','manhattan'):
            spec = rule('C1','U1',.8,pin=1,targetPin=24,metric=metric)
            cfg = dict(size=[20,16],fixed={'U1':[8,8,0]},proximity=[spec],rotations=[0])
            with patch('src.project.fit.project_geometry',return_value=(self.board,parts,'id','board')):
                layout = fit_project(self.src,cfg)
                self.assertEqual(layout,fit_project(self.src,cfg))
            best = layout['candidates'][0]
            self.assertTrue(layout['feasible'])
            self.assertEqual(best['hpwlMm'],0)
            self.assertEqual(best['poses']['C1'],(13.8,8,0))
            self.assertEqual(best['proximity'],[dict(spec,pin='1',targetPin='24',
                                                     distanceMm=.784,passed=True)])

    def test_active_priority(self):
        parts = {'U':square(2,(2,0),(0,2)),'C1':square(.5),'C2':square(.5),
                 'H1':square(1.5),'H2':square(1.5),'H3':square(1.5)}
        links = [rule('C1','U',1,targetPin=2),rule('C2','U',.7,targetPin=1)]
        for fixed in ({},{'U':[2.2,2.2,0]}):
            c = constraints(dict(rotations=[0],fixed=fixed,proximity=links),parts,[16,12])
            poses = pack(parts,c,0)
            self.assertEqual(list(poses)[:3],['U','C2','C1'])
            self.assertEqual(validate(parts,c,poses)[0],[])

    def test_face_inward_and_reserve_all_sides(self):
        parts = {'U':square(2,(-2,0),(2,0),(0,-2),(0,2)),'C1':square(.5)}
        parts['U']['geometry']['box'] = (-2,-2,2.00001,2)
        links = [rule('C1','U',.71,targetPin=1)]
        c = constraints(dict(rotations=[0,180],proximity=links),parts,[14,12])
        poses = pack(parts,c,0)
        self.assertEqual(poses['U'][2],180)
        self.assertEqual(validate(parts,c,poses)[0],[])
        parts['U']['geometry']['box'] = (-2,-2,2,2)
        for i in range(2,5):
            parts[f'C{i}'] = square(.5)
            links.append(rule(f'C{i}','U',.7,targetPin=i))
        c = constraints(dict(rotations=[0],proximity=links),parts,[14,12])
        poses = pack(parts,c,0)
        self.assertEqual(poses['U'],(3.4,3.4,0))
        self.assertEqual(validate(parts,c,poses)[0],[])

    def test_rigid_refine(self):
        parts = {'U':square(2,(2,0),(-2,0)),'C':square(.5),'J':square(.5,(0,0))}
        parts['U']['pinNets'] = {'1':'VCC','2':'DATA'}
        parts['J']['pinNets'] = {'1':'DATA'}
        cfg = dict(size=[24,12],fixed={'J':[22,6.2,0]},rotations=[0,180],
                   proximity=[rule('C','U',.7,targetPin=1)])
        with patch('src.project.fit.project_geometry',return_value=(self.board,parts,'id','board')):
            layout = fit_project(self.src,cfg)
            self.assertEqual(layout,fit_project(self.src,cfg))
        trials = {item['method']:item for item in layout['candidates']}
        before,after = trials['rows'],trials['rows+refine']
        self.assertLess(after['hpwlMm'],before['hpwlMm']/4)
        self.assertFalse(after['issues'])
        self.assertTrue(after['proximity'][0]['passed'])
        self.assertEqual(after['poses']['J'],(22,6.2,0))
        for r in ('U','C'):
            self.assertGreater(after['poses'][r][0],before['poses'][r][0]+8)
            self.assertEqual((before['poses'][r][2],after['poses'][r][2]),(0,180))

    def test_diagonal_metrics(self):
        for metric,d,passed in [('euclidean',5,True),('manhattan',7,False)]:
            cfg = dict(size=[20,15],fixed={'R1':[5,5,0],'R2':[8,9,0]},
                       proximity=[rule(limit=5,metric=metric)])
            layout = fit_project(self.src,cfg)
            self.assertEqual(layout['feasible'],passed)
            row = next(x for x in layout['candidates'] if x['method']=='rows')
            self.assertEqual(row['proximity'],[dict(cfg['proximity'][0],distanceMm=d,passed=passed)])

    def test_rotated_pads(self):
        cfg = dict(fixed={'R1':[5,5,90],'R2':[5,10,270]},size=[15,15],
                   proximity=[rule(limit=2.968,pin=1,targetPin=1)])
        layout = fit_project(self.src,cfg)
        self.assertTrue(layout['feasible'])
        poses = dict(layout['candidates'][0]['poses'])
        self.assertEqual(layout['candidates'][0]['proximity'][0]['distanceMm'],2.968)
        poses['R2'] = (5,10,180)
        self.assertIn(['R2','相对距离超限','R1'],
                      validate(self.parts,constraints(cfg,self.parts,[15,15]),poses)[0])

    def test_order_reverse_cycle_and_intersection(self):
        parts = {r:self.parts[r] for r in ('R1','R2','R3')}
        parts['R3']['geometry'] = dict(parts['R3']['geometry'],box=(-2,-1,2,1))
        def place(rules,fixed):
            c = constraints(dict(fixed=fixed,rotations=[0],proximity=rules),parts,[20,15])
            poses = pack(parts,c,0)
            self.assertEqual(validate(parts,c,poses)[0],[])
            self.assertEqual(poses,pack(parts,c,0))
            return poses
        link = rule('R3','R1',2)
        self.assertEqual(next(iter(place([link],{}))),'R1')
        place([link],{'R3':[12,9,0]})
        place([link,rule('R1','R3',2)],{})
        poses = place([link,rule('R3','R2',2)],{'R1':[10,5,0],'R2':[10,9,0]})
        self.assertEqual(poses['R3'],(10,7,0))

    def test_refine_both_directions(self):
        self.src.write_text(self.src.read_text().replace('"A"','"VCC"',1))
        for spec in (rule(limit=2),rule('R1','R2',2)):
            cfg = dict(size=[18,12],fixed={'R1':[14,9,0]},proximity=[spec])
            candidates = {x['method']:x for x in fit_project(self.src,cfg)['candidates']}
            refined = candidates['rows+refine']
            self.assertNotEqual(refined['poses']['R2'],candidates['rows']['poses']['R2'])
            self.assertTrue(refined['proximity'][0]['passed'])
            self.assertFalse(refined['issues'])

    def test_infeasible(self):
        cfg = dict(proximity=[rule(limit=.1,pin=1,targetPin=2)])
        for check in (True,False):
            layout = fit_project(self.src,cfg,check_only=check)
            self.assertFalse(layout['feasible'])
            self.assertIn(['R2','相对距离超限','R1'],layout['candidates'][0]['issues'])
            for candidate in layout['candidates']:
                self.assertFalse(candidate['proximity'][0]['passed'])
                if 'R2' not in candidate['poses']:
                    self.assertIsNone(candidate['proximity'][0]['distanceMm'])

    def test_tamper(self):
        layout = json.loads(json.dumps(fit_project(self.src,dict(size=[18,12],proximity=[rule()]))))
        report = plan_traces(self.src,layout,selected=['A'])
        self.assertNotIn('id="proximity"',render(self.src,layout,report))
        layout['candidates'][0]['poses']['R2'] = [15,9,0]
        for func,args in [(plan_traces,()),(audit_traces,(report,)),(render,())]:
            with self.assertRaisesRegex(ValueError,'相对距离超限'):
                func(self.src,layout,*args)

    def test_sweep_pipeline_preview(self):
        out = self.src.parent/'scan'
        cfg = dict(constraints=dict(anchors={'R1':dict(right=3,centerY=0)},proximity=[rule()]))
        for row in sweep(self.src,out,cfg,[(16,12),(18,14)])['cases']:
            folder = out/row['folder']
            poses = json.loads((folder/'layout.json').read_text())['candidates'][0]['poses']
            x,y = row['widthMm']-3,row['heightMm']/2
            self.assertEqual(poses['R1'],[x,y,0])
            self.assertEqual(poses['R2'],[x,y-1.5,0])
            root = ElementTree.fromstring((folder/'preview.svg').read_text())
            guide = root.find(".//*[@id='proximity']/{*}line")
            self.assertEqual(float(guide.get('x1')),x)
            self.assertIn('邻近约束 R2 → R1',guide.find('{*}title').text)

    def test_schema(self):
        bad = [None,{},[None],[dict(rule(),extra=0)],[rule('R1')],[rule('X')],[rule(target='X')]]
        for key in rule():
            bad.append([{k:v for k,v in rule().items() if k!=key}])
        for key,values in [('maxDistanceMm',[True,0,-1,float('inf'),float('nan'),'1']),
                           ('metric',['invalid',None,[]]),('ref',[1,[]]),('target',[False])]:
            bad.extend([{**rule(),key:v}] for v in values)
        for key in ('pin','targetPin'):
            bad.extend([{**rule(),key:v}] for v in (True,None,'',1.0,'9'))
        for spec in bad:
            with self.subTest(spec=spec),self.assertRaises(ValueError):
                constraints(dict(proximity=spec),self.parts,[12,10])
        for key,r in [('pin','R2'),('targetPin','R1')]:
            pads = self.parts[r]['geometry']['pads']
            self.parts[r]['geometry'] = dict(self.parts[r]['geometry'],pads=[*pads,*pads])
            with self.assertRaisesRegex(ValueError,'唯一'):
                constraints(dict(proximity=[rule(**{key:1})]),self.parts,[12,10])

    def test_optional(self):
        old = fit_project(self.src,{})
        self.assertNotIn('proximity',old['constraints'])
        self.assertTrue(all('proximity' not in x for x in old['candidates']))
        empty = fit_project(self.src,dict(proximity=[]))
        self.assertEqual(empty['constraints'].pop('proximity'),[])
        self.assertEqual(old,empty)
        cfg = constraints(dict(proximity=[rule()]),self.parts,[12,10])
        self.assertEqual(cfg['proximity'][0]['metric'],'euclidean')
