from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_project_fit import synthetic
from src.project.fit import fit_project
from src.project.prune import prune_project
from src.project.traces import audit_traces, plan_traces, route, rules, verify


def pin(n,x,y):
    return dict(net=n,xy=(x,y),rect=(x-.1,y-.1,x+.1,y+.1))


class TraceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'board.epru'
        synthetic(self.path)
        fixed = {f'R{i}':[x,y,0] for i,(x,y) in enumerate(((3,2),(9,2),(3,8),(9,8)),1)}
        self.layout = json.loads(json.dumps(fit_project(self.path,dict(fixed=fixed))))
        self.c = dict(size=[10,10],keepouts=[])
        self.r = rules({},self.c['size'])
        self.pads = [pin('a',1,5),pin('a',9,5)]

    def test_shortcuts_and_locked_pairs(self):
        from src.project.traces import reduce_bends, bend_count
        pts = [(1,1),(2,1),(3,2),(4,2),(5,3),(7,3),(9,5)]
        pads = [pin('a',1,1),pin('a',9,5)]
        paths = [dict(net='a',points=pts)]
        report = dict(traces=paths,rules=self.r,nets=['a'],
                      audit=verify(self.c,pads,self.r,paths,['a']))
        data = self.c,pads,None
        reduce_bends(data,report,dict(pairs=[dict(positive='a',negative='b')]))
        self.assertEqual(report['traces'],paths)
        reduce_bends(data,report,dict(pairs=[]))
        self.assertEqual(bend_count(report['traces']),1)
        self.assertEqual(report['traces'][0]['points'],[(1,1),[5,1],(9,5)])
        self.assertTrue(report['audit']['passed'])

    def test_shortcut_keeps_branch_and_obstacle(self):
        from src.project.traces import miter_traces
        route = [(1,5),(2,5),(3,6),(4,7),(6,7),(8,5),(9,5)]
        paths = [dict(net='a',points=route.copy()),dict(net='a',points=[(5,7),(5,9)])]
        pads = self.pads+[pin('a',5,9)]
        miter_traces(self.c,pads,self.r,paths,straighten=True)
        self.assertTrue(verify(self.c,pads,self.r,paths,['a'])['passed'])
        self.c['keepouts'] = [(4,4,6,6)]
        paths = [dict(net='a',points=route.copy())]
        miter_traces(self.c,self.pads,self.r,paths,straighten=True)
        self.assertGreater(len(paths[0]['points']),2)
        self.assertTrue(verify(self.c,self.pads,self.r,paths,['a'])['passed'])

    def test_off_grid_power_pad(self):
        from src.project.layers import dual_route
        from src.project.traces import simplify
        r = rules(dict(layers=2,grid=.05,width=.381,clearance=.1524),self.c['size'])
        for direction in (1,-1):
            x = 5+direction*1.023
            pads = [dict(net='V',xy=(x,3),rect=(x-.15,2.6,x+.15,3.4)),
                    pin('V',5+direction*4,3)]
            u = x-direction*.5
            pads.append(dict(net='X',xy=(u,3),rect=(u-.15,2.6,u+.15,3.4)))
            paths = dual_route(self.c,pads,r,['V'],simplify)
            self.assertTrue(verify(self.c,pads,r,paths,['V'])['passed'])
            pads[-1]['rect'] = (x-.1,2.6,x+.1,3.4)
            self.assertFalse(dual_route(self.c,pads,r,['V'],simplify))

    def test_diagonal_seed_on_copper(self):
        from src.project.layers import add_tracks
        seeds = {}
        add_tracks(seeds,[dict(layer='T',points=[(1,1),(4,4)])],1)
        self.assertEqual(set(seeds),{(x,x,0) for x in range(1,5)})

    def test_retain_complete_network(self):
        from src.project.traces import continue_traces
        seed = plan_traces(self.path,self.layout,config=dict(layers=2),selected=['A'])
        before = deepcopy(seed)
        report = continue_traces(self.path,self.layout,seed)
        self.assertEqual(before,seed)
        self.assertEqual(report['traces'][:len(seed['traces'])],seed['traces'])
        self.assertEqual(report['audit']['omitted'],[])
        self.assertEqual(report['audit'],audit_traces(self.path,self.layout,report))
        with self.assertRaises(ValueError):
            continue_traces(self.path,self.layout,seed,['A'])
        seed['traces'].pop()
        with self.assertRaises(ValueError):
            continue_traces(self.path,self.layout,seed)

    def test_ground_return(self):
        seed = plan_traces(self.path,self.layout,config=dict(layers=2),selected=['A'])
        seed['returnVias'] = [dict(net='GND',xy=[6,5])]
        result = audit_traces(self.path,self.layout,seed)
        self.assertFalse(result['referencePlaneVerified'])
        self.assertEqual(result['viaCount'],seed['audit']['viaCount']+1)
        seed['returnVias'][0]['xy'] = [0,0]
        self.assertTrue(audit_traces(self.path,self.layout,seed)['violations'])
        seed['returnVias'][0]['net'] = 'A'
        with self.assertRaises(ValueError):
            audit_traces(self.path,self.layout,seed)

    def test_multidrop(self):
        report = plan_traces(self.path,self.layout,selected=['A'])
        self.assertTrue(report['audit']['passed'])
        self.assertEqual(report['audit']['traceCount'],3)
        self.assertEqual(report['audit']['omitted'],['GND'])
        report['traces'].pop()
        self.assertEqual(audit_traces(self.path,self.layout,report)['unrouted'],['A'])

    def test_obstacles(self):
        self.c['keepouts'] = [(4,2,6,8)]
        paths = route(self.c,self.pads,self.r,['a'])
        audit = verify(self.c,self.pads,self.r,paths,['a'])
        self.assertTrue(audit['passed'])
        raw = route(self.c,self.pads,dict(self.r,miter=False),['a'])
        original = verify(self.c,self.pads,self.r,raw,['a'])
        self.assertGreater(original['lengthMm'],14)
        self.assertLess(audit['lengthMm'],original['lengthMm'])
        self.assertEqual(audit['rightAngleCount'],0)
        self.c['keepouts'] = [(4,0,6,10)]
        paths = route(self.c,self.pads,self.r,['a'])
        self.assertFalse(verify(self.c,self.pads,self.r,paths,['a'])['passed'])

    def test_miter_roundtrip(self):
        from src.project.build import copper
        for cfg in ({},{'layers':2},{'layers':2,'forbidRightAngles':True}):
            report = plan_traces(self.path,self.layout,config=cfg,selected=['A'],
                                 repairs=1 if cfg.get('forbidRightAngles') else 0)
            self.assertEqual(report['attempts'][0]['violations'],0)
            audit = audit_traces(self.path,self.layout,report)
            self.assertTrue(audit['passed'])
            self.assertEqual(audit['rightAngleCount'],0)
            lines = [v for h,v in copper(report,audit,self.layout['sizeMm']) if h['type']=='LINE']
            self.assertTrue(any(v['startX']!=v['endX'] and v['startY']!=v['endY'] for v in lines))

    def test_angles_and_rules(self):
        def check(points,**flags):
            return verify(self.c,self.pads,rules(flags,self.c['size']),
                          [dict(net='a',points=points)],['a'])
        pts = [(1,5),(2,6),(3,5),(9,5)]
        self.assertEqual(check(pts)['rightAngleCount'],1)
        self.assertTrue(check(pts)['passed'])
        self.assertFalse(check(pts,forbidRightAngles=True)['passed'])
        with self.assertRaisesRegex(ValueError,'45'):
            check([(1,5),(3,6),(9,5)])
        for name in ('forbidRightAngles','miter'):
            with self.assertRaises(ValueError):
                rules({name:1},self.c['size'])

    def test_tiers(self):
        from src.project.traces import net_priority_tier
        for tier,names in enumerate(('USB_DP NRST XTAL SWDIO D+ EN BOOT0','VCC GND 3V3',
                                     'UART I2C SPI SDA','GPIO1 PA4')):
            for name in names.split():
                self.assertEqual(net_priority_tier(name),tier)

    def test_miter_preserves_branch_and_shrinks_at_obstacle(self):
        from src.project.traces import miter_traces
        pads = [pin('a',1,1),pin('a',5,5),pin('a',8,1)]
        paths = [dict(net='a',points=[(1,1),(5,1),(5,5)]),dict(net='a',points=[(5,1),(8,1)])]
        miter_traces(self.c,pads,self.r,paths)
        audit = verify(self.c,pads,self.r,paths,['a'])
        self.assertTrue(audit['passed'])
        self.assertEqual(audit['rightAngleCount'],1)
        self.c['keepouts'] = [(4,1.35,4.65,2)]
        paths.pop()
        miter_traces(self.c,pads[:2],self.r,paths)
        self.assertTrue(verify(self.c,pads[:2],self.r,paths,['a'])['passed'])
        self.assertTrue(4.5<paths[0]['points'][1][0]<5)

    def test_collision(self):
        pads = self.pads+[pin('b',5,1),pin('b',5,9),pin('',2,5)]
        paths = [dict(net=n,points=[p['xy'] for p in pads if p['net']==n]) for n in ('a','b')]
        audit = verify(self.c,pads,self.r,paths,['a','b'])
        self.assertEqual(len(audit['violations']),2)
        self.assertFalse(audit['passed'])
        self.assertEqual(audit['unrouted'],[])

    def test_revalidate_candidate(self):
        bad = deepcopy(self.layout)
        bad['candidates'][0]['poses']['R1'] = [30,30,0]
        with self.assertRaisesRegex(ValueError,'几何复验'):
            plan_traces(self.path,bad)
        with self.assertRaises(ValueError):
            plan_traces(self.path,self.layout,index=-1)

    def test_source_change(self):
        plan = prune_project(self.path,self.path.parent/'cut')
        self.path.write_text(self.path.read_text().replace('"A"','"DIFFERENT"'))
        with self.assertRaisesRegex(ValueError,'源工程'):
            plan_traces(self.path,self.layout)
        with self.assertRaisesRegex(ValueError,'来源不匹配'):
            fit_project(self.path,{},plan)

    def test_validate_saved(self):
        report = plan_traces(self.path,self.layout,selected=['A'])
        report['traces'][0]['points'][0] = [0,0]
        with self.assertRaisesRegex(ValueError,'起止焊盘'):
            audit_traces(self.path,self.layout,report)
        report['layoutId'] = 'stale'
        with self.assertRaisesRegex(ValueError,'不匹配'):
            audit_traces(self.path,self.layout,report)

    def test_rule_errors(self):
        for config in [dict(width=0),dict(grid=.00001),dict(clearance=-1),dict(margin=1)]:
            with self.assertRaises(ValueError):
                plan_traces(self.path,self.layout,config=config)
        with self.assertRaises(ValueError):
            plan_traces(self.path,self.layout,selected=['not_found'])

    def test_cli_roundtrip(self):
        layout = self.path.with_suffix('.json')
        out = self.path.with_suffix('.route.json')
        layout.write_text(json.dumps(self.layout))
        def cli(*args):
            return subprocess.run([sys.executable,'-B','pcb_mini.py','traces',self.path,
                                   '--layout',layout,*args],text=True,capture_output=True)
        first = cli('--nets','A','--out',out)
        self.assertEqual(first.returncode,0,first.stderr)
        second = cli('--audit',out)
        self.assertEqual(second.returncode,0,second.stderr)
        self.assertEqual(json.loads(second.stdout)['audit'],json.loads(first.stdout)['audit'])
        self.assertEqual(cli('--nets','A','--out',out).returncode,2)

    def test_compare_prefers_routed(self):
        from src.project.traces import compare_candidates
        layout = deepcopy(self.layout)
        layout['constraints']['fixed'] = {}
        layout['candidates'] = layout['candidates'][:1]
        layout['constraints']['keepouts'] = [[5,0,6,10.16]]
        layout['candidates'].append(dict(method='stack',issues=[],poses={
            f'R{i+1}':[2,1.3+2.2*i,0] for i in range(4)}))
        best = compare_candidates(self.path,layout,selected=['A'])
        self.assertEqual(best['candidate'],1)
        self.assertFalse(best['trials'][0]['passed'])
        self.assertTrue(audit_traces(self.path,layout,best)['passed'])

    def test_two_layer_escape(self):
        barrier = dict(net='',xy=(5,5),rect=(4,0,6,10))
        pads = [*self.pads,barrier]
        r = rules(dict(layers=2),self.c['size'])
        self.assertFalse(route(self.c,pads,self.r,['a']))
        paths = route(self.c,pads,r,['a'])
        summary = verify(self.c,pads,r,paths,['a'])
        self.assertTrue(summary['passed'])
        self.assertEqual(summary['viaCount'],2)
        barrier['both']=True
        self.assertFalse(verify(self.c,pads,r,paths,['a'])['passed'])
        self.assertFalse(route(self.c,pads,r,['a']))

    def test_via_clearance_and_continuity(self):
        r = rules(dict(layers=2),self.c['size'])
        legs = [dict(layer='T',points=[(1,5),(1.2,5)]),
                dict(layer='B',points=[(1.2,5),(1.3,5)]),
                dict(layer='T',points=[(1.3,5),(9,5)])]
        paths = [dict(net='a',runs=legs)]
        d = verify(self.c,self.pads,r,paths,['a'])
        self.assertIn([0,'a','过孔间距不足'],d['violations'])
        self.assertIn([0,'a','过孔靠近焊盘'],d['violations'])
        legs[1]['points'][0]=(1.25,5)
        with self.assertRaisesRegex(ValueError,'换层'):
            verify(self.c,self.pads,r,paths,['a'])

    def test_bottom_endpoints(self):
        r = rules(dict(layers=2),self.c['size'])
        paths = [dict(net='a',runs=[dict(layer='B',points=[(1,5),(9,5)])])]
        with self.assertRaisesRegex(ValueError,'起止焊盘'):
            verify(self.c,self.pads,r,paths,['a'])
        for p in self.pads:
            p.update(both=True,through=True)
        self.assertTrue(verify(self.c,self.pads,r,paths,['a'])['passed'])
        with self.assertRaisesRegex(ValueError,'图层'):
            verify(self.c,self.pads,self.r,paths,['a'])

    def test_via_rules(self):
        for raw in [dict(layers=3),dict(layers=True),dict(layers=2,viaDiameter=.3,viaDrill=.3),
                    dict(layers=2,viaPenalty=-1),dict(layers=1,viaDiameter=.8)]:
            with self.assertRaises(ValueError):
                rules(raw,self.c['size'])

    def test_dual_roundtrip(self):
        report = plan_traces(self.path,self.layout,config=dict(layers=2),selected=['A'])
        self.assertEqual(report['layer'],'TB')
        self.assertTrue(report['audit']['passed'])
        self.assertEqual(audit_traces(self.path,self.layout,json.loads(json.dumps(report))),report['audit'])

    def test_partial_report_pin_groups(self):
        pads = [dict(**p,ref='X',pin=str(i)) for i,p in enumerate(self.pads)]
        audit = verify(self.c,pads,self.r,[],['a'])
        self.assertEqual(audit['missingLinks'],1)
        self.assertEqual([g[0]['pin'] for g in audit['disconnected']['a']],['0','1'])

    def test_attempt_budget(self):
        for attempts in [0,11,1.5,False]:
            with self.assertRaises(ValueError):
                plan_traces(self.path,self.layout,attempts=attempts)
        d = plan_traces(self.path,self.layout,selected=['A'],attempts=5)
        self.assertEqual(len(d['attempts']),1)
        self.assertEqual(d['audit']['missingLinks'],0)

    def test_via_crosses_foreign_line(self):
        r = rules(dict(layers=2),self.c['size'])
        legs = [dict(layer='T',points=[(1,5),(3,5)]),
                dict(layer='B',points=[(3,5),(7,5)]),
                dict(layer='T',points=[(7,5),(9,5)])]
        pads = self.pads+[pin('b',3.4,1),pin('b',3.4,9)]
        paths = [dict(net='a',runs=legs),dict(net='b',points=[(3.4,1),(3.4,9)])]
        d = verify(self.c,pads,r,paths,['a','b'])
        self.assertEqual(d['violations'],[[0,'a','过孔与异网走线净距不足']])

    def test_branch_joins_existing_line(self):
        r = rules(dict(layers=2),self.c['size'])
        pads = [pin('a',1,1),pin('a',5,1),pin('a',3,8)]
        paths = route(self.c,pads,r,['a'])
        audit = verify(self.c,pads,r,paths,['a'])
        self.assertTrue(audit['passed'])
        self.assertEqual(audit['lengthMm'],11)
        self.assertEqual(paths[1]['runs'][0]['points'][0],(3,1))
        with self.assertRaisesRegex(ValueError,'分支'):
            verify(self.c,pads,r,paths[1:],['a'])
        paths[1]['runs'][0]['layer']='B'
        with self.assertRaisesRegex(ValueError,'分支'):
            verify(self.c,pads,r,paths,['a'])

    def test_branch_cannot_join_other_net(self):
        pads = self.pads+[pin('b',5,2),pin('b',5,9)]
        paths = [dict(net='a',points=[(1,5),(9,5)]),dict(net='b',points=[(5,5),(5,9)])]
        with self.assertRaisesRegex(ValueError,'分支'):
            verify(self.c,pads,self.r,paths,['a','b'])

    def test_repair_limits_and_early_exit(self):
        for n in (-1,51,True):
            with self.assertRaises(ValueError):
                plan_traces(self.path,self.layout,config=dict(layers=2),repairs=n)
        with self.assertRaises(ValueError):
            plan_traces(self.path,self.layout,repairs=1)
        report = plan_traces(self.path,self.layout,config=dict(layers=2),selected=['A'],repairs=2)
        self.assertTrue(report['audit']['passed'])
        self.assertEqual(report['repairs'],[])

    def test_local_repair_preserves_unrelated_copper(self):
        from src.project.traces import repair
        r = rules(dict(layers=2),self.c['size'])
        pads = self.pads+[pin('b',5,1),pin('b',5,9),pin('c',1,1),pin('c',2,1)]
        paths = route(self.c,pads,r,['b','c'])
        order = ['a','b','c']
        report = dict(traces=paths,nets=order,audit=verify(self.c,pads,r,paths,order))
        saved = deepcopy(paths[1])
        self.assertEqual(report['audit']['missingLinks'],1)
        repair(self.c,pads,r,report,1)
        self.assertTrue(report['audit']['passed'])
        self.assertIn(saved,report['traces'])
        self.assertTrue(report['repairs'][0]['accepted'])
        self.assertEqual(report['audit'],verify(self.c,pads,r,report['traces'],order))

    def test_priority_and_limit_validation(self):
        for cfg in [dict(priority='A'),dict(priority=['A','A']),dict(priority=['BAD']),
                    dict(limits={'A':{'maxVias':-1}}),dict(limits={'A':{'maxLengthMm':0}}),
                    dict(limits={'BAD':{'maxVias':1}}),dict(limits={'A':{'maxVias':True}})]:
            with self.assertRaises(ValueError):
                plan_traces(self.path,self.layout,config=cfg)
        with self.assertRaisesRegex(ValueError,'未纳入'):
            plan_traces(self.path,self.layout,config={'priority':['GND']},selected=['A'])

    def test_fixed_priority_all_attempts(self):
        cfg = dict(priority=['GND'],limits={'GND':{'maxLengthMm':.1}})
        result = plan_traces(self.path,self.layout,config=cfg,attempts=3)
        self.assertTrue(all(x['nets'][0]=='GND' for x in result['attempts']))
        audit = result['audit']
        self.assertFalse(audit['passed'])
        self.assertEqual(audit['priorityFailures'],['GND'])
        self.assertTrue(audit['netMetrics']['GND']['connected'])
        self.assertEqual(audit['limitFailures'][0][:2],['GND','maxLengthMm'])
        result['audit'] = dict(passed=True)
        self.assertEqual(audit_traces(self.path,self.layout,result),audit)

    def test_no_via_policy(self):
        pads = self.pads+[dict(net='',xy=(5,5),rect=(4,0,6,10))]
        r = rules(dict(layers=2,limits={'a':{'maxVias':0}}),self.c['size'])
        self.assertFalse(route(self.c,pads,r,['a']))
        other = rules(dict(layers=2),self.c['size'])
        paths = route(self.c,pads,other,['a'])
        audit = verify(self.c,pads,r,paths,['a'])
        self.assertFalse(audit['passed'])
        self.assertEqual(audit['limitFailures'],[['a','maxVias',2,0]])

    def test_repair_preserves_priority(self):
        from src.project.traces import repair
        r = rules(dict(layers=2,priority=['b']),self.c['size'])
        pads = self.pads+[pin('b',5,1),pin('b',5,9)]
        paths = route(self.c,pads,r,['b'])
        report = dict(traces=paths,nets=['b','a'],audit=verify(self.c,pads,r,paths,['b','a']))
        repair(self.c,pads,r,report,2)
        self.assertEqual(report['repairs'],[])
        self.assertEqual(report['traces'],paths)

    def test_priority_detects_foreign_crossing(self):
        pads = self.pads+[pin('b',5,1),pin('b',5,9)]
        paths = [dict(net=n,points=[p['xy'] for p in pads if p['net']==n]) for n in ('a','b')]
        r = rules(dict(priority=['a']),self.c['size'])
        for sequence in (paths,paths[::-1]):
            result = verify(self.c,pads,r,sequence,['a','b'])
            self.assertEqual(result['violationNets'],['a','b'])
            self.assertEqual(result['priorityFailures'],['a'])
