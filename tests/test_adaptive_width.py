import tempfile
import unittest
from pathlib import Path

from test_infer import source
from test_project_fit import synthetic
from src.project import wiring
from src.project.build import build_project
from src.project.fit import fit_project
from src.project.infer import infer_constraints


def rules(low=5):
    track = dict(isOpen=True,content=[dict(stroDef=10,stroMin=x) for x in (None,-1,8,low)])
    spacing = dict(isOpen=True,content=[dict(spacDef=7,spacMin=x) for x in (0,6,4)])
    return [(dict(type='RULE'),dict(ruleState='DEFAULT',ruleContext=dict(
        unit='mm',track=track,spacing=spacing)))]


class AdaptiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/'board.epru'

    def test_defaults(self):
        self.assertEqual(wiring.defaults(rules()),dict(track=10,spacing=7,trackMin=5,spacingMin=4))

    def test_pitch_and_layers(self):
        pads = [dict(pin=str(i),center=[i*.5,0]) for i in range(3)]
        pads.append(dict(pin='0',center=[-.01,0]))
        parts = {'U1':dict(geometry=dict(pads=pads),pinNets={'0':'IO','1':'VCC','2':'GND'})}
        self.assertEqual(wiring.min_pad_pitch(parts),{'U1':.5})
        for n,other in [(2,10),(6,6)]:
            widths,_,_ = wiring.resolve(rules(),{'VCC','+5V','GND','IO','A'},{'VCC':18,'IO':7.09},
                                        {},adaptive_width=True,parts=parts,layer_count=n)
            self.assertEqual([widths[k]['widthMil'] for k in ('VCC','+5V','GND','IO','A')],
                             [18,10,10,6,other])
            self.assertIn('细间距',widths['IO']['reason'])
            self.assertIn('floor',widths['IO']['reason'])

    def test_policy(self):
        policy = dict(widths={'IO':dict(widthMil=5,reason='局部扇出')})
        with self.assertRaisesRegex(ValueError,'基准'):
            wiring.resolve(rules(),{'IO'},{},policy,adaptive_width=False)
        for low,width in [(5,5),(2,4),(7,7)]:
            data = policy['widths']['IO']
            data['widthMil'] = width
            args = dict(adaptive_width=True,layer_count=6)
            self.assertEqual(wiring.resolve(rules(low),{'IO'},{},policy,**args)[0]['IO'],data)
            data['widthMil'] -= .1
            with self.assertRaisesRegex(ValueError,'floor'):
                wiring.resolve(rules(low),{'IO'},{},policy,**args)
            self.assertEqual(wiring.resolve(rules(low),{'IO'},{},{},**args)[0]['IO']['widthMil'],
                             max(6,width))

    def test_build(self):
        synthetic(self.src)
        layout = fit_project(self.src,{})
        result = build_project(self.src,layout,self.src.parent/'out',add_layers=True,adaptive_width=True)
        profile = result['routingProfile']
        self.assertTrue(profile['adaptiveWidth'])
        self.assertEqual(next(c['width'] for c in profile['classes'] if 'A' in c['nets']),6.)

    def test_clusters(self):
        source(self.src,[('CN1',400,360,0,['A','GND']),('H7',1000,400,0,['B','GND']),
                         ('U1',500,400,0,['OSC1','OSC2','RF','GND']),
                         ('U14',500,300,0,['OSC1','OSC2']),('R1',600,500,0,['RF','GND']),
                         ('U8',750,400,0,['$1N1','VCC','GND','BIAS']),
                         ('U2',750,300,0,['$1N1','+5V']),('C1',750,500,0,['VCC','GND']),
                         ('C2',850,400,0,['BIAS','GND'])])
        self.src.write_text(self.src.read_text().replace('LDO','2.2uH').replace(
            '"Designator": "U14"','"Designator": "U14", "Value": "32.768kHz"'))
        c = infer_constraints(self.src,clusters=True)['constraints']
        self.assertEqual(set(c['anchors']),{'CN1','H7'})
        self.assertIn('right',c['anchors']['H7'])
        self.assertCountEqual([(r['ref'],r['target']) for r in c['proximity']],
                              [('U14','U1')]*2+[('U2','U8'),('R1','U1'),('C1','U8'),('C2','U8')])
        coil = next(r for r in c['proximity'] if r['ref']=='U2')
        self.assertEqual((coil['targetPin'],coil['maxDistanceMm']),('1',4.04))
        layout = fit_project(self.src,dict(c,gap=1.))
        self.assertTrue(layout['feasible'],layout['candidates'][0]['issues'])

    def test_source_compact_and_show_layers(self):
        from src.project.build import documents, upgrade_stackup
        source(self.src,[('U1',400,400,0,['N1','N2','VCC','GND']),
                         ('R1',460,400,0,['N1','GND']),
                         ('U8',900,400,0,['N3','N4','VCC','GND']),
                         ('R2',960,400,0,['N3','GND'])])
        layout = fit_project(self.src,dict(size=[24,18],gap=1.0,edge=1.0))
        self.assertTrue(layout['feasible'])
        sc = next((c for c in layout['candidates'] if c['method'].startswith('sourceCompact')),None)
        self.assertIsNotNone(sc)
        # R1 stays beside U1 (left half), R2 stays beside U8 (right half).
        self.assertLess(sc['poses']['R1'][0], sc['poses']['R2'][0])
        self.assertLess(sc['poses']['U1'][0], sc['poses']['U8'][0])
        # Previously hidden inner layers must be shown when upgraded to 6 layers.
        rows = [
            (dict(type='LAYER',id='["LAYER",1]'),dict(layerId=1,layerType='TOP',use=True,show=True,layerStatus=1)),
            (dict(type='LAYER',id='["LAYER",15]'),dict(layerId=15,layerType='PLANE',use=True,show=True,layerStatus=1)),
            (dict(type='LAYER',id='["LAYER",16]'),dict(layerId=16,layerType='SIGNAL',use=True,show=True,layerStatus=1)),
            (dict(type='LAYER',id='["LAYER",17]'),dict(layerId=17,layerType='SIGNAL',use=False,show=False,layerStatus=0)),
            (dict(type='LAYER',id='["LAYER",18]'),dict(layerId=18,layerType='SIGNAL',use=False,show=False,layerStatus=0)),
            (dict(type='LAYER',id='["LAYER",2]'),dict(layerId=2,layerType='BOTTOM',use=True,show=True,layerStatus=1)),
        ]
        upgrade_stackup(rows,add_layers=True)
        by_id = {v['layerId']:v for h,v in rows if h['type']=='LAYER'}
        for z in (1,15,16,17,18,2):
            self.assertTrue(by_id[z]['use'])
            self.assertTrue(by_id[z]['show'])
            self.assertEqual(by_id[z]['layerStatus'],1)

    def test_fine_pitch_power_fanout_clearance_audit(self):
        profile = dict(adaptiveWidth=True, trackMinMil=5.0, defaultsMil=dict(spacing=6.0),
                       widthBasis={'+5V': dict(widthMil=12.0, reason='power')}, pairs=[])
        # A 55 mil, 5 mil +5V trace escaping a fine-pitch pad with an adjacent foreign GND pad
        # 14 mil center-to-center away (pad width 10 -> half=5, trace half at 6 mil=3 -> gap=6.0 < 6.25).
        line = dict(netName='+5V', layerId=2, width=5.0, startX=0.0, startY=0.0, endX=55.0, endY=0.0)
        pads = [
            dict(id='p1', net='+5V', layerId=2, x=0.0, y=0.0, width=10.0, height=10.0),
            dict(id='p2', net='GND', layerId=2, x=25.0, y=14.0, width=10.0, height=10.0),
        ]
        # Without pads info, >48 mil fails as before
        self.assertFalse(wiring.audit([line], profile)['passed'])
        # With live pads, physically clearance-blocked short pad fanout passes cleanly with audit reason
        res = wiring.audit([line], profile, pads=pads, clearance_mil=6.0)
        self.assertTrue(res['passed'])
        self.assertEqual(res['widthViolations'], [])
        self.assertEqual(res['neckDownSegments'][0]['reason'], 'fine_pitch_pad_fanout_clearance_limit')
        # Open-space 55 mil trace (foreign pad far away) must STILL fail and trigger widening!
        far_pads = [
            dict(id='p1', net='+5V', layerId=2, x=0.0, y=0.0, width=10.0, height=10.0),
            dict(id='p2', net='GND', layerId=2, x=25.0, y=60.0, width=10.0, height=10.0),
        ]
        self.assertFalse(wiring.audit([line], profile, pads=far_pads, clearance_mil=6.0)['passed'])
        # Long trunk (>90 mil) must NEVER be exempted even if passing near a pad!
        long_line = dict(line, endX=120.0)
        self.assertFalse(wiring.audit([long_line], profile, pads=pads, clearance_mil=6.0)['passed'])
