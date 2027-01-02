"""Infer reviewable placement constraints from source poses and pad nets."""
import argparse
from collections import Counter, defaultdict
import json
from math import dist
from pathlib import Path
import re
from zipfile import BadZipFile

from src.project.fit import EPS, datum, side_entry_vector
from src.project.geometry import collect_geometry_warnings, finite, project_geometry, transform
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


def _supply(net):
    # Analog rails such as +3.3VA use the same voltage notation with a suffix.
    return power(net) or (net.upper().endswith('VA') and power(net[:-1]))


def _is_pure_decoupling(ref, part):
    nets = [net for net in part.get('pinNets', {}).values() if net]
    return bool(re.fullmatch(r'C\d+', ref, re.I) and part.get('pinCount') == 2
                and len(nets) == 2 and all(_supply(net) for net in nets))


def critical_pads(parts,ref):
    part = parts[ref]
    counts = Counter(p['pin'] for p in part['geometry']['pads'])
    for pin,net in part['pinNets'].items():
        if not net or counts[pin]!=1:
            continue
        if (_supply(net) and not re.fullmatch(r'[ADP]?GND|VSS[AD]?',net,re.I)
                or re.fullmatch(r'N?RST|RESET|EN|BOOT\d*',net,re.I)):
            yield pin,net,datum(parts,ref,pin,(*part['posMm'],part['rotation']),part.get('layer','T'))


def crystal(ref,p):
    desc = ' '.join(str(p.get(k,'')) for k in ('value','mpn','package'))
    return (re.match(r'^(?:X|Y|XTAL)\d',ref,re.I) or
            re.search('晶振|crystal|xtal|oscillator',desc,re.I) or
            p['pinCount'] in (2,4) and re.search('[km]Hz',desc,re.I))


def cluster_rules(parts,anchors,signals,rules,reasons,threshold,margin,floor):
    degree = Counter(n for p in parts.values() for n in p['pinNets'].values() if n)
    best = {}
    crystals = defaultdict(list)
    for rule in rules:
        ref = rule['ref']
        key = ref+'.'+rule['pin']
        if key not in reasons:
            key = ref
        info = reasons[key]
        if info.get('kind')=='crystal':
            crystals[ref].append((info['sourceDistanceMm'],key,rule,info))
        elif ref not in best or info['sourceDistanceMm']<best[ref][0]:
            best[ref] = (info['sourceDistanceMm'],key,rule,info)
    for ref,p in sorted(parts.items()):
        if ref in anchors or p['pinCount']!=2 or crystal(ref,p):
            continue
        inductor = ref.upper().startswith('L') or re.search(
            r'[uµμn]H\b',f"{p.get('value','')} {p.get('mpn','')}",re.I)
        if not inductor and not re.match(r'^[RCLD]\d',ref,re.I):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        # Prefer a regulator's switch node over a nearby load on the output side.
        switches = {(net,ic) for net in p['pinNets'].values() for ic,_,_ in signals.get(net,())
                    if inductor and (parts[ic]['module']=='power_regulator'
                                     or re.fullmatch(r'(?:SW|LX|PHASE)_?\d*',net,re.I))}
        for pin,net in p['pinNets'].items():
            if counts[pin]!=1 or net not in signals:
                continue
            xy = datum(parts,ref,pin,(*p['posMm'],p['rotation']),p.get('layer','T'))
            for ic,ipin,point in signals[net]:
                d = dist(xy,point)
                if switches and (net,ic) not in switches:
                    continue
                if not inductor and (parts[ic]['pinCount']<4 or degree[net]>4 or d>threshold+EPS):
                    continue
                if ref in best and best[ref][0]<=d:
                    continue
                limit = max(4.,d+1.5) if inductor else max(floor,d+margin)
                rule = dict(ref=ref,pin=pin,target=ic,targetPin=ipin,metric='euclidean',
                            maxDistanceMm=round(limit,2))
                info = dict(sourceDistanceMm=round(d,7),net=net,kind='inductor' if inductor else 'local')
                best[ref] = (d,ref,rule,info)
    reasons.clear()
    selected = [v for r,v in best.items() if r not in crystals]
    for matches in crystals.values():
        selected.extend(sorted(matches)[:2])
    result = []
    for _,key,rule,info in selected:
        reasons[key] = info
        result.append(rule)
    return result


def nearby(parts,anchors,threshold,margin,floor,reasons,clusters=False):
    def is_ic(ref,p):
        return (p['pinCount']>=3 and not crystal(ref,p) and
                (p.get('isMcu') or p['module']=='power_regulator' or re.match(r'^(U|IC)\d',ref,re.I)))

    targets = defaultdict(list)
    for ref,p in parts.items():
        if (p.get('isMcu') or p['module']=='power_regulator' and p['pinCount']>=3
                or clusters and is_ic(ref,p) and p['pinCount']>=4):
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
        if clusters:
            if not is_ic(ref,p):
                continue
        elif not (p.get('isMcu') or re.fullmatch(r'U[0-9]+',ref,re.I)):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        for pin,net in p['pinNets'].items():
            if net and not _supply(net) and counts[pin]==1:
                signals[net].append((ref,pin,datum(parts,ref,pin,(*p['posMm'],p['rotation']),p.get('layer','T'))))
    for ref,p in sorted(parts.items()):
        desc = ' '.join(str(p.get(k,'')) for k in ('value','mpn','package'))
        if clusters:
            if not crystal(ref,p):
                continue
        elif not (re.fullmatch(r'(Y|XTAL|X)[0-9]+',ref,re.I) or
                re.search(r'晶振|crystal|xtal|oscillator',desc,re.I)):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        for pin,net in p['pinNets'].items():
            candidates = signals.get(net,())
            if clusters and len(candidates)>1:
                candidates = [item for item in candidates if parts[item[0]].get('isMcu')]
            if counts[pin]!=1 or len(candidates)!=1:
                continue
            if not clusters and re.fullmatch(r'X[0-9]+',ref,re.I) and not re.search(
                    r'OSC|XTAL|晶振|crystal|[KM]Hz',net+' '+desc,re.I):
                continue
            ic,ipin,point = candidates[0]
            if ic==ref:
                continue
            d = dist(point,datum(parts,ref,pin,(*p['posMm'],p['rotation']),p.get('layer','T')))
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
            if net and not _supply(net) and counts[pin]==1:
                ports[net].append((r,pin,datum(parts,r,pin,(*p['posMm'],p['rotation']),p.get('layer','T'))))
    for r,p in sorted(parts.items()):
        if r in anchors or p['module']!='usb_interface':
            continue
        if not (p['pinCount']==2 or re.match('^D[0-9]',r,re.I) or
                re.search('ESD|TVS|USBLC|SRV05',str(p.get('mpn')),re.I)):
            continue
        counts = Counter(pad['pin'] for pad in p['geometry']['pads'])
        pairs = [(dist(datum(parts,r,pin,(*p['posMm'],p['rotation']),p.get('layer','T')),xy),u,k,pin,net)
                 for pin,net in p['pinNets'].items() if counts[pin]==1 for u,k,xy in ports[net]]
        if pairs:
            d,u,k,pin,net = min(pairs)
            rules.append(dict(ref=r,pin=pin,target=u,targetPin=k,metric='euclidean',
                              maxDistanceMm=round(max(floor,d+margin),2)))
            reasons[f'{r}.{pin}'] = dict(sourceDistanceMm=round(d,7),net=net,kind='usb')
    if clusters:
        return cluster_rules(parts,anchors,signals,rules,reasons,threshold,margin,floor)
    # Include oscillator loads and feedback networks even outside cluster mode.
    local = {net: peers for net, peers in signals.items()
             if re.search(r'OSC|XTAL|FEEDBACK|(?:^|_)FB\d*(?:_|$)', net, re.I)}
    if local:
        # Keep all existing pin-specific rules, including USB and crystal pairs.
        protected = set(anchors).union(rule['ref'] for rule in rules)
        extra = {}
        rules.extend(cluster_rules(parts,protected,local,[],extra,threshold,margin,floor))
        reasons.update(extra)
    return rules


def infer_constraints(path,*,shrink=None,edge=0.2,edge_threshold=1.5,center_tol=1.5,
                      proximity_threshold=8.0,proximity_margin=1.0,proximity_floor=3.5,
                      clusters=False,replacements=None):
    check_distance(edge,'edge')
    check_distance(edge_threshold,'edge_threshold')
    check_distance(center_tol,'center_tol')
    check_distance(proximity_threshold,'proximity_threshold')
    check_distance(proximity_margin,'proximity_margin')
    check_distance(proximity_floor,'proximity_floor')
    if shrink is not None and (not isinstance(shrink,dict) or not isinstance(shrink.get('keptRefs'),list)):
        raise ValueError('裁剪计划缺少 keptRefs 数组')
    path = board_source(path,shrink.get('boardUuid') if shrink else None)
    board,parts,source_id,uid = project_geometry(path,shrink['keptRefs'] if shrink else None,replacements)
    if clusters:
        edge_threshold = max(edge_threshold,6.)
        proximity_floor = max(proximity_floor,4.)
    if shrink and shrink.get('sourceId')!=source_id:
        raise ValueError('裁剪计划来源不匹配，请用当前工程重新执行 prune')
    if shrink and shrink.get('originalBoardMm')!=board:
        raise ValueError('裁剪计划与源板尺寸不符')
    w,h = board['width'],board['height']
    reasons = dict(overhang={},anchors={},proximity={})
    warnings,anchors = collect_geometry_warnings(parts),{}
    for ref,p in sorted(parts.items()):
        x,y = p['posMm']
        a = p['rotation']
        g = p['geometry']
        l,t,r,b = transform(g['box'],x,y,a,p.get('layer','T'))
        edges = l,w-r,t,h-b
        l,t,r,b = transform(g['padBox'],x,y,a,p.get('layer','T'))
        pad = min(l,w-r,t,h-b)
        gap = min(edges)
        if gap<edge-EPS and pad>=-0.05:
            reasons['overhang'][ref] = dict(boxClearanceMm=round(gap,7),padClearanceMm=round(pad,7))
            if pad<edge-EPS:
                warnings.append(f'{ref} 源板焊盘距板边 {pad:.5g} mm 小于 edge {edge} mm')
        elif clusters:
            port = p['pinCount']>=2 and re.match(r'^(CN|J|P|H|SW|BTN|ANT|SMA|UFL)',ref,re.I)
            if (re.match(r'^(R|C|L|FB|D|Q|RN)\d',ref,re.I) or crystal(ref,p)
                    or not port and p['module'] not in ('usb_interface','headers_connectors','buttons')):
                continue
            if gap>edge_threshold+EPS and not (port and re.match(r'^(CN|J|H|SW)',ref,re.I)
                                               or p['module']=='headers_connectors'):
                continue
            # fit uses origin distances and needs one coordinate on each axis.
            i = edges.index(gap)
            key = ('left','right','top','bottom')[i]
            offset = (x,w-x,y,h-y)[i]-gap
            other = 'centerY' if i<2 else 'centerX'
            anchors[ref] = {key:round(offset+max(edge,.5),7),other:'source','angle':a%360}
            reasons['anchors'][ref] = dict(module=p['module'],axes=[key,other],angle=a%360)
            continue
        elif (p['module'] not in ('usb_interface','headers_connectors','buttons')
              or re.fullmatch(r'(?:R|C|L|FB|D|Q|RN)\d+',ref,re.I) or gap>edge_threshold+EPS):
            continue
        kx = axis(x,w,*edges[:2],('left','right','centerX'),edge_threshold,center_tol)
        ky = axis(y,h,*edges[2:],('top','bottom','centerY'),edge_threshold,center_tol)
        anchors[ref] = {kx:'source',ky:'source','angle':a%360}
        reasons['anchors'][ref] = dict(module=p['module'],axes=[kx,ky],angle=a%360)
    rules = nearby(parts,anchors,proximity_threshold,proximity_margin,proximity_floor,reasons['proximity'],clusters)
    for rule in rules:
        ref, target = rule['ref'], rule['target']
        if (parts[ref]['layer'] == parts[target]['layer']
                and not _is_pure_decoupling(ref, parts[ref])):
            rule['sameSide'] = True
    c = dict(edge=edge)
    if any(p.get('layer') == 'B' for p in parts.values()):
        c['doubleSided'] = True
        c['sides'] = {r:p.get('layer','T') for r,p in parts.items()
                      if r in anchors or side_entry_vector(r,p) is not None}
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
    if 'sides' in inferred and isinstance(override.get('sides',{}),dict):
        merged['sides'] = {**inferred['sides'], **override.get('sides',{})}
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
    parser.add_argument('--clusters',action='store_true',help='扩展板边接口及芯片周边阻容、电感、晶振约束')
    parser.add_argument('--replacements',type=Path,help='替换器件清单 JSON')
    parser.add_argument('--plan',type=Path,help='裁剪计划 JSON')
    for name in ('edge',*OPTIONS.values()):
        parser.add_argument('--'+name.replace('_','-'),type=float,default=argparse.SUPPRESS)
    parser.add_argument('--out',type=Path,help='将 fit 约束写入新文件')
    parser.add_argument('--full',action='store_true',help='将完整推导报告写入 --out')
    args = parser.parse_args(argv)
    try:
        shrink = json.loads(args.plan.read_text('utf-8-sig')) if args.plan else None
        opts = {k:v for k,v in vars(args).items() if k in ('edge',*OPTIONS.values())}
        result = infer_constraints(board_source(args.source,args.board),shrink=shrink,clusters=args.clusters,
                                   replacements=args.replacements,**opts)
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
