"""Plan module removal without changing the source project."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import re
from zipfile import BadZipFile

from src.project.inspect import board_source, inspect_project, power
from src.schematic.schematic_cli import plan


def normalize(parts):
    mapping = {}
    used = set()
    for r in sorted(parts):
        if re.fullmatch('[A-Za-z]+[0-9]+',r) and r.upper() not in used:
            used.add(r.upper())
            mapping[r] = r
    for r in sorted(parts.keys()-mapping.keys()):
        prefix = {'buttons':'SW','headers_connectors':'J','led_rgb':'D',
                  'usb_interface':'J'}.get(parts[r]['module'],'X')
        i = 1
        while prefix+str(i) in used:
            i += 1
        mapping[r] = prefix+str(i)
        used.add(mapping[r])
    return mapping


def layout(report, mapping):
    base_modules = []
    for group in report['modules']:
        refs = [mapping[r] for r in group['refs'] if r in mapping]
        if refs:
            base_modules.append((group['name'], refs))
    # Keep all boxes above the title block. Try A4 first (identical to legacy), then A3/A2 for large boards.
    for paper, max_cols, span_w, span_h in (('A4', 4, 1100, 510), ('A3', 5, 1580, 850), ('A2', 6, 2260, 1340)):
        cols = min(max_cols, math.ceil(math.sqrt(len(base_modules))))
        rows = math.ceil(len(base_modules)/cols)
        w, h = span_w//cols, span_h//rows
        modules = []
        dense = False
        for i, (name, refs) in enumerate(base_modules):
            x, y = 30+i%cols*w, 215+i//cols*h
            nx = min(len(refs), max(1, math.ceil(math.sqrt(len(refs)*w/max(1, h-40)))))
            ny = math.ceil(len(refs)/nx)
            if w-5 < 100 or h-5 < 80 or w/nx < 25 or (h-40)/ny < 20:
                dense = True
                break
            parts = {r: [5*round((x+(j%nx+.5)*(w-5)/nx)/5),
                         5*round((y+12+(j//nx+.5)*(h-55)/ny)/5)] for j, r in enumerate(refs)}
            modules.append(dict(name=name, box=[x, y, w-5, h-5], parts=parts))
        if not dense:
            spec = dict(title=report['title'], subtitle='PCB MINI', modules=modules)
            try:
                plan(spec, mapping.values(), paper)
                return spec
            except ValueError:
                continue
    raise ValueError('单页 A4/A3/A2 分区过密，请减少器件或模块')


def usb_links(parts,remaining):
    """Recognise a direct connection or one series resistor on each leg."""
    from src.project.wiring import usb_peer
    routes = []
    for ref,p in parts.items():
        if ref not in remaining or p.get('module')!='usb_interface':
            continue
        if not re.search(r'TYPE.?C|CONNECTOR|^USB[C0-9]|^J[0-9]|^CN[0-9]',ref+' '+p.get('mpn',''),re.I):
            continue
        for pos in p['nets']:
            neg = usb_peer(pos)
            if neg not in p['nets']:
                continue
            def endpoints(refs):
                def reach(net):
                    return {net} | {n for r in refs if re.fullmatch(r'R[0-9]+',r,re.I)
                                    and parts[r]['pinCount']==2 and net in parts[r]['nets']
                                    for n in parts[r]['nets'] if n and not power(n)}
                a,b = reach(pos),reach(neg)
                return sorted(r for r in refs if (parts[r].get('isMcu') or parts[r].get('module')=='usb_uart_bridge')
                              and (a-b).intersection(parts[r]['nets']) and (b-a).intersection(parts[r]['nets']))
            before = endpoints(parts.keys())
            if before:
                routes.append(dict(connector=ref,nets=[pos,neg],before=before,after=endpoints(remaining)))
    return routes


def prune_project(path, out_dir, target_size=None, max_height=None, drop_modules=(),
                  drop_refs=(), keep_refs=(), keep_nets=(), auto_clean=True, allow_usb_disconnect=False):
    out = Path(out_dir)
    if out.exists():
        raise FileExistsError(f'输出目录已存在 {out}')
    if target_size is not None and len(target_size)!=2:
        raise ValueError('目标尺寸需要宽和长')
    for v in [*(target_size or ()), *([] if max_height is None else [max_height])]:
        if type(v) not in (int,float) or not math.isfinite(v) or v<=0:
            raise ValueError('尺寸与高度必须是正的有限数')
    report = inspect_project(path)
    parts = {p['ref']:p for p in report['components']}
    modules = {m['id']:m['refs'] for m in report['modules']}
    if not report['hasPcb']:
        raise ValueError('仅有原理图，缺少 PCB 逐脚网络，无法裁剪')
    unknown = (set(drop_modules)-modules.keys()) | ((set(drop_refs)|set(keep_refs))-parts.keys())
    if unknown:
        raise ValueError('未知模块或位号 '+','.join(sorted(unknown)))
    protected = set(keep_refs)
    keep = set(keep_nets)
    dropped = (set(drop_refs).union(*(modules[g] for g in drop_modules)) - protected)
    mcus = {r for r,p in parts.items() if p.get('isMcu')}
    if dropped & mcus:
        raise ValueError('禁止删除主控 IC '+','.join(sorted(dropped & mcus)))
    signals = {r:{n for n in p['nets'] if not power(n)} for r,p in parts.items()}

    def counts(refs):
        return Counter(n for r in refs for n in parts[r]['pinNets'].values() if n)

    original = counts(parts)
    remaining = parts.keys()-dropped
    auto = {}
    while auto_clean:
        degree = counts(remaining)
        dead = set()
        for r in sorted(remaining-protected-mcus):
            n = parts[r]['pinCount']
            if not ((n==2 and re.fullmatch(r'(R|C|FB|L)\d+',r,re.I)) or
                    (n==3 and re.fullmatch(r'Q\d+',r,re.I))):
                continue
            nets = signals[r]
            if nets and not nets & keep and all(degree[s]<=1 for s in nets) and any(original[s]>1 for s in nets):
                dead.add(r)
                auto[r] = '信号网失去对端 '+','.join(sorted(nets))
        if not dead:
            break
        remaining -= dead
    if not remaining:
        raise ValueError('裁剪后没有器件')
    for name in sorted(keep):
        owners = {r for r in remaining if name in parts[r]['nets']}
        if not owners & mcus or len(owners)<2:
            raise ValueError('保留网络必须连接主控与另一器件 '+name)
    warnings = list(report.get('warnings', ()))
    for r in sorted(remaining):
        if not parts[r]['pinCount']:
            if parts[r].get('nonElectrical'):
                warnings.append(f'{r} 无电气焊盘网络（纯机械/固定孔或单焊盘器件），已保留')
            else:
                raise ValueError('缺少焊盘网络 '+r)
    mapping = normalize({r:parts[r] for r in remaining})
    degree = counts(remaining)
    pins, nets = {}, defaultdict(list)
    links = usb_links(parts,remaining)
    for link in links:
        if not link['after']:
            msg = f"{link['connector']} 的 USB 数据对失去全部主控或桥接端点 {link['before']}"
            if not allow_usb_disconnect:
                raise ValueError(msg+'，请保留接收端或明确允许断开 USB 数据')
            warnings.append(msg)
    bom = []
    for r in sorted(remaining):
        p = parts[r]
        ref = mapping[r]
        if not re.fullmatch('C[1-9][0-9]*',p['lcsc'],re.I):
            warnings.append(f'{r} 缺少有效 LCSC 编号，选料前请补齐')
        bom.append([ref,p['value'],p['package'] or p['footprint'],1,p['manufacturer'],
                    p['mpn'],p['lcsc'],r,p['module']])
        for pin, net in p['pinNets'].items():
            key = f'{ref}.{pin}'
            if not net or (degree[net]<2 and not power(net)):
                net = 'NC'
            pins[key] = net
            if net!='NC':
                nets[net].append(key)
    if len(bom)>50:
        warnings.append('超过 parts 单次 50 颗限制，请拆分')
    spec = layout(report,mapping)
    board = report['boardMm']
    area = board and board.get('profile',{}).get('areaMm2',board['width']*board['height'])
    if board and board.get('outlineError'):
        area = None
        warnings.append('源轮廓无法验证，不计算面积变化')
    reduction = None
    if area and target_size:
        unchanged = tuple(target_size)==(board['width'],board['height'])
        reduction = 0 if unchanged else round(100*(1-math.prod(target_size)/area),3)
    result = dict(sourceId=report["sourceId"],boardUuid=report["boardUuid"],originalBoardMm=board,targetSizeMm=target_size,maxHeightMm=max_height,
                  areaReductionPercent=reduction,keptRefs=sorted(remaining),droppedRefs=sorted(dropped|auto.keys()),
                  autoDropped=auto,refMapping=mapping,netCount=len(nets),ncCount=list(pins.values()).count('NC'),
                  warnings=warnings,usbLinks=links,nextStep='M2 核实封装尺寸、外壳限高及接口位置，目标面积尚未验证可布局。')
    out.mkdir(parents=True,exist_ok=False)
    with (out/'pruned_bom.csv').open('x',encoding='utf8',newline='') as f:
        writer = csv.writer(f)
        writer.writerow('Ref Value Footprint Qty Manufacturer MPN LCSC OrigRef Module'.split())
        writer.writerows(bom)
    for name, value in [('pruned_nets',dict(pinMap=pins,nets=nets)),('pruned_layout',spec),('shrink_plan',result)]:
        with (out/(name+'.json')).open('x',encoding='utf8') as f:
            json.dump(value,f,ensure_ascii=False,indent=2)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py prune')
    parser.add_argument('path',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--out',dest='out_dir',required=True,type=Path)
    parser.add_argument('--size',dest='target_size',nargs=2,type=float)
    parser.add_argument('--max-height',type=float)
    for opt in ['drop-modules','drop-refs','keep-refs','keep-nets']:
        parser.add_argument('--'+opt,type=lambda s:[x.strip() for x in s.split(',') if x.strip()],default=())
    parser.add_argument('--allow-usb-disconnect',action='store_true',help='明确允许裁剪断开 USB 数据链路')
    parser.add_argument('--no-auto-clean',dest='auto_clean',action='store_false')
    try:
        args = vars(parser.parse_args(argv))
        args['path'] = board_source(args['path'],args.pop('board'))
        print(json.dumps(prune_project(**args),ensure_ascii=False,separators=(',',':')))
    except (OSError,ValueError,KeyError,TypeError,BadZipFile) as exc:
        parser.error(str(exc))
