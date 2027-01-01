import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from src.project.build import build_project, documents
from src.project.fit import fit_project, vertical_internal
from src.project.geometry import footprint, transform
from src.project.infer import infer_constraints
from src.project.sch_emit import arrange
from src.project.silkscreen import separation
from test_infer import source
from test_project_fit import synthetic


class SilkTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/'board.epru'
        synthetic(self.path)

    def test_ink_stroke_and_rotation(self):
        g = footprint([('FILL','a',dict(layerId=48,path=['R',-10,10,20,20])),
                       ('PAD','b',dict(defaultPad=dict(width=8,height=8,padType='RECT'),
                                       centerX=0,centerY=0,num='1')),
                       ('POLY','c',dict(layerId=3,width=10,path=['CIRCLE',40,0,10]))])
        self.assertAlmostEqual(transform(g['assemblyBox'],0,0,90)[1],-55*.0254)

    def test_crystal_on_two_signal_nets(self):
        source(self.path,[('U1',400,400,0,['OSC_IN','OSC_OUT','GND','VDD']),
                          ('Y1',400,300,0,['OSC_IN','GND','OSC_OUT','GND'])])
        rules = infer_constraints(self.path)['constraints']['proximity']
        self.assertEqual([(r['pin'],r['targetPin']) for r in rules],[('1','1'),('3','2')])
        self.assertTrue(all(r['target']=='U1' for r in rules))

    def test_labels_parent_and_gaps(self):
        fixed = {f'R{i}':[x,y,0] for i,(x,y) in enumerate(((3,2),(9,2),(3,8),(9,8)),1)}
        layout = fit_project(self.path,dict(fixed=fixed))
        out = self.path.parent/'built'
        report = build_project(self.path,layout,out)
        silk = report['silkscreen']
        self.assertEqual(silk['unresolved'],[])
        self.assertEqual(len(set(silk['fontsMil'].values())),1)
        self.assertEqual(set(silk['sides']),set(fixed))
        labels = silk['estimatedBoxesMm']
        for ref,rect in labels.items():
            for box in layout['candidates'][0]['boxes'].values():
                self.assertGreaterEqual(separation(rect,box),.099)
            for other,b in labels.items():
                if ref!=other:
                    self.assertGreaterEqual(separation(rect,b),.119)
        rows = documents(out)['PCB',report['boardUuid']]
        self.assertEqual({v['parentId']:v['value'] for h,v in rows if h['type']=='ATTR'
                          and v.get('valueVisible')},{r:r for r in fixed})

    def test_paper(self):
        group = [dict(name='core',refs=['U1'])]
        self.assertEqual(arrange(group,{'U1':[0,0,40,40]})['paper'],'A4')
        wide = {'U1':[0,0,1050,40]}
        self.assertEqual(arrange(group,wide)['paper'],'A3')
        with self.assertRaises(ValueError):
            arrange(group,wide,'A4')
        self.assertEqual(arrange(group,{'U1':[0,0,2500,40]})['paper'],'A1')
        with self.assertRaises(ValueError):
            arrange(group,{'U1':[0,0,4000,40]})

    def test_port_signal_not_ground(self):
        source(self.path,[('USB1',600,850,0,['CC1','GND']),('R9',600,720,0,['CC1','GND'])])
        rule, = infer_constraints(self.path)['constraints']['proximity']
        self.assertEqual((rule['ref'],rule['target'],rule['pin'],rule['targetPin']),('R9','USB1','1','1'))

    def test_no_room_keeps_assembly_reference(self):
        from src.project.silkscreen import label
        rows = [({'type':'COMPONENT','id':'abc'},{'attrs':{'Designator':'R1'}})]
        parts = {'R1':dict(geometry=dict(box=(-1,-1,1,1)))}
        result = label(rows,parts,{'R1':(1,1,0)},dict(size=(2,2),edge=0))
        self.assertEqual(result['unresolved'],['R1'])
        self.assertFalse(rows[-1][1]['valueVisible'])
        self.assertEqual(rows[-1][1]['parentId'],'abc')

    def test_displace_for_missing_label(self):
        from src.project.silkscreen import assign
        def slot(n):
            return ((0,n),(n,0,n+.6,1),{})
        options = {'A':[slot(0),slot(1)],'B':[slot(0),slot(2)],'C':[slot(0),slot(2)]}
        placed = assign(options)
        self.assertEqual(set(placed),set(options))
        self.assertEqual(placed['A'],slot(1))
        self.assertEqual({v[1][0] for v in placed.values()},{0,1,2})
        self.assertEqual(assign({k:options[k] for k in reversed(options)}),placed)

    def test_failed_relocation_keeps_valid_labels(self):
        from src.project.silkscreen import assign
        item = ((0,0),(0,0,1,1),{})
        self.assertEqual(assign({'A':[item],'B':[item]}),{'A':item})

    def test_side_order(self):
        from src.project.silkscreen import choices
        box = (4,4,6,6)
        cfg = dict(size=(10,10),edge=.1)
        owner = [(4,4,4.2,4.2)]
        def best(keepouts):
            opts = choices(box,dict(fontSize=32),'R1',{'R1':box},dict(cfg,keepouts=keepouts),owner=owner)
            return min(opts,key=lambda item:item[0])[0][2]
        self.assertEqual(best([]),0)
        self.assertEqual(best([(0,0,10,4)]),1)
        both = [(0,0,10,4),(0,6,10,10)]
        self.assertEqual(best(both),2)
        owner.append(box)
        self.assertEqual(best(both),3)
        self.assertEqual(best(both+[(0,4,4,6)]),4)

    def test_centered_before_shifted(self):
        from src.project.silkscreen import choices
        box = (3,4,9,8)
        opts = list(choices(box,dict(fontSize=24),'U1',{'U1':box},
                            dict(size=(12,12),edge=.1,keepouts=[(5.9,0,6.1,4)])))
        self.assertTrue(any(score[1:3]==(1,0) for score,_,_ in opts))
        self.assertEqual(min(score for score,_,_ in opts)[1:3],(0,1))

    def test_middle_pad_clearance(self):
        from src.project.silkscreen import label
        rows = [({'type':'COMPONENT','id':'ic'},{'attrs':{'Designator':'U1'}})]
        pads = [dict(box=(x,-2,x+.5,2)) for x in (-3,2.5)]
        g = dict(box=(-3,-3,3,3),body=(-3,-3,3,3),padBox=(-3,-2,3,2),pads=pads)
        cfg = dict(size=(12,12),edge=.1,keepouts=[(0,0,12,3),(0,9,12,12)])
        def place():
            return label(rows,{'U1':dict(geometry=g)},{'U1':(6,6,0)},cfg)
        report = place()
        self.assertEqual(report['sides']['U1'],'middle')
        self.assertEqual(report['centeredCount'],1)
        self.assertEqual(rows[-1][1]['origin'],'CENTER_MIDDLE')
        rect = report['estimatedBoxesMm']['U1']
        self.assertAlmostEqual(rect[0]+rect[2],12)
        self.assertAlmostEqual(rect[1]+rect[3],12)
        for pad in pads:
            self.assertGreaterEqual(separation(rect,transform(pad['box'],6,6,0)),.1)
        pads.append(dict(box=(-1,-1,1,1)))
        self.assertEqual(place()['sides']['U1'],'left')

    def test_headers(self):
        p = dict(module='headers_connectors')
        self.assertTrue(vertical_internal(p,[4,4,6,16],[20,20]))
        self.assertFalse(vertical_internal(p,[1,4,3,16],[20,20]))
        self.assertFalse(vertical_internal(p,[4,4,16,6],[20,20]))

    def test_vertical_fallback_label(self):
        from src.project.silkscreen import label
        rows = [({'type':'COMPONENT','id':'r1'},{'attrs':{'Designator':'R10'}})]
        parts = {'R10':dict(geometry=dict(box=(-0.6,-0.3,0.6,0.3)))}
        # Block top, bottom, and left; leave a 1.1 mm wide x 3.0 mm tall vertical lane on the right.
        cfg = dict(size=(10,10),edge=.1,keepouts=[
            (0,0,5.55,4.6),(0,5.4,5.55,10),(0,4.6,4.2,5.4),(6.8,0,10,10)
        ])
        report = label(rows,parts,{'R10':(5,5,0)},cfg)
        self.assertEqual(report['unresolved'],[])
        self.assertEqual(report['angles']['R10'],90)
