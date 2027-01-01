import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from src.parts.lcsc import requests
from src.project.inspect import inspect_project, power
from src.project.prune import prune_project
from src.schematic.schematic_cli import plan


PARTS = {
    'U1':('ESP32','GND 3V3 TX RX IO2 IO3 EN BOOT IO5'),
    'C1':('100n','GND 3V3'), 'R1':('10k','3V3 EN'),
    'U2':('CH340C','GND 3V3 RX TX DTR RTS DP DM'),
    'R2':('10k','DTR base1'), 'Q1':('S8050','base1 RTS EN'),
    'R3':('10k','RTS base2'), 'Q2':('S8050','base2 DTR BOOT'),
    'USBC1':('TYPE-C','VBUS GND DP DM $CC'),
    'R4':('5k1','$CC GND'), 'D1':('USBLC6','DP DM GND'),
    'U3':('ME6211','VBUS GND 3V3'), 'C2':('1u','VBUS GND'),
    'RGB':('WS2812','3V3 GND IO5'), '3.3V':('red','3V3 $LED'),
    'R5':('1k','$LED GND'), 'BOOT':('TS-01','BOOT GND'),
    'G|V|SC|SD':('FPC','GND 3V3 IO2 IO3'),
}


def row(kind, ident, data, ticket=1):
    return json.dumps(dict(type=kind,id=ident,ticket=ticket))+'||'+json.dumps(data)+'|\n'


def source(rect=True,sch=False):
    text = ''
    for i,(ref,(name,_)) in enumerate(PARTS.items(),1):
        text += row('DOCHEAD','h',dict(docType='DEVICE',uuid=ref))
        text += row('META','meta',dict(title=name,attributes={
            'Supplier Part':f'C{i}','Manufacturer Part':name,'Supplier Footprint':'demo',
            'Footprint':'fp','3D Model':'body'}))
    text += row('DOCHEAD','h',dict(docType='SCH_PAGE' if sch else 'PCB',uuid='board'))
    if not sch:
        outline = ['R',0,0,1000,2000] if rect else [0,0,'L',1000,0,1000,-2000,0,-2000,0,0]
        text += row('POLY','outline',dict(layerId=11,path=outline))
        text += row('LINE','old',None,4)+row('LINE','old',dict(layerId=11,startX=-999,startY=0),3)
    for ref,(_,names) in PARTS.items():
        text += row('COMPONENT',ref,dict(x=500,y=-1000,layerId=1,attrs={'Device':ref,
                    'Manufacturer Part':'={Manufacturer Part}'}))
        text += row('ATTR','a'+ref,dict(parentId=ref,key='Designator',value=ref))
        if not sch:
            for i,n in enumerate(names.split(),1):
                text += row('PAD_NET',json.dumps(['PAD_NET',ref,str(i),str(i)]),dict(padNet=n))
    return text


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root/'out'
        self.src = self.root/'a.epru'
        self.src.write_text(source())
        self.zip = self.root/'a.epro2'
        with ZipFile(self.zip,'w') as z:
            z.writestr('project2.json','{"title":"demo"}')
            z.writestr('sub/main.epru',source(False))
        (self.root/'pcb').mkdir()
        (self.root/'sch').mkdir()
        (self.root/'a.eprj3').write_text('{"name":"demo"}')
        (self.root/'pcb/a.epcb2').write_text(source())
        (self.root/'sch/a.esch2').write_text(source(sch=True))

    def test_formats(self):
        for path in (self.root,self.root/'a.eprj3',self.zip,self.src):
            data = inspect_project(path)
            b = data['boardMm']
            self.assertEqual((b['width'],b['height']),(25.4,50.8))
            parts = {p['ref']:p for p in data['components']}
            self.assertEqual(parts.keys(),PARTS.keys())
            for i,(ref,(name,nets)) in enumerate(PARTS.items(),1):
                p = parts[ref]
                self.assertEqual((p['mpn'],p['lcsc'],p['package']),(name,f'C{i}','demo'))
                self.assertEqual(p['posMm'],[12.7,25.4])
                self.assertEqual(list(p['pinNets'].values()),nets.split())
            groups = {m['id']:set(m['refs']) for m in data['modules']}
            self.assertEqual(groups,dict(mcu_core={'U1','R1','C1'},usb_uart_bridge={'U2','R2','R3','Q1','Q2'},
                usb_interface={'USBC1','R4','D1'},power_regulator={'U3','C2'},led_rgb={'RGB','3.3V','R5'},
                buttons={'BOOT'},headers_connectors={'G|V|SC|SD'}))

    def test_usb_data_guard(self):
        with self.assertRaisesRegex(ValueError,'USB 数据对'):
            prune_project(self.zip,self.out,drop_modules=['usb_uart_bridge'])
        result = prune_project(self.zip,self.out,drop_modules=['led_rgb'])
        self.assertEqual(result['usbLinks'][0]['after'],['U2'])

    def test_prune(self):
        result = prune_project(self.zip,self.out,(12.7,50.8),drop_modules=['usb_uart_bridge','led_rgb'],
                               keep_nets=['IO2','IO3'],allow_usb_disconnect=True)
        self.assertEqual(result['usbLinks'][0]['after'],[])
        self.assertEqual(result['areaReductionPercent'],50)
        self.assertEqual(set(result['droppedRefs']),{'U2','R2','R3','Q1','Q2','RGB','3.3V','R5'})
        self.assertEqual(result['refMapping']['BOOT'],'SW1')
        self.assertEqual(result['refMapping']['G|V|SC|SD'],'J1')
        items = requests([],bom=self.out/'pruned_bom.csv')
        self.assertEqual(len(items),len(PARTS)-8)
        pins = json.loads((self.out/'pruned_nets.json').read_text())['pinMap']
        for pin in ['U1.3','U1.4','U1.9']:
            self.assertEqual(pins[pin],'NC')
        self.assertEqual(pins['C1.2'],'3V3')
        self.assertEqual(plan(json.loads((self.out/'pruned_layout.json').read_text()),
                              [i['ref'] for i in items])[0],'A4')
        with self.assertRaises(FileExistsError):
            prune_project(self.src,self.out)

    def test_guards(self):
        for opts in [dict(drop_refs=['U1']),dict(drop_modules=['mcu_core']),dict(drop_refs=['?']),
                     dict(drop_modules=['?']),dict(keep_nets=['TX'],drop_refs=['U2']),
                     dict(max_height=float('nan')),dict(target_size=(1,0))]:
            with self.assertRaises(ValueError):
                prune_project(self.src,self.out,**opts)
            self.assertFalse(self.out.exists())

    def test_isolated(self):
        for i,kwargs in enumerate([{},dict(auto_clean=False),dict(keep_refs=['R5'])]):
            result = prune_project(self.src,self.root/str(i),drop_refs=['3.3V'],**kwargs)
            self.assertEqual('R5' in result['autoDropped'],i==0)

    def test_schematic(self):
        self.src.write_text(source(sch=True))
        data = inspect_project(self.src)
        self.assertIsNone(data['boardMm'])
        self.assertEqual(data['componentCount'],len(PARTS))
        with self.assertRaises(ValueError):
            prune_project(self.src,self.out)

    def test_cli(self):
        def run(*args):
            return subprocess.run([sys.executable,'-B','pcb_mini.py',*args],capture_output=True,text=True)
        report = self.root/'report.json'
        self.assertEqual(run('inspect',self.zip,'--out',report).returncode,0)
        self.assertEqual(json.loads(report.read_text())['title'],'demo')
        self.assertNotEqual(run('inspect',self.zip,'--out',report).returncode,0)
        p = run('prune',self.zip,'--out',self.out,'--drop-modules','led_rgb,buttons')
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('BOOT',json.loads(p.stdout)['droppedRefs'])

    def test_power(self):
        for n in ['+3V3','3.3V','+5V','-12V','AGND','vdd','VIN','VBUS']:
            self.assertTrue(power(n))
        self.assertFalse(power('GPIO3'))

    def test_polygon_pad_footprint(self):
        from src.project.geometry import footprint
        rows = [
            ('FILL', {}, {'layerId': 48, 'path': [[-100, -100, 'L', 100, -100, 100, 100, -100, 100, -100, -100]]}),
            ('PAD', {}, {
                'num': 'B1A12', 'layerId': 1, 'centerX': 100.0, 'centerY': 50.0,
                'padAngle': 0, 'plated': True, 'hole': {'width': 0}, 'specialPad': [],
                'defaultPad': {'padType': 'POLYGON', 'path': [90.0, 40.0, 'L', 110.0, 40.0, 110.0, 60.0, 90.0, 60.0, 90.0, 40.0]},
            }),
        ]
        fp = footprint(rows)
        self.assertEqual(len(fp['pads']), 1)
        pad = fp['pads'][0]
        self.assertEqual(pad['shape'], 'POLYGON')
        self.assertAlmostEqual(pad['width'], 20 * 0.0254, places=5)
        self.assertAlmostEqual(pad['height'], 20 * 0.0254, places=5)
        self.assertAlmostEqual(pad['box'][0], 90 * 0.0254, places=5)
        self.assertAlmostEqual(pad['box'][2], 110 * 0.0254, places=5)
