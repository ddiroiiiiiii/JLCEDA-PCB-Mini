import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.project.fit import (constraints, fit_project, hpwl, mating_corridor,
                             measure, pack, source_compact, validate)
from src.project.geometry import (is_through_hole, place_point, placed_slots,
                                  project_geometry, transform)
from src.project.infer import _is_pure_decoupling, infer_constraints
from src.project.silkscreen import assembly_svg, label, overlap_count, separation
from test_infer import source


def part(side='T', count=2):
    pads = [dict(pin=str(i+1), center=(0, .6), box=(-.1,.5,.1,.7), layer=1)
            for i in range(count)]
    box = (-1,-1,1,1)
    return dict(layer=side, posMm=[10,10], rotation=0, pinCount=count, pinNets={},
                geometry=dict(box=box, padBox=box, pads=pads))


class DoubleSided(unittest.TestCase):
    def setUp(self):
        self.parts = {'R1':part(), 'C1':part('B')}
        self.poses = {r:[10,10,0] for r in self.parts}
        self.c = constraints({}, self.parts, [20,20])

    def test_mirror_before_rotation(self):
        a = math.radians(37)
        expected = (10+2*math.cos(a)-3*math.sin(a), 9-3*math.cos(a)-2*math.sin(a))
        pose = (10,9,37)
        self.assertLess(math.dist(place_point((2,3),*pose,'B'),expected),1e-12)
        self.assertEqual(transform((1,2,3,4),10,9,90,'B'), (6,6,8,8))
        self.assertEqual(transform((1,2,3,4),10,9,90), (12,6,14,8))
        shape, margin = next(placed_slots({'slots':[([(2,3)],.25)]},pose,'B'))
        self.assertLess(math.dist((shape.x,shape.y),expected),1e-12)
        self.assertEqual(margin,.25)

    def test_through_hole(self):
        self.assertFalse(is_through_hole({'pads':[dict(layer=1,drill=None)]}))
        for g in (dict(slots=[1]),dict(pads=[dict(layer=12)]),dict(pads=[dict(drill=.2)])):
            self.assertTrue(is_through_hole(g))

    def test_overlaps(self):
        self.assertTrue(self.c['doubleSided'])
        self.assertFalse(validate(self.parts,self.c,self.poses)[0])
        self.assertTrue(validate(self.parts,self.c,self.poses,{'C1':'T'})[0])
        self.assertEqual(overlap_count(self.parts,self.poses),0)
        self.parts['R1']['geometry']['pads'][0]['layer'] = 12
        self.assertTrue(validate(self.parts,self.c,self.poses)[0])
        self.assertEqual(overlap_count(self.parts,self.poses),1)

    def test_mating_and_mechanical(self):
        parts = {'J1':part('B',3),'R1':part()}
        poses = {'J1':[3,10,0],'R1':[3,16,0]}
        c = constraints({},parts,[20,20])
        self.assertEqual(mating_corridor('J1',parts['J1'],poses['J1'],c['size'],'B'),
                         (2,11,4,20))
        self.assertFalse(validate(parts,c,poses)[0])
        for blocker in (part('B'),part()):
            if blocker['layer']=='T':
                blocker['geometry']['pads'][0]['drill'] = .3
            errors,_ = validate(dict(parts,R1=blocker),c,poses)
            self.assertIn(['J1','插拔通道受阻','R1'],errors)
        c = constraints(dict(mechanical=dict(screw='M2')),parts,[20,20])
        poses['R1'] = [3,3,0]
        errors,_ = validate(parts,c,poses)
        self.assertTrue(any(e[:2]==['J1','插拔通道受阻'] for e in errors))
        self.assertTrue(any(e[0]=='R1' for e in errors))
        self.assertTrue(validate(self.parts,c,dict.fromkeys(self.parts,(3,3,0)))[0])

    def test_pack_and_flip(self):
        raw = dict(fixed={'R1':[1.2,1.2,0]},doubleSided=True)
        c = constraints(raw,self.parts,[2.4,2.4])
        for poses in (pack(self.parts,c,0),source_compact(self.parts,c)):
            self.assertFalse(validate(self.parts,c,poses)[0])
        self.parts['C1']['layer'] = 'T'
        self.assertNotIn('C1',source_compact(self.parts,c))
        c['autoFlip'] = True
        sides = {}
        poses = source_compact(self.parts,c,sides)
        self.assertEqual(sides,{'R1':'T','C1':'B'})
        self.assertFalse(validate(self.parts,c,poses,sides)[0])
        for lock in (dict(flipLock=['C1']),dict(sides={'C1':'T'})):
            self.assertNotIn('C1',source_compact(self.parts,dict(c,**lock)))

    def test_same_side(self):
        rule = dict(ref='C1',target='R1',maxDistanceMm=4,sameSide=True)
        raw = dict(proximity=[rule],fixed={'R1':self.poses['R1']},autoFlip=True)
        c = constraints(raw,self.parts,[20,20])
        self.poses['C1'] = [13,10,0]
        self.assertEqual(validate(self.parts,c,self.poses)[0],[['C1','必须与 R1 同面']])
        self.assertFalse(validate(self.parts,c,self.poses,{'C1':'T'})[0])
        for poses in (pack(self.parts,c,0),source_compact(self.parts,c)):
            self.assertNotIn('C1',poses)
        for value in (1,0,'true',None):
            with self.assertRaisesRegex(ValueError,'sameSide.*布尔'):
                constraints(dict(proximity=[dict(rule,sameSide=value)]),self.parts,[20,20])

    def test_supply_only(self):
        for net in ('VCC','+3.3V','+5V','-3.3V','+3.3VA','OSC_IN','FB','$1N5',''):
            p = dict(part(),pinNets={'1':net,'2':'GND'})
            self.assertEqual(_is_pure_decoupling('C1',p),net in ('VCC','+3.3V','+5V','-3.3V','+3.3VA'))
            self.assertFalse(_is_pure_decoupling('R1',p))

    def test_functional_inference(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'clock.epru'
            source(path,[('U1',400,400,0,['OSC_IN','XTAL_OUT','FB','VCC','GND']),
                         ('X1',400,300,0,['OSC_IN','XTAL_OUT']),
                         ('C1',320,400,0,['OSC_IN','GND']),
                         ('R1',500,400,0,['FB','GND']),
                         ('C2',470,500,0,['VCC','GND'])])
            for clusters in (False,True):
                rules = infer_constraints(path,clusters=clusters)['constraints']['proximity']
                self.assertCountEqual([r['ref'] for r in rules],['X1','X1','C1','R1','C2'])
                for rule in rules:
                    self.assertEqual(rule['target'],'U1')
                    self.assertIs(rule.get('sameSide',False),rule['ref']!='C2')

    def test_protected_overflow(self):
        for ref,count in [('X1',2),('Y1',2),('U2',6),('D1',4),('SW1',2),('C1',2),('R1',2)]:
            with self.subTest(ref=ref):
                parts = {'U1':part(count=4),ref:part(count=count)}
                rules = []
                if ref in ('C1','R1'):
                    a,b = (ref,'U1') if ref=='C1' else ('U1',ref)
                    rules = [dict(ref=a,target=b,sameSide=True,maxDistanceMm=4)]
                c = constraints(dict(autoFlip=True,fixed={'U1':[1.2,1.2,0]},
                                     proximity=rules),parts,[2.4,2.4])
                self.assertNotIn(ref,source_compact(parts,c))

    def test_flip_pin_limit(self):
        parts = {'U1':part(count=4),'C1':dict(part(),pinNets={'1':'VCC','2':'GND'})}
        for limit in (1.19,1.21):
            rule = dict(ref='C1',target='U1',pin='1',targetPin='1',maxDistanceMm=limit)
            c = constraints(dict(autoFlip=True,fixed={'U1':[1.2,1.2,0]},rotations=[0],
                                 proximity=[rule]),parts,[2.4,2.4])
            sides = {}
            poses = source_compact(parts,c,sides)
            self.assertEqual('C1' in poses,limit>1.2)
            if 'C1' in poses:
                self.assertEqual(sides['C1'],'B')
                self.assertFalse(validate(parts,c,poses,sides)[0])

    def test_invalid_constraints(self):
        for raw in (dict(sides={'R1':'X'}),dict(sides={'Q1':'T'}),dict(flipLock=['Q1']),
                    dict(autoFlip=1),dict(doubleSided='yes')):
            with self.assertRaises(ValueError):
                constraints(raw,self.parts,[20,20])

    def test_pin_positions(self):
        rule = dict(ref='R1',target='C1',pin='1',targetPin='1',metric='euclidean')
        self.assertAlmostEqual(measure(self.parts,rule,self.poses),1.2)
        offsets = {r:{'N':[(0,.6)]} for r in self.parts}
        self.assertEqual(hpwl(offsets,self.poses,{'C1':'B'}),1.2)

    def test_flip_candidate_and_bottom_ink(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'compact.epru'
            source(path,[(r,400,400,0,['N','GND']) for r in self.parts])
            ink = '{"type":"POLY","id":"ink"}||{"layerId":4,"path":["CIRCLE",0,0,40]}|\n'
            path.write_text(path.read_text().replace('{"type": "PAD", "id": "0"}',
                                                     ink+'{"type": "PAD", "id": "0"}'))
            self.assertIn('inkBoxes',project_geometry(path)[1]['R1']['geometry'])
            result = fit_project(path,dict(size=[2,1.6],fixed={'R1':[1,.8,0]},
                                           doubleSided=True,autoFlip=True))
            self.assertTrue(result['feasible'])
            best = result['candidates'][0]
            self.assertEqual(best['sides'],{'R1':'T','C1':'B'})
            self.assertTrue(best['method'].startswith('sourceCompact'))

    def test_source_and_inference(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'mixed.epru'
            source(path,[('U1',400,400,0,['VDD','NRST','GND','IO']),
                         ('C1',400,410,0,['VDD','GND']),('J1',115,450,180,['A','B']),
                         ('R1',400,530,0,['GND','NRST'])])
            rows = []
            for line in path.read_text().splitlines():
                header,body = map(json.loads,line[:-1].split('||'))
                if header['type']=='DOCHEAD':
                    fp = header['id']
                if header['type']=='PAD' and fp=='C1':
                    body['centerY'] = -10
                if header['type']=='COMPONENT' and header['id']!='U1':
                    body['layerId'] = 2
                rows.append(json.dumps(header)+'||'+json.dumps(body)+'|\n')
            path.write_text(''.join(rows))
            _,parts,_,_ = project_geometry(path)
            self.assertEqual([parts[r]['layer'] for r in ('U1','C1')],['T','B'])
            inferred = infer_constraints(path)
            self.assertTrue(inferred['constraints']['doubleSided'])
            reset = next(r for r in inferred['constraints']['proximity'] if r['ref']=='R1')
            self.assertFalse(reset.get('sameSide'))
            self.assertEqual(inferred['constraints']['sides']['J1'],'B')
            self.assertAlmostEqual(inferred['reasons']['proximity']['C1']['sourceDistanceMm'],0)
            result = fit_project(path,{},check_only=True)
            self.assertTrue(result['feasible'],result['candidates'][0]['issues'])
            for candidate in fit_project(path,inferred['constraints'])['candidates']:
                self.assertEqual(candidate['sides']['C1'],'B')
                self.assertTrue(all(len(p)==3 for p in candidate['poses'].values()))

    def test_silk_and_panels(self):
        rows = [(dict(type='COMPONENT',id=r),dict(attrs=dict(Designator=r))) for r in self.parts]
        silk = label(rows,self.parts,self.poses,self.c)
        boxes = silk['estimatedBoxesMm']
        self.assertEqual(boxes['R1'],boxes['C1'])
        self.assertEqual(silk['envelopeConflicts'],[])
        self.assertEqual([(a['layerId'],a['mirror'],a['reverse']) for _,a in rows[2:]],
                         [(3,False,False),(4,False,False)])
        with TemporaryDirectory() as folder:
            path = Path(folder)/'map.svg'
            assembly_svg(path,self.parts,self.poses,self.c,silk)
            for panel in ('ASSEMBLY','SILK'):
                for side in ('TOP','BOTTOM'):
                    self.assertIn(panel+' / '+side,path.read_text('utf8'))
        hole = part()
        hole['geometry']['pads'][0]['layer'] = 12
        silk = label(rows,dict(self.parts,H1=hole),dict(self.poses,H1=[10,8,0]),self.c)
        self.assertEqual(silk['placed'],2)
        for box in silk['estimatedBoxesMm'].values():
            self.assertGreaterEqual(separation(box,(9,7,11,9)),.1)
