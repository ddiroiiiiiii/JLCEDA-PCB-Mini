from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_project_fit import synthetic
from src.project.build import documents, build_project, extract_routing_profile
from src.project.mechanical import mechanical
from src.project.wiring import audit


class MechanicalWiring(unittest.TestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as d:
            from src.project.fit import fit_project
            path = Path(d)/'src.epru'
            synthetic(path)
            fixed = {'R1':[7,7,0],'R2':[17,7,90],'R3':[7,17,180],'R4':[17,17,270]}
            spec = dict(mechanical=dict(screw='M1.6',cornerRadiusMm=2),size=[24,24],fixed=fixed)
            layout = fit_project(path,spec)
            result = build_project(path,layout,Path(d)/'board')
            self.assertEqual(result['cornerRadiusMm'],2)
            self.assertEqual([h['diameterMm'] for h in result['mountingHoles']],[1.8]*4)
            rows = documents(Path(d)/'board')['PCB',result['boardUuid']]
            pads = [v for h,v in rows if h['type']=='PAD']
            self.assertEqual(len(pads),4)
            self.assertEqual(sum(h['type']=='POLY' and v.get('layerId')==11 for h,v in rows),1)
            self.assertEqual({(round(v['centerX']*.0254,2),round(-v['centerY']*.0254,2)) for v in pads},
                             {(x,y) for x in (1.9,22.1) for y in (1.9,22.1)})
            for pad in pads:
                self.assertTrue(pad['plated'] and pad['locked'])
                self.assertEqual((pad['layerId'],pad['netName'],pad['hole']['holeType']),(12,'','ROUND'))
                self.assertAlmostEqual(pad['hole']['width']*.0254,1.8,5)
                self.assertAlmostEqual(pad['defaultPad']['width']*.0254,2.5,5)
            self.assertEqual(list(result['silkscreen']['angles'].values()),[0]*4)
            spec['mechanical'] = dict(screw='M2')
            rect = fit_project(path,spec)
            self.assertTrue(rect['feasible'])
            self.assertEqual(len(build_project(path,rect,Path(d)/'rect')['mountingHoles']),4)
            fixed['R1'] = [2.1,2.1,0]
            blocked = fit_project(path,spec)
            self.assertFalse(blocked['feasible'])
            self.assertTrue(any(i[0]=='R1' and '禁布区' in i[1] for i in blocked['candidates'][0]['issues']))

    def test_mechanical(self):
        m = mechanical(dict(cornerRadiusMm=2,screw='M2'),[20,24])
        self.assertEqual([p.count('ARC') for p in m['paths']],[4])
        self.assertEqual(len(m['profile']['rings']),1)
        self.assertEqual(m['holes'][0]['diameterMm'],2.2)
        for spec in [dict(screw='M2',insetMm=1),dict(cornerRadiusMm=12),dict(screw='M3'),dict(screw='M2',padDiameterMm=2.2)]:
            with self.assertRaises(ValueError):
                mechanical(spec,[20,24])

    def profile(self,policy=None):
        ctx = dict(unit='mil',track=dict(isOpen=True,content=[dict(stroDef=10)]),
                   spacing=dict(isOpen=True,content=[dict(spacDef=6)]),differPairLenTolerMax=5)
        rows = [(dict(type='RULE'),dict(ruleState='DEFAULT',ruleContext=ctx)),
                (dict(type='LINE'),dict(layerId=1,netName='GND',width=4))]
        return extract_routing_profile(rows,{'GND','5V','CLK_P','CLK_N'},policy=policy)

    def test_width(self):
        p = self.profile(dict(widths={'5V':dict(widthMil=15,reason='supply resistance budget')}))
        self.assertEqual(p['widthBasis']['GND']['widthMil'],10)
        self.assertEqual(p['widthBasis']['5V']['widthMil'],15)
        for item in [dict(widthMil=9,reason='space'),dict(widthMil=20),dict(widthMil=20,reason=' ')]:
            with self.assertRaises(ValueError):
                self.profile(dict(widths={'5V':item}))

    def test_pair(self):
        profile = self.profile()
        a = dict(layerId=1,netName='CLK_P',width=10,startX=0,endX=100,startY=0,endY=0)
        b = dict(a,netName='CLK_N',startY=16,endY=16)
        self.assertTrue(audit([a,b],profile)['passed'])
        for line in [dict(b,width=9),dict(b,startY=15,endY=15),dict(b,endX=110),dict(b,layerId=2)]:
            self.assertFalse(audit([a,line],profile)['passed'])
        self.assertFalse(audit([a],profile)['passed'])

    def test_pair_clearance_conflict(self):
        profile = self.profile()
        pair = profile['pairs'][0]
        pair['gapMil'] = 5.9843
        a = dict(layerId=1,netName='CLK_P',width=10,startX=0,endX=100,startY=0,endY=0)
        b = dict(a,netName='CLK_N',startY=16,endY=16)
        rules = dict(clearance=.1524)
        check = audit([a,b],profile,rules)['pairChecks'][0]
        self.assertEqual(check['routingClearanceMil'],6)
        self.assertEqual(check['parallelAtClearance']['CLK_P'][0]['parallelMil'],100)
        self.assertTrue(check['unmatchedSpans'])
        segments = [a,dict(b,endX=40),dict(b,startX=100,endX=60),dict(b,layerId=2)]
        metric = audit(segments,profile,rules)['pairChecks'][0]['parallelAtClearance']
        self.assertEqual(metric['CLK_P'],[dict(layerId=1,totalMil=100,parallelMil=80)])
        self.assertEqual(metric['CLK_N'][1]['parallelMil'],0)
        self.assertEqual(check['targetGapMil'],5.9843)
        self.assertIn('差分目标间距加容差仍低于布线净距下限',check['issues'])
        pair['toleranceMil'] = .0157
        self.assertTrue(audit([a,b],profile,rules)['passed'])
        self.assertFalse(audit([a,dict(b,startY=15.9843,endY=15.9843)],profile,rules)['passed'])

    def test_split_and_partial_pair(self):
        profile = self.profile()
        a = dict(layerId=1,netName='CLK_P',width=10,startX=0,endX=100,startY=0,endY=0)
        b = dict(a,netName='CLK_N',startY=16,endY=16,endX=40)
        c = dict(b,startX=100,endX=40)
        self.assertTrue(audit([a,c,b],profile)['passed'])
        result = audit([a,dict(c,endX=41),b],profile)
        self.assertFalse(result['passed'])
        self.assertEqual(result['pairChecks'][0]['unmatchedSpans'],[
            dict(net='CLK_P',layerId=1,segment=0,startMil=40,endMil=41)])

    def test_direct_pair_transaction(self):
        from src.project.traces import rules, direct_pairs
        profile = self.profile()
        c = dict(size=[10,10],keepouts=[])
        nets = ['CLK_P','CLK_N']
        pads = [dict(net=n,xy=(x,y),rect=(x-.08,y-.08,x+.08,y+.08))
                for n,y in zip(nets,[4,4+16*.0254]) for x in (1,9)]
        for layers in (1,2):
            r = rules(dict(width=.254,layers=layers),c['size'])
            report = dict(rules=r,nets=nets,traces=[])
            c['keepouts'] = [[3,3,5,5]]
            direct_pairs((c,pads,None),report,profile)
            self.assertEqual(report['traces'],[])
            c['keepouts'] = []
            direct_pairs((c,pads,None),report,profile)
            self.assertEqual(report['directPairs'],[nets])
            self.assertTrue(report['audit']['passed'])

    def test_per_net_width_and_recheck(self):
        from src.project.fit import fit_project
        from src.project.traces import plan_traces, audit_traces
        with TemporaryDirectory() as d:
            path = Path(d)/'board.epru'
            synthetic(path)
            fixed = {f'R{i}':[x,y,0] for i,(x,y) in enumerate(((3,2),(9,2),(3,8),(9,8)),1)}
            layout = fit_project(path,dict(fixed=fixed))
            policy = dict(widths={'GND':dict(widthMil=18,reason='test return width')})
            r = plan_traces(path,layout,config=dict(wirePolicy=policy,layers=2))
            self.assertAlmostEqual(r['rules']['widths']['GND'],18*.0254)
            self.assertEqual(r['audit'],audit_traces(path,layout,r))
            r['rules']['widths']['GND'] = .1
            self.assertTrue(audit_traces(path,layout,r)['wireAudit']['widthViolations'])
