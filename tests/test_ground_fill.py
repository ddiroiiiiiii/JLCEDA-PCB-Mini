import unittest
from shapely.geometry import Point
from src.project.ground_fill import ground_records, decode


class GroundFillTest(unittest.TestCase):
    def setUp(self):
        self.rows = [(dict(type='POUR',id='g'),dict(layerId=1,netName='GND',
                      pourType={'pourType':'SOLID'},path=[['R',0,0,400,400,0,0]])),
                     (dict(type='VIA'),dict(netName='GND',centerX=50,centerY=-50,viaDiameter=20)),
                     (dict(type='VIA'),dict(netName='SIG',centerX=200,centerY=-200,viaDiameter=20))]

    def test_isolation(self):
        h,v = ground_records(self.rows,[])[1]
        self.assertEqual(h['id'],'["POURED","g"]')
        g = decode(v['pourFill'][0])
        self.assertTrue(g.covers(Point(1.27,1.27)))
        self.assertGreaterEqual(g.distance(Point(5.08,5.08)),.254+.305)

    def test_refuse_unanchored_and_duplicate(self):
        for rows in (self.rows[:1],self.rows+self.rows[:1]):
            with self.assertRaises(ValueError):
                ground_records(rows,[])
