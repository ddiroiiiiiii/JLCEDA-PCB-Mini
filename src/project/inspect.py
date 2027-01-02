"""Offline JLCEDA Pro project reader. Coordinates are mil until report generation."""
import argparse
import hashlib
from dataclasses import dataclass
from collections import defaultdict
import json
import math
from pathlib import Path
import re
from zipfile import ZipFile, BadZipFile

from src.project.outline import profile

MM = .0254


@dataclass(frozen=True)
class BoardSource:
    path: Path
    selector: str | None = None


def board_source(path,selector=None):
    if isinstance(path,BoardSource):
        return BoardSource(path.path,path.selector if path.selector is not None else selector)
    return BoardSource(Path(path),selector)


def board_name(uid,rows):
    return next((v.get('title') or v.get('name') or uid for k,_,v in rows if k=='META'),uid)


def select_board(docs,selector):
    if not isinstance(selector,str) or not selector.strip():
        raise ValueError('请提供 PCB 名称或 UUID')
    if ('PCB',selector) in docs:
        uid = selector
    else:
        matches = [u for (k,u),rows in docs.items() if k=='PCB' and board_name(u,rows)==selector]
        if len(matches)!=1:
            raise ValueError(f'未找到唯一 PCB「{selector}」，用 inspect --list-boards 查看 UUID')
        uid = matches[0]
    return {key:rows for key,rows in docs.items() if key[0]!='PCB' or key[1]==uid}


def load_project(path):
    source = board_source(path)
    path = source.path
    title = path.stem
    docs = defaultdict(dict)

    def read(stream):
        current = None
        for i, line in enumerate(stream, 1):
            line = line.decode('utf-8-sig').strip()
            if not line:
                continue
            head, raw = line.split('||', 1)
            h, v = json.loads(head), json.loads(raw.removesuffix('|') or 'null')
            kind = h['type']
            if kind == 'DOCHEAD':
                current = docs[v['docType'], v['uuid']]
            elif current is None:
                raise ValueError(f'第 {i} 行之前缺 DOCHEAD')
            elif kind in ('META','COMPONENT','ATTR','PAD_NET','LAYER','POLY','ARC','LINE','NET','PAD','FILL','HOLE'):
                key = kind, h.get('id', f'@{i}')
                ticket = h.get('ticket', i)
                if key not in current or ticket >= current[key][0]:
                    current[key] = ticket, v

    if path.is_dir() or path.suffix.lower() == '.eprj3':
        if path.is_dir():
            found = list(path.glob('*.eprj3'))
            if len(found) != 1:
                raise ValueError('目录需有唯一的 .eprj3 工程文件')
            path = found[0]
        info = json.loads(path.read_text('utf-8-sig'))
        title = info.get('name') or info.get('title') or path.stem
        for pattern in ('sch/**/*.esch2','pcb/*.epcb2'):
            for file in sorted(path.parent.glob(pattern)):
                with file.open('rb') as stream:
                    read(stream)
    elif path.suffix.lower() == '.epro2':
        with ZipFile(path) as z:
            sources = [s for s in z.namelist() if s.lower().endswith('.epru')]
            if len(sources) != 1:
                raise ValueError('归档需有唯一的 .epru')
            for name in z.namelist():
                if Path(name).name == 'project2.json':
                    title = json.loads(z.read(name)).get('title') or title
            with z.open(sources[0]) as stream:
                read(stream)
    elif path.suffix.lower() == '.epru':
        with path.open('rb') as stream:
            read(stream)
    else:
        raise ValueError('仅支持 .eprj3 工程、.epro2 或 .epru')
    result = {key: [(kind, ident, v) for (kind, ident), (_, v) in rows.items()
                         if v is not None] for key, rows in docs.items()}
    if source.selector is not None:
        result = select_board(result,source.selector)
    return title,result


def list_boards(path):
    title,docs = load_project(path)
    boards = []
    for (kind,uid),rows in docs.items():
        if kind!='PCB':
            continue
        item = dict(uuid=uid,name=board_name(uid,rows),
                    componentRecords=sum(k=='COMPONENT' for k,_,_ in rows))
        try:
            item['boardMm'] = board_outline(rows)
        except (KeyError,TypeError,ValueError) as exc:
            item.update(boardMm=None,outlineError=str(exc))
        boards.append(item)
    return dict(title=title,boards=boards)


def board_outline(doc):
    layers = {str(v.get('layerId', ident)) for k, ident, v in doc
              if k == 'LAYER' and v.get('layerType') == 'OUTLINE'} or {'11'}
    points = []
    records = []
    for k, _, v in doc:
        if k not in ('LINE','POLY','ARC'):
            continue
        if str(v.get('layerId')) not in layers and v.get('polyType') != 'BOARD_OUTLINE':
            continue
        records.append((k,v))
        for prefix in ('start','end','mid'):
            if prefix+'X' in v and prefix+'Y' in v:
                points.append((v[prefix+'X'], v[prefix+'Y']))
        path = v.get('path') or []
        subpaths = path if path and isinstance(path[0], list) else ([path] if path else [])
        for sp in subpaths:
            if sp[:1] == ['R']:
                x,y,w,h = sp[1:5]
                points.extend([(x,y),(x+w,y-abs(h))])
            elif sp[:1] == ['CIRCLE'] and len(sp) >= 4:
                _,cx,cy,radius = sp[:4]
                points.extend([(cx-radius,cy-radius),(cx+radius,cy+radius)])
            else:
                nums = []
                for token in [*sp, None]:
                    if type(token) in (int,float):
                        nums.append(token)
                    else:
                        # An odd segment can include an arc angle preceding the endpoint.
                        nums = nums[len(nums)%2:]
                        points.extend(zip(nums[::2],nums[1::2]))
                        nums = []
    if not points:
        return None
    if not all(math.isfinite(x) and math.isfinite(y) for x,y in points):
        raise ValueError('板框坐标无效')
    xs,ys = zip(*points)
    result = dict(width=round((max(xs)-min(xs))*MM,3), height=round((max(ys)-min(ys))*MM,3),
                minX=min(xs)*MM, maxX=max(xs)*MM, minY=min(ys)*MM, maxY=max(ys)*MM)
    try:
        contour = profile(records,result)
        if contour:
            result['profile'] = contour
    except (KeyError,ValueError,TypeError,OverflowError) as exc:
        result['outlineError'] = str(exc)
    return result


def power(net):
    return bool(re.fullmatch(r'\+?(?:[ADP]?GND|VSS[AD]?|VCC|VDD[AD]?|VBAT|VBUS|VIN)|[+-]?\d+(?:\.\d+)?V\d*',net,re.I))


def merge_pad_net(nets, num, net, label, conflict_label='焊盘网络冲突'):
    """Merge same-pin duplicate pad nets: allow {net, ''} with notice, reject distinct non-empty nets."""
    num = str(num)
    net = net or ''
    if num not in nets:
        nets[num] = net
        return None
    existing = nets[num]
    if existing == net:
        return None
    if not existing and net:
        nets[num] = net
        return (num, net)
    if existing and not net:
        return (num, existing)
    raise ValueError(f'{label} {conflict_label}')


def _footprint_electrical_info(docs, fp_uuid):
    if not docs or not fp_uuid or ('FOOTPRINT', fp_uuid) not in docs:
        return None
    rows = docs['FOOTPRINT', fp_uuid]
    pad_count = 0
    plated_count = 0
    for kind, _, v in rows:
        if kind == 'PAD':
            pad_count += 1
            if v.get('plated', False) or v.get('layerId') in (1, 2):
                plated_count += 1
    return pad_count, plated_count


def components(rows, devices, board, pcb, warnings=None, docs=None):
    attrs, pins = defaultdict(dict), defaultdict(dict)
    merged_blank = defaultdict(dict)
    for kind, key, v in rows:
        if kind == 'ATTR':
            attrs[v['parentId']][v['key']] = v.get('value')
        elif kind == 'PAD_NET':
            _, parent, number, *_ = json.loads(key)
            net = v.get('padNet') or v.get('netName') or ''
            notice = merge_pad_net(pins[parent], number, net, f'{parent}.{number}')
            if notice is not None:
                merged_blank[parent][notice[0]] = notice[1]
    seen_parents = set()
    for kind, key, v in rows:
        if kind != 'COMPONENT':
            continue
        data = {}
        for group in (v.get('attrs') or {}, attrs[key]):
            for field, val in group.items():
                if val and not str(val).startswith('={'):
                    data[field] = val
        ref = str(data.get('Designator','')).strip()
        if not ref:
            continue
        seen_parents.add(key)
        if warnings is not None and key in merged_blank:
            for num, net in sorted(merged_blank[key].items()):
                warnings.append(f'{ref}.{num} 同脚号多焊盘存在未连线空焊盘，已按有效网络 {net} 兼容')
        device = devices.get(data.get('Device') or v.get('deviceUuid'), {})
        a = {**(device.get('attributes') or {}), **data}
        pos = None
        if board and 'x' in v and 'y' in v:
            pos = [round(v['x']*MM-board['minX'],4),round(board['maxY']-v['y']*MM,4)]
        fp_uuid = a.get('Footprint') or v.get('footprintUuid') or ''
        item = dict(ref=ref, lcsc=a.get('Supplier Part') or '',
                    mpn=a.get('Manufacturer Part') or device.get('title') or '',
                    manufacturer=a.get('Manufacturer') or '', value=a.get('Value') or '',
                    package=a.get('Supplier Footprint') or '', footprint=fp_uuid,
                    has3dModel=bool(a.get('3D Model')), rotation=v.get('angle',0), posMm=pos,
                    layer=('B' if v.get('layerId')==2 else 'T') if pcb else None,
                    pinCount=len(pins[key]),pinNets=pins[key],nets=sorted(set(pins[key].values())-{''}))
        if pcb and item['pinCount'] == 0:
            fp_info = _footprint_electrical_info(docs, fp_uuid)
            if fp_info is not None and (fp_info[0] == 0 or fp_info[1] <= 1):
                item['nonElectrical'] = True
        yield item
    if warnings is not None:
        for parent in sorted(merged_blank.keys() - seen_parents):
            for num, net in sorted(merged_blank[parent].items()):
                warnings.append(f'{parent}.{num} 同脚号多焊盘存在未连线空焊盘，已按有效网络 {net} 兼容')


NAMES = dict(mcu_core='主控与外围', usb_uart_bridge='USB 转串口', usb_interface='USB 接口',
             power_regulator='稳压电源', led_rgb='指示灯', buttons='按键',
             headers_connectors='连接器', other='其他')
BUS = dict(UART='TX|RX|UART', I2C='SCL|SDA|I2C', SPI='SPI|MOSI|MISO|SCK|NSS',
           SWD='SWD|SWCLK', USB=r'USB|^D[PM+-]$', GPIO=r'GPIO|IO\d|P[A-Z]\d')


def classify(parts):
    signals = {r:{n for n in p['nets'] if not power(n)} for r,p in parts.items()}
    owners = defaultdict(set)
    groups = {}
    candidates = []
    for r,p in parts.items():
        for net in signals[r]:
            owners[net].add(r)
        text = ' '.join([r,p['mpn'],p['package']]).upper()
        count = p['pinCount']
        if re.search('CH34[01]|CP210|FT232|PL2303|CH9102',text):
            group = 'usb_uart_bridge'
        elif re.search('USB|TYPE-?C|SRV05',text):
            group = 'usb_interface'
        elif re.search('STM32|ESP32|ESPC|RP2040|CH32|GD32|NRF|ATMEGA|SAMD|LPC|MSP430',text):
            group = 'mcu_core'
            p['isMcu'] = True
        elif re.search('AMS1117|LM1117|ME6211|RT9013|XC6206|SY8089|MP1584|TPS|LDO|DC-DC|BUCK|BOOST',text) or (
                re.match(r'^(U|IC)\d',r) and 3<=count<=8 and not signals[r] and len(p['nets'])>=3
                and any('GND' in n.upper() or 'VSS' in n.upper() for n in p['nets'])):
            group = 'power_regulator'
        elif re.search('LED|WS2812|SK6812|RGB|NCD0805',text) or (
                r.upper() in ('3.3V','5V') and count==2):
            group = 'led_rgb'
        elif count in (0,2,3,4) and re.search('BOOT|RESET|RST|KEY|BTN|USR|SW|TS-',text):
            group = 'buttons'
        elif '|' in r or re.search(r'^[JHP]|HDR|PZ2|PH2|XH|JST|FPC|HEADER|CONN|2\.54|2\.0MM',text):
            group = 'headers_connectors'
            p['buses'] = [b for b,pat in BUS.items() if any(re.search(pat,n,re.I) for n in p['nets'])]
            if any(map(power,p['nets'])):
                p['buses'].append('POWER')
        else:
            if re.match(r'^(U|IC)\d',r,re.I) and not re.search('ESD|TVS',text):
                candidates.append((count,r))
            continue
        groups[r] = group
    if candidates and not any(p.get('isMcu') for p in parts.values()):
        _, r = max(candidates)
        groups[r] = 'mcu_core'
        parts[r]['isMcu'] = True

    for r,p in parts.items():
        if r in groups:
            continue
        if re.search('ESD|TVS',str(p['mpn']),re.I) and any(
                re.fullmatch(r'(USB_?)?D[PM+-]',n,re.I) for n in signals[r]):
            groups[r] = 'usb_interface'
            continue
        if re.match(r'^[XY]\d',r) and any(any(parts[x].get('isMcu') for x in owners[n]) for n in signals[r]):
            groups[r] = 'mcu_core'
        elif re.match(r'^C\d',r) and not signals[r] and p['nets']:
            groups[r] = ('power_regulator' if any(n.upper().lstrip('+') in ('VIN','VBUS','5V')
                         for n in p['nets']) else 'mcu_core')
        elif re.match(r'^[RC]\d',r) and any(
                any(re.search('BOOT|RESET|RST',x,re.I) and groups.get(x)=='buttons' for x in owners[n])
                and any(parts[x].get('isMcu') for x in owners[n]) for n in signals[r]):
            groups[r] = 'mcu_core'
        elif re.match(r'^[RCXY]\d',r) and any(re.search(r'^(?:N?RST|RESET|EN|BOOT|OSC|XTAL)',n,re.I)
                                                for n in signals[r]):
            groups[r] = 'mcu_core'
        elif re.match(r'^D\d',r) and any(re.fullmatch(r'(USB_?)?D[PM+-]',n,re.I) for n in signals[r]):
            groups[r] = 'usb_interface'
    changed = True
    while changed:
        changed = False
        for r in sorted(parts.keys()-groups.keys()):
            if not re.match(r'^(?:R|C|Q|FB)\d',r):
                continue
            for n in sorted(signals[r]):
                peers = owners[n]-{r}
                tags = {groups.get(x) for x in peers}
                if ('usb_uart_bridge' in tags and (re.search('DTR|RTS',n,re.I) or
                        len(peers)==1 and not re.search('TX|RX|USB|^D[PM+-]$',n,re.I))):
                    groups[r]='usb_uart_bridge'
                elif tags == {'led_rgb'} and len(peers)==1 and r.startswith('R'):
                    groups[r]='led_rgb'
                elif tags == {'usb_interface'} and len(signals[r])==1 and r.startswith('R'):
                    groups[r]='usb_interface'
                elif ('buttons' in tags and len(signals[r])==1 and
                      not tags.intersection({'usb_uart_bridge','usb_interface','led_rgb'}) and
                      all(groups.get(x) in ('buttons','mcu_core','headers_connectors')
                          or re.fullmatch(r'[RC]\d+',x) for x in peers)):
                    groups[r]='buttons'
                else:
                    continue
                changed = True
                break
    remaining = parts.keys()-groups.keys()
    index = 0
    while remaining:
        index += 1
        todo = {min(remaining)}
        while todo:
            r = todo.pop()
            if r not in remaining:
                continue
            remaining.remove(r)
            groups[r] = 'other' if index==1 else f'other_{index}'
            for net in signals[r]:
                todo.update(owners[net] & remaining)
    modules = []
    for group in dict.fromkeys([*NAMES,*sorted(groups.values())]):
        refs = sorted(r for r in parts if groups[r]==group)
        if not refs:
            continue
        for r in refs:
            parts[r]['module']=group
        name = NAMES.get(group, '其他 '+group.split('_')[-1])
        modules.append(dict(id=group,name=name,refs=refs,componentCount=len(refs),
                            removable=group!='mcu_core',signalNets=sorted(set().union(*(signals[r] for r in refs))),
                            summary=f'{name}，共 {len(refs)} 颗'))
    return modules


def fingerprint(value):
    payload = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def inspect_project(path):
    return inspect_docs(*load_project(path))


def inspect_docs(title, docs):
    devices = {uid:v for (kind,uid),rows in docs.items() if kind=='DEVICE'
               for k,_,v in rows if k=='META'}
    keys = [key for key in docs if key[0]=='PCB']
    boards = [docs[key] for key in keys]
    if len(boards)>1:
        raise ValueError('工程含多块 PCB，请用 inspect --list-boards 查看，再用 --board 指定名称或 UUID')
    board = board_outline(boards[0]) if boards else None
    sheets = [rows for (kind,_),rows in docs.items() if kind=='SCH_PAGE']
    parts = {}
    warnings = []
    for rows in boards or sheets:
        for p in components(rows,devices,board,bool(boards),warnings=warnings,docs=docs):
            if p['ref'] in parts:
                raise ValueError('位号重复 '+p['ref'])
            parts[p['ref']]=p
    if not parts:
        raise ValueError('未找到带位号的器件')
    modules = classify(parts)
    source_id = fingerprint([(key,docs[key]) for key in sorted(docs)
                             if key[0] in ('PCB','FOOTPRINT','DEVICE','SCH_PAGE')])
    return dict(title=title,sourceId=source_id,boardMm=board,componentCount=len(parts),components=list(parts.values()),
                modules=modules,hasPcb=bool(boards),boardUuid=keys[0][1] if keys else None,
                boardName=board_name(keys[0][1],boards[0]) if keys else None,warnings=warnings)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py inspect')
    parser.add_argument('path',type=Path)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--board',help='目标 PCB 名称或 UUID')
    choice.add_argument('--list-boards',action='store_true',help='列出工程所有 PCB')
    parser.add_argument('--out',type=Path)
    args = parser.parse_args(argv)
    try:
        result = list_boards(args.path) if args.list_boards else inspect_project(board_source(args.path,args.board))
        if args.out:
            with args.out.open('x',encoding='utf8') as f:
                json.dump(result,f,ensure_ascii=False,indent=2)
            if args.list_boards:
                result = dict(out=str(args.out),boardCount=len(result['boards']))
            else:
                result = dict(out=str(args.out),boardUuid=result['boardUuid'],
                              componentCount=result['componentCount'],boardMm=result['boardMm'],
                              warnings=result.get('warnings',[]))
        print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    except (OSError,ValueError,KeyError,TypeError,BadZipFile) as exc:
        parser.error(str(exc))
