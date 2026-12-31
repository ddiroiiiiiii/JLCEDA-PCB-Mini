import json
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from test_build import row
from src.parts.lcsc import empty_project
from src.parts.shrink import analyze_shrink, resolve_shrink, load_replacements
from src.project.build import build_project, documents
from src.project.fit import fit_project
from src.project.inspect import inspect_project
from src.project.sch_emit import instances


def fixture(folder, original):
    project,page = empty_project(folder)
    libs,pcb,sch = [],[],[]
    for index,(ref,value,count) in enumerate([('R7','10k',2),('C1','100PF',2),('U1','LDO',3)],1):
        if not original and ref=='U1':
            count = 5
        package = ('SOT-223' if original else 'SOT-23-5') if ref=='U1' else ('0805' if original else '0402')
        prefix = ('old' if original else 'new')+ref
        fp,sym,dev,part = [prefix+k for k in ('fp','sym','dev','part')]
        attrs = {'Manufacturer Part':'AMS1117' if original and ref=='U1' else 'M'+prefix,'Manufacturer':'Maker','Supplier Part':f'C{100*int(original)+index}',
                 'Supplier':'LCSC','Supplier Footprint':package,'Value':value,'Symbol':sym,'Footprint':fp}
        libs.extend([row('DOCHEAD',dev,docType='DEVICE',uuid=dev),row('META','META',attributes=attrs),
                     row('DOCHEAD',sym,docType='SYMBOL',uuid=sym),row('PART',part,BBOX=[-20,-30,20,30])])
        for i in range(count):
            key = 'pin'+str(i+1)
            libs.extend([row('PIN',key,partId=part,x=-20,y=10*i,rotation=0,yAxisDirection='up'),
                         row('ATTR','n'+key,parentId=key,key='Pin Number',value=str(i+1))])
        w = 90 if original else 50 if count>2 else 22
        libs.extend([row('DOCHEAD',fp,docType='FOOTPRINT',uuid=fp),
                     row('FILL','body',layerId=48,path=[[-w,15,'L',w,15,w,-15,-w,-15]])])
        for records in (pcb,sch):
            records.extend([row('COMPONENT',ref,x=200,y=-100,layerId=1,angle=0,partId=part,
                                deviceUuid=dev,footprintUuid=fp,attrs=dict(attrs,Designator=ref,Device=dev,
                                Dirty='obsolete',**{'Unique ID':'id'+ref})),
                            row('ATTR',ref+'old',parentId=ref,key='Old Spec',value='obsolete'),
                            row('ATTR',ref+'dev',parentId=ref,key='Device',value=dev)])
        for i in range(count):
            pin = str(i+1)
            pad = prefix+'land'+pin
            libs.append(row('PAD',pad,num=pin,layerId=1,centerX=18*(i-(count-1)/2),centerY=0,
                            defaultPad=dict(width=12,height=15,padType='RECT')))
            pcb.append(row('PAD_NET',json.dumps(['PAD_NET',ref,pin,pad]),padNet='N'+pin))
    with (folder/'sch/Main/Parts.esch2').open('a',encoding='utf8') as stream:
        stream.writelines((sch if original else [])+libs)
    if original:
        (folder/'pcb').mkdir()
        (folder/'pcb/PCB1.epcb2').write_text(''.join(libs+[
            row('DOCHEAD','b',docType='PCB',uuid='board'),
            row('POLY','outline',layerId=11,path=['R',0,0,1000,600])]+pcb),encoding='utf8')
    return project


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir())/uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree,self.root)
        self.src = fixture(self.root/'source',True)
        self.lib = self.root/'library'
        fixture(self.lib,False)
        self.plan = analyze_shrink(self.src,include_review=True)
        self.catalog = dict(rules=[dict(targetPackage='0402',value='10kΩ',lcsc='C1'),
                                   dict(targetPackage='0402',value='100pF',lcsc='C2')],
                            refs={'U1':dict(lcsc='C3',pinMap={'1':'5','2':'2','3':'4'})})
        self.out = self.root/'resolved'

    def resolve(self,**kwargs):
        return resolve_shrink(self.plan,self.catalog,self.out,library_project=self.lib,**kwargs)

    def test_rules(self):
        items = load_replacements(self.resolve())
        self.assertEqual(set(items),{'R7','C1','U1'})
        self.assertAlmostEqual(items['R7']['targetGeometry']['body'][2],22*.0254)
        self.assertEqual(items['C1']['pinMap'],{'1':'1','2':'2'})
        with self.assertRaisesRegex(ValueError,'已存在'):
            self.resolve()

    def test_partial_csv(self):
        self.catalog = self.root/'refs.csv'
        self.catalog.write_text('Ref,LCSC,MPN,PinMap\nR7,C1,MnewR7,"1:2,2:1"\n')
        with self.assertRaisesRegex(ValueError,'缺少 LCSC'):
            self.resolve()
        data = self.resolve(partial=True)
        self.assertEqual(set(data['unresolvedRefs']),{'C1','U1'})
        self.assertEqual(list(load_replacements(data)),['R7'])
        self.assertEqual(load_replacements(data)['R7']['pinMap']['1'],'2')
        self.assertEqual(data['summary']['approvedCount'],1)

    def test_bad_pins(self):
        for mapping in (None,{'1':'1'}, {'1':'1','2':'1','3':'3'}, {'1':'1','2':'2','3':'6'}):
            self.catalog['refs']['U1']['pinMap'] = mapping
            with self.assertRaisesRegex(ValueError,'U1.*pinMap'):
                self.resolve()

    def test_unresolved(self):
        with self.assertRaisesRegex(ValueError,'请先运行 shrink-parts resolve'):
            build_project(self.src,dict(boardUuid='board'),self.root/'build',replacements=self.plan)

    def test_batch_cache(self):
        template = load_replacements(self.plan)['R7']
        items = [dict(template,ref='R'+str(n)) for n in range(52)]
        catalog = {item['ref']:dict(lcsc='C'+str(max(1,n))) for n,item in enumerate(items)}
        batches = []

        def fetch(folder,codes,eda):
            batches.append(len(codes))
            empty_project(folder)
            rows = (self.lib/'sch/Main/Parts.esch2').read_text('utf8').splitlines(True)
            with (folder/'sch/Main/Parts.esch2').open('a',encoding='utf8') as stream:
                for code in codes:
                    for line in rows[3:]:
                        if 'newC1dev' in line:
                            break
                        stream.write(line.replace('newR7','new'+code).replace('"C1"','"'+code+'"'))

        plan = dict(self.plan,items=items)
        with patch('src.parts.shrink._fetch',side_effect=fetch):
            data = resolve_shrink(plan,catalog,self.out,eda='mock')
        self.assertEqual(batches,[50,1])
        again = resolve_shrink(plan,catalog,self.root/'offline',library_project=data['libraryProject'])
        self.assertEqual(len(load_replacements(again)),52)

    def test_copy_csv_rules(self):
        self.catalog = self.root/'rules.csv'
        self.catalog.write_text('TargetPackage,Value,LCSC,MPN\n0402,10K,C1,MnewR7\n')
        data = self.resolve(partial=True)
        layout = fit_project(self.src,dict(fixed={'R7':[4,5,0],'C1':[10,5,0],'U1':[18,5,0]}),
                             replacements=data)
        dest = self.root/'copy'
        result = build_project(self.src,layout,dest,replacements=data)
        self.assertEqual(result['schematicMode'],'copied')
        page, = [v for (kind,_),v in documents(dest).items() if kind=='SCH_PAGE']
        attrs = {a['Designator']:a for _,_,_,a in instances(page)}
        self.assertEqual(attrs['R7']['Device'],'newR7dev')
        self.assertNotIn('Old Spec',attrs['R7'])
        self.assertEqual(attrs['C1']['Device'],'oldC1dev')

    def test_build(self):
        self.catalog['refs']['R7'] = dict(lcsc='C1',pinMap={'1':'2','2':'1'})
        self.resolve()
        path = self.out/'resolved-replacements.json'
        fixed = {'R7':[4,5,0],'C1':[10,5,0],'U1':[18,5,0]}
        layout = fit_project(self.src,dict(fixed=fixed),replacements=path)
        dest = self.root/'build'
        result = build_project(self.src,layout,dest,replacements=path,redraw=True)
        self.assertEqual(len(result['replacedComponents']),3)
        docs = documents(dest)
        pcb = docs['PCB',result['boardUuid']]
        page, = [v for (kind,_),v in docs.items() if kind=='SCH_PAGE']
        parts = {p['ref']:p for p in inspect_project(dest)['components']}
        self.assertEqual(parts['R7']['pinNets'],{'2':'N1','1':'N2'})
        self.assertEqual(parts['U1']['pinNets'],{'5':'N1','2':'N2','4':'N3','1':'','3':''})
        for h,v in pcb:
            if h['type']=='PAD_NET':
                _,ref,num,pad = json.loads(h['id'])
                self.assertEqual(pad,'new'+ref+'land'+num)
        labels = {v['parentId']:v['value'] for h,v in page if h['type']=='ATTR' and v['key']=='NET'}
        wires = {(v['startX'],v['startY']):labels[v['lineGroup']] for h,v in page if h['type']=='LINE'}
        for h,v,_,a in instances(page):
            for n,net in parts[a['Designator']]['pinNets'].items():
                self.assertEqual(wires.get((v['x']-20,-v['y']+10*(int(n)-1)),''),net)
        fields = {}
        for rows in (pcb,page):
            self.assertNotIn('obsolete',str(rows))
            for h,v,_,a in instances(rows):
                ref = a['Designator']
                prefix = 'new'+ref
                self.assertEqual(a['Device'],prefix+'dev')
                self.assertEqual(v['deviceUuid'],a['Device'])
                ids = (a['Unique ID'],a['Channel ID'])
                self.assertEqual(fields.setdefault(ref,ids),ids)
                for kind,key in [('DEVICE','dev'),('SYMBOL','sym'),('FOOTPRINT','fp')]:
                    self.assertIn((kind,prefix+key),docs)
                p = parts[ref]
                self.assertEqual((p['lcsc'],p['mpn'],p['footprint']),
                                 (a['Supplier Part'],'M'+prefix,prefix+'fp'))

    def test_verify_cold_netlist_retry(self):
        from src.project import sch_emit
        calls = []
        class FakeClient:
            def run(self, code, **_):
                calls.append(code)
                if 'getNetlist' in code and sum('sch_Drc' in c for c in calls) == 0:
                    raise ValueError("TypeError: Cannot read properties of undefined (reading 'text')")
                if 'getNetlist' in code:
                    return {'R7': {'1': 'N1', '2': 'N2'}}
                if 'false,false' in code:
                    return True
                return []
            def close(self):
                pass
        page = [({'type': 'DOCHEAD'}, {'docType': 'SCH_PAGE', 'uuid': 'p1'})]
        res = sch_emit.verify(FakeClient(), Path('x.eprj3'), {'pages': [page]},
                              {'R7': {'1': 'N1', '2': 'N2'}}, lambda *_: None)
        self.assertTrue(res['schDrcPassed'])
        self.assertEqual(res['schFindingsCount'], 0)
        self.assertEqual(sum('getNetlist' in c for c in calls), 2)
