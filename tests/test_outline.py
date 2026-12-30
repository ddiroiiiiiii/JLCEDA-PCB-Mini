import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_project_fit import synthetic
from test_project_traces import pin
from src.project.fit import fit_project,inside
from src.project.inspect import board_outline,inspect_project
from src.project.traces import rules,route,verify,inputs
from src.views.preview import render


class ProfileTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)/'shape.epru'
        synthetic(self.src)
        self.base = self.src.read_text()
        self.outer = [0,0,'L',500,0,500,-400,0,-400,0,0]
        self.slot = [200,-100,'L',300,-100,300,-300,200,-300,200,-100]
        self.notch = [0,0,'L',200,0,200,-160,300,-160,300,0,500,0,500,-400,0,-400,0,0]

    def shape(self,*paths):
        data = [x for x in self.base.splitlines() if '"outline"' not in x]
        for i,path in enumerate(paths):
            data.append(json.dumps(dict(type='POLY',id='edge'+str(i)))+'||'+
                        json.dumps(dict(layerId=11,path=path))+'|')
        self.src.write_text('\n'.join(data))

    def test_slot(self):
        self.shape(self.outer,self.slot)
        d = fit_project(self.src,{})
        c = d['constraints']
        self.assertAlmostEqual(c['profile']['areaMm2'],180000*.0254**2,4)
        self.assertFalse(inside((4,2,9,8),c))
        self.assertTrue(inside((1,1,3,4),c))
        self.assertTrue(d['feasible'])
        self.assertIn('board-profile',render(self.src,json.loads(json.dumps(d))))
        d['constraints']['profile']['rings'].pop()
        with self.assertRaisesRegex(ValueError,'板框'):
            inputs(self.src,d,0)

    def test_open_notch(self):
        self.shape(self.notch)
        self.assertFalse(fit_project(self.src,dict(fixed={'R1':[6.35,2,0]}))['feasible'])
        d = fit_project(self.src,dict(size=[15,11]))
        self.assertEqual(d['outlineMode'],'newRectangle')
        self.assertNotIn('profile',d['constraints'])

    def test_broken_edge(self):
        self.shape(self.notch[:-2])
        self.assertIn('outlineError',inspect_project(self.src)['boardMm'])
        with self.assertRaisesRegex(ValueError,'轮廓'):
            fit_project(self.src,{})

    def test_disjoint_boards(self):
        self.shape(['R',0,0,100,100],['R',200,0,100,100])
        self.assertIn('outlineError',inspect_project(self.src)['boardMm'])

    def test_round_corner(self):
        d = board_outline([('POLY','p',dict(layerId=11,
            path=[0,0,'L',100,0,100,-80,'ARC',-90,80,-100,'L',0,-100,0,0]))])
        self.assertAlmostEqual(d['profile']['areaMm2'],2.54**2-(.508**2)*(1-3.14159/4),delta=.005)
        self.assertGreater(d['profile']['toleranceMm'],0)

    def test_lines(self):
        corners = [(10,15),(30,15),(30,0),(10,0),(10,15)]
        lines = [('LINE',str(i),dict(layerId=11,startX=x,startY=y,endX=u,endY=v))
                 for i,((x,y),(u,v)) in enumerate(zip(corners,corners[1:]))]
        d = board_outline(lines[::-1])
        self.assertEqual(d['width'],.508)
        self.assertNotIn('outlineError',d)

    def test_tracks_and_vias(self):
        self.shape(self.outer,self.slot)
        c = fit_project(self.src,{})['constraints']
        pads = [pin('a',2,5),pin('a',10,5)]
        for layers in (1,2):
            r = rules(dict(layers=layers),c['size'])
            bad = [dict(net='a',points=[(2,5),(10,5)])]
            self.assertFalse(verify(c,pads,r,bad,['a'])['passed'])
            paths = route(c,pads,r,['a'])
            result = verify(c,pads,r,paths,['a'])
            self.assertTrue(result['passed'])
            self.assertGreater(result['lengthMm'],12)
        via = [dict(net='a',runs=[dict(layer='T',points=[(2,5),(6,5)]),
                                dict(layer='B',points=[(6,5),(9,5)]),
                                dict(layer='T',points=[(9,5),(10,5)])])]
        self.assertIn([0,'a','过孔板边净距不足'],verify(c,pads,r,via,['a'])['violations'])

    def test_grid_matches_clipped_rectangles(self):
        from src.project.outline import Grid
        import math
        import random
        rng = random.Random(1213)
        for step in (.05,.1,.25):
            grid = Grid(41,29)
            expected = set()
            for _ in range(25):
                x,y = rng.uniform(-2,10),rng.uniform(-2,7)
                r,b = x+rng.uniform(.01,1),y+rng.uniform(.01,1)
                gap = rng.uniform(0,.4)
                grid.block((x,y,r,b),gap,step)
                expected.update((i,j) for i in range(max(0,math.ceil((x-gap)/step)),
                                                   min(41,math.floor((r+gap)/step)+1))
                                      for j in range(max(0,math.ceil((y-gap)/step)),
                                                     min(29,math.floor((b+gap)/step)+1)))
            self.assertEqual(expected,{(i,j) for i in range(41) for j in range(29) if (i,j) in grid})
            self.assertNotIn((-1,1),grid)
            self.assertNotIn((41,0),grid)
            snapshot = grid.copy()
            grid.block((-10,-10,20,20),0,step)
            self.assertEqual(sum(grid.data),41*29)
            self.assertEqual(sum(snapshot.data),len(expected))

    def test_grid_coverage(self):
        from src.project.outline import blocked_cells,region
        from shapely.geometry import Point
        self.shape(self.outer,self.slot)
        c = fit_project(self.src,{})['constraints']
        r = rules(dict(grid=.5),c['size'])
        grid = blocked_cells(c,r,.2)
        shape = region(c,r['edge']+.2+.25)
        for i in range(grid.width):
            for j in range(grid.height):
                self.assertEqual((i,j) in grid,not shape.covers(Point(i*.5,j*.5)))
