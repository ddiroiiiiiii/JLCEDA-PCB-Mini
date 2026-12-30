from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
import json
import subprocess
import sys
import unittest

from test_project_fit import synthetic
from src.project.fit import fit_project
from src.project.traces import plan_traces
from src.views.preview import render, gaps


class PreviewTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/'board.epru'
        synthetic(self.src)
        self.layout = fit_project(self.src,{})
        self.routes = plan_traces(self.src,self.layout,selected=['A'],config={'layers':2})

    def test_layout(self):
        xml = render(self.src,self.layout)
        self.assertIn('布局约束通过',xml)
        self.assertNotIn('布线复验',xml)
        pads = ET.fromstring(xml).find(".//*[@id='pads']")
        self.assertEqual(len(pads),8)

    def test_audit_and_filter(self):
        self.routes['traces'].pop()
        self.routes['audit'] = dict(passed=True)
        xml = render(self.src,self.layout,self.routes,layer='T',focus='A')
        self.assertIn('布线复验未通过',xml)
        self.assertIn('copper-T',xml)
        self.assertNotIn('copper-B',xml)
        self.assertTrue(ET.fromstring(xml).findall(".//*[@id='missing']/{*}line"))
        bottom = render(self.src,self.layout,self.routes,layer='B')
        self.assertNotIn('copper-T',bottom)
        self.assertEqual(len(ET.fromstring(bottom).find(".//*[@id='pads']")),0)

    def test_reject_stale_data(self):
        for args in (dict(index=-1),dict(focus='GND'),dict(layer='invalid')):
            with self.assertRaises(ValueError):
                render(self.src,self.layout,self.routes,**args)
        self.src.write_text(self.src.read_text().replace('R2','other'))
        with self.assertRaises(ValueError):
            render(self.src,self.layout,self.routes)

    def test_escape_free_text(self):
        name = '<script>&"net'
        self.src.write_text(self.src.read_text().replace('"A"',json.dumps(name)))
        layout = fit_project(self.src,{})
        svg = render(self.src,layout,focus=name)
        self.assertNotIn('<script>',svg)
        self.assertEqual(ET.fromstring(svg).findall('.//{*}script'),[])

    def test_disconnected_components(self):
        guides = list(gaps([[dict(xy=[0,0]),dict(xy=[9,1])],[dict(xy=[8,1])],[dict(xy=[2,0])]]))
        self.assertEqual(guides,[((9,1),(8,1)),((0,0),(2,0))])

    def test_cli(self):
        folder = self.src.parent
        layout = folder/'layout.json'
        layout.write_text(json.dumps(self.layout))
        dest = folder/'view.svg'
        args = [sys.executable,'-B','pcb_mini.py','preview',self.src,'--layout',layout,'--out',dest]
        self.assertEqual(subprocess.run(args,capture_output=True).returncode,0)
        ET.parse(dest)
        self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
