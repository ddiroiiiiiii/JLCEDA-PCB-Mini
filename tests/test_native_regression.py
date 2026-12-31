import unittest
from unittest.mock import Mock, patch

from shapely.geometry import Point
from src.project import native_usb as usb
from src.project.build import checks
from src.project.geometry import footprint, placed_slots
from src.project.traces import rules, verify, grid_route


class NativeRegression(unittest.TestCase):
    def test_line_width_fallback(self):
        client = Mock()
        client.run.side_effect = [True,[],dict(items=[],hasMore=False),[],0]
        checks(client)
        query = client.run.call_args_list[3].args[0]
        self.assertIn('l.getState_Width?.() ?? l.width ?? l.lineWidth',query)

    def test_transformed_slots(self):
        rows = [('POLY','outline',dict(layerId=48,path=['R',0,0,100,100])),
                ('PAD','pad',dict(defaultPad=dict(width=5,height=5,padType='RECT'),
                                  centerX=0,centerY=0,num=1,layerId=1)),
                ('FILL','e23',dict(layerId=12,path=[['CIRCLE',114.17,47.467,14.764]])),
                ('FILL','poly',dict(layerId=12,path=[0,0,'L',100,0,100,100,0,0])),
                ('HOLE','hole',dict(x=100,y=0,diameter=20))]
        circle,poly,hole = placed_slots(footprint(rows),(10,20,90))
        self.assertAlmostEqual(circle[0].x,10-47.467*.0254)
        self.assertAlmostEqual(circle[0].y,20-114.17*.0254)
        self.assertAlmostEqual(circle[1],.3750056)
        self.assertAlmostEqual(poly[0].area,2.54**2/2)
        self.assertTrue(hole[0].equals_exact(Point(10,17.46),1e-8))
        self.assertAlmostEqual(hole[1],.254)

    def test_device_clone(self):
        def device(attrs):
            return [({'type':'HEAD'},{}),({'type':'META'},dict(attributes=attrs,source='old'))]
        def component(ref,key):
            return (dict(type='COMPONENT',id=ref),dict(attrs={'Device':key,'Designator':ref,'Unique ID':ref}))
        board = [component('R10','r'),component('R11','r'),component('U1','u')]
        page = [component('R10','r'),
                (dict(type='ATTR',id='stale1'),dict(parentId='R10',key='Voltage-Supply(Max)',value='75V')),
                component('U1','u'),
                (dict(type='ATTR',id='fp1'),dict(parentId='U1',key='Footprint',value=None))]
        docs = {('PCB','b'):board,('SCH_PAGE','s'):page,
                ('DEVICE','r'):device({'Value':'10kΩ','Voltage-Supply(Max)':'75V'}),
                ('DEVICE','u'):device({'Supplier Part':'C52139914','Footprint':'fp','Name':'={Manufacturer Part}'})}
        with patch.object(usb,'inspect_project',return_value=dict(components=[],boardUuid='b')), \
             patch.object(usb,'documents',return_value=docs), patch.object(usb,'edits',return_value={}), \
             patch.object(usb,'write_docs'):
            usb.prepare(None,dict(positive=dict(series='R10'),negative=dict(series='R11')),None)
        for _,body in board[:2]:
            clone = usb.meta(docs['DEVICE',body['attrs']['Device']])
            self.assertEqual(clone['source'],'dc350a4449fc446cb76492694e54aa4c|0819f05c4eef4c71ace90d822a990e87')
            attrs = clone['attributes']
            self.assertEqual(attrs['LCSC Part Name'],'22Ω ±1% 100mW 厚膜电阻')
            self.assertEqual(attrs['Manufacturer'],'UNI-ROYAL(厚声)')
            self.assertEqual(attrs['Supplier Part'],'C23345')
            self.assertEqual(attrs['Temperature Coefficient'],'±100ppm/℃')
        # Stale template attr removed from R10 so SCH/PCB netlists stay aligned
        r10_keys = {v['key'] for h,v in page if h['type']=='ATTR' and v['parentId']=='R10'}
        self.assertNotIn('Voltage-Supply(Max)',r10_keys)
        u1_attrs = {v['key']:v['value'] for h,v in page if h['type']=='ATTR' and v['parentId']=='U1'}
        self.assertEqual(u1_attrs['Footprint'],'fp')
        self.assertEqual(u1_attrs['Add into BOM'],'yes')
        self.assertEqual(u1_attrs['Convert to PCB'],'yes')
        self.assertEqual(usb.meta(docs['DEVICE','u'])['attributes']['Value'],'2.4GHz；5GHz')
        self.assertEqual(usb.meta(docs['DEVICE','u'])['attributes']['Name'],'={Value}')


class SlotRouting(unittest.TestCase):
    def setUp(self):
        self.c = dict(size=(10,10),keepouts=[],slots=[(Point(5,5),.4)])
        self.pads = [dict(net='GND',xy=(x,5),rect=(x-.1,4.9,x+.1,5.1),both=True,through=True)
                     for x in (1,9)]
        self.r = rules(dict(layers=2,width=.2,viaDiameter=.6,viaDrill=.3),self.c['size'])

    def test_both_layers(self):
        for layer in 'TB':
            path = dict(net='GND',runs=[dict(layer=layer,points=[[1,5],[9,5]])])
            result = verify(self.c,self.pads,self.r,[path],['GND'])
            self.assertIn('走线与机械槽孔',result['violations'][0][2])

    def test_via_clearances(self):
        for distance,count in ((.452,0),(.451,1),(.326,1),(.325,2)):
            via = dict(net='GND',xy=[5,5.4+distance])
            result = verify(self.c,self.pads,self.r,[],['GND'],[via])
            self.assertEqual(len(result['violations']),count)

    def test_router_detour(self):
        for layers in (1,2):
            r = dict(self.r,layers=layers)
            paths = grid_route(self.c,self.pads,r,['GND'])
            self.assertTrue(verify(self.c,self.pads,r,paths,['GND'])['passed'])


class DiffPairPolicyTests(unittest.TestCase):
    def test_min_parallel_ratio_pass_fail_and_bounds(self):
        from src.project import wiring
        lines = [
            dict(net='USB_D+',layerId=1,width=10,startX=0,startY=0,endX=100,endY=0),
            dict(net='USB_D+',layerId=1,width=10,startX=100,startY=0,endX=100,endY=-100),
            dict(net='USB_D-',layerId=1,width=10,startX=0,startY=16,endX=100,endY=16),
            dict(net='USB_D-',layerId=1,width=10,startX=100,startY=16,endX=100,endY=116),
        ]
        # 50% of each net (100 of 200 mil) is parallel at exact 6.0 mil edge gap.
        base = dict(widthBasis={'USB_D+':{'widthMil':10},'USB_D-':{'widthMil':10}})
        strict = wiring.audit(lines,dict(base,pairs=[dict(positive='USB_D+',negative='USB_D-',gapMil=6.0,toleranceMil=0,maxSkewMil=10)]))
        self.assertFalse(strict['passed'])
        self.assertIn('存在未确认等距平行的线段',strict['pairChecks'][0]['issues'])

        ok = wiring.audit(lines,dict(base,pairs=[dict(positive='USB_D+',negative='USB_D-',gapMil=6.0,toleranceMil=0.5,maxSkewMil=10,minParallelRatio=0.45)]))
        self.assertTrue(ok['passed'])
        self.assertAlmostEqual(ok['pairChecks'][0]['parallelRatio']['USB_D+'],0.5)

        low = wiring.audit(lines,dict(base,pairs=[dict(positive='USB_D+',negative='USB_D-',gapMil=6.0,toleranceMil=0.5,maxSkewMil=10,minParallelRatio=0.6)]))
        self.assertFalse(low['passed'])
        self.assertIn('差分等距平行占比不足',low['pairChecks'][0]['issues'])

        for bad in (0, -0.1, 1.1):
            with self.assertRaises(ValueError):
                wiring.resolve([],{'USB_D+','USB_D-'},{'USB_D+':10,'USB_D-':10},
                               dict(pairs=[dict(positive='USB_D+',negative='USB_D-',gapMil=6.0,minParallelRatio=bad,reason='test')]))

    def test_rule_unit_mm_values_are_still_internal_mil(self):
        from src.project import wiring
        rows = [
            ({'type': 'RULE'}, {
                'ruleState': 'DEFAULT',
                'ruleContext': {
                    'unit': 'mm',
                    'track': {'isOpen': True, 'content': [{'layerId': 1, 'stroMin': 5, 'stroDef': 10, 'stroMax': 100}]},
                    'spacing': {'isOpen': True, 'content': [{'layerId': 1, 'spacMin': 6, 'spacDef': 6}]},
                    'differPairLenTolerMax': 10,
                },
            })
        ]
        d = wiring.defaults(rows)
        self.assertEqual(d['track'], 10)
        self.assertEqual(d['spacing'], 6)
        self.assertEqual(d['skew'], 10)
