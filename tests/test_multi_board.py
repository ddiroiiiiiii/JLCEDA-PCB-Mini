import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from src.project.inspect import inspect_project, board_source, list_boards
from src.project.fit import fit_project
from src.project.pipeline import pipeline
from src.project.prune import prune_project
from src.project.traces import plan_traces, audit_traces
from src.views.preview import render
from test_project_fit import synthetic


class MultiBoardTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root/'boards.epru'
        synthetic(self.src)
        lines = self.src.read_text().splitlines(keepends=True)
        pos = next(i for i,line in enumerate(lines) if '"PCB"' in line)
        self.lib = ''.join(lines[:pos])
        def board(uid,title,net):
            header = lines[pos].replace('"board"',json.dumps(uid))
            meta = '{"type":"META","id":"meta"}||'+json.dumps({'title':title})+'|\n'
            return header+meta+''.join(lines[pos+1:]).replace('"A"',json.dumps(net))
        self.a = board('uid-a','逻辑板','SIGNAL1')
        self.b = board('uid-b','接口板','SIGNAL2')
        self.src.write_text(self.lib+self.a+self.b)
        self.out = self.root/'results'

    def test_same_refs_and_size(self):
        listing = list_boards(self.src)
        self.assertEqual([b['name'] for b in listing['boards']],['逻辑板','接口板'])
        a = inspect_project(board_source(self.src,'逻辑板'))
        b = inspect_project(board_source(self.src,'uid-b'))
        self.assertNotEqual(a['sourceId'],b['sourceId'])
        self.assertEqual(a['boardMm'],b['boardMm'])
        self.assertEqual(a['componentCount'],4)
        self.assertTrue(all('SIGNAL2' in p['nets'] for p in b['components']))
        with self.assertRaisesRegex(ValueError,'多块'):
            inspect_project(self.src)
        with self.assertRaisesRegex(ValueError,'唯一'):
            inspect_project(board_source(self.src,'none'))

    def test_same_titles(self):
        self.src.write_text(self.lib+self.a+self.b.replace(json.dumps('接口板'),json.dumps('逻辑板')))
        with self.assertRaisesRegex(ValueError,'唯一'):
            inspect_project(board_source(self.src,'逻辑板'))
        self.assertEqual(inspect_project(board_source(self.src,'uid-b'))['boardUuid'],'uid-b')

    def test_archive_and_directory(self):
        archive = self.root/'test.epro2'
        with ZipFile(archive,'w') as z:
            z.write(self.src,'nested/boards.epru')
        (self.root/'project.eprj3').write_text('{}')
        folder = self.root/'pcb'
        folder.mkdir()
        (folder/'1.epcb2').write_text(self.lib+self.a)
        (folder/'2.epcb2').write_text(self.lib+self.b)
        for path in [archive,self.root]:
            self.assertEqual(len(list_boards(path)['boards']),2)
            d = pipeline(path,self.out/path.name,dict(board='接口板',routing=dict(nets=['SIGNAL2'])))
            self.assertEqual(d['exitCode'],0,d)
            self.assertEqual(d['boardUuid'],'uid-b')

    def test_auto_selection_and_rejection(self):
        a = board_source(self.src,'uid-a')
        b = board_source(self.src,'uid-b')
        shrink = prune_project(b,self.out)
        layout = fit_project(self.src,{},shrink)
        self.assertEqual(layout['boardUuid'],'uid-b')
        report = plan_traces(self.src,layout,selected=['SIGNAL2'])
        self.assertEqual(audit_traces(self.src,layout,report),report['audit'])
        self.assertIn('SIGNAL2',render(self.src,layout,report))
        with self.assertRaises(ValueError):
            fit_project(a,{},shrink)
        with self.assertRaises(ValueError):
            audit_traces(a,layout,report)
        with self.assertRaises(ValueError):
            render(a,layout,report)

    def test_cli(self):
        def run(command,*args):
            return subprocess.run([sys.executable,'-B','pcb_mini.py',command,self.src,*args],
                                  capture_output=True,text=True)
        listing = run('inspect','--list-boards')
        self.assertEqual(len(json.loads(listing.stdout)['boards']),2)
        d = run('prune','--board','接口板','--out',self.out)
        self.assertEqual(d.returncode,0,d.stderr)
        f = self.root/'layout.json'
        self.assertEqual(run('fit','--plan',self.out/'shrink_plan.json','--out',f).returncode,0)
        t = self.root/'traces.json'
        self.assertEqual(run('traces','--layout',f,'--nets','SIGNAL2','--out',t).returncode,0)
        self.assertEqual(run('preview','--layout',f,'--traces',t,'--out',self.root/'x.svg').returncode,0)
        self.assertEqual(run('traces','--layout',f,'--board','逻辑板','--audit',t).returncode,2)
