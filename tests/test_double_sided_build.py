import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.project.build import assemble, build_project, documents, _extract_footprint_slots, _fix_autoroute_layer_swap
from src.project.fit import fit_project
from src.project.geometry import project_geometry
from src.project.traces import inputs, route, rules, verify
from src.views.preview import render
from src.views.report import generate_report
from test_project_fit import synthetic


def pad(x, face, net='A'):
    return dict(net=net, xy=(x, 5), rect=(x-.4, 4.6, x+.4, 5.4),
                copperLayer=face, both=face=='TB', through=face=='TB')


class Routing(unittest.TestCase):
    def setUp(self):
        self.c = dict(size=(12, 10), keepouts=[])
        self.r = rules(dict(layers=2), self.c['size'])

    def test_routes(self):
        for start, end, layers in [('B','B','B'), ('T','B','TB'), ('B','T','BT')]:
            with self.subTest(layers=layers):
                pads = [pad(2,start), pad(10,end)]
                paths = route(self.c,pads,self.r,['A'])
                self.assertEqual(''.join(run['layer'] for run in paths[0]['runs']),layers)
                audit = verify(self.c,pads,self.r,paths,['A'])
                self.assertTrue(audit['passed'],audit)
                self.assertEqual(audit['viaCount'],len(layers)-1)

    def test_coincident_pins(self):
        pads = [pad(5,'T'), pad(5,'B')]
        self.assertEqual(verify(self.c,pads,self.r,[],['A'])['missingLinks'],1)
        paths = route(self.c,pads,self.r,['A'])
        self.assertTrue(verify(self.c,pads,self.r,paths,['A'])['passed'])

    def test_clearance(self):
        for layer in 'TB':
            for face in ['T','B','TB']:
                pads = [pad(2,layer),pad(10,layer),pad(6,face,'X')]
                paths = [dict(net='A',runs=[dict(layer=layer,points=[(2,5),(10,5)])])]
                audit = verify(self.c,pads,self.r,paths,['A'])
                self.assertEqual(bool(audit['violations']),layer in face)
                routed = route(self.c,pads,self.r,['A'])
                self.assertTrue(verify(self.c,pads,self.r,routed,['A'])['passed'])

    def test_inner_endpoints(self):
        r = rules(dict(layers=4),self.c['size'])
        paths = [dict(net='A',runs=[dict(layer='I1',points=[(2,5),(10,5)])])]
        pads = [pad(2,'TB'),pad(10,'TB')]
        self.assertTrue(verify(self.c,pads,r,paths,['A'])['passed'])
        for p in [pad(10,'B'),dict(pad(10,'TB'),through=False)]:
            with self.assertRaises(ValueError):
                verify(self.c,[pads[0],p],r,paths,['A'])


class Board(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root/'sample.epru'
        synthetic(self.src)
        fixed = dict(R1=[3,2,0],R2=[9,2,0],R3=[3,8,0],R4=[9,8,0])
        self.layout = fit_project(self.src,dict(fixed=fixed))
        self.candidate = self.layout['candidates'][0]
        self.candidate['sides'] = dict(R1='B',R2='T',R3='T',R4='T')

    def test_pad_flip(self):
        geometry = project_geometry(self.src)
        for part in geometry[1].values():
            part['geometry']['pads'][0].update(layer=2,center=(0,.2),box=(-.1,.1,.1,.3))
        _,pads,_ = inputs(self.src,self.layout,0,geometry)
        self.assertEqual([p['copperLayer'] for p in pads[:4]],list('TBBT'))
        self.assertEqual(pads[0]['xy'],(3,1.8))
        self.assertEqual(pads[0]['rect'],(2.9,1.7,3.1,1.9))

    def test_assemble_and_offline(self):
        docs = documents(self.src)
        docs['PCB','board'].append((dict(type='ATTR',id='a'),
            dict(parentId='R1',key='Designator',value='R1',x=100,y=-100)))
        _,rows,_ = assemble(docs,project_geometry(self.src),self.candidate['poses'],
                            self.layout['sizeMm'],'pcb','board',1,sides=self.candidate['sides'])
        self.check_rows(rows)
        result = build_project(self.src,self.layout,self.root/'out')
        self.assertTrue(result['offlineVerified'])
        self.assertEqual(result['sideCounts'],dict(T=3,B=1))
        self.check_rows(documents(self.root/'out')['PCB',result['boardUuid']])

    def check_rows(self,rows):
        component = next(v for h,v in rows if h['type']=='COMPONENT' and h['id']=='R1')
        self.assertEqual(component['layerId'],2)
        attr = next(v for h,v in rows if h['type']=='ATTR' and v.get('value')=='R1')
        self.assertEqual((attr['layerId'],attr['mirror'],attr['reverse']),(4,False,False))

    def test_slot(self):
        rows = [(dict(type='COMPONENT',id='a'),dict(x=10,y=20,angle=90,layerId=2,
                 attrs=dict(Footprint='f',Designator='J1')))]
        docs = {('FOOTPRINT','f'):[(dict(type='FILL',id='b'),dict(layerId=12,path=['CIRCLE',2,3,1]))]}
        slot, = _extract_footprint_slots(docs,rows)
        self.assertAlmostEqual(slot['x'],13)
        self.assertAlmostEqual(slot['y'],22)

    def test_preview(self):
        for layer in ('both','T','B'):
            svg = render(self.src,self.layout,layer=layer)
            self.assertIn('Top 3 / Bottom 1',svg)
            self.assertEqual('>R1</title>' in svg,layer!='T')
            self.assertEqual('>R2</title>' in svg,layer!='B')
            self.assertEqual('R1.1 ' in svg,layer!='T')
            self.assertEqual('#38bdf8' in svg,layer!='T')

    def test_html(self):
        for key,data in [('build',dict(sideCounts=dict(T=3,B=1))),
                         ('export',dict(cpl=dict(top=3,bottom=1)))]:
            out = self.root/(key+'.html')
            generate_report(out,**{key:data})
            html = out.read_text('utf8')
            self.assertIn('双面 SMT',html)
            self.assertEqual(html.count('顶面 3 / 底面 1'),2)

    def test_fix_autoroute_layer_swap(self):
        layers = [(dict(type='LAYER'), dict(layerId=z, layerType='SIGNAL', use=True, layerStatus=1))
                  for z in (1, 2, 15, 16, 17, 18)]
        pads = [dict(layerId=2, net=f'N{i}', x=100*i, y=-100) for i in range(1, 6)]
        # Swapped: tracks hitting Bottom pads were erroneously emitted on layer 18, while 1 track is on layer 2.
        swapped_lines = [(dict(type='LINE', id=f'l{i}'), dict(layerId=18, netName=f'N{i}', startX=100*i, startY=-100, endX=100*i+50, endY=-100))
                         for i in range(1, 6)]
        swapped_lines.append((dict(type='LINE', id='other'), dict(layerId=2, netName='OTHER', startX=900, startY=-900, endX=950, endY=-900)))
        rows = layers + swapped_lines
        fix = _fix_autoroute_layer_swap(rows, pads)
        self.assertIsNotNone(fix)
        self.assertEqual(fix['layers'], [2, 18])
        self.assertEqual(fix['swappedLines'], 6)
        self.assertEqual(next(v['layerId'] for h, v in rows if h.get('id') == 'l1'), 2)
        self.assertEqual(next(v['layerId'] for h, v in rows if h.get('id') == 'other'), 18)
        # Running again on already-fixed rows must be a strict no-op.
        self.assertIsNone(_fix_autoroute_layer_swap(rows, pads))
