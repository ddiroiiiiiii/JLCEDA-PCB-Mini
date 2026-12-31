"""Resolve trace geometry from project rules. Native lengths are in mil."""
from collections import defaultdict
import re
from statistics import median
from shapely.geometry import LineString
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
        if 'differPairLenTolerMax' in ctx:
            result['skew'] = finite(ctx['differPairLenTolerMax'],'差分容差')*scale
    return result


def usb_peer(net):
    if re.search(r'(?:USB.*|^)D[+P]$',net,re.I):
        return net[:-1]+{'+':'-','P':'M','p':'m'}[net[-1]]
    return None


def resolve(rows,nets,typical,policy):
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
    for net,data in overrides.items():
        if not isinstance(data,dict) or data.keys()!={'widthMil','reason'} or not isinstance(data['reason'],str) or not data['reason'].strip():
            raise ValueError(f'{net} 需指定 widthMil 并记录 reason')
        if positive(data['widthMil'],net)<evidence[net]['widthMil']-1e-6:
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


def audit(lines,profile,routing_rules=None):
    clearance = (routing_rules or {}).get('clearance')
    minimum = None if clearance is None else finite(clearance,'布线净距')/MM
    groups = defaultdict(list)
    bad = []
    for i,v in enumerate(lines):
        n = v.get('netName') or v.get('net')
        layer = int(v.get('layerId',0))
        if layer not in (1,2,*range(15,47)) or not n:
            continue
        width = v.get('width')
        target = profile['widthBasis'].get(n,{}).get('widthMil')
        if target is None or width is None or abs(finite(width,n)-target)>.001:
            bad.append(dict(index=i,net=n,widthMil=width,targetMil=target))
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
    return dict(widthViolations=bad,checkedSegments=sum(map(len,groups.values())),pairChecks=pairs,
                passed=bool(groups) and not bad and not any(p['issues'] for p in pairs))
