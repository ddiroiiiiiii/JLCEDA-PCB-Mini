"""Resolve trace geometry from project rules. Native lengths are in mil."""
from collections import defaultdict
from math import dist, hypot, isfinite
from itertools import combinations
import re
from statistics import median
from shapely.affinity import rotate as _rotate, translate as _translate
from shapely.geometry import LineString, Point, box as _box
from src.project.geometry import finite
from src.project.inspect import power, MM


def positive(x,name):
    if finite(x,name)<=0:
        raise ValueError(f'{name} 必须为正数')
    return x


def defaults(rows):
    result = {}
    for h,v in rows:
        if h['type']!='RULE' or v.get('ruleState')!='DEFAULT':
            continue
        ctx = v.get('ruleContext',{})
        if ctx.get('unit') not in ('mil','mm'):
            continue
        # EasyEDA Pro always stores RULE geometry values internally in mil;
        # ruleContext.unit is only the editor's UI display unit.
        scale = 1
        for section,key,name in [('track','stroDef','track'),('stroWidth','stroDef','pair'),
                                 ('spacing','spacDef','spacing')]:
            rule = ctx.get(section,{})
            if rule.get('isOpen') and rule.get('content'):
                values = [item[key]*scale for item in rule['content'] if key in item]
                if values:
                    result[name] = positive(max(values),name)
        for section,key,name in [('track','stroMin','trackMin'),('spacing','spacMin','spacingMin')]:
            rule = ctx.get(section,{})
            if rule.get('isOpen'):
                for item in rule.get('content') or ():
                    x = item.get(key)
                    if type(x) in (int,float) and isfinite(x) and x>0:
                        result[name] = min(result.get(name,x),x)
        if 'differPairLenTolerMax' in ctx:
            result['skew'] = finite(ctx['differPairLenTolerMax'],'差分容差')*scale
    return result


def usb_peer(net):
    if re.search(r'(?:USB.*|^)D[+P]$',net,re.I):
        return net[:-1]+{'+':'-','P':'M','p':'m'}[net[-1]]
    return None


def min_pad_pitch(parts):
    pitches = {}
    for ref,part in parts.items():
        pads = part['geometry']['pads']
        if len(pads)>=3:
            pitch = min((dist(a['center'],b['center']) for a,b in combinations(pads,2)
                         if a['pin']!=b['pin']),default=None)
            if pitch is not None:
                pitches[ref] = pitch
    return pitches


def resolve(rows,nets,typical,policy,*,adaptive_width=False,parts=None,layer_count=None):
    if not isinstance(policy,dict) or policy.keys()-{'widths','pairs'}:
        raise ValueError('布线策略仅支持 widths 和 pairs')
    overrides = policy.get('widths',{})
    if not isinstance(overrides,dict) or overrides.keys()-nets:
        raise ValueError('widths 中的网络必须存在于 PCB')
    rules = defaults(rows)
    sig = [w for n,w in typical.items() if not power(n)]
    evidence = {}
    for net in sorted(nets):
        if 'track' in rules:
            width,why = rules['track'],'源工程默认 TRACK 线宽'
            if power(net) and typical.get(net,0)>width:
                width,why = typical[net],'源板该电源网络较宽，继承其中位线宽'
        elif net in typical:
            width,why = typical[net],'源板同网络中位线宽'
        elif sig and not power(net):
            width,why = median(sig),'源板信号网络中位线宽'
        else:
            width,why = (16 if power(net) else 8),'缺少工程规则，兼容旧版试布值，需确认'
        evidence[net] = dict(widthMil=width,reason=why)
    pairs = policy.get('pairs',[])
    if not isinstance(pairs,list):
        raise ValueError('pairs 必须为数组')
    pairs = list(pairs)
    used = set()
    for p in pairs:
        if not isinstance(p,dict) or p.keys()-{'positive','negative','gapMil','maxSkewMil','toleranceMil','minParallelRatio','reason'}:
            raise ValueError('差分规则字段无效')
        for key in ('positive','negative'):
            n = p.get(key)
            if not isinstance(n,str) or n not in nets or n in used:
                raise ValueError('差分网络缺失或重复')
            used.add(n)
        if not isinstance(p.get('reason'),str) or not p['reason'].strip():
            raise ValueError('自定义差分规则必须记录 reason')
    for n in sorted(nets-used):
        peer = usb_peer(n)
        if peer is None and n.upper().endswith('_P'):
            peer = n[:-1]+('n' if n.endswith('p') else 'N')
        if peer in nets-used:
            pairs.append(dict(positive=n,negative=peer,reason='根据网络命名和源工程差分规则识别'))
            used.update((n,peer))
    for n in used:
        if 'pair' in rules and rules['pair']>=evidence[n]['widthMil']:
            evidence[n] = dict(widthMil=rules['pair'],reason='源工程差分默认线宽')
    if adaptive_width:
        floor = max(rules.get('trackMin') or 5.0,4.0)
        target = max(floor,6.0)
        fine = {net for ref,pitch in min_pad_pitch(parts or {}).items() if pitch<=.65+1e-9
                for net in parts[ref].get('pinNets',{}).values() or parts[ref].get('nets',()) if net}
        # Keep the two members of a differential pair at the same fanout width.
        for pair in pairs:
            members = {pair['positive'],pair['negative']}
            if members & fine:
                fine.update(members)
        for net,data in evidence.items():
            causes = []
            if net in fine:
                causes.append('细间距封装扇出（间距≤0.65 mm）')
            if layer_count is not None and layer_count>=4:
                causes.append(f'{layer_count} 层高层板')
            width = data['widthMil']
            if power(net):
                width = max(width,10.0,floor)
                causes = ['电源网保留载流能力']
            elif causes and width>target:
                width = target
            elif width<floor:
                width = floor
                causes = ['满足工艺下限']
            if width!=data['widthMil']:
                data.update(widthMil=width,reason='、'.join(causes)+f'，安全下限 floor={floor:g} mil')
    for net,data in overrides.items():
        if not isinstance(data,dict) or data.keys()!={'widthMil','reason'} or not isinstance(data['reason'],str) or not data['reason'].strip():
            raise ValueError(f'{net} 需指定 widthMil 并记录 reason')
        minimum = floor if adaptive_width else evidence[net]['widthMil']
        if positive(data['widthMil'],net)<minimum-1e-6:
            if adaptive_width:
                raise ValueError(f'{net} 低于安全下限 floor={floor:g} mil')
            raise ValueError(f'{net} 低于基准线宽，请优先调整空间或布局')
        evidence[net] = dict(data)
    resolved = []
    for p in pairs:
        a,b = p['positive'],p['negative']
        if evidence[a]['widthMil']!=evidence[b]['widthMil']:
            raise ValueError(f'{a} 与 {b} 差分线宽不一致')
        entry = dict(gapMil=rules.get('spacing'),maxSkewMil=rules.get('skew'),toleranceMil=0)
        entry.update(p)
        if entry['toleranceMil'] is None:
            raise ValueError('差分间距容差不能为空')
        for k in ('gapMil','toleranceMil','maxSkewMil'):
            if entry[k] is not None and finite(entry[k],k)<0:
                raise ValueError('差分间距和容差不能为负')
        if entry['gapMil'] is not None and entry['gapMil']<=entry['toleranceMil']:
            raise ValueError('差分间距必须大于允许误差')
        if 'minParallelRatio' in entry and entry['minParallelRatio'] is not None:
            ratio = finite(entry['minParallelRatio'],'minParallelRatio')
            if not 0 < ratio <= 1:
                raise ValueError('minParallelRatio 必须在 (0, 1] 范围内')
        resolved.append(entry)
    return evidence,resolved,rules


def parallel_gaps(layer,line,width,others,rule):
    """Union projections of parallel partner segments and return uncovered spans in mil."""
    if not line.length:
        return [(0,0)]
    (x,y),(s,t) = line.coords
    dx,dy = (s-x)/line.length,(t-y)/line.length
    spans = []
    for z,other,w in others:
        if z!=layer or not other.length:
            continue
        (i,j),(p,q) = other.coords
        if abs(dx*(q-j)-dy*(p-i))>1e-5*other.length:
            continue
        gap = other.distance(line)-(width+w)/2
        if abs(gap-rule['gapMil'])>rule['toleranceMil']+.001:
            continue
        start,end = sorted((a-x)*dx+(b-y)*dy for a,b in other.coords)
        if end>0 and start<line.length:
            spans.append((max(0,start),min(line.length,end)))
    cursor = 0
    missing = []
    for start,end in sorted(spans):
        if start>cursor+.001:
            missing.append((cursor,start))
        cursor = max(cursor,end)
    if not spans or cursor<line.length-.001:
        missing.append((cursor,line.length))
    return missing


def parallel_lengths(tracks,partners,gap):
    """Diagnostic only. Measure projected overlap at one edge gap, per layer."""
    layers = defaultdict(lambda: [0.,0.])
    rule = dict(gapMil=gap,toleranceMil=0)
    for z,line,width in tracks:
        missing = parallel_gaps(z,line,width,partners,rule)
        layers[z][0] += line.length
        layers[z][1] += max(0,line.length-sum(end-start for start,end in missing))
    return [dict(layerId=z,totalMil=round(total,5),parallelMil=round(length,5))
            for z,(total,length) in sorted(layers.items())]


def _pad_geom(pad):
    if pad.get('_polygon') is not None:
        return pad['_polygon']
    x, y = float(pad['x']), float(pad['y'])
    w = float(pad.get('width') or pad.get('diameter') or 10.0)
    h = float(pad.get('height') or pad.get('diameter') or w)
    shape = str(pad.get('shape') or 'RECT').upper()
    if shape in ('ELLIPSE', 'ROUND', 'CIRCLE') and abs(w - h) <= 1e-6:
        return Point(x, y).buffer(w / 2.0)
    g = _box(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0)
    angle = float(pad.get('angle') or pad.get('rot') or 0.0)
    if angle % 360:
        g = _rotate(g, angle, origin=(0.0, 0.0))
    return _translate(g, xoff=x, yoff=y)


def _prepare_pad_index(pads):
    by_layer = defaultdict(list)
    for pad in pads or ():
        if pad.get('x') is None or pad.get('y') is None:
            continue
        geom = _pad_geom(pad)
        net = str(pad.get('net') or pad.get('netName') or '')
        layer = int(pad.get('layerId') or pad.get('layer') or 1)
        entry = (net, geom, geom.bounds)
        by_layer[layer].append(entry)
    return by_layer


def _is_fine_pitch_fanout_blocked(seg_line, net, layer, width, target, pad_index, clearance_mil):
    """Return True iff a short (<=90 mil) pad-connected segment cannot widen by +1 mil without
    violating clearance against an adjacent foreign-net pad."""
    if not pad_index or seg_line.length > 90.0:
        return False
    p_start = Point(seg_line.coords[0])
    p_end = Point(seg_line.coords[-1])
    minx, miny, maxx, maxy = seg_line.bounds
    test_half = min(float(target), float(width) + 1.0) / 2.0
    pad_reach = test_half + clearance_mil + 2.0

    same_connected = False
    foreign_blocked = False
    for check_layer in ({layer, 12} if layer != 12 else {12}):
        for pnet, geom, (bx0, by0, bx1, by1) in pad_index.get(check_layer, ()):
            if pnet == net:
                if not same_connected and (
                    bx0 - 18.0 <= maxx and bx1 + 18.0 >= minx and by0 - 18.0 <= maxy and by1 + 18.0 >= miny
                ):
                    if p_start.distance(geom) <= 18.0 or p_end.distance(geom) <= 18.0:
                        same_connected = True
            else:
                if not foreign_blocked and (
                    bx0 - pad_reach <= maxx and bx1 + pad_reach >= minx
                    and by0 - pad_reach <= maxy and by1 + pad_reach >= miny
                ):
                    if seg_line.distance(geom) - test_half < clearance_mil + 0.25:
                        foreign_blocked = True
            if same_connected and foreign_blocked:
                return True
    return False


def audit(lines,profile,routing_rules=None,*,pads=None,clearance_mil=None):
    clearance = (routing_rules or {}).get('clearance')
    minimum = None if clearance is None else finite(clearance,'布线净距')/MM
    eff_clearance = (float(clearance_mil) if clearance_mil is not None
                     else (minimum if minimum is not None
                           else float((profile.get('defaultsMil') or {}).get('spacing') or 6.0)))
    pad_index = _prepare_pad_index(pads) if pads else None
    groups = defaultdict(list)
    bad = []
    neck_down = []
    adaptive = profile.get('adaptiveWidth')
    floor = max(profile.get('trackMinMil') or 5.0,4.0) if adaptive else None
    for i,v in enumerate(lines):
        n = v.get('netName') or v.get('net')
        layer = int(v.get('layerId',0))
        if layer not in (1,2,*range(15,47)) or not n:
            continue
        width = v.get('width')
        target = profile['widthBasis'].get(n,{}).get('widthMil')
        if target is None or width is None or abs(finite(width,n)-target)>.001:
            segment = dict(index=i,net=n,widthMil=width,targetMil=target)
            if (adaptive and target is not None and width is not None
                    and floor-.001 <= width < target-.001
                    and all(v.get(k) is not None for k in ('startX','startY','endX','endY'))):
                length = hypot(v['endX']-v['startX'],v['endY']-v['startY'])
                if length <= 48:
                    neck_down.append(dict(segment,lengthMil=length))
                elif pad_index and _is_fine_pitch_fanout_blocked(
                        LineString([(v['startX'],v['startY']),(v['endX'],v['endY'])]),
                        n,layer,width,target,pad_index,eff_clearance):
                    neck_down.append(dict(segment,lengthMil=length,
                                          reason='fine_pitch_pad_fanout_clearance_limit'))
                else:
                    bad.append(segment)
            else:
                bad.append(segment)
        groups[n].append(dict(v,layerId=layer))
    pairs = []
    for rule in profile['pairs']:
        a,b = rule['positive'],rule['negative']
        def tracks(net):
            return [(v['layerId'],LineString([(v['startX'],v['startY']),(v['endX'],v['endY'])]),
                     v.get('width') or 0) for v in groups[net]]
        left,right = tracks(a),tracks(b)
        gaps = [g.distance(f)-(w+u)/2 for z,g,w in left for k,f,u in right if k==z]
        skew = abs(sum(g.length for _,g,_ in left)-sum(g.length for _,g,_ in right))
        issue = []
        if (minimum is not None and rule['gapMil'] is not None
                and rule['gapMil']+rule['toleranceMil']<minimum-1e-9):
            issue.append('差分目标间距加容差仍低于布线净距下限')
        if minimum is not None and gaps and min(gaps)<minimum-1e-4:
            issue.append('差分实际边间距低于布线净距下限')
        if not left or not right:
            issue.append('缺少差分走线')
        if rule['maxSkewMil'] is None or rule['gapMil'] is None:
            issue.append('差分规则不完整')
        elif skew>rule['maxSkewMil']+.001:
            issue.append('总线长差超限')
        if left and right and (not gaps or {t[0] for t in left}!={t[0] for t in right}):
            issue.append('差分层不匹配')
        if gaps and rule['gapMil'] is not None:
            if min(gaps)<rule['gapMil']-rule['toleranceMil']-.001:
                issue.append('最小边间距不足')
        unmatched = []
        parallel_ratio = {}
        if rule['gapMil'] is not None:
            for net,first,second in ((a,left,right),(b,right,left)):
                net_total = 0.0
                net_uncovered = 0.0
                for index,(z,line,w) in enumerate(first):
                    net_total += line.length
                    for start,end in parallel_gaps(z,line,w,second,rule):
                        net_uncovered += max(0.0,end-start)
                        unmatched.append(dict(net=net,layerId=z,segment=index,
                                              startMil=round(start,5),endMil=round(end,5)))
                parallel_ratio[net] = round(max(0.0,net_total-net_uncovered)/net_total,5) if net_total else 0.0
            min_ratio = rule.get('minParallelRatio')
            if min_ratio is not None:
                if any(r < min_ratio - 1e-6 for r in parallel_ratio.values()):
                    issue.append('差分等距平行占比不足')
            elif unmatched:
                issue.append('存在未确认等距平行的线段')
        diagnostic = {}
        if minimum is not None:
            diagnostic = {a:parallel_lengths(left,right,minimum),
                          b:parallel_lengths(right,left,minimum)}
        pairs.append(dict(nets=[a,b],parallelAtClearance=diagnostic,parallelRatio=parallel_ratio,
                          minParallelRatio=rule.get('minParallelRatio'),skewMil=round(skew,5),
                          minGapMil=round(min(gaps),5) if gaps else None,
                          routingClearanceMil=None if minimum is None else round(minimum,6),
                          targetGapMil=rule['gapMil'],toleranceMil=rule['toleranceMil'],
                          unmatchedSpans=unmatched,issues=sorted(set(issue))))
    return dict(neckDownCount=len(neck_down),**({'neckDownSegments':neck_down} if neck_down else {}),
                widthViolations=bad,checkedSegments=sum(map(len,groups.values())),pairChecks=pairs,
                passed=bool(groups) and not bad and not any(p['issues'] for p in pairs))
