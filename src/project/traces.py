"""Read-only top copper planning. All coordinates and rules are in mm."""
import argparse
from collections import defaultdict
from copy import deepcopy
from heapq import heappop, heappush
import json
import math
import re
from pathlib import Path
from zipfile import BadZipFile

from shapely import STRtree
from shapely.geometry import LineString, Point, box
from src.project.layers import LAYER_NAMES, dual_route, pin_key, pin_layers, runs
from src.project.outline import region, blocked_cells

from src.project.fit import constraints, validate, vector
from src.project.geometry import SLOT_TRACK, SLOT_RING, SLOT_DRILL, placed_slots, finite, replacement_info, project_geometry, placement_sides, place_point, transform
from src.project.inspect import board_source, fingerprint, power

EPS = 1e-7


def inputs(path, layout, index, geometry=None,replacements=None):
    refs = layout['keptRefs']
    if not isinstance(refs,list) or len(set(refs))!=len(refs):
        raise ValueError('布局器件清单无效')
    board,parts,source,uid = geometry or project_geometry(board_source(path,layout.get('boardUuid')),refs,replacements)
    if layout.get('boardUuid',uid)!=uid:
        raise ValueError('布局与目标 PCB 不一致')
    if layout.get('sourceId')!=source:
        raise ValueError('布局与源工程不匹配，请重新运行 fit')
    c = constraints(layout['constraints'],parts,[board['width'],board['height']],board)
    if type(index)!=int or not 0<=index<len(layout['candidates']):
        raise ValueError('布局候选序号无效')
    candidate = layout['candidates'][index]
    poses = candidate['poses']
    sides = placement_sides(parts,candidate.get('sides'))
    if set(poses)!=set(parts) or tuple(layout['sizeMm'])!=c['size']:
        raise ValueError('布局位号或尺寸不一致')
    issues,_ = validate(parts,c,poses,sides)
    if issues:
        raise ValueError(f'候选未通过几何复验 {issues[0]}')
    pads = []
    for r in sorted(parts):
        p = parts[r]
        pose = poses[r]
        nets = p['pinNets']
        shapes = p['geometry']['pads']
        if not shapes:
            if nets:
                raise ValueError(f'{r} 缺少焊盘或网络')
            continue
        if set(nets)-{pad['pin'] for pad in shapes}:
            raise ValueError(f'{r} 缺少焊盘或网络')
        if not nets and not p.get('nonElectrical'):
            if sum(1 for pad in shapes if pad.get('plated') or pad.get('layer') in (1,2)) >= 2:
                raise ValueError(f'{r} 缺少焊盘或网络')
        for pad in shapes:
            if pad['layer'] not in (1,2,12):
                raise ValueError(f'{r} 不支持的焊盘层')
            side = sides[r]
            xy = tuple(round(v,7) for v in place_point(pad['center'],*pose,side))
            both = pad['layer']==12 or pad['drill']>0
            layer = 3-pad['layer'] if side=='B' and pad['layer']!=12 else pad['layer']
            pads.append(dict(ref=r,pin=pad['pin'],net=nets.get(pad['pin']) or '',
                             drill=pad['drill'],both=both,layer=layer,
                             copperLayer='TB' if both else 'B' if layer==2 else 'T',
                             through=pad['layer']==12 and pad['plated'] and pad['drill']>0,
                             xy=xy,rect=transform(pad['box'],*pose,side=side)))
    info = replacement_info(parts)
    if any(layout.get(k) != info.get(k) for k in ('replacedRefs','replacementsId')):
        raise ValueError('替换清单与布局不一致，请核对 --replacements')
    key = [source,c,poses]
    if info:
        key.append(info)
    if 'B' in sides.values():
        key.append(sides)
    identity = fingerprint(key)
    c['slots'] = [slot for ref,p in parts.items() for slot in placed_slots(p['geometry'],poses[ref],sides[ref])]
    return c,pads,identity


def net_priority_tier(net):
    if re.search(r'USB|^D[PM+-]$|XTAL|OSC|CLK|SWD|JTAG|N?RST|RESET|^EN$|BOOT\d*',net,re.I):
        return 0
    if power(net):
        return 1
    if re.search(r'UART|TX|RX|I2C|SCL|SDA|SPI|MOSI|MISO|SCK|NSS|CAN|PWM|ADC',net,re.I):
        return 2
    return 3


def rules(raw,size):
    defaults = dict(width=.15,clearance=.15,grid=.1,edge=.2)
    if not isinstance(raw,dict) or type(raw.get('layers',1))!=int or raw.get('layers',1) not in LAYER_NAMES:
        raise ValueError('layers 必须为 1、2、4 或 6')
    raw = dict(raw)
    widths = raw.pop('widths',{})
    if not isinstance(widths,dict) or any(not isinstance(n,str) or not n or finite(v,'widths')<=0
                                         for n,v in widths.items()):
        raise ValueError('widths 应为网络到正线宽 mm 的映射')
    flags = dict(miter=raw.pop('miter',True),forbidRightAngles=raw.pop('forbidRightAngles',False))
    for name,value in flags.items():
        if type(value)!=bool:
            raise ValueError(f'{name} 必须为布尔值')
    priority = raw.pop('priority',[])
    if not isinstance(priority,list) or any(not isinstance(n,str) or not n.strip() for n in priority) or len(set(priority))!=len(priority):
        raise ValueError('priority 需要不重复的网络名数组')
    limits = raw.pop('limits',{})
    if not isinstance(limits,dict):
        raise ValueError('limits 需要网络名到限制的映射')
    for net,limit in limits.items():
        if not isinstance(net,str) or not net or not isinstance(limit,dict) or not limit or limit.keys()-{'maxLengthMm','maxVias'}:
            raise ValueError('limits 仅允许 maxLengthMm 和 maxVias')
        if 'maxLengthMm' in limit and finite(limit['maxLengthMm'],net)<=0:
            raise ValueError(f'{net} maxLengthMm 必须为正')
        if 'maxVias' in limit and (type(limit['maxVias'])!=int or limit['maxVias']<0):
            raise ValueError(f'{net} maxVias 必须为非负整数')
    defaults['layers'] = raw.get('layers',1)
    if defaults['layers']>1:
        defaults.update(viaDiameter=.6,viaDrill=.3,viaPenalty=3)
    if raw.keys()-defaults.keys():
        raise ValueError(f'未知布线规则 {sorted(raw.keys()-defaults.keys())}')
    config = {**defaults,**raw}
    for name,value in config.items():
        if finite(value,name)<=0:
            raise ValueError(f'{name} 必须为正')
    if config['layers']>1 and config['viaDrill']>=config['viaDiameter']:
        raise ValueError('过孔钻径必须小于外径')
    if math.prod(math.ceil(v/config['grid'])+1 for v in size)>500000:
        raise ValueError('搜索超过 500000 网格点，请增大 grid')
    if widths:
        config['widths'] = widths
    config.update(priority=priority,limits=limits,**flags)
    return config


def check_policy(r,order):
    missing = (set(r['priority'])|r['limits'].keys())-set(order)
    if missing:
        raise ValueError(f'关键网络或受限网络未纳入试布 {sorted(missing)}')


def simplify(points):
    result = []
    for p in points:
        if result and p==result[-1]:
            continue
        if len(result)>1:
            a,b = result[-2:]
            if a[0]==b[0]==p[0] or a[1]==b[1]==p[1]:
                result.pop()
        result.append(p)
    return result


def search(start,end,blocked,limits,step):
    def cell(pt):
        return tuple(round(v/step) for v in pt)
    def legal(pt):
        x,y = pt
        lo,nx,ny = limits
        return lo<=x<=nx and lo<=y<=ny and pt not in blocked
    src,dst = cell(start),cell(end)
    if not legal(src) or not legal(dst):
        return None
    queue = [(0,0,src)]
    dist = {src:0}
    prev = {src:None}
    while queue:
        _,neg_cost,cur = heappop(queue)
        if -neg_cost!=dist[cur]:
            continue
        if cur==dst:
            pts = []
            while cur is not None:
                pts.append(tuple(round(v*step,7) for v in cur))
                cur = prev[cur]
            pts.reverse()
            return simplify([start,(pts[0][0],start[1]),*pts,(pts[-1][0],end[1]),end])
        x,y = cur
        for nxt in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
            cost = dist[cur]+1
            if legal(nxt) and cost<dist.get(nxt,math.inf):
                prev[nxt],dist[nxt] = cur,cost
                h = abs(nxt[0]-dst[0])+abs(nxt[1]-dst[1])
                heappush(queue,(cost+h,-cost,nxt))
    return None


def net_points(pads):
    nets = defaultdict(list)
    for pad in pads:
        if pad['net']:
            nets[pad['net']].append(pad['xy'])
    return {k:v for k,v in nets.items() if len(v)>1}


def trace_width(r,net):
    return r.get('widths',{}).get(net,r['width'])


def obstacles(c,pads,prior,net,r):
    radius = trace_width(r,net)/2
    for pad in pads:
        if pad['net']!=net and (pad.get('both') or pad.get('copperLayer','T')=='T'):
            yield pad['rect'],r['clearance']+radius
    for shape,margin in c.get('slots',()):
        yield shape.bounds,margin+SLOT_TRACK+radius
    for rect in c['keepouts']:
        yield rect,r['clearance']+radius
    for trace in prior:
        if trace['net']!=net:
            for (x,y),(u,v) in zip(trace['points'],trace['points'][1:]):
                yield (min(x,u),min(y,v),max(x,u),max(y,v)),r['clearance']+radius+trace_width(r,trace['net'])/2


def right_angle(a,b,c):
    dot = (b[0]-a[0])*(c[0]-b[0])+(b[1]-a[1])*(c[1]-b[1])
    return abs(dot)<=EPS*math.dist(a,b)*math.dist(b,c)


def bend_count(paths):
    def turn(a,b,c):
        u,v = b[0]-a[0],b[1]-a[1]
        x,y = c[0]-b[0],c[1]-b[1]
        return u*x+v*y<=0 or abs(u*y-v*x)>EPS*math.hypot(u,v)*math.hypot(x,y)
    return sum(turn(a,b,c) for path in paths for run in runs(path)
               for pts in [run['points']] for a,b,c in zip(pts,pts[1:],pts[2:]))


def shortcuts(a,b):
    """Both shortest axis/diagonal paths, straight first when aligned."""
    dx,dy = b[0]-a[0],b[1]-a[1]
    step = min(abs(dx),abs(dy))
    if step==0 or abs(abs(dx)-abs(dy))<=EPS:
        yield [a,b]
        return
    x,y = math.copysign(step,dx),math.copysign(step,dy)
    for mid in ((b[0]-x,b[1]-y),(a[0]+x,a[1]+y)):
        yield [a,[round(t,9) for t in mid],b]


def straighten_run(pts,branches,tree,obstacles,margin,outline):
    # Work from the start of the run. Pin branch contacts, even mid-segment.
    i = 0
    while i+2<len(pts):
        for j in range(min(len(pts)-1,i+48),i+1,-1):
            old = LineString(pts[i:j+1])
            for candidate in shortcuts(pts[i],pts[j]):
                if len(candidate)>=j-i+1:
                    continue
                local = pts[max(0,i-1):i]+candidate+pts[j+1:j+2]
                if any((b[0]-a[0])*(c[0]-b[0])+(b[1]-a[1])*(c[1]-b[1])<=.7*math.dist(a,b)*math.dist(b,c)
                       for a,b,c in zip(local,local[1:],local[2:])):
                    continue
                line = LineString(candidate)
                if line.length>old.length+EPS or not outline.covers(line):
                    continue
                l,t,r,b = line.bounds
                nearby = tree.query(box(l-margin,t-margin,r+margin,b+margin))
                if any(line.distance(obstacles[k][0])<obstacles[k][1]-EPS for k in nearby):
                    continue
                if any(not line.intersection(g).equals(old.intersection(g)) for g in branches):
                    continue
                trial = pts[:i]+candidate+pts[j+1:]
                if not LineString(trial).is_simple:
                    continue
                pts[:] = trial
                break
            else:
                continue
            break
        i += 1


def reduce_bends(data,report,profile):
    c,pads,_ = data
    locked = set(report.get('retainedNets',[]))
    for pair in profile['pairs']:
        locked.update((pair['positive'],pair['negative']))
    paths = deepcopy(report['traces'])
    r = rules(report['rules'],c['size'])
    returns = report.get('returnVias',[])
    before = bend_count(paths)
    miter_traces(c,pads,r,paths,locked,straighten=True,returns=returns)
    after = bend_count(paths)
    if after>=before:
        return
    audit = verify(c,pads,r,paths,report['nets'],returns)
    prior = report['audit']
    if (audit['violations'] or audit['unrouted']!=prior['unrouted']
            or audit['missingLinks']>prior['missingLinks'] or audit['lengthMm']>prior['lengthMm']
            or audit['freeRightAngles']>prior['freeRightAngles'] or audit['vias']!=prior['vias']):
        return
    if returns:
        audit['referencePlaneVerified'] = False
    report.update(traces=paths,audit=audit,bendReduction=dict(before=before,after=after,
                  savedMm=round(prior['lengthMm']-audit['lengthMm'],5)))


def straighten_traces(path,layout,source,replacements=None):
    report = deepcopy(source)
    report.pop('bendReduction',None)
    report['audit'] = audit_traces(path,layout,report,replacements=replacements)
    data = inputs(path,layout,report['candidate'],replacements=replacements)
    _,profile,_ = project_rules(path,layout,dict(wirePolicy=report.get('wirePolicy')))
    reduce_bends(data,report,profile)
    check_wires(report,profile,data[0]['size'])
    return report


def miter_traces(c,pads,r,paths,locked=(),straighten=False,returns=()):
    """Trim grid corners in place, preserving all branch anchors and vias."""
    gap = r['clearance']
    w,h = c['size']
    fixed = [(p['net'],box(*p['rect']),None if p.get('both') else p.get('copperLayer','T'),gap) for p in pads]
    fixed.extend((None,box(*q),None,gap) for q in c['keepouts'])
    fixed.extend((None,g,None,m+SLOT_TRACK) for g,m in c.get('slots',()))
    fixed.extend((None,Point(v['xy']),None,gap+r['viaDiameter']/2) for v in returns)
    legs = [(path['net'],leg) for path in paths for leg in runs(path)]
    lines = [LineString(leg['points']) for _,leg in legs]
    for path in paths:
        for leg in runs(path)[1:]:
            fixed.append((path['net'],Point(leg['points'][0]),None,gap+r['viaDiameter']/2))
    for i,(net,leg) in enumerate(legs):
        if net in locked:
            continue
        layer = leg['layer']
        pts = leg['points']
        radius = trace_width(r,net)/2
        edge = r['edge']+radius
        outline = region(c,edge)
        obstacles = [(g,d+radius) for n,g,z,d in fixed if n!=net and z in (None,layer)]
        branches,anchors = [],[]
        for j,(other,run) in enumerate(legs):
            if i==j or layer!=run['layer']:
                continue
            if other!=net:
                obstacles.append((lines[j],gap+radius+trace_width(r,other)/2))
            else:
                branches.append(lines[j])
                anchors.append(Point(run['points'][0]))
        tree = STRtree([g for g,_ in obstacles])
        margin = max((d for _,d in obstacles),default=0)
        if straighten:
            bounds = box(edge,edge,w-edge,h-edge)
            straighten_run(pts,branches,tree,obstacles,margin,
                           bounds if outline is None else bounds.intersection(outline))
            lines[i] = LineString(pts)
            continue
        result = [pts[0]]
        for a,b,c0 in zip(pts,pts[1:],pts[2:]):
            if not right_angle(a,b,c0):
                result.append(b)
                continue
            first,second = math.dist(a,b),math.dist(b,c0)
            limit = min(.5,.4*first,.4*second)
            reach = limit+margin
            nearby = [obstacles[j] for j in tree.query(box(b[0]-reach,b[1]-reach,b[0]+reach,b[1]+reach))]
            for d in (limit,.35,.25,.15,.1,.06):
                if d>limit or d<=EPS:
                    continue
                p,q = [tuple(b[k] if v[k]==b[k] else round(b[k]+(v[k]-b[k])*d/length,9)
                             for k in (0,1)) for v,length in ((a,first),(c0,second))]
                diagonal = LineString([p,q])
                if min(p[0],q[0],w-p[0],w-q[0],p[1],q[1],h-p[1],h-q[1])<edge-EPS:
                    continue
                if outline is not None and not outline.covers(diagonal):
                    continue
                if any(diagonal.distance(g)<clearance-EPS for g,clearance in nearby):
                    continue
                # Neither cut away an existing junction nor create a new one.
                if any(g.crosses(diagonal) or g.overlaps(diagonal) for g in branches):
                    continue
                if anchors:
                    cut = LineString([p,b,q])
                    if any(cut.contains(anchor) for anchor in anchors):
                        continue
                result.extend((p,q))
                break
            else:
                result.append(b)
        result.append(pts[-1])
        pts[:] = result
        lines[i] = LineString(pts)
    return paths


def route(c,pads,r,order):
    paths = grid_route(c,pads,r,order)
    return miter_traces(c,pads,r,paths) if r.get('miter',True) else paths


def grid_route(c,pads,r,order):
    if r['layers']>1:
        return dual_route(c,pads,r,order,simplify)
    step = r['grid']
    nets = net_points(pads)
    paths = []
    cache = {}
    for net in order:
        radius = trace_width(r,net)/2
        edge = r['edge']+radius
        nx,ny = (math.floor((v-edge)/step) for v in c['size'])
        limits = math.ceil(edge/step),nx,ny
        if radius not in cache:
            cache[radius] = blocked_cells(c,r,radius)
        blocked = cache[radius].copy()
        for rect,margin in obstacles(c,pads,paths,net,r):
            blocked.block(rect,margin+step/2-EPS,step)
        pending = {p['xy'] for p in pads if p['net']==net and pin_layers(p,('T',))}
        # Snapped endpoints outside the free grid cannot be routed. Keep them
        # in the independent connectivity check, but still connect other pads.
        pending = {p for p in pending if (round(p[0]/step),round(p[1]/step)) not in blocked
                   and limits[0]<=round(p[0]/step)<=nx and limits[0]<=round(p[1]/step)<=ny}
        if len(pending)<2:
            continue
        tree = {min(pending)}
        pending -= tree
        while pending:
            choices = ((abs(x-u)+abs(y-v),(x,y),(u,v))
                       for x,y in tree for u,v in pending)
            best = min(choices,default=None)
            if not best:
                break
            _,a,b = best
            pts = search(a,b,blocked,limits,step)
            if not pts:
                # All points in tree lie in the same connected grid region.
                # A failed A* search excludes b for this entire region.
                pending.remove(b)
                continue
            paths.append(dict(net=net,points=pts))
            pending.remove(b)
            tree.add(b)
    return paths


def verify(c,pads,r,paths,order,return_vias=()):
    """Check actual continuous segments independently of grid search."""
    w,h = c['size']
    via_region = region(c,r['edge']+r.get('viaDiameter',0)/2)
    nets = net_points(pads)
    if not order or len(set(order))!=len(order) or set(order)-nets.keys():
        raise ValueError('网络选择为空、重复或没有至少两个焊盘')
    check_policy(r,order)
    affected = set()
    lengths = defaultdict(float)
    pad_shapes = [(p['net'],box(*p['rect']),None if p.get('both') else p.get('copperLayer','T')) for p in pads]
    names = LAYER_NAMES[r['layers']]
    endpoints = {(p['net'],p['xy'],names[i]):pin_key(p) for p in pads for i in pin_layers(p,names)}
    keepouts = [box(*q) for q in c['keepouts']]
    tracks,issues,vias = [],[],[]
    connected_lines = defaultdict(list)
    linked = defaultdict(lambda:defaultdict(set))
    length = angles = junctions = 0
    starts = defaultdict(set)
    for path in paths:
        first = runs(path)[0]
        if first['points']:
            starts[path['net'],first['layer']].add(vector(first['points'][0],2,'走线起点'))
    gap = r['clearance']
    vr = r.get('viaDiameter',0)/2
    for i,trace in enumerate(paths):
        net = trace['net']
        radius = trace_width(r,net)/2
        edge = r['edge']+radius
        track_region = region(c,edge)
        legs = runs(trace)
        if net not in order:
            raise ValueError(f'走线 {i} 未选择该网络')
        last = None
        for j,leg in enumerate(legs):
            layer = leg['layer']
            if layer not in LAYER_NAMES[r['layers']]:
                raise ValueError(f'走线 {i} 图层无效')
            pts = [vector(pt,2,'走线坐标') for pt in leg['points']]
            if len(pts)<2:
                raise ValueError(f'走线 {i} 需要有效正交线段')
            if j==0:
                start = pts[0]
                if (net,start,layer) not in endpoints:
                    # Attach only to an already validated path on the same net and layer.
                    point = Point(start)
                    anchor = next((pin for line,pin in connected_lines[net,layer]
                                   if line.covers(point)),None)
                    if anchor is None:
                        raise ValueError(f'走线 {i} 起止焊盘无效，或分支没有接入同层同网走线')
                    start = anchor
                else:
                    start = endpoints[net,start,layer]
            else:
                if last!=pts[0] or layer==legs[j-1]['layer']:
                    raise ValueError(f'走线 {i} 换层处断开或图层重复')
                vias.append((i,net,Point(last)))
            for a,b in zip(pts,pts[1:]):
                dx,dy = abs(b[0]-a[0]),abs(b[1]-a[1])
                if a==b or (dx and dy and abs(dx-dy)>1e-4):
                    raise ValueError(f'走线 {i} 需要有效正交或 45° 线段')
            corners = [b for a,b,d in zip(pts,pts[1:],pts[2:]) if right_angle(a,b,d)]
            count = len(corners)
            for b in corners:
                if b in starts[net,layer] or any(n==net and z in (None,layer) and g.covers(Point(b))
                                                  for n,g,z in pad_shapes):
                    junctions += 1
            angles += count
            if count and r.get('forbidRightAngles'):
                issues.append([i,net,f'存在 {count} 处直角'])
            last = pts[-1]
            line = LineString(pts)
            length += line.length
            lengths[net] += line.length
            l,t,u,b = line.bounds
            if min(l,t,w-u,h-b)<edge-EPS or (track_region is not None and not track_region.covers(line)):
                issues.append([i,net,'板边净距不足'])
            near = {n for n,g,z in pad_shapes if n!=net and z in (None,layer)
                    and line.distance(g)<gap+radius-EPS}
            if near:
                affected.update(near)
                issues.append([i,net,'焊盘净距不足'])
            if any(line.distance(g)<m+SLOT_TRACK+radius-EPS for g,m in c.get('slots',())):
                issues.append([i,net,'走线与机械槽孔净距不足'])
            if any(line.distance(g)<gap+radius-EPS for g in keepouts):
                issues.append([i,net,'进入禁布区'])
            near = {n for n,z,g in tracks if n!=net and z==layer and line.distance(g)<gap+radius+trace_width(r,n)/2-EPS}
            if near:
                affected.update(near)
                issues.append([i,net,'异网走线净距不足'])
            tracks.append((net,layer,line))
            connected_lines[net,layer].append((line,start))
        if (net,last,legs[-1]['layer']) not in endpoints:
            raise ValueError(f'走线 {i} 起止焊盘无效')
        last = endpoints[net,last,legs[-1]['layer']]
        linked[net][start].add(last)
        linked[net][last].add(start)
    # Return vias do not by themselves prove connectivity to a ground plane.
    for item in return_vias:
        if r['layers']==1 or item['net'] not in nets or not re.fullmatch(r'[ADP]?GND|VSS[AD]?',item['net'],re.I):
            raise ValueError('回流过孔需要多层布线及已有地网')
        vias.append((-1,item['net'],Point(vector(item['xy'],2,'回流过孔坐标'))))
    for j,(i,net,via) in enumerate(vias):
        if (min(via.x,via.y,w-via.x,h-via.y)<r['edge']+vr-EPS
                or (via_region is not None and not via_region.covers(via))):
            issues.append([i,net,'过孔板边净距不足'])
        near = {n for n,g,_ in pad_shapes if via.distance(g)<gap+vr-EPS}
        if near:
            affected.update(near)
            issues.append([i,net,'过孔靠近焊盘'])
        for shape,margin in c.get('slots',()):
            distance = via.distance(shape)-margin
            if distance < vr+SLOT_RING-EPS:
                issues.append([i,net,'过孔铜环与机械槽孔净距不足'])
            if distance < r['viaDrill']/2+SLOT_DRILL-EPS:
                issues.append([i,net,'过孔钻孔与机械槽孔净距不足'])
        if any(via.distance(g)<gap+vr-EPS for g in keepouts):
            issues.append([i,net,'过孔进入禁布区'])
        near = {n for n,_,g in tracks if n!=net and via.distance(g)<gap+vr+trace_width(r,n)/2-EPS}
        if near:
            affected.update(near)
            issues.append([i,net,'过孔与异网走线净距不足'])
        near = {n for _,n,g in vias[:j] if via.distance(g)<gap+2*vr-EPS}
        if near:
            affected.update(near)
            issues.append([i,net,'过孔间距不足'])
    opens,groups = [],{}
    for net in order:
        remaining = {pin_key(p) for p in pads if p['net']==net}
        chunks = []
        while remaining:
            todo = {min(remaining)}
            seen = set()
            while todo:
                point = todo.pop()
                seen.add(point)
                todo.update(linked[net][point]-seen)
            remaining -= seen
            chunks.append([dict(ref=p.get('ref'),pin=p.get('pin'),xy=list(p['xy']))
                           for p in pads if p['net']==net and pin_key(p) in seen])
        if len(chunks)>1:
            opens.append(net)
            groups[net] = chunks
    metrics,exceeded = {},[]
    for net in order:
        count = sum(n==net for _,n,_ in vias)
        metrics[net] = dict(widthMm=trace_width(r,net),lengthMm=round(lengths[net],5),viaCount=count,connected=net not in groups)
        caps = r['limits'].get(net,{})
        if count>caps.get('maxVias',math.inf):
            exceeded.append([net,'maxVias',count,caps['maxVias']])
        if lengths[net]>caps.get('maxLengthMm',math.inf)+EPS:
            exceeded.append([net,'maxLengthMm',round(lengths[net],7),caps['maxLengthMm']])
    affected.update(x[1] for x in issues)
    affected.discard('')
    critical = [n for n in r['priority'] if n in groups or n in affected or any(x[0]==n for x in exceeded)]
    return dict(rightAngleCount=angles,rightAngleJunctions=junctions,freeRightAngles=angles-junctions,
                passed=not issues and not opens and not exceeded,unrouted=opens,violations=issues,
                netMetrics=metrics,limitFailures=exceeded,priorityFailures=critical,violationNets=sorted(affected),
                missingLinks=sum(len(x)-1 for x in groups.values()),disconnected=groups,
                omitted=sorted(nets.keys()-set(order)),lengthMm=round(length,5),traceCount=len(paths),viaCount=len(vias),
                vias=[dict(net=n,xy=[g.x,g.y]) for _,n,g in vias])


def project_rules(path,layout,config):
    from src.project.build import documents, extract_routing_profile
    from src.project.inspect import MM
    raw = dict(config or {})
    policy = raw.pop('wirePolicy',None)
    source = board_source(path,layout.get('boardUuid'))
    rows = documents(source.path)['PCB',layout['boardUuid']]
    nets = {v['padNet'] for h,v in rows if h['type']=='PAD_NET' and v.get('padNet')}
    profile = extract_routing_profile(rows,nets,layout['sizeMm'],policy)
    default = profile['defaultsMil'].get('track')
    if default or policy or profile['netWidths'] or profile['pairs']:
        baseline = default*MM if default else raw.get('width',.15)
        if finite(raw.setdefault('width',baseline),'width')<baseline-EPS:
            raise ValueError('线宽低于源工程默认，先调整布局空间')
        widths = dict(raw.get('widths',{}))
        for n,entry in profile['widthBasis'].items():
            target = entry['widthMil']*MM
            if n in widths and finite(widths[n],n)<target-EPS:
                raise ValueError(f'{n} 低于工程要求线宽')
            if target>raw['width']+EPS or (not default and 'width' not in (config or {}) and abs(target-raw['width'])>EPS):
                widths.setdefault(n,target)
        if widths:
            raw['widths'] = widths
    return raw,profile,policy


def check_wires(report,profile,size):
    from src.project.build import copper
    from src.project.wiring import audit
    if profile['source']=='guideline' and not profile['pairs'] and not report.get('wirePolicy'):
        return
    selected = set(report['nets'])
    pairs = [p for p in profile['pairs'] if selected.intersection((p['positive'],p['negative']))]
    lines = [v for h,v in copper(report,report['audit'],size) if h['type']=='LINE']
    check = audit(lines,dict(profile,pairs=pairs),report.get('rules'))
    report['audit']['wireAudit'] = check
    report['audit']['passed'] &= check['passed']


def direct_pairs(data,report,profile):
    """Try a matched pair as one transaction, keeping other routed copper fixed."""
    c,pads,_ = data
    r,order = report['rules'],report['nets']
    points = net_points(pads)
    for pair in profile['pairs']:
        nets = (pair['positive'],pair['negative'])
        if any(n not in order or len(points[n])!=2 for n in nets):
            continue
        paths = [t for t in report['traces'] if t['net'] not in nets]
        for n in nets:
            a,b = sorted(points[n])
            dx,dy = abs(b[0]-a[0]),abs(b[1]-a[1])
            if dx and dy and abs(dx-dy)>EPS:
                break
            names = LAYER_NAMES[r['layers']]
            common = set(range(len(names)))
            for pad in pads:
                if pad['net']==n:
                    common.intersection_update(pin_layers(pad,names))
            if not common:
                break
            paths.append(dict(net=n,runs=[dict(layer=names[min(common)],points=[a,b])]) if r['layers']>1
                         else dict(net=n,points=[a,b]))
        else:
            result = verify(c,pads,r,paths,order)
            if result['violations'] or any(item[0] in nets for item in result['limitFailures']):
                continue
            trial = dict(report,traces=paths,audit=result)
            check_wires(trial,dict(profile,pairs=[pair]),c['size'])
            if result['wireAudit']['passed']:
                report.update(traces=paths,audit=result)
                report.setdefault('directPairs',[]).append(list(nets))


def planned(data,index,resolved,selected,attempts,repairs):
    config,profile,policy = resolved
    report = _plan(data,index,config,selected,attempts,repairs)
    if policy:
        report['wirePolicy'] = policy
    report['widthBasis'] = {n:profile['widthBasis'][n] for n in report['nets'] if n in profile['widthBasis']}
    if profile['source']=='guideline' and not policy and not profile['pairs']:
        for n in report['nets']:
            report['widthBasis'][n] = dict(widthMil=round(trace_width(report['rules'],n)/.0254,5),
                                           reason='离线试布规则，源工程未给出线宽，需复核')
    direct_pairs(data,report,profile)
    if report['rules']['miter']:
        reduce_bends(data,report,profile)
    check_wires(report,profile,data[0]['size'])
    return report


def plan_traces(path,layout,index=0,config=None,selected=None,attempts=1,repairs=0,replacements=None):
    return planned(inputs(path,layout,index,replacements=replacements),index,project_rules(path,layout,config),selected,attempts,repairs)


def score(audit):
    return (len(audit['violations']),len(audit['priorityFailures']),audit['missingLinks'],len(audit['limitFailures']),len(audit['unrouted']),
            audit['viaCount'],audit['lengthMm'])


def _plan(data,index,config,selected,attempts,repairs):
    if type(attempts)!=int or not 1<=attempts<=10:
        raise ValueError('attempts 必须为 1 到 10 的整数')
    c,pads,identity = data
    r = rules({} if config is None else config,c['size'])
    if type(repairs)!=int or not 0<=repairs<=50 or (repairs and r['layers']==1):
        raise ValueError('局部重布需要多层规则，repairs 为 0–50 的整数')
    nets = net_points(pads)
    order = sorted(nets,key=lambda n:(net_priority_tier(n),len(nets[n]),n)) if selected is None else list(selected)
    if not order or len(set(order))!=len(order) or set(order)-nets.keys():
        raise ValueError('请选择至少有两个焊盘的有效网络，不能重复')
    check_policy(r,order)
    priority = r['priority']
    order = priority+[n for n in order if n not in priority]
    history = []
    tried = set()
    best = None
    for trial in range(attempts):
        if tuple(order) in tried:
            break
        tried.add(tuple(order))
        grid = grid_route(c,pads,r,order)
        paths = deepcopy(grid) if repairs and r['miter'] else grid
        if r['miter']:
            miter_traces(c,pads,r,paths)
        audit = verify(c,pads,r,paths,order)
        history.append(dict(nets=order,priorityFailures=audit['priorityFailures'],
                            limitFailures=audit['limitFailures'],missingLinks=audit['missingLinks'],unrouted=audit['unrouted'],
                            violations=len(audit['violations']),viaCount=audit['viaCount'],lengthMm=audit['lengthMm']))
        if best is None or score(audit)<score(best['audit']):
            best_grid = grid
            best = dict(layoutId=identity,candidate=index,layer='TB' if r['layers']>1 else 'T',
                        rules=r,nets=order,traces=paths,audit=audit)
        if audit['passed']:
            break
        failed = set(audit['unrouted'])|{x[1] for x in audit['violations']}
        failed.update(x[0] for x in audit['limitFailures'])
        # Move blocked nets earlier without pushing all other signals to the back.
        movable = order[len(priority):]
        rank = {n:i for i,n in enumerate(movable)}
        shift = max(1,len(movable)//(3 if trial%2==0 else 2))
        changed = priority+sorted(movable,key=lambda n:(rank[n]-(shift if n in failed else 0),n not in failed))
        order = changed if tuple(changed) not in tried else priority+movable[1:]+movable[:1]
    if repairs:
        # Grid seeding in dual_route requires rectilinear retained tracks.
        repair(c,pads,r,best,repairs,best_grid)
    best['attempts'] = history
    return best


def repair(c,pads,r,report,budget,grid=None):
    """Reroute nearby aggressors one net at a time. Reject regressions."""
    if grid is None:
        grid = report['traces']
    history = report['repairs'] = []
    tried = set()
    while len(history)<budget and report['audit']['unrouted']:
        candidates = []
        shapes = [(p['net'],LineString(leg['points'])) for p in report['traces'] for leg in p['runs']]
        for net,chunks in report['audit']['disconnected'].items():
            blocked = sorted(chunks,key=len)[:-1] if len(chunks)>2 else chunks
            points = [Point(p['xy']) for group in blocked for p in group]
            by_net = {}
            for other,line in shapes:
                if other==net or other in r['priority'] or (net,other) in tried:
                    continue
                distance = min(pt.distance(line) for pt in points)
                by_net[other] = min(distance,by_net.get(other,math.inf))
            for other,distance in by_net.items():
                candidates.append((net not in r['priority'],distance,net,other))
        if not candidates:
            break
        _,_,net,other = min(candidates)
        tried.add((net,other))
        locked = [p for p in grid if p['net']!=other]
        candidate = dual_route(c,pads,r,[net,other],simplify,locked)
        paths = miter_traces(c,pads,r,deepcopy(candidate)) if r['miter'] else candidate
        audit = verify(c,pads,r,paths,report['nets'])
        protected = set(report['audit']['priorityFailures'])
        accepted = (score(audit)<score(report['audit']) and not audit['violations']
                    and set(audit['priorityFailures'])<=protected)
        history.append(dict(target=net,rerouted=other,accepted=accepted,
                            missingLinks=audit['missingLinks'],viaCount=audit['viaCount'],
                            violations=len(audit['violations'])))
        if accepted:
            grid = candidate
            report.update(traces=paths,audit=audit)


def compare_candidates(path,layout,config=None,selected=None,attempts=1,repairs=0,replacements=None):
    geometry = project_geometry(board_source(path,layout.get('boardUuid')),layout['keptRefs'],replacements)
    config = project_rules(path,layout,config)
    trials = []
    best = None
    best_key = None
    for i,candidate in enumerate(layout['candidates']):
        if candidate.get('issues'):
            continue
        data = inputs(path,layout,i,geometry)
        report = planned(data,i,config,selected,attempts,repairs)
        audit = report['audit']
        key = (not audit['passed'],)+score(audit)+(i,)
        trials.append(dict(candidate=i,method=candidate['method'],**audit))
        if best_key is None or key<best_key:
            best_key,best = key,report
    if best is None:
        raise ValueError('没有可试布的候选，请先检查 fit 结果')
    best['trials'] = trials
    return best


def audit_traces(path,layout,report,geometry=None,replacements=None):
    c,pads,identity = inputs(path,layout,report['candidate'],geometry,replacements)
    if report['layoutId']!=identity or report['layer']!=('TB' if report['rules'].get('layers',1)!=1 else 'T'):
        raise ValueError('布局或图层与布线记录不匹配')
    result = verify(c,pads,rules(report['rules'],c['size']),report['traces'],report['nets'],report.get('returnVias',[]))
    if report.get('returnVias'):
        result['referencePlaneVerified'] = False
    _,profile,_ = project_rules(path,layout,dict(wirePolicy=report.get('wirePolicy')))
    check_wires(dict(report,audit=result),profile,c['size'])
    return result


def continue_traces(path,layout,seed,order=None,replacements=None):
    """Keep complete networks intact while routing remaining multilayer nets."""
    c,pads,identity = inputs(path,layout,seed['candidate'],replacements=replacements)
    original_pads = pads.copy()
    audit = audit_traces(path,layout,seed,replacements=replacements)
    if (seed['layer']!='TB' or audit['violations'] or audit['unrouted'] or audit['limitFailures']
            or audit.get('wireAudit',{}).get('widthViolations')):
        raise ValueError('保留走线需要已连通且通过净距、线宽和限制检查的多层记录')
    rest = set(audit['omitted'])
    if order is None:
        order = sorted(rest,key=lambda n:(net_priority_tier(n),n))
    if set(order)!=rest or len(order)!=len(rest):
        raise ValueError('续布顺序须恰好覆盖所有剩余网络')
    r = rules(seed['rules'],c['size'])
    for via in seed.get('returnVias',[]):
        x,y = via['xy']
        d = r['viaDiameter']/2
        pads.append(dict(net='',both=True,rect=(x-d,y-d,x+d,y+d)))
    paths = dual_route(c,pads,r,order,simplify,retained=seed['traces'])
    if r['miter']:
        miter_traces(c,pads,r,paths,locked=seed['nets'])
    result = dict(layoutId=seed['layoutId'],candidate=seed['candidate'],layer='TB',rules=r,
                  nets=seed['nets']+order,traces=paths,retainedNets=seed['nets'],wirePolicy=seed.get('wirePolicy'),
                  returnVias=seed.get('returnVias',[]))
    _,profile,_ = project_rules(path,layout,dict(wirePolicy=result['wirePolicy']))
    result['widthBasis'] = {n:profile['widthBasis'][n] for n in result['nets']}
    if profile['source']=='guideline' and not result['wirePolicy'] and not profile['pairs']:
        for n in result['nets']:
            result['widthBasis'][n] = dict(widthMil=round(trace_width(r,n)/.0254,5),
                                           reason='离线试布规则，源工程未给出线宽，需复核')
    result['audit'] = audit_traces(path,layout,result,replacements=replacements)
    if r['miter']:
        reduce_bends((c,original_pads,identity),result,profile)
        check_wires(result,profile,c['size'])
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py traces',description='生成或核验单层、多层布线草案')
    parser.add_argument('path',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--layout',required=True,type=Path)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--candidate',type=int,help='候选序号，从 0 开始')
    choice.add_argument('--compare',action='store_true',help='试布全部几何检查通过的候选')
    parser.add_argument('--attempts',type=int,help='按未连通情况调整顺序，最多尝试 1–10 次')
    parser.add_argument('--repairs',type=int,default=0,help='多层局部重布尝试次数，0–50')
    parser.add_argument('--rules',type=Path)
    parser.add_argument('--nets',nargs='+')
    parser.add_argument('--out',type=Path)
    parser.add_argument('--audit',type=Path)
    choice.add_argument('--straighten',type=Path,help='减少已有走线的多余折点，保留差分网络与锁定网络')
    parser.add_argument('--retain',type=Path,help='保留已有多层走线，续布其余网络并完整复验')
    parser.add_argument('--replacements',type=Path)
    args = parser.parse_args(argv)
    def read(p):
        return json.loads(p.read_text('utf-8-sig'))
    try:
        layout = read(args.layout)
        args.path = board_source(args.path,args.board)
        if args.straighten:
            if args.retain or args.audit or args.repairs or args.rules or args.nets or args.attempts is not None:
                parser.error('减弯模式使用原走线记录中的规则和网络')
            result = straighten_traces(args.path,layout,read(args.straighten),args.replacements)
        elif args.retain:
            if args.audit or args.repairs or args.rules or args.attempts is not None or args.compare or args.candidate is not None:
                parser.error('续布使用保留记录的候选和规则，--nets 可指定剩余网络顺序')
            result = continue_traces(args.path,layout,read(args.retain),args.nets,args.replacements)
        elif args.audit:
            if args.repairs or args.rules or args.nets or args.attempts is not None or args.compare or args.candidate is not None:
                parser.error('复核模式使用记录中的候选、规则和网络')
            result = dict(audit=audit_traces(args.path,layout,read(args.audit),replacements=args.replacements))
        elif args.compare:
            result = compare_candidates(args.path,layout,read(args.rules) if args.rules else None,args.nets,1 if args.attempts is None else args.attempts,args.repairs,args.replacements)
        else:
            result = plan_traces(args.path,layout,args.candidate or 0,
                                 read(args.rules) if args.rules else None,args.nets,1 if args.attempts is None else args.attempts,args.repairs,args.replacements)
        if args.out:
            with args.out.open('x',encoding='utf8') as f:
                json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False)
            result = dict(out=str(args.out),candidate=result.get('candidate'),audit=result['audit'])
        print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
        return 0 if result['audit']['passed'] else 1
    except (OSError,KeyError,TypeError,ValueError,BadZipFile) as exc:
        parser.error(str(exc))
