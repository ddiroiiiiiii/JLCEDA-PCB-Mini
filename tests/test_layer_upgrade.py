import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

import test_manufacture
from test_build import row
from test_project_fit import synthetic
from test_project_traces import pin
from src.parts.shrink import analyze_shrink, main
from src.pcb.manufacture import audit
from src.project.build import build_project, documents, upgrade_stackup
from src.project.fit import fit_project
from src.project.traces import plan_traces, audit_traces, route, rules, verify
from src.views.preview import render


class UpgradeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root/'sample.epru'
        synthetic(self.src)

    def test_prune(self):
        full = analyze_shrink(self.src)
        plan = dict(sourceId=full['sourceId'],boardUuid=full['boardUuid'],keptRefs=['R2'])
        path = self.root/'shrink_plan.json'
        path.write_text(json.dumps(plan))
        out = self.root/'result.json'
        self.assertEqual(main(['analyze',str(self.src),'--plan',str(path),'--out',str(out)]),0)
        result = json.loads(out.read_text('utf8'))
        self.assertEqual(result['keptRefs'],['R2'])
        self.assertEqual(result['prunedCount'],3)
        self.assertEqual([x['ref'] for x in result['items']],['R2'])
        self.assertEqual(result['summary']['totalBodyAreaMm2'],full['summary']['totalBodyAreaMm2']/4)
        for key in ('sourceId','boardUuid'):
            with self.assertRaisesRegex(ValueError,key):
                analyze_shrink(self.src,shrink={**plan,key:'other'})

    def corridor(self,count):
        # Only one track per plane fits between the two keepouts.
        rows = [row('DOCHEAD','fp',docType='FOOTPRINT',uuid='fp'),
                row('FILL','body',layerId=48,path=[[-16,16,'L',16,16,16,-16,-16,-16]]),
                row('PAD','1',layerId=12,num='1',centerX=0,centerY=0,plated=True,
                    hole=dict(width=12),defaultPad=dict(width=32,height=32,padType='RECT')),
                row('DOCHEAD','board',docType='PCB',uuid='board'),
                row('POLY','outline',layerId=11,path=['R',0,0,500,500])]
        fixed = {}
        for i in range(count):
            for side,x in enumerate((2,10)):
                ref = f'J{2*i+side+1}'
                fixed[ref] = [x,1+2*i,0]
                rows.append(row('COMPONENT',ref,x=100,y=-100,layerId=1,angle=0,
                                attrs={'Designator':ref,'Footprint':'fp'}))
                rows.append(row('PAD_NET',json.dumps(['PAD_NET',ref,'1','1']),
                                padNet=f'N{i}' if i else 'GND'))
        self.src.write_text(''.join(rows))
        return fit_project(self.src,dict(size=[12,12],fixed=fixed,
                                         keepouts=[[5,0,7,5.7],[5,6.3,7,12]]))

    def test_corridor(self):
        layout = self.corridor(4)
        for layers in (2,4,6):
            report = plan_traces(self.src,layout,config=dict(layers=layers),repairs=1)
            checked = audit_traces(self.src,layout,report)
            if layers==2:
                self.assertTrue(checked['unrouted'])
                continue
            self.assertTrue(checked['passed'],checked)
            self.assertFalse(checked['violations'])
            for side in ('both','I1'):
                svg = render(self.src,layout,report,layer=side)
                root = ElementTree.fromstring(svg)
                self.assertTrue(len(root.find(".//*[@id='copper-I1']")))
                self.assertIn('#4ecb8d',svg)

    def test_inner_vias_and_clearance(self):
        board = dict(size=[10,10],keepouts=[])
        pads = [pin('a',1,5),pin('a',9,5),dict(net='',xy=(5,5),rect=(4,0,6,10))]
        config = rules(dict(layers=6),board['size'])
        paths = route(board,pads,config,['a'])
        self.assertEqual([r['layer'] for r in paths[0]['runs']],['T','I1','T'])
        self.assertEqual(verify(board,pads,config,paths,['a'])['viaCount'],2)
        pads.extend(dict(pin('b',5,y),both=True,through=True) for y in (1,9))
        cross = dict(layer='I4',points=[(5,1),(5,9)])
        paths.append(dict(net='b',runs=[cross]))
        self.assertTrue(verify(board,pads,config,paths,['a','b'])['passed'])
        cross['layer'] = 'I1'
        self.assertIn([1,'b','异网走线净距不足'],verify(board,pads,config,paths,['a','b'])['violations'])

    def test_build(self):
        layout = self.corridor(6)
        four = self.root/'four'
        for src,out,n,options in [(self.src,four,4,dict(target_layers=4)),
                                  (self.src,self.root/'six',6,dict(target_layers=6)),
                                  (four,self.root/'auto',6,dict(add_layers=True))]:
            if src==four:
                layout = fit_project(src,layout['constraints'])
            report = plan_traces(src,layout,config=dict(layers=n))
            result = build_project(src,layout,out,traces_report=report,**options)
            stack = result['stackup']
            before = 4 if src==four else 2
            code,mm = ('JLC04161H-7628',1.586) if n==4 else ('JLC06161H-3313',1.560)
            self.assertEqual(stack,dict(sourceLayers=before,targetLayers=n,addedLayers=n-before,
                                        stackupCode=code,nominalThicknessMm=mm))
            records = documents(out)['PCB',result['boardUuid']]
            def values(kind):
                return [v for h,v in records if h['type']==kind]
            self.assertEqual([v['layerId'] for v in values('LAYER')],[1,*range(15,13+n),2])
            phys = values('LAYER_PHYS')
            ids = [1,361,15,362,16,363]
            if n==6:
                ids.extend([17,364,18,365])
            self.assertEqual([v['layerId'] for v in phys],ids+[2])
            self.assertTrue(all(v['layerType']=='SIGNAL' and v['use'] for v in values('LAYER')[1:-1]))
            self.assertEqual([v['zIndex'] for v in phys],[*range(1000,998+2*n),9000])
            self.assertEqual([v['thickness'] for v in phys],
                             [1.378,8.283,.598,41.929,.598,8.283,1.378] if n==4 else
                             [1.378,3.913,.598,21.654,.598,5.118,.598,21.654,.598,3.913,1.378])
            self.assertEqual({v['layerId'] for v in values('LINE')},{1,2,*range(15,13+n)})
            self.assertTrue({15,12+n}<={v['layerId'] for v in values('POUR') if v['netName']=='GND'})
        with self.assertRaisesRegex(ValueError,'降层'):
            build_project(four,layout,self.root/'bad',target_layers=2)

    def test_stackup_guards(self):
        layout = self.corridor(4)
        report = plan_traces(self.src,layout,config=dict(layers=4))
        out = self.root/'upgrade'
        with self.assertRaisesRegex(ValueError,'未启用'):
            build_project(self.src,layout,out,traces_report=report)
        with self.assertRaisesRegex(ValueError,'互斥'):
            build_project(self.src,layout,out,target_layers=4,add_layers=True)
        result = build_project(self.src,layout,out,add_layers=True,pour='none',traces_report=report)
        self.assertFalse(result['pourPlan'])
        rows = documents(out)['PCB',result['boardUuid']]
        self.assertFalse(any(h['type']=='POUR' for h,v in rows))
        self.assertEqual(upgrade_stackup(rows,add_layers=True)['targetLayers'],6)
        before = json.dumps(rows)
        self.assertEqual(upgrade_stackup(rows,add_layers=True)['addedLayers'],0)
        self.assertEqual(json.dumps(rows),before)

    def test_gerber(self):
        case = test_manufacture.ProjectManufactureTest()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with case.pcb.open('a') as stream:
            for z in (17,18):
                stream.write(row('LAYER',str(z),layerId=z,layerType='SIGNAL'))
        for i in (3,4):
            case.files[f'board.G{i}'] = 'layer'
        case.write_layers()
        result = audit(case.root,project=case.project)
        self.assertTrue(result['pass'])
        self.assertEqual(result['gerber']['copperLayers'],6)
        del case.files['board.G4']
        case.write_layers()
        with self.assertRaisesRegex(ValueError,'G4'):
            audit(case.root,project=case.project)
        for i in range(1,5):
            case.files[f'board.GL{i+1}'] = case.files.pop(f'board.G{i}','layer')
        case.write_layers()
        self.assertTrue(audit(case.root,project=case.project)['pass'])
