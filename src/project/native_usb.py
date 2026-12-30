"""Build an offline native USB variant using an explicit, checked pin map."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid5, NAMESPACE_URL

from src.project.build import build_project, documents, write_docs
from src.project.inspect import inspect_project
from src.project.pipeline import pipeline
from src.project.sch_emit import instances, meta
from src.project.wiring import usb_peer


def edits(parts,spec):
    """Do not infer USB capability from a part name or cut arbitrary GPIO loads."""
    mcu,connector,bridge = (spec[k] for k in ('mcu','connector','bridge'))
    if not parts[mcu].get('isMcu') or parts[mcu]['mpn']!=spec['model']:
        raise ValueError('主控型号不匹配，需核对 USB 引脚')
    if parts[bridge]['module']!='usb_uart_bridge':
        raise ValueError('未找到指定的 USB 转串口器件')
    changes = {}
    rails = set()
    for key in ('positive','negative'):
        item = spec[key]
        pin,old,net,ref = (item[k] for k in ('pin','gpioNet','usbNet','series'))
        if not old or not net or old==net or {net,old}&rails or ref in changes:
            raise ValueError('USB 数据对或串联电阻重复')
        rails.update((old,net))
        if any(net not in parts[r]['nets'] for r in (connector,bridge)):
            raise ValueError('原接口和桥接器件未共用指定 USB 网络')
        header,number = item['release']
        actual = {(r,num) for r,p in parts.items() for num,n in p['pinNets'].items() if n==old}
        if actual!={(mcu,pin),(header,number)} or parts[header]['module']!='headers_connectors':
            raise ValueError(f'{old} 引脚或负载不符合预期，不能自动断开')
        if not ref.startswith('R') or parts[ref]['package']!='0603' or set(parts[ref]['pinNets'])!={'1','2'}:
            raise ValueError('需要可复用的 0603 两脚电阻')
        if parts[ref]['pinNets']!=item['expectedPins']:
            raise ValueError(f'{ref} 原网络不匹配')
        changes.setdefault(header,{})[number] = ''
        changes[ref] = {'1':old,'2':net}
    if usb_peer(spec['positive']['usbNet'])!=spec['negative']['usbNet']:
        raise ValueError('USB 正负网络命名不匹配')
    return changes


def prepare(source,spec,path):
    info = inspect_project(source)
    changes = edits({p['ref']:p for p in info['components']},spec)
    docs = documents(source)
    board = docs['PCB',info['boardUuid']]
    ids = {h['id']:f for h,_,_,f in instances(board)}
    for h,v in board:
        if h['type']=='PAD_NET':
            _,parent,pin,*_ = json.loads(h['id'])
            ref = ids[parent].get('Designator')
            if str(pin) in changes.get(ref,{}):
                v['padNet'] = changes[ref][str(pin)]
                if 'netName' in v:
                    v['netName'] = v['padNet']
    resistors = {spec[k]['series'] for k in ('positive','negative')}
    devices = {f['Device'] for f in ids.values() if f.get('Designator') in resistors}
    if len(devices)!=1:
        raise ValueError('串联电阻必须采用相同封装和器件模板')
    original = devices.pop()
    part = meta(docs['DEVICE',original])
    device = uuid5(NAMESPACE_URL,original+'/C23345').hex[:16]
    from copy import deepcopy
    clone = deepcopy(docs['DEVICE',original])
    clone[0][1].update(uuid=device,user=dict(uuid=device))
    attrs = {k:v for k,v in part['attributes'].items() if k in
             ('Symbol','Footprint','3D Model','3D Model Title','3D Model Transform','Supplier Footprint',
              'Designator','Add into BOM','Convert to PCB','Name','Supplier')}
    attrs.update({'Manufacturer Part':'0603WAF220JT5E','Value':'22Ω','Supplier Part':'C23345',
                  'Manufacturer':'UNI-ROYAL(厚声)','Tolerance':'±1%','Power(Watts)':'100mW',
                  'Description':'22Ω ±1% 0603','LCSC Part Name':'22Ω ±1% 100mW 厚膜电阻',
                  'Supplier Footprint':'0603','JLCPCB Part Class':'Basic Part','Name':'={Value}',
                  'Datasheet':'https://atta.szlcsc.com/upload/public/pdf/source/20200306/C422600_1E6D84923E4A46A82E41ADD87F860B5C.pdf',
                  'Overload Voltage (Max)':'75V','Temperature Coefficient':'±100ppm/℃',
                  'Operating Temperature Range':'-55℃~+155℃','Type':'厚膜电阻'})
    metadata = meta(clone)
    metadata.clear()
    metadata.update(title=attrs['Manufacturer Part'],attributes=attrs,
                    source='dc350a4449fc446cb76492694e54aa4c|0819f05c4eef4c71ace90d822a990e87')
    docs['DEVICE',device] = clone
    keys = {f['Unique ID'] for f in ids.values() if f.get('Designator') in resistors}
    u1_official = {
        'Utilized IC / Part':'ESP32-C5',
        'Wireless Standard':'IEEE802.11b/g/n/ax；IEEE802.15.4；Bluetooth5.0',
        'Interface Type':'UART；SPI；I2C',
        'Value':'2.4GHz；5GHz',
        'Antenna Type':'板载PCB天线',
        'Output Power':'18.5dBm；18dBm',
        'Voltage - Supply':'3V~3.6V',
        'Receive  Current':'95mA',
        'Send  Current':'338mA；273mA；273mA',
        'Sensitivity':'-99dBm',
        'Operating Temperature':'-40℃~+125℃',
        'Name':'={Value}',
        'Description':'核心芯片:ESP32-C5;频率:2.4GHz；5GHz;天线形式:板载PCB天线;发射功率:18.5dBm；18dBm;接收灵敏度:-99dBm;',
    }
    stale = {k for k in part['attributes'] if k not in attrs and k not in ('Designator','Name')}
    for (kind,_),rows in docs.items():
        if kind not in ('PCB','SCH_PAGE'):
            continue
        drop = set()
        additions = []
        for head,body,children,fields in instances(rows):
            library = meta(docs.get(('DEVICE',fields.get('Device')),[])).get('attributes') or {}
            if library.get('Supplier Part')=='C52139914':
                library.update(u1_official)
                body.setdefault('attrs',{})['Value'] = library['Value']
                present = {field['key'] for _,field in children}
                for _,field in children:
                    if field['key']=='Footprint' and not field.get('value'):
                        field['value'] = library['Footprint']
                if kind=='SCH_PAGE':
                    for key in ('Add into BOM','Convert to PCB'):
                        if key not in present:
                            additions.append((dict(type='ATTR',id=uuid5(NAMESPACE_URL,f"{head['id']}/{key}").hex[:16]),
                                              dict(parentId=head['id'],key=key,value='yes',keyVisible=False,
                                                   valueVisible=False,x=None,y=None,rotation=0,yAxisDirection='up')))
            if fields.get('Unique ID') not in keys or fields.get('Device')!=original:
                continue
            updates = {k:attrs[k] for k in attrs if k not in ('Designator','Name')}
            updates['Device'] = device
            if body.get('deviceUuid')==original:
                body['deviceUuid'] = device
            for attr_head,field in children:
                if field['key'] in stale:
                    drop.add(id(attr_head))
                elif field['key'] in updates:
                    field['value'] = updates[field['key']]
            inline = body.get('attrs') or {}
            for k in stale:
                inline.pop(k,None)
            inline.update({k:updates[k] for k in inline.keys() & updates.keys()})
        if drop:
            rows[:] = [(h,v) for h,v in rows if id(h) not in drop]
        if additions:
            rows.extend(additions)
    write_docs(path,docs.values())
    return changes


def verify(parts,spec):
    mcu,connector = spec['mcu'],spec['connector']
    if spec['bridge'] in parts or parts[mcu]['mpn']!=spec['model']:
        raise ValueError('桥接器件未移除或主控不符')
    paths = []
    for key in ('positive','negative'):
        item = spec[key]
        header,num = item['release']
        series,usb,gpio = item['series'],item['usbNet'],item['gpioNet']
        resistor = parts[series]
        owners = {(r,pin) for r,p in parts.items() for pin,n in p['pinNets'].items() if n==gpio}
        if (owners!={(mcu,item['pin']),(series,'1')} or parts[header]['pinNets'][num]
                or resistor['lcsc']!='C23345' or resistor['pinNets']!={'1':gpio,'2':usb}
                or usb not in parts[connector]['nets']):
            raise ValueError(f'{usb} 原生通道、串联电阻或排针释放复验失败')
        paths.append(dict(connector=connector,usbNet=usb,series=series,ohms=22,gpioNet=gpio,
                          mcu=mcu,pin=item['pin'],released=[header,num]))
    return paths


def run(source,config,out,traces=None,pour_ground=False,pour_power=False,eda=None):
    if eda and traces is None:
        raise ValueError('原生验收需要 --traces')
    if out.exists():
        raise FileExistsError(f'输出目录已存在 {out}')
    spec = config['usb']
    policy = config['wirePolicy']
    pair = (spec['positive']['gpioNet'],spec['negative']['gpioNet'])
    if not any((p['positive'],p['negative'])==pair for p in policy.get('pairs',[])):
        raise ValueError('需声明电阻主控侧的差分正负网络')
    with TemporaryDirectory() as temp:
        work = Path(temp)/'work.epru'
        prepare(source,spec,work)
        out.mkdir(parents=True)
        (out/'config.json').write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding='utf8')
        result = pipeline(work,out/'plan',config['job'])
        if result['exitCode']:
            return result
        layout = json.loads((out/'plan/layout.json').read_text('utf8'))
        if spec['bridge'] in layout['keptRefs']:
            raise ValueError('裁剪计划必须移除原桥接器件')
        dest = out/'native-usb'
        audit = None
        if traces is not None:
            from src.project.traces import audit_traces
            if traces.get('wirePolicy')!=policy:
                raise ValueError('导入走线的线宽和差分策略与工程不一致')
            audit = audit_traces(work,layout,traces)
            (out/'audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf8')
        report = build_project(work,layout,dest,eda=eda,redraw=True,wire_policy=policy,report=out/'build.json',
                               traces_report=traces,pour='power' if pour_power else 'GND' if pour_ground else None,
                               pour_layers='all' if pour_ground else 'auto',pour_inset=.8)
        paths = verify({p['ref']:p for p in inspect_project(dest)['components']},spec)
        result = dict(project=report['project'],usbPaths=paths,exitCode=0,routed=False,pourSource=report['pourSource'])
        if pour_power:
            result['powerAnalysis'] = report['powerAnalysis']
        if audit is not None:
            result.update(offlineConnected=not (audit['missingLinks'] or audit['omitted']),
                          freeRightAngles=audit['freeRightAngles'],exitCode=int(not audit['passed'] or bool(audit['omitted'])),
                          omitted=audit['omitted'],unrouted=audit['unrouted'],wireAudit=report['wireAudit'])
        if eda:
            result.update({k:report[k] for k in ('schDrcPassed','drcPassed','ratlineCount','routed')})
            result['pouredCount'] = report.get('pouredCount',0)
            result['exitCode'] = int(bool(result['exitCode']) or not (
                report['schDrcPassed'] and report['drcPassed'] and report['routed']
                and (not report['pourPlan'] or result['pouredCount']>0)
                and report['wireAudit']['passed']))
        (out/'usb-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description='使用已确认的 USB 引脚与两颗 0603 电阻生成原生 USB 布局')
    parser.add_argument('source',type=Path)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--traces',type=Path,help='按改接后的网络复验并写入已有走线，部分走线返回 1')
    parser.add_argument('--eda',type=Path,help='嘉立创专业版可执行文件，重建铺铜并执行原理图和 PCB 原生验收')
    pours = parser.add_mutually_exclusive_group()
    pours.add_argument('--pour-power',action='store_true',help='顶层电源局部铺铜，其他信号层保留参考地')
    pours.add_argument('--pour-ground',action='store_true',help='所有信号层添加 GND 铺铜轮廓，需 EDA 重建')
    args = parser.parse_args(argv)
    try:
        traces = json.loads(args.traces.read_text('utf-8-sig')) if args.traces else None
        result = run(args.source,json.loads(args.config.read_text('utf-8-sig')),args.out,traces,args.pour_ground,args.pour_power,args.eda)
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OSError) as error:
        parser.error(str(error))
    print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    return result['exitCode']
