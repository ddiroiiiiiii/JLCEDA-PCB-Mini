import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from test_project_fit import synthetic
from src.project.geometry import compact, mil
from src.project.build import build_project, documents, main
from src.project.fit import fit_project
from src.project.geometry import project_geometry
from src.project.inspect import board_source, inspect_project
from src.project.traces import plan_traces


def row(kind,ident,**v):
    return compact(dict(type=kind,id=ident))+'||'+compact(v)+'|\n'


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root/'src.epru'
        self.out = self.root/'new'
        synthetic(self.src)
        self.fixed = {f'R{i}':[x,y,0] for i,(x,y) in enumerate(((3,2),(9,2),(3,8),(9,8)),1)}
        self.layout = fit_project(self.src,dict(fixed=self.fixed))
        self.file = self.root/'layout.json'
        self.file.write_text(json.dumps(self.layout))

    def rows(self,out=None):
        docs = documents(out or self.out)
        return next(rows for (k,u),rows in docs.items() if k=='PCB')

    def test_rectangle(self):
        archive = self.root/'src.epro2'
        with ZipFile(archive,'w') as z:
            z.write(self.src,'nested/src.epru')
        for i,src in enumerate([self.src,archive]):
            out = self.root/str(i)
            layout = fit_project(src,dict(size=[10,9],fixed={'R1':[2,2,90]}))
            result = build_project(src,layout,out)
            self.assertTrue(result['offlineVerified'])
            self.assertEqual(inspect_project(out)['componentCount'],4)
            board,parts,_,uuid = project_geometry(out)
            self.assertEqual((board['width'],board['height']),(10,9))
            self.assertEqual(uuid,result['boardUuid'])
            for ref,(x,y,a) in layout['candidates'][0]['poses'].items():
                self.assertEqual(parts[ref]['posMm'],[x,y])
                self.assertEqual(parts[ref]['rotation'],a)
            self.assertTrue(fit_project(out,{},check_only=True)['feasible'])
            self.assertEqual({f.name for f in out.iterdir()},{'pcb',out.name+'.eprj3','assembly.svg'})
            for rows in documents(out).values():
                self.assertEqual([h['ticket'] for h,v in rows],list(range(1,len(rows)+1)))

    def test_folder_tickets(self):
        build_project(self.src,self.layout,self.out)
        file = self.out/'pcb/PCB1.epcb2'
        with file.open('a') as stream:
            for ident,ticket,value in [('rule',300,'new'),('rule',200,'old'),
                                       ('deleted',100,'old'),('deleted',200,None)]:
                head = dict(type='RULE',id=ident,ticket=ticket,firstTicket=1)
                stream.write(compact(head)+'||'+(compact(dict(value=value)) if value else '')+'|\n')
        for i,source in enumerate((self.out,self.out/'new.eprj3')):
            dest = self.root/f'copy{i}'
            layout = fit_project(source,{},check_only=True)
            build_project(source,layout,dest)
            rules = [(h,v) for h,v in self.rows(dest) if h['type']=='RULE']
            self.assertEqual(len(rules),1)
            self.assertEqual(rules[0][1],dict(value='new'))
            self.assertNotIn('firstTicket',rules[0][0])

    def test_profile(self):
        raw = ''.join(x for x in self.src.read_text().splitlines(True) if '"outline"' not in x)
        outer = [20,50,'L',520,50,520,-330,'ARC',-90,500,-350,'L',20,-350,20,50]
        self.src.write_text(raw+row('POLY','outer',layerId=11,path=outer)
                            +row('POLY','slot',layerId=11,path=['R',225,-80,80,100]))
        layout = fit_project(self.src,dict(fixed=self.fixed))
        build_project(self.src,layout,self.out)
        board = inspect_project(self.out)['boardMm']
        self.assertEqual((board['minX'],board['maxY']),(0,0))
        self.assertEqual(board['profile'],inspect_project(self.src)['boardMm']['profile'])
        self.assertEqual(next(v['path'][8] for h,v in self.rows() if h.get('id')=='outer'),-90)

    def test_pruned(self):
        raw = self.src.read_text()
        lib,pcb = raw.splitlines(True)[:4],raw.splitlines(True)[4:]
        extra = ''
        for n in ('1','2'):
            for kind,prefix in [('DEVICE','dev'),('SYMBOL','sym'),('BLOB','blob')]:
                extra += row('DOCHEAD',prefix+n,docType=kind,uuid=prefix+n)
                extra += row('META','META',attributes=dict(Symbol='sym'+n,Footprint='fp'+n),
                             model='blob'+n)
            extra += row('ATTR','attr'+n,parentId='R'+n,key='Device',value='dev'+n,x=None,y=None)
        # 将子属性放回 PCB 文档。
        attrs = ''.join(x for x in extra.splitlines(True) if '"ATTR"' in x)
        extra = ''.join(x for x in extra.splitlines(True) if '"ATTR"' not in x)
        pcb = ''.join(pcb).replace('"Footprint": "fp"','"Footprint": "fp2"').replace(
            '"Footprint": "fp2"','"Footprint": "fp1", "3D Model": "model1"',1)
        self.src.write_text(extra+''.join(''.join(lib).replace('"fp"',f'"fp{n}"') for n in '12')
                            +pcb+attrs+row('ATTR','visible',parentId='R1',key='Designator',value='R1',x=1,y=2)
                            +row('RULE','keep',value=1)+row('STRING','old',text='old'))
        info = inspect_project(self.src)
        shrink = dict(keptRefs=['R1'],sourceId=info['sourceId'],originalBoardMm=info['boardMm'])
        layout = fit_project(self.src,dict(fixed={'R1':[3,4,90]}),shrink)
        build_project(self.src,layout,self.out)
        self.assertEqual({u for k,u in documents(self.out) if k!='PCB'},{'fp1','dev1','sym1','blob1'})
        p, = inspect_project(self.out)['components']
        self.assertEqual(p['pinNets'],{'1':'','2':'GND'})
        self.assertTrue(p['has3dModel'])
        data = {h.get('id'):v for h,v in self.rows()}
        self.assertNotIn('old',data)
        self.assertIn('keep',data)
        self.assertEqual([data['attr1'][k] for k in ('x','y')],[None,None])
        label = data['visible']
        self.assertEqual((label['parentId'],label['origin'],label['valueVisible']),('R1','CENTER_MIDDLE',True))
        self.assertTrue(abs(label['x']*.0254-3)>.635 or abs(-label['y']*.0254-4)>1.524)

    def test_traces(self):
        single = plan_traces(self.src,self.layout,selected=['A'])
        build_project(self.src,self.layout,self.out,traces_report=single)
        self.assertTrue(any(h['type']=='LINE' for h,v in self.rows()))
        report = plan_traces(self.src,self.layout,config=dict(layers=2),selected=['A'])
        legs = [dict(layer='T',points=[[1.984,2],[1.984,4]]),
                dict(layer='B',points=[[1.984,4],[1.984,6]]),
                dict(layer='T',points=[[1.984,6],[1.984,8]])]
        report['traces'] = [dict(net='A',runs=legs)]
        out = self.root/'dual'
        result = build_project(self.src,self.layout,out,traces_report=report)
        self.assertEqual((result['unrouted'],result['missingLinks']),(['A'],2))
        rows = self.rows(out)
        self.assertEqual([(v['layerId'],v['width']) for h,v in rows if h['type']=='LINE'],
                         [(l,mil(.15)) for l in (1,2,1)])
        self.assertEqual([(v['viaDiameter'],v['holeDiameter'],v['netName']) for h,v in rows
                          if h['type']=='VIA'],[(mil(.6),mil(.3),'A')]*2)
        bad = self.root/'bad'
        with self.assertRaisesRegex(ValueError,'候选号'):
            build_project(self.src,self.layout,bad,candidate=1,traces_report=report)
        for layout,traces in [(dict(self.layout,sourceId='bad'),report),(self.layout,dict(report,layoutId='bad'))]:
            with self.assertRaises(ValueError):
                build_project(self.src,layout,bad,traces_report=traces)
        legs[1]['points'][1:1] = [[0,4],[0,6]]
        with self.assertRaisesRegex(ValueError,'违规'):
            build_project(self.src,self.layout,bad,traces_report=report)
        self.assertFalse(bad.exists())

    def test_boards_and_paths(self):
        raw = self.src.read_text().splitlines(True)
        self.src.write_text(''.join(raw)+''.join(raw[4:]).replace('"board"','"second"').replace('"A"','"B"'))
        layout = fit_project(board_source(self.src,'second'),{})
        with self.assertRaises(ValueError):
            build_project(self.src,layout,self.out,board='board')
        build_project(self.src,layout,self.out,board='second')
        self.assertIn('B',inspect_project(self.out)['components'][0]['nets'])
        for source,out,opts in [(self.out,self.out/'nested',{}),(self.src,self.out,{}),
                                (self.src,self.root/'test',dict(report=self.file))]:
            with self.assertRaises(ValueError):
                build_project(source,layout,out,**opts)
        self.assertEqual(json.loads(self.file.read_text())['sourceId'],self.layout['sourceId'])

    def test_cli(self):
        report = self.root/'report.json'
        cmd = [sys.executable,'-B','pcb_mini.py','build',self.src,'--layout',self.file,
               '--out',self.out,'--report',report]
        for flag in ['--autoroute','--keep-traces','--replace-traces']:
            self.assertEqual(subprocess.run(cmd+[flag],capture_output=True).returncode,2)
        run = subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(run.stdout,compact(json.loads(report.read_text()))+'\n')
        self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)

    def native(self,flags=(),errors=(),ratlines=True,timeout=False):
        states = iter(['queued','running','completed'])
        calls = []
        def run(code,**args):
            calls.append((code,args))
            if 'openDocument' in code or 'save()' in code:
                return True
            if 'PrimitiveComponent' in code:
                return [dict(designator=r,x=mil(x),y=-mil(y),rotation=a,
                             pads=[dict(padNumber='1',net='A'),dict(padNumber='2',net='GND')])
                        for r,(x,y,a) in self.fixed.items()]
            if 'rebuildAllCopperRegions' in code:
                self.assertIn('pcb_PrimitivePour.create',code)
                self.assertEqual([p['layerId'] for p in args['plan']],[1,2])
                return True
            if 'PrimitivePour' in code:
                return 2
            if 'startAutoRouting' in code:
                self.assertIn("l.type === 'SIGNAL' && l.layerStatus === 1",code)
                for token in ('.ULTRA_FAST','.KEEP','.REMOVE'):
                    self.assertIn(token,code)
                return dict(jobId='job')
            if 'getAutoJobStatus' in code:
                return dict(state=next(states))
            if 'cancelAutoJob' in code:
                self.assertEqual(args['jobId'],'job')
                return True
            if 'check(true,false,false)' in code:
                return not errors
            if 'check(true,false,true)' in code:
                return [dict(name=e,list=[dict(list=[{},{}])]) for e in errors]
            if 'getRatlines' in code:
                self.assertEqual(args['limit'],200)
                return dict(items=[{}] if ratlines else [],hasMore=ratlines and 'cursor' not in args,nextCursor='c')
            if 'pcb_PrimitivePad' in code:
                return []
            if 'PrimitiveLine' in code or 'PrimitiveVia' in code:
                return 2
            self.fail(code)
        with patch('src.project.build.Editor') as editor,patch('src.project.build.time.sleep'),redirect_stdout(io.StringIO()) as buf:
            editor.return_value.run.side_effect = run
            if timeout:
                with patch('src.project.build.time.monotonic',side_effect=[0,121]):
                    with self.assertRaisesRegex(ValueError,'超时'):
                        build_project(self.src,self.layout,self.out,eda='mock',autoroute=True)
                self.assertTrue(any('cancelAutoJob' in code for code,args in calls))
                return
            code = main([str(self.src),'--layout',str(self.file),'--out',str(self.out),'--eda','mock',*flags])
            self.assertEqual(editor.return_value.open.call_count,4 if flags else 2)
            return code,json.loads(buf.getvalue()),calls

    def test_layout_live(self):
        code,r,_ = self.native(errors=['Connection Error'])
        self.assertEqual((code,r['connectionErrors'],r['ratlineCount']),(0,2,2))
        self.assertFalse(r['routed'] or r['drcPassed'])
        self.out = self.root/'second'
        code,r,_ = self.native(errors=['Clearance'])
        self.assertEqual((code,r['otherDrcErrors']),(1,{'Clearance':2}))

    def test_autoroute(self):
        for i,(flags,errors,ratlines) in enumerate([([],[],False),(['--keep-traces'],[],True),
                                                  (['--replace-traces'],['Connection Error'],False)]):
            self.out = self.root/str(i)
            code,r,calls = self.native(['--autoroute',*flags],errors,ratlines)
            self.assertEqual(code,int(i!=0))
            self.assertEqual(r['autoRoute']['state'],'completed')
            self.assertEqual([args['keep'] for body,args in calls if 'startAutoRouting' in body],[i==1])
            self.assertEqual(sum('getAutoJobStatus' in body for body,args in calls),3)

    def test_timeout(self):
        self.native(timeout=True)

    def test_keep_by_default(self):
        report = self.root/'traces.json'
        report.write_text(json.dumps(plan_traces(self.src,self.layout,selected=['A'])))
        code,result,calls = self.native(['--autoroute','--traces',str(report)],ratlines=False)
        self.assertEqual((code,result['existingPrimitiveMode']),(0,'keep'))
        self.assertTrue(next(args['keep'] for body,args in calls if 'startAutoRouting' in body))

    def test_libraries_resolves_source_uuid_alias(self):
        from src.project.build import libraries
        docs = {
            ('SYMBOL', 'local_sym_16'): [
                ({'type': 'DOCHEAD'}, {'docType': 'SYMBOL', 'uuid': 'local_sym_16'}),
                ({'type': 'META'}, {'source': 'upstream_32_uuid|syslib_uuid'}),
            ],
        }
        out = libraries(docs, [{'Symbol': 'upstream_32_uuid'}])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0][1]['uuid'], 'local_sym_16')
