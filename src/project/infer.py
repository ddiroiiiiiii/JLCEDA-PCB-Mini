"""Infer reviewable placement constraints from source poses and pad nets."""
import argparse
from collections import Counter, defaultdict
import json
from math import dist
from pathlib import Path
import re
from zipfile import BadZipFile

from src.project.fit import EPS, datum
from src.project.geometry import finite, project_geometry, transform
from src.project.inspect import board_source, power

OPTIONS = dict(edgeThresholdMm='edge_threshold',centerTolMm='center_tol',
               proximityThresholdMm='proximity_threshold',proximityMarginMm='proximity_margin',
               proximityFloorMm='proximity_floor')


def check_distance(value,name):
    if finite(value,name)<0:
        raise ValueError(f'{name} 不能为负数')
    if name in ('proximityFloorMm','proximity_floor') and value==0:
        raise ValueError(f'{name} 必须为正数')
    return value


def infer_options(config):
    if isinstance(config,bool):
        return {} if config else None
    if not isinstance(config,dict):
        raise ValueError('infer 需要布尔值或 JSON 对象')
    if config.keys()-OPTIONS.keys():
        raise ValueError(f'infer 未知字段 {sorted(config.keys()-OPTIONS.keys())}')
    return {OPTIONS[k]:check_distance(v,k) for k,v in config.items()}


def axis(position,length,near,far,keys,threshold,tol):
    if abs(position-length/2)<=tol+EPS and (min(near,far)>threshold or abs(near-far)<=2*tol):
        return keys[2]
    return keys[0] if near<=far else keys[1]


def critical_pads(parts,ref):
    part = parts[ref]
    counts = Counter(p['pin'] for p in part['geometry']['pads'])
    for pin,net in part['pinNets'].items():
        if not net or counts[pin]!=1:
            continue
        if (power(net) and not re.fullmatch(r'[ADP]?GND|VSS[AD]?',net,re.I)
                or re.fullmatch(r'N?RST|RESET|EN|BOOT\d*',net,re.I)):
            yield pin,net,datum(parts,ref,pin,(*part['posMm'],part['rotation']))


def nearby(parts,anchors,threshold,margin,floor,reasons):
    targets = defaultdict(list)
    for ref,p in parts.items():
        if p.get('isMcu') or p['module']=='power_regulator' and p['pinCount']>=3:
            for pin,net,xy in critical_pads(parts,ref):
                targets[net].append((ref,pin,xy))
    rules = []
    for ref,p in sorted(parts.items()):
        if ref in anchors or p['pinCount']!=2 or not re.fullmatch(r'[CR]\d+',ref,re.I):
            continue
        matches = ((dist(xy,point),ic,ipin,pin,net)
                   for pin,net,xy in critical_pads(parts,ref)
                   for ic,ipin,point in targets[net] if ic!=ref)
        # Ignore floating-point noise in symmetric source coordinates.
        best = min(matches,key=lambda m:(round(m[0],12),*m[1:4]),default=None)
        if best and best[0]<=threshold+EPS:
            d,ic,ipin,pin,net = best
            rules.append(dict(ref=ref,pin=pin,target=ic,targetPin=ipin,
                              maxDistanceMm=round(max(floor,d+margin),2),metric='euclidean'))
            reasons[ref] = dict(sourceDistanceMm=round(d,7),net=net)
    # Match crystal pins to unique IC pads on the same signal, never through a supply.
    signals = defaultdict(list)
    for ref,p in sorted(parts.items()):
        if not (p.get('isMcu') or re.fullmatch(r'U[0-9]+',ref,re.I)):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        for pin,net in p['pinNets'].items():
            if net and not power(net) and counts[pin]==1:
                signals[net].append((ref,pin,datum(parts,ref,pin,(*p['posMm'],p['rotation']))))
    for ref,p in sorted(parts.items()):
        desc = ' '.join(str(p.get(k,'')) for k in ('value','mpn','package'))
        if not (re.fullmatch(r'(Y|XTAL|X)[0-9]+',ref,re.I) or
                re.search(r'晶振|crystal|xtal|oscillator',desc,re.I)):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        for pin,net in p['pinNets'].items():
            if counts[pin]!=1 or len(signals.get(net,()))!=1:
                continue
            if re.fullmatch(r'X[0-9]+',ref,re.I) and not re.search(
                    r'OSC|XTAL|晶振|crystal|[KM]Hz',net+' '+desc,re.I):
                continue
            ic,ipin,point = signals[net][0]
            if ic==ref:
                continue
            d = dist(point,datum(parts,ref,pin,(*p['posMm'],p['rotation'])))
            rules.append(dict(ref=ref,pin=pin,target=ic,targetPin=ipin,
                              maxDistanceMm=round(max(floor,d+margin),2),metric='euclidean'))
            reasons[f'{ref}.{pin}'] = dict(sourceDistanceMm=round(d,7),net=net,kind='crystal')
    # Protect the port's local passives and suppressors even on unnamed CC nets.
    ports = defaultdict(list)
    for r in sorted(anchors):
        p = parts[r]
        if p['module']!='usb_interface':
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        for pin,net in p['pinNets'].items():
            if net and not power(net) and counts[pin]==1:
                ports[net].append((r,pin,datum(parts,r,pin,(*p['posMm'],p['rotation']))))
    for r,p in sorted(parts.items()):
        if r in anchors or p['module']!='usb_interface':
            continue
        if not (p['pinCount']==2 or re.match('^D[0-9]',r,re.I) or
                re.search('ESD|TVS|USBLC|SRV05',str(p.get('mpn')),re.I)):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        pairs = [(dist(datum(parts,r,pin,(*p['posMm'],p['rotation'])),xy),u,k,pin,net)
                 for pin,net in p['pinNets'].items() if counts[pin]==1 for u,k,xy in ports[net]]
        if pairs:
            d,u,k,pin,net = min(pairs)
            rules.append(dict(ref=r,pin=pin,target=u,targetPin=k,metric='euclidean',
                              maxDistanceMm=round(max(floor,d+margin),2)))
            reasons[f'{r}.{pin}'] = dict(sourceDistanceMm=round(d,7),net=net,kind='usb')
    return rules


def infer_constraints(path,*,shrink=None,edge=0.2,edge_threshold=1.5,center_tol=1.5,
                      proximity_threshold=8.0,proximity_margin=1.0,proximity_floor=3.5):
    check_distance(edge,'edge')
    check_distance(edge_threshold,'edge_threshold')
    check_distance(center_tol,'center_tol')
    check_distance(proximity_threshold,'proximity_threshold')
    check_distance(proximity_margin,'proximity_margin')
    check_distance(proximity_floor,'proximity_floor')
    if shrink is not None and (not isinstance(shrink,dict) or not isinstance(shrink.get('keptRefs'),list)):
        raise ValueError('裁剪计划缺少 keptRefs 数组')
    path = board_source(path,shrink.get('boardUuid') if shrink else None)
    board,parts,source_id,uid = project_geometry(path,shrink['keptRefs'] if shrink else None)
    if shrink and shrink.get('sourceId')!=source_id:
        raise ValueError('裁剪计划来源不匹配，请用当前工程重新执行 prune')
    if shrink and shrink.get('originalBoardMm')!=board:
        raise ValueError('裁剪计划与源板尺寸不符')
    w,h = board['width'],board['height']
    reasons = dict(overhang={},anchors={},proximity={})
    warnings,anchors = [],{}
    for ref,p in sorted(parts.items()):
        x,y = p['posMm']
        a = p['rotation']
        g = p['geometry']
        l,t,r,b = transform(g['box'],x,y,a)
        edges = l,w-r,t,h-b
        l,t,r,b = transform(g['padBox'],x,y,a)
        pad = min(l,w-r,t,h-b)
        gap = min(edges)
        if gap<edge-EPS and pad>=-0.05:
            reasons['overhang'][ref] = dict(boxClearanceMm=round(gap,7),padClearanceMm=round(pad,7))
            if pad<edge-EPS:
                warnings.append(f'{ref} 源板焊盘距板边 {pad:.5g} mm 小于 edge {edge} mm')
        elif (p['module'] not in ('usb_interface','headers_connectors','buttons')
              or re.fullmatch(r'(?:R|C|L|FB|D|Q|RN)\d+',ref,re.I) or gap>edge_threshold+EPS):
            continue
        kx = axis(x,w,*edges[:2],('left','right','centerX'),edge_threshold,center_tol)
        ky = axis(y,h,*edges[2:],('top','bottom','centerY'),edge_threshold,center_tol)
        anchors[ref] = {kx:'source',ky:'source','angle':a%360}
        reasons['anchors'][ref] = dict(module=p['module'],axes=[kx,ky],angle=a%360)
    rules = nearby(parts,anchors,proximity_threshold,proximity_margin,proximity_floor,reasons['proximity'])
    c = dict(edge=edge)
    if reasons['overhang']:
        c['overhang'] = sorted(reasons['overhang'])
    if anchors:
        c['anchors'] = anchors
    if rules:
        c['proximity'] = rules
    return dict(sourceId=source_id,boardUuid=uid,originalBoardMm=dict(width=w,height=h),
                componentCount=len(parts),constraints=c,reasons=reasons,warnings=warnings)


def merge_constraints(inferred,override):
    merged = {**inferred,**override}
    fixed = override.get('fixed',{})
    if not isinstance(fixed,dict) or not isinstance(override.get('anchors',{}),dict):
        raise ValueError('fixed 和 anchors 应为位号映射')
    anchors = {r:v for r,v in inferred.get('anchors',{}).items() if r not in fixed}
    anchors.update(override.get('anchors',{}))
    merged.pop('anchors',None)
    anchors = {r:v for r,v in anchors.items() if v is not None}
    if anchors:
        merged['anchors'] = anchors
    extra = override.get('overhang',[])
    if not isinstance(extra,list) or any(not isinstance(r,str) for r in extra):
        raise ValueError('overhang 应为位号数组')
    overhang = sorted(set(inferred.get('overhang',[])).union(extra))
    merged.pop('overhang',None)
    if overhang:
        merged['overhang'] = overhang
    return merged


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py infer',description='从源板推导探出器件、板边锚点和关键阻容邻近约束（单位 mm）')
    parser.add_argument('source',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--plan',type=Path,help='裁剪计划 JSON')
    for name in ('edge',*OPTIONS.values()):
        parser.add_argument('--'+name.replace('_','-'),type=float,default=argparse.SUPPRESS)
    parser.add_argument('--out',type=Path,help='将 fit 约束写入新文件')
    parser.add_argument('--full',action='store_true',help='将完整推导报告写入 --out')
    args = parser.parse_args(argv)
    try:
        shrink = json.loads(args.plan.read_text('utf-8-sig')) if args.plan else None
        opts = {k:v for k,v in vars(args).items() if k in ('edge',*OPTIONS.values())}
        result = infer_constraints(board_source(args.source,args.board),shrink=shrink,**opts)
        if args.out:
            c = result['constraints']
            with args.out.open('x',encoding='utf8') as f:
                json.dump(result if args.full else c,f,ensure_ascii=False,indent=2,allow_nan=False)
            result = dict(out=str(args.out),overhangCount=len(c.get('overhang',[])),
                          anchorCount=len(c.get('anchors',{})),proximityCount=len(c.get('proximity',[])),
                          warnings=result['warnings'])
        print(json.dumps(result,ensure_ascii=False,separators=(',',':'),allow_nan=False))
        return 0
    except (OSError,ValueError,KeyError,TypeError,BadZipFile) as exc:
        parser.error(str(exc))
