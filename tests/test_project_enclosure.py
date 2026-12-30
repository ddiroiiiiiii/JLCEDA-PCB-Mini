import itertools
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from src.project.enclosure import enclosure, shell_boxes


class ProjectEnclosureTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/'board.epru'
        self.obj = self.root/'board.obj'
        self.out = self.root/'out'
        rows = []
        def add(kind,key,**v):
            rows.append(json.dumps(dict(type=kind,id=key))+'||'+json.dumps(v)+'|\n')

        self.parts = [('U1',500,40,80,120),('USBC1',400,950,80,40),
                      ('BOOT',600,950,40,40),('J1',40,500,120,80),
                      ('J2',960,500,120,80),('R1',500,500,30,20),('C1',40,40,20,20)]
        for ref,x,y,a,b in self.parts:
            add('DOCHEAD',ref,docType='FOOTPRINT',uuid=ref)
            add('FILL','body',layerId=48,path=['R',-a,b,2*a,2*b])
            for i in (-1,1):
                add('PAD',str(i),num=str(i),layerId=1,centerX=i*10,centerY=0,
                    defaultPad=dict(width=12,height=12,padType='RECT'),
                    hole=dict(width=8 if ref=='C1' else 0))
        add('DOCHEAD','b',docType='PCB',uuid='board')
        add('POLY','edge',layerId=11,path=['R',100,200,1000,1000])
        add('LAYER_PHYS','core',thickness=48)
        add('LAYER_PHYS','cu',thickness=2)
        points = []
        for ref,x,y,a,b in self.parts:
            add('COMPONENT',ref,x=x+100,y=200-y,layerId=1,angle=0,
                attrs={'Designator':ref,'Footprint':ref})
            for i in (-1,1):
                add('PAD_NET',json.dumps(['PAD_NET',ref,str(i),str(i)]),padNet='A')
            for u,v in itertools.product((x-a,x+a),(y-b,y+b)):
                points.append(f'v {(u+100)*.0254} {(200-v)*.0254} {5 if ref=="R1" else 3}')
        points.append('v 15 -8 -4')
        self.source.write_text(''.join(rows))
        self.obj.write_text('\n'.join(points))

    def run_cli(self,out,*args):
        result = subprocess.run([sys.executable,'pcb_mini.py','enclosure',self.source,
                                 '--out',out,'--obj',self.obj,*args],capture_output=True,text=True)
        self.assertNotIn('Traceback',result.stderr)
        return result

    def test_windows_and_cli(self):
        result = self.run_cli(self.out)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)
        self.assertEqual({f.name for f in self.out.iterdir()},
                         {'report.json','enclosure.json','shell-open.stl','shell-closed.stl','enclosure-fit.svg'})
        spec = json.loads((self.out/'enclosure.json').read_text())
        wins = {w['side']:w for w in spec['windows']}
        self.assertEqual({s:w['refs'] for s,w in wins.items()},
                         dict(left=['J1'],right=['J2'],top=['U1'],bottom=['BOOT','USBC1']))
        self.assertAlmostEqual(wins['bottom']['start'],1+320*.0254-.8)
        self.assertAlmostEqual(wins['bottom']['end'],1+640*.0254+.8)
        self.assertEqual(wins['top']['zMaxFromPcbTop'],3.8)
        svg = (self.out/'enclosure-fit.svg').read_text()
        self.assertEqual({e.get('data-side') for e in ET.fromstring(svg).iter() if e.get('data-side')},set(wins))
        self.assertIn('外尺寸',svg)
        self.assertEqual(self.run_cli(self.out).returncode,2)

    def test_measure_and_trim(self):
        report = enclosure(self.source,self.out,obj=self.obj,trim_tail=.6)
        m = report['measurements']
        self.assertTrue(report['pass'],report['checks'])
        self.assertEqual(m['pcbMaxMm'],1.397)
        self.assertEqual(m['topMaxMm'],5)
        self.assertAlmostEqual(m['untrimmedBottomMm'],2.603)
        self.assertEqual(m['effectiveBottomMm'],.6)
        self.assertAlmostEqual(m['overhangMm']['top'],80*.0254)
        spec = json.loads((self.out/'enclosure.json').read_text())
        self.assertEqual(spec['standoffBottom'],1)
        foot = spec['standoffs'][0]
        self.assertGreaterEqual(max(foot['x']-56*.0254,foot['y']-46*.0254),.5)
        self.assertIn('stroke-dasharray',(self.out/'enclosure-fit.svg').read_text())

    def test_reject_interference(self):
        enclosure(self.source,self.out,obj=self.obj)
        for case in ('topClearance','windowCoverage'):
            spec = json.loads((self.out/'enclosure.json').read_text())
            if case=='topClearance':
                spec['cavity']['height'] -= 2
            else:
                spec['windows'].pop(0)
            path = self.root/'spec.json'
            path.write_text(json.dumps(spec))
            out = self.root/case
            result = self.run_cli(out,'--spec',path)
            self.assertEqual(result.returncode,1,result.stderr+result.stdout)
            report = json.loads((out/'report.json').read_text())
            self.assertFalse(report['pass'])
            failed = {c['name'] for c in report['checks'] if not c['pass']}
            self.assertTrue({case,'shellSolidClearance'}<=failed,failed)
            ET.fromstring((out/'enclosure-fit.svg').read_bytes())

    def test_stl(self):
        enclosure(self.source,self.out,obj=self.obj)
        spec = json.loads((self.out/'enclosure.json').read_text())
        for lid,name in ((True,'closed'),(False,'open')):
            boxes = shell_boxes(spec,lid)
            for (_,a),(_,b) in itertools.combinations(boxes,2):
                self.assertTrue(any(min(a[i+3],b[i+3])-max(a[i],b[i])<=1e-8 for i in range(3)))
            text = (self.out/f'shell-{name}.stl').read_text('ascii')
            self.assertTrue(text.startswith('solid ') and text.endswith('endsolid enclosure\n'))
            self.assertEqual(text.count('facet normal'),12*len(boxes))
            points = [tuple(map(float,row.split()[1:])) for row in text.splitlines()
                      if row.strip().startswith('vertex ')]
            self.assertEqual(len(points),36*len(boxes))
            for i,(axis,key) in enumerate(zip(zip(*points),('width','length','height'))):
                self.assertAlmostEqual(max(axis)-min(axis),spec['cavity'][key]+(1 if i==2 and not lid else 2)*1.5)
            for i in range(0,len(points),36):
                self.assertEqual(len(set(points[i:i+36])),8)

    def test_draft_and_validation(self):
        report = enclosure(self.source,self.out,fallback_height=4)
        self.assertFalse(report['verified3d'])
        self.assertTrue(report['warnings'])
        for opts in [dict(wall=True),dict(clearance=.29),dict(trim_tail=-1),
                     dict(thickness=0),dict(top_margin=float('nan')),dict(fallback_height=2)]:
            with self.assertRaises(ValueError):
                enclosure(self.source,self.root/'invalid',obj=self.obj,**opts)
        spec = json.loads((self.out/'enclosure.json').read_text())
        spec['windows'][0]['start'] = False
        path = self.root/'bad.json'
        path.write_text(json.dumps(spec))
        with self.assertRaises(ValueError):
            enclosure(self.source,self.root/'invalid',obj=self.obj,spec=path)
        self.assertFalse((self.root/'invalid').exists())

    @patch('src.project.enclosure.download')
    @patch('src.project.enclosure.pcb_session')
    def test_eda(self,session,download):
        root = self.root/'source'
        (root/'pcb').mkdir(parents=True)
        (root/'test.eprj3').write_text('{}')
        (root/'pcb'/'test.epcb2').write_bytes(self.source.read_bytes())
        session.return_value.__enter__.return_value.run.return_value = [
            dict(ref=r,model=r!='U1') for r,*_ in self.parts]
        def export(client,path,*args):
            path.parent.mkdir()
            with ZipFile(path,'w') as z:
                z.write(self.obj,'model.obj')
        download.side_effect = export
        report = enclosure(root,self.out,eda='mock')
        self.assertEqual(report['model3dCoverage'],dict(total=7,present=6,missingRefs=['U1']))
        self.assertIn('U1',' '.join(report['warnings']))
        self.assertFalse(report['verified3d'])
        with self.assertRaises(ValueError):
            enclosure(root,root/'out',obj=self.obj)
        session.assert_called_once()

    def test_outside_envelope_crosses_wall(self):
        # 板左侧 x=-3，位于外壁之外，但板外实体跨过窗台。
        with self.obj.open('a') as stream:
            for y in (11,14):
                stream.write(f'\nv {2.54-3} {5.08-y} -0.7')
        report = enclosure(self.source,self.out,obj=self.obj)
        hits = next(c['value'] for c in report['checks'] if c['name']=='shellSolidClearance')
        self.assertTrue(any('J1/outside' in refs for refs in hits.values()))
        self.assertFalse(report['pass'])

    def test_bottom_envelope_and_trim(self):
        from src.project.enclosure import _parts, _collisions
        g = dict(box=(0,0,6,6),padBox=(1,1,5,5),pads=[])
        parts = dict(U2=dict(geometry=g,posMm=(4,4),rotation=0,module='other'))
        points = [(4,4,-3),(10,10,-3)]
        boxes = [('support',(6,-8,-3,8,-6,-1.6))]
        for tail,expected in ((1.4,{'support':['U2/bottom']}),(0,{})):
            m = dict(pcbMaxMm=1.6,effectiveBottomMm=tail)
            solids = _parts(dict(width=20,height=20),parts,points,m,[],[])[3]
            self.assertEqual(_collisions(boxes,solids,points,m),expected)
