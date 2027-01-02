import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_build import row
from test_project_fit import synthetic
from src.project.geometry import mil
from src.project.build import build_project, documents, extract_routing_profile, silk
from src.project.fit import fit_project
from src.project.inspect import inspect_project
from src.project.sch_emit import instances, READ_NETS


class UnifiedTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root/'board.epru'
        self.out = self.root/'out'
        synthetic(self.src)
        self.fixed = {f'R{i}':[x,y,0] for i,(x,y) in enumerate(((3,2),(9,2),(3,8),(9,8)),1)}

    def append(self,*records):
        with self.src.open('a') as f:
            f.writelines(records)

    def sheets(self):
        self.append(row('META','META',board='b'))
        for r in self.fixed:
            self.append(row('ATTR',r+'id',parentId=r,key='Unique ID',value='id'+r))
            self.append(row('ATTR',r+'ch',parentId=r,key='Channel ID',value='$4I'+r[1:]))
        self.append(row('DOCHEAD','s',docType='SYMBOL',uuid='sym'),
                    row('PART','part',BBOX=[-30,-130,30,130]))
        for title in ('Old','Main'):
            self.append(row('DOCHEAD',title,docType='SCH',uuid=title),
                        row('META','META',title=title,board='b' if title=='Main' else ''),
                        row('DOCHEAD',title+'p',docType='SCH_PAGE',uuid=title+'p'),
                        row('META','META',title='Parts',schematic=title),
                        row('WIRE','wire',net='A'))
            for r in self.fixed:
                ident = title+r
                self.append(row('COMPONENT',ident,partId='part',x=0,y=0,rotation=90,isMirror=True),
                            row('ATTR',ident+'ref',parentId=ident,key='Designator',value=r,x=0,y=0),
                            row('ATTR',ident+'sym',parentId=ident,key='Symbol',value='sym',x=None,y=None),
                            row('ATTR',ident+'id',parentId=ident,key='Unique ID',
                                value=('id' if title=='Main' else 'old')+r))

    def layout(self,cut=False):
        info = inspect_project(self.src)
        if not cut:
            return fit_project(self.src,dict(fixed=self.fixed))
        plan = dict(keptRefs=['R1'],sourceId=info['sourceId'],originalBoardMm=info['boardMm'])
        return fit_project(self.src,dict(fixed={'R1':self.fixed['R1']}),plan)

    def test_copy_and_skip(self):
        self.sheets()
        layout = self.layout()
        result = build_project(self.src,layout,self.out)
        self.assertEqual(result['schematicMode'],'copied')
        profile = json.loads(Path(result['project']).read_text())['profile']
        self.assertEqual({v['board'] for k in ('schematics','sheets','pcbs') for v in profile[k].values()},
                         set(profile['boards']))
        docs = documents(self.out)
        for _,_,_,fields in instances(docs['PCB',result['boardUuid']]):
            self.assertEqual(fields['Channel ID'],'$4I'+fields['Designator'][1:])
        self.assertNotIn(('SCH','Old'),docs)
        page = docs['SCH_PAGE','Mainp']
        self.assertTrue(any(h['type']=='WIRE' and v['net']=='A' for h,v in page))
        self.assertEqual({a['Unique ID'] for _,_,_,a in instances(page)},{'id'+r for r in self.fixed})
        dest = self.root/'only'
        self.assertFalse(build_project(self.src,layout,dest,no_schematic=True)['hasSchematic'])
        self.assertFalse((dest/'sch').exists())

    def test_pruned(self):
        self.sheets()
        layout = self.layout(True)
        result = build_project(self.src,layout,self.out)
        self.assertEqual(result['schematicMode'],'pruned')
        self.assertFalse(result['schematicWired'])
        self.assertEqual(result['schematicPaper'],'A4')
        self.assertFalse(result['nativeFrame'])
        page, = [v for (k,u),v in documents(self.out).items() if k=='SCH_PAGE']
        self.assertFalse(any(h['type']=='WIRE' for h,v in page))
        (head,item,attrs,data), = instances(page)
        self.assertEqual((head['id'],item['rotation'],item['isMirror'],data['Unique ID']),('MainR1',0,False,'idR1'))
        x,y,w,h = result['schematicModules'][0]['box']
        self.assertTrue(y+130<=-item['y']<=y+h-130 and x+30<=item['x']<=x+w-30)
        self.assertIsNone(next(v['x'] for _,v in attrs if v['key']=='Symbol'))
        with self.assertRaises(ValueError):
            build_project(self.src,layout,self.out)

    def test_pruned_channels(self):
        self.sheets()
        for start in (1,2):
            if start==2:
                self.append(row('COMPONENT','frame',attrs={'Page Size':'A4','Width':'1170'}))
            out = self.root/str(start)
            result = build_project(self.src,self.layout(True),out)
            docs = documents(out)
            page, = [v for (k,u),v in docs.items() if k=='SCH_PAGE']
            self.assertEqual(len(list(instances(page))),start)
            self.assertTrue(all('Channel ID' not in fields for _,_,_,fields in instances(page)))
            (_,body,attrs,_), = instances(docs['PCB',result['boardUuid']])
            self.assertEqual(body['attrs']['Channel ID'],f'$1I{start}')
            self.assertEqual([a['value'] for _,a in attrs if a['key']=='Channel ID'],[f'$1I{start}'])

    def test_reading_order_and_centered_attributes(self):
        from src.project.sch_emit import prune
        refs = list(self.fixed)
        items = []
        for ref in refs:
            attrs = [({},dict(key=k,x=0,y=0,parentId=ref,value=ref)) for k in ('Designator','Value','Name')]
            items.append((dict(type='COMPONENT',id=ref),dict(yAxisDirection='up',partId='p'),
                          attrs,dict(Designator=ref,Symbol='s')))
        docs = {('SYMBOL','s'):[(dict(type='PART',id='p'),dict(BBOX=[-10,-8,20,8]))]}
        boxes = [[400,50,300,200],[30,50,250,280],[400,350,200,100],[30,350,160,210]]
        modules = [dict(box=box,name=r,parts={r:[]}) for r,box in zip(refs,boxes)]
        plan = dict(dimensions=[1170,825],spec=dict(modules=modules),positions={r:(x+70,y+30) for r,(x,y,_,_) in zip(refs,boxes)})
        with patch('src.project.sch_emit.arrange',return_value=plan):
            _,page,_ = prune(docs,[],dict(zip(refs,items)),[(None,items)])
        self.assertEqual([v['value'] for h,v in page if h.get('type')=='TEXT'],
                         ['1  R4','2  R3','3  R2','4  R1'])
        for _,v in page:
            if v.get('key') in ('Designator','Value','Name'):
                x,y = plan['positions'][v['parentId']]
                dx,dy,align = {'Designator':(5,11,'CENTER_BOTTOM'), 'Value':(5,-11,'CENTER_TOP'),
                               'Name':(25,0,'LEFT_CENTER')}[v['key']]
                self.assertEqual((v['x'],v['y'],v['rotation'],v['align']), (x+dx,y+dy,0,align))

    def _redraw_at(self, positions):
        from src.project.sch_emit import prune
        items = []
        for ref in positions:
            attrs = [(dict(type='ATTR'),dict(key=k,value=value,x=7,y=9,parentId=ref))
                     for k,value in [('Symbol','s'),('Name','={Value}'),('Designator',ref)]]
            items.append((dict(type='COMPONENT',id=ref),dict(yAxisDirection='up',partId='p'),
                          attrs,dict(Designator=ref,Symbol='s',Value='100nF 50V X7R')))
        docs = {('SYMBOL','s'):[(dict(type='PART',id='p'),dict(BBOX=[-10,8,10,-8]))]}
        module = dict(name='Signals',box=[0,0,400,220],parts=positions)
        plan = dict(dimensions=[1170,825],spec=dict(modules=[module]),positions=positions)
        with patch('src.project.sch_emit.arrange',return_value=plan):
            _,page,_ = prune(docs,[],dict(zip(positions,items)),[(None,items)])
        return [v for h,v in page if h['type']=='ATTR']

    def test_inverted_symbol_bbox_no_text_overlap(self):
        attrs = {a['key']:a for a in self._redraw_at({'C1':(150,100)})}
        self.assertGreater(attrs['Designator']['y'],108)
        self.assertEqual(attrs['Designator']['align'],'CENTER_BOTTOM')
        self.assertLess(attrs['Name']['y'],92)
        self.assertEqual(attrs['Name']['align'],'CENTER_TOP')

    def test_schematic_text_collision_avoidance_and_hidden_attr_filter(self):
        positions = {'RESISTOR_1001':(150,100),'RESISTOR_1002':(185,100),
                     'RESISTOR_1003':(150,127)}
        boxes = [(x-10,y-8,x+10,y+8) for x,y in positions.values()]
        hidden = 0
        for a in self._redraw_at(positions):
            x,y = a['x'],a['y']
            if a['key']=='Symbol':
                self.assertEqual((x,y),(7,9))
                self.assertNotIn('align',a)
                hidden += 1
                continue
            w = len('100nF 50V X7R' if a['key']=='Name' else a['value'])*6.5
            dx,dy = {'CENTER_BOTTOM':(-w/2,0),'CENTER_TOP':(-w/2,-10.5),
                     'LEFT_CENTER':(0,-5.25),'RIGHT_CENTER':(-w,-5.25)}[a['align']]
            l,b = x+dx,y+dy
            self.assertTrue(0<l<l+w<400 and 0<b<b+10.5<178)
            for left,bottom,right,top in boxes:
                self.assertTrue(l>=right or l+w<=left or b>=top or b+10.5<=bottom)
            boxes.append((l,b,l+w,b+10.5))
        self.assertEqual(hidden,len(positions))
        self.assertEqual(len(boxes),3*len(positions))

    def wired_source(self,large=False):
        self.sheets()
        data = self.src.read_text()
        start = data.index(row('DOCHEAD','Old',docType='SCH',uuid='Old'))
        extra = ''.join(row('PIN','p'+i,x=x,y=0,rotation=a,partId='part',yAxisDirection='up')
                        +row('ATTR','num'+i,parentId='p'+i,key='Pin Number',value=i)
                        for i,x,a in [('1',-40,0),('2',40,180)])
        data = data[:start]+extra+data[start:]
        if large:
            data = data.replace(row('PART','part',BBOX=[-30,-130,30,130]),
                                row('PART','part',BBOX=[-380,-185,380,185]))
        self.src.write_text(data)

    def test_large_auto(self):
        self.wired_source(True)
        result = build_project(self.src,self.layout(),self.out,redraw=True)
        self.assertEqual((result['schematicPaper'],result['schematicPageCount']),('A2',1))
        self.assertTrue((self.out/'sch/Main/Parts.esch2').is_file())
        self.assertEqual(result['offlineNetLabels'],8)
        self.assertEqual({p['ref'] for p in inspect_project(self.out)['components']},set(self.fixed))

    def test_multi_sheet(self):
        self.wired_source(True)
        layout = self.layout()
        with self.assertRaisesRegex(ValueError,'--multi-sheet'):
            build_project(self.src,layout,self.out,redraw=True,paper='A4')
        from contextlib import redirect_stdout
        from io import StringIO
        from src.project.build import main
        source = self.root/'layout.json'
        source.write_text(json.dumps(layout))
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main([str(self.src),'--layout',str(source),'--out',str(self.out),
                                   '--redraw','--paper','A4','--multi-sheet']),0)
        result = json.loads(output.getvalue())
        profile = json.loads(Path(result['project']).read_text())['profile']
        docs = documents(self.out)
        sheets = profile['sheets']
        self.assertEqual(len(sheets),4)
        self.assertEqual({key for kind,key in docs if kind=='SCH_PAGE'},set(sheets))
        channels = {f['Designator']:f['Channel ID'] for _,_,_,f in instances(docs['PCB',result['boardUuid']])}
        refs = []
        for i,entry in enumerate(sorted(sheets.values(),key=lambda e:e['zIndex']),1):
            self.assertEqual((entry['title'],entry['zIndex']),(f'Parts_{i}',i))
            self.assertIn(entry['schematic_uuid'],profile['schematics'])
            self.assertTrue((self.out/f'sch/Main/Parts_{i}.esch2').is_file())
            page = docs['SCH_PAGE',entry['uuid']]
            (_,_,_,fields), = instances(page)
            ref = fields['Designator']
            refs.append(ref)
            self.assertEqual((fields['Unique ID'],channels[ref]),('id'+ref,f'${i}I1'))
            self.assertCountEqual([v['value'] for h,v in page if v.get('key')=='NET'],['A','GND'])
        self.assertCountEqual(refs,self.fixed.keys())

    def test_a1_and_limits(self):
        from src.project.sch_emit import arrange, net_label_font_size
        boxes = {f'R{i}':[-20,-15,20,15] for i in range(12)}
        groups = [dict(name=f'Mod{k}',refs=[f'R{3*k+j}' for j in range(3)]) for k in range(4)]
        draw_grid = arrange(groups,boxes,'A3')
        mods = draw_grid['spec']['modules']
        top_y = max(m['box'][1] + m['box'][3] for m in mods)
        row0 = [m for m in mods if abs((m['box'][1] + m['box'][3]) - top_y) <= 5]
        self.assertGreaterEqual(len(row0), 2)
        self.assertEqual([m['box'][0] for m in row0], sorted(m['box'][0] for m in row0))
        self.assertGreater(net_label_font_size('GND', 20), net_label_font_size('CURRENT_SENSE_OUT', 10))
        self.assertLessEqual(net_label_font_size('CURRENT_SENSE_OUT', 10), 6)
        group = [dict(name='core',refs=['U1'])]
        draw = arrange(group,{'U1':[0,0,2500,40]})
        self.assertEqual((draw['paper'],draw['dimensions']),('A1',[3310,2340]))
        self.assertEqual(draw['pages'][0]['title'],'Parts')
        with self.assertRaisesRegex(ValueError,'U1'):
            arrange(group,{'U1':[0,0,3500,40]})

    def test_auto_overflow(self):
        from src.project.sch_emit import arrange, intersects
        boxes = {f'R{i}':[-100,-100,100,100] for i in range(120)}
        draw = arrange([dict(name='Bank',refs=list(boxes))],boxes)
        self.assertEqual(draw['paper'],'A2')
        self.assertGreater(draw['pageCount'],1)
        self.assertCountEqual([r for p in draw['pages'] for r in p['positions']],boxes.keys())
        for i,plan in enumerate(draw['pages'],1):
            module, = plan['spec']['modules']
            self.assertEqual(module['name'],f"Bank ({i}/{draw['pageCount']})")
            x,y,w,h = module['box']
            self.assertTrue(x>=25 and y>=25 and x+w<=2315 and y+h<=1565)
            self.assertFalse(intersects(module['box'],[1615,0,725,205]))

    def test_verify_pages(self):
        from unittest.mock import Mock, call
        from src.project import sch_emit
        self.wired_source(True)
        with patch('src.project.build.live',return_value={}) as live:
            build_project(self.src,self.layout(),self.out,redraw=True,paper='A4',multi_sheet=True,eda='mock')
        sch = live.call_args.args[-2]
        project = self.out/'board.eprj3'
        client,activate = Mock(),Mock()
        pins = {r:{'1':'A','2':'GND'} for r in self.fixed}
        draw_replies,read_replies,fixes,draw_acts,read_acts = [],[],[],[],[]
        for i,page in enumerate(sch['pages'],1):
            (_,_,_,fields), = instances(page)
            r = fields['Designator']
            draw_replies.append(dict(saved=True,expectedNcYs={r:i}))
            read_replies.append({r:pins[r]})
            fixes.append(call(self.out/f'sch/Main/Parts_{i}.esch2',{r:i}))
            draw_acts.append(call(client,project,page[0][1]['uuid']))
            read_acts.append(call(client,project,page[0][1]['uuid']))
        read_replies.reverse()
        read_acts.reverse()
        client.run.side_effect = draw_replies + [True,[]] + read_replies
        with patch('src.project.sch_emit.fix_no_connect') as fix:
            self.assertTrue(sch_emit.verify(client,project,sch,pins,activate)['schDrcPassed'])
            self.assertEqual(fix.call_args_list,fixes)
        self.assertEqual(activate.call_args_list,draw_acts + read_acts)
        n = len(sch['draw']['pages'])
        for i,plan in enumerate(sch['draw']['pages']):
            draw_call = client.run.call_args_list[i]
            self.assertEqual(draw_call.args,(sch_emit.DRAW,))
            self.assertEqual(draw_call.kwargs['positions'],plan['positions'])
            self.assertEqual(draw_call.kwargs['spec'],plan['spec'])
        drc,details = client.run.call_args_list[n:n+2]
        self.assertIn('sch_Drc',drc.args[0])
        self.assertIn('sch_Drc',details.args[0])
        for i in range(n):
            self.assertEqual(client.run.call_args_list[n+2+i].args,(READ_NETS,))

    def test_compact_redraw(self):
        self.wired_source()
        result = build_project(self.src,self.layout(),self.out,redraw=True)
        pages = [v for (k,_),v in documents(self.out).items() if k=='SCH_PAGE']
        rects = [v for p in pages for h,v in p if h['type']=='RECT' and h.get('id')!='__FALLBACK_FRAME__']
        texts = [v for p in pages for h,v in p if h['type']=='TEXT']
        self.assertTrue(rects and all(r.get('strokeWidth')==3 and r.get('strokeColor')=='#CC0000' for r in rects))
        self.assertTrue(texts and all(t.get('fontSize')==24 and t.get('color')=='#CC0000' for t in texts))
        self.assertEqual(result['schematicMode'],'redrawn')
        self.assertEqual(result['offlineNetLabels'],8)
        docs = documents(self.out)
        channels = {f['Designator']:f['Channel ID'] for _,_,_,f in instances(docs['PCB',result['boardUuid']])}
        sheet, = [v for (k,u),v in docs.items() if k=='SCH_PAGE']
        self.assertEqual([channels[f['Designator']] for _,_,_,f in instances(sheet)],
                         ['$1I1','$1I2','$1I3','$1I4'])
        page, = [v for (k,u),v in documents(self.out).items() if k=='SCH_PAGE']
        modules = result['schematicModules']
        self.assertEqual({h['id'] for h,v in page if h['type']=='WIRE'},
                         {v['lineGroup'] for h,v in page if h['type']=='LINE'})
        self.assertEqual([v['value'] for h,v in page if h['type']=='TEXT'],[m['title'] for m in modules])
        self.assertEqual({r for m in modules for r in m['parts']},set(self.fixed))
        labels = [v['value'] for h,v in page if v.get('key')=='NET']
        self.assertEqual(sorted(labels),['A']*4+['GND']*4)
        from shapely.geometry import LineString
        nets = {v['parentId']:v['value'] for _,v in page if v.get('key')=='NET'}
        lines = [(nets[v['lineGroup']],LineString([(v['startX'],v['startY']),(v['endX'],v['endY'])]))
                 for h,v in page if h['type']=='LINE']
        for n,line in lines:
            self.assertFalse(any(line.intersects(other) for m,other in lines if n!=m))
            self.assertTrue(any(x<=line.bounds[0] and line.bounds[2]<=x+w and y<=line.bounds[1]
                                and line.bounds[3]<=y+h-30 for x,y,w,h in (m['box'] for m in modules)))

    def test_missing_symbol_pins(self):
        self.sheets()
        with self.assertRaisesRegex(ValueError,'引脚不完整'):
            build_project(self.src,self.layout(),self.out,redraw=True)
        self.assertFalse(self.out.exists())

    def test_external(self):
        self.sheets()
        layout = self.layout(True)
        build_project(self.src,layout,self.out)
        page = self.out/'sch/Main/Parts.esch2'
        page.write_text(page.read_text().replace('"R1"','"X1"').replace('idR1','new-id'))
        dest = self.root/'external'
        result = build_project(self.src,layout,dest,schematic=self.out,plan={'refMapping':{'R1':'X1'}})
        self.assertEqual(result['schematicMode'],'external')
        pcb = documents(dest)['PCB',result['boardUuid']]
        self.assertEqual([(a['Designator'],a['Unique ID']) for _,_,_,a in instances(pcb)],[('X1','new-id')])
        self.assertEqual(page.read_bytes(),(dest/'sch/Main/Parts.esch2').read_bytes())

    def test_silk(self):
        for angle in (180,270):
            attr = dict(x=110,y=-80,fontSize=32,strokeWidth=5,angle=90)
            silk(attr,dict(x=100,y=-100,angle=90),(5,5,angle),(-1,-1,1,1),(10,10))
            dx,dy = (-20,10) if angle==180 else (-10,-20)
            self.assertEqual((attr['x'],attr['y'],attr['angle']),(mil(5)+dx,-mil(5)+dy,angle-180))
            self.assertEqual((attr['fontSize'],attr['strokeWidth']),(32,5))
        attr = dict(x=0,y=0)
        silk(attr,dict(x=0,y=0),(2,4,0),(-1,-1,1,1),(10,10))
        self.assertEqual((attr['x'],attr['fontSize'],attr['strokeWidth']),(mil(3.6),40,6))

    def test_inherit_local_pours(self):
        selector = json.dumps(['RULE_SELECTOR',['NET','GND']])
        self.append(row('RULE_SELECTOR',selector,ruleKeyValue={'COPPER':'local'}),
                    row('POURED','stale',netName='GND'))
        for i,n in enumerate(['GND','GND','A','removed']):
            self.append(row('POUR',str(i),netName=n,name='zone'+str(i),layerId=1,
                            width=.2,order=i,keepIsland=bool(i),path=[['R',20+i*110,-80,90,60,0,0]],
                            pourType=dict(pourType='GRID45',fineness=6)))
        layout = self.layout()
        result = build_project(self.src,layout,self.out)
        self.assertEqual(result['pourSource'],'inherited')
        rows = documents(self.out)['PCB',result['boardUuid']]
        self.assertFalse(any(h['type']=='POURED' for h,v in rows))
        self.assertEqual([h['id'] for h,v in rows if h['type']=='RULE_SELECTOR'],[selector])
        pours = [v for h,v in rows if h['type']=='POUR']
        self.assertEqual([v['name'] for v in pours],['zone0','zone1','zone2'])
        for i,v in enumerate(pours):
            self.assertEqual((v['order'],v['width'],v['keepIsland']),(i,.2,bool(i)))
            self.assertEqual(v['pourType'],dict(pourType='GRID45',fineness=6))
            self.assertAlmostEqual(v['path'][0][3],90*layout['sizeMm'][0]/12.7,places=4)
        self.assertEqual(build_project(self.src,layout,self.root/'skip',pour='none')['pourPlan'],[])

    def test_pour_origin_and_clipping(self):
        from src.project.inherit_pour import inherit
        board = dict(minX=25.4,maxY=-25.4,width=25.4,height=25.4)
        c = dict(size=(12.7,12.7),keepouts=[])
        rows = [(dict(type='POUR'),dict(layerId=1,netName='GND',path=[['R',900,-1100,500,200]]))]
        plan = inherit(rows,{'GND'},{1},board,c,.254)
        self.assertEqual(plan[0]['rect'],['R',10,-50,190,100,0,0])
        rows[0][1]['path'] *= 2
        with self.assertRaisesRegex(ValueError,'复合'):
            inherit(rows,{'GND'},{1},board,c,.254)

    def test_pours_and_width(self):
        layout = self.layout()
        result = build_project(self.src,layout,self.out,pour='auto')
        self.assertEqual(result['pourSource'],'guideline')
        self.assertEqual([p['layerId'] for p in result['pourPlan']],[1,2])
        self.assertEqual([v['width'] for v in result['routingProfile']['classes']],[16,8])
        for options in [dict(pour='bad'),dict(pour_inset=-1),dict(pour_inset=float('nan')),
                        dict(pour_inset=6),dict(pour_layers='11')]:
            with self.assertRaises(ValueError):
                build_project(self.src,layout,self.root/'invalid',**options)
        self.append(row('POUR','p',layerId=2,netName='GND',pourType=dict(pourType='SOLID'),keepIsland=False))
        dest = self.root/'inherited'
        result = build_project(self.src,self.layout(),dest,pour='auto')
        self.assertEqual(result['pourSource'],'inherited')
        pour, = [v for h,v in documents(dest)['PCB',result['boardUuid']] if h['type']=='POUR']
        self.assertEqual((pour['layerId'],pour['keepIsland'],pour['path'][0][:3]),(2,False,['R',mil(.3),-mil(.3)]))
        profile = extract_routing_profile([(dict(type='LINE'),dict(netName=n,width=w,layerId=1))
                                           for n,w in [('A',8),('A',12),('GND',22)]],{'A','GND'})
        self.assertEqual([c['width'] for c in profile['classes']],[22,10])
        self.assertEqual(profile['source'],'inherited')

    def test_four_layer_routing(self):
        from src.project.build import auto_route, checks
        from unittest.mock import Mock
        rows = [(dict(type='LAYER'),dict(layerType='INNER',layerId=z)) for z in (16,15)]
        nets = {'GND','USB_DP','UART_TX','PA0'}
        profile = extract_routing_profile(rows,nets,(20,30))
        plan = profile['layerPlan']
        self.assertEqual([(v['id'],v['dir']) for v in plan],[(1,'H'),(15,'V'),(16,'H'),(2,'V')])
        self.assertEqual([v['dir'] for v in extract_routing_profile(rows,nets,(30,20))['layerPlan']],list('VHVH'))
        client = Mock()
        client.run.side_effect = [dict(jobId='j',layerPlan=plan,classes=profile['classes']),dict(state='completed')]
        auto_route(client,False,1,profile)
        call = client.run.call_args_list[0]
        self.assertIn('engineConfig: {classes, layers:layerPlan}',call.args[0])
        classes = call.kwargs['classes']
        self.assertEqual([(v['name'],v['priority']) for v in classes],
                         [('CRITICAL',30),('PWR',20),('BUS',15),('SIG',10)])
        self.assertEqual(classes[1]['layers'],[15,16,1,2])
        self.assertTrue(all(set(v['layers'])=={1,2,15,16} for v in classes))
        lines = [dict(layerId=z,net=n,startX=0,startY=0,endX=x,endY=y)
                 for z,n,x,y in [(1,'A',1,0),(1,'A',0,1),(1,'B',0,1),(15,'A',0,1),
                                 (16,'A',1,1),(2,'A',1,0),(3,'A',1,0)]]
        client.run.side_effect = [True,[],dict(items=[],hasMore=False),lines,0]
        result = checks(client)
        self.assertEqual(result['tracksByLayer'],{'1':3,'15':1,'16':1,'2':1})
        self.assertEqual(result['rightAngleCount'],1)
        self.assertEqual(result['trackCount'],6)

    def test_right_angle_junctions(self):
        from src.project.build import checks
        from unittest.mock import Mock
        client = Mock()
        for count,pads,vias,free in [(2,[],0,1),(3,[],[],0),(2,[(2,-1,5,1)],[],0),
                                    (2,[],[[0,2]],0),(2,[],[[2,2]],1)]:
            lines = [dict(layerId=1,net='A',startX=0,startY=0,endX=x,endY=y)
                     for x,y in [(10,0),(0,10),(-10,0)][:count]]
            client.run.side_effect = [True,[],dict(items=[],hasMore=False),lines,vias]
            result = checks(client,pads)
            self.assertEqual(result['rightAngleCount'],free)
            self.assertEqual(result['rightAngleJunctions'],1-free)
            self.assertEqual(result['viaCount'],int(bool(vias)))

    def test_live(self):
        self.append(row('LINE','line',netName='GND',layerId=1,width=21))
        self.sheets()
        calls = []
        pins = {'R1':{'1':'','2':'GND'}}
        def run(code,**args):
            calls.append(code)
            if 'sch_PrimitiveWire.create' in code:
                self.assertEqual(args['nets'],pins)
                return dict(saved=True,expectedNcYs={'pin':1})
            if code==READ_NETS:
                return pins
            if 'startAutoRouting' in code:
                self.assertEqual(args['classes'][0]['width'],21)
                return dict(jobId=1)
            if 'getAutoJobStatus' in code:
                return dict(state='completed')
            if 'pcb_PrimitiveComponent' in code:
                return [dict(designator='R1',x=mil(3),y=-mil(2),rotation=0,
                             pads=[dict(padNumber=n,net=v) for n,v in pins['R1'].items()])]
            if 'getRatlines' in code:
                return dict(items=[],hasMore=False)
            if 'pcb_PrimitiveLine.getAll' in code:
                x,y = mil(3)-40,-mil(2)
                return [dict(layerId=1,net='A',startX=x,startY=y,endX=x+dx,endY=y+dy)
                        for dx,dy in [(30,0),(0,30)]]
            if 'pcb_PrimitiveVia.getAll' in code:
                return []
            if 'false,true)' in code:
                return []
            if '.length' in code:
                return 2
            return True
        with patch('src.project.build.Editor') as editor,patch('src.project.sch_emit.fix_no_connect') as fix:
            editor.return_value.run.side_effect = run
            result = build_project(self.src,self.layout(True),self.out,eda='mock',autoroute=True)
            fix.assert_called_once_with(self.out/'sch/Main/Parts.esch2',{'pin':1})
        self.assertTrue(result['schematicWired'] and result['schDrcPassed'])
        self.assertEqual((result['rightAngleCount'],result['rightAngleJunctions']),(0,1))
        self.assertEqual(result['pouredCount'],2)
        self.assertFalse(any(h['type']=='POUR' for h,v in documents(self.out)['PCB',result['boardUuid']]))
        order = ['sch_PrimitiveWire.create',READ_NETS,'sch_Drc','pcb_PrimitiveComponent',
                 'startAutoRouting','rebuildAllCopperRegions','pcb_Drc']
        indices = [next(i for i,c in enumerate(calls) if token in c) for token in order[:-1]] + [
            max(i for i,c in enumerate(calls) if order[-1] in c)]
        self.assertEqual(indices,sorted(indices))

    def test_copy_live_and_cleanup(self):
        self.sheets()
        layout = self.layout()
        nets = {r:{'1':'A','2':'GND'} for r in self.fixed}
        def run(code,**args):
            self.assertNotIn('sch_PrimitiveWire.create',code)
            if code==READ_NETS:
                return nets
            if 'sch_Drc.check(true,false,true)' in code:
                return []
            if 'pcb_Document.save' in code:
                raise ValueError('模拟保存异常')
            return True
        with patch('src.project.build.Editor') as editor:
            editor.return_value.run.side_effect = run
            editor.return_value.close.side_effect = [None,RuntimeError('会话失效')]
            with self.assertRaisesRegex(ValueError,'模拟保存异常'):
                build_project(self.src,layout,self.out,eda='mock')
            self.assertTrue(any(c.args[0]==READ_NETS for c in editor.return_value.run.call_args_list))

    def test_explicit_layers(self):
        self.append(row('LAYER','inner',layerType='SIGNAL',layerId=15,use=True),
                    row('LAYER','off',layerType='SIGNAL',layerId=16,use=False))
        layout = self.layout()
        for layers,expected in [('T',[1]),('B',[2]),('all',[1,2,15]),('2,15',[2,15])]:
            result = build_project(self.src,layout,self.root/layers,pour='A',pour_layers=layers)
            self.assertEqual(result['pourSource'],'explicit')
            self.assertEqual([p['layerId'] for p in result['pourPlan']],expected)

    def test_verify_nets_match_allows_unconnected_mechanical_pads_only(self):
        from src.project import sch_emit
        expected = {'USB1': {'1': '+5V', '2': 'GND', '7': '', '8': ''}}
        self.assertTrue(sch_emit._nets_match({'USB1': {'1': '+5V', '2': 'GND'}}, expected))
        self.assertFalse(sch_emit._nets_match({'USB1': {'1': '+5V'}}, expected))
        self.assertFalse(sch_emit._nets_match({'USB1': {'1': '+5V', '2': 'GND', '9': ''}}, expected))

    def test_align_pcb_attrs_preserves_symbol_inherited_attrs(self):
        from src.project import sch_emit
        docs = {
            ('DEVICE', 'dev1'): [(dict(type='META'), dict(attributes={'Symbol': 'sym1'}))],
            ('SYMBOL', 'sym1'): [
                (dict(type='ATTR', id='s1'), dict(parentId='', key='Supplier Part', value='')),
                (dict(type='ATTR', id='s2'), dict(parentId='', key='JLCPCB Part Class', value='')),
            ],
        }
        pcb_body = dict(attrs={'Supplier Part': '', 'JLCPCB Part Class': '', 'StaleOnlyOnPcb': 'x'})
        pcb_children = [
            (dict(type='ATTR', id='a1'), dict(parentId='c1', key='Supplier Part', value='')),
            (dict(type='ATTR', id='a2'), dict(parentId='c1', key='JLCPCB Part Class', value='')),
            (dict(type='ATTR', id='a3'), dict(parentId='c1', key='StaleOnlyOnPcb', value='x')),
        ]
        pcb_fields = {'Designator': 'LED1', 'Device': 'dev1', 'Supplier Part': '', 'JLCPCB Part Class': '', 'StaleOnlyOnPcb': 'x'}
        sch_item = (dict(type='COMPONENT', id='sc1'), {}, [], {'Designator': 'LED1', 'Device': 'dev1'})
        rows = [(dict(type='COMPONENT', id='c1'), pcb_body), *pcb_children]
        pcb = {'LED1': (rows[0][0], pcb_body, pcb_children, pcb_fields)}
        sch_emit._align_pcb_attrs(docs, rows, pcb, [(None, [sch_item])])
        self.assertIn('Supplier Part', pcb_body['attrs'])
        self.assertIn('JLCPCB Part Class', pcb_body['attrs'])
        self.assertNotIn('StaleOnlyOnPcb', pcb_body['attrs'])
        self.assertEqual([h['id'] for h, _ in rows if h['type'] == 'ATTR'], ['a1', 'a2'])
