import unittest
from shapely.geometry import Polygon,box
from src.project.outline import parse_path,MM
from src.project.power_pour import plan_power


class PowerPourTest(unittest.TestCase):
    def setUp(self):
        self.c = dict(size=[20,20],keepouts=[(0,0,2,2)])
        self.report = dict(nets=['VDD','VBUS','GND','CLK_P','CLK_N'],rules=dict(width=.25,clearance=.2),
                           traces=[dict(net='VDD',points=[[3,6],[17,6]]),
                                   dict(net='VBUS',points=[[5,3],[5,15]]),
                                   dict(net='CLK_P',points=[[9,2],[9,15]])])
        self.profile = dict(pairs=[dict(positive='CLK_P',negative='CLK_N')])
        self.audit = dict(omitted=[],unrouted=[],violations=[],limitFailures=[],
                          netMetrics=dict(VDD=dict(lengthMm=14),VBUS=dict(lengthMm=12)))

    def plan(self,layers):
        return plan_power(self.c,[],layers,self.report,self.audit,self.profile,.4)

    def test_local_rails(self):
        plan,summary = self.plan({1,2,15,16})
        self.assertEqual(summary['groundLayers'],[2,15,16])
        self.assertFalse(summary['fillVerified'])
        self.assertEqual({p['netName'] for p in plan},{'VDD','VBUS','GND'})
        top = []
        for p in plan:
            poly = Polygon([(x*MM,-y*MM) for x,y in parse_path(p['rect'])[0]])
            self.assertTrue(poly.is_valid)
            self.assertFalse(poly.intersects(box(0,0,2,2)))
            self.assertFalse(p['keepIsland'])
            if p['layerId']==1:
                self.assertFalse(poly.intersects(box(8.7,2,9.3,15)))
                for n,other in top:
                    if n!=p['netName']:
                        self.assertGreaterEqual(poly.distance(other),.2)
                top.append((p['netName'],poly))
            else:
                self.assertEqual(p['netName'],'GND')

    def test_two_layer_reference(self):
        self.assertEqual(self.plan({1,2})[1]['groundLayers'],[2])
        self.report['traces'][-1]=dict(net='CLK_P',runs=[dict(layer='B',points=[[9,2],[9,15]])])
        with self.assertRaisesRegex(ValueError,'参考地'):
            self.plan({1,2})

    def test_refuse_ambiguous_or_partial(self):
        self.audit['unrouted']=['VDD']
        with self.assertRaisesRegex(ValueError,'连通'):
            self.plan({1,2})
        self.audit['unrouted']=[]
        self.report['nets'].append('AGND')
        with self.assertRaisesRegex(ValueError,'分地'):
            self.plan({1,2})
