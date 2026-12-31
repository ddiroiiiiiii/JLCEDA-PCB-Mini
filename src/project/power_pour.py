"""Local supply pour outlines from verified copper, in board millimetres."""
import math
import re
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from src.project.geometry import mil
from src.project.geometry import finite
from src.project.inspect import power
from src.project.layers import runs
from src.project.outline import region, parse_path, MM
from src.project.traces import rules, trace_width


def contour(poly):
    if poly.is_empty or poly.geom_type!='Polygon' or poly.interiors:
        raise ValueError('铺铜区域分裂或含内孔，需手动设置区域')
    result = []
    for x,y in poly.exterior.coords:
        if result:
            result.append('L')
        result.extend((mil(x),-mil(y)))
    return result


def plan_power(c,pads,enabled,report,audit,profile,inset):
    if not report or not audit or any(audit[k] for k in ('unrouted','omitted','violations','limitFailures')):
        raise ValueError('电源铺铜需要全板已连通且几何复核通过的走线')
    if audit.get('wireAudit',{}).get('widthViolations'):
        raise ValueError('电源铺铜前需解决线宽违规')
    if not {1,2}<=set(enabled):
        raise ValueError('电源铺铜至少需要启用顶层和底层')
    nets = set(report['nets'])
    grounds = sorted(n for n in nets if re.fullmatch('[ADP]?GND|VSS[AD]?',n,re.I))
    if len(grounds)!=1:
        raise ValueError('需唯一可识别的地网，分地工程请手动指定铺铜')
    ground = grounds[0]
    pairs = {p[k] for p in profile['pairs'] for k in ('positive','negative')}
    supplies = sorted(n for n in nets if power(n) and n!=ground and n not in pairs)
    w,h = c['size']
    r = rules(report['rules'],c['size'])
    gap = r['clearance']
    if not 0<finite(inset,'铺铜内缩距离')<min(w,h)/2:
        raise ValueError('铺铜内缩距离超出板框')
    area = box(inset,inset,w-inset,h-inset)
    outline = region(c,inset)
    if outline is not None:
        area = area.intersection(outline)
    for rect in c['keepouts']:
        area = area.difference(box(*rect).buffer(gap,join_style='mitre'))
    # Inflate polygonal buffers so chords at round joins also clear the minimum.
    def safe_buffer(shape,distance):
        return shape.buffer((distance+.001)/math.cos(math.pi/16),quad_segs=4)

    plan = []
    emitted = []

    def add(net,layer,poly):
        index = len(plan)+1
        path = contour(poly)
        actual = Polygon(parse_path(path)[0])
        if not actual.is_valid or actual.is_empty:
            raise ValueError(f'{net} 铺铜轮廓转换后无效')
        if any(z==layer and n!=net and actual.distance(g)*MM<gap for n,z,g in emitted):
            raise ValueError(f'{net} 铺铜轮廓转换后异网净距不足')
        emitted.append((net,layer,actual))
        plan.append(dict(netName=net,layerId=layer,fillMethod='solid',keepIsland=False,
                         name=f'POUR{index}',priority=index,rect=path))

    for layer in sorted(enabled-{1}):
        add(ground,layer,area)
    tracks = {n:[] for n in supplies}
    blocked = []
    for trace in report['traces']:
        net = trace['net']
        for run in runs(trace):
            if run['layer']!='T':
                continue
            line = LineString(run['points'])
            if net in pairs:
                blocked.append(safe_buffer(line,trace_width(r,net)/2+gap))
            elif net in tracks:
                tracks[net].append(line)
    for via in audit.get('vias',[]):
        if via['net'] in pairs:
            blocked.append(safe_buffer(Point(via['xy']),r['viaDiameter']/2+gap))
    blocked.extend(box(*p['rect']).buffer(gap,join_style='mitre') for p in pads if p['net'] in pairs)
    # Never turn a two-layer high-speed return path into a split power plane.
    if len(enabled)==2 and any(t['net'] in pairs and any(s['layer']=='B' for s in runs(t))
                               for t in report['traces']):
        raise ValueError('双层板底层含差分走线，需保留顶层参考地或调整布线')
    available = area.difference(unary_union(blocked))
    summary = []
    for net in supplies:
        width = trace_width(r,net)
        lines = tracks[net]
        # Geometric candidate only. No current or impedance inferred from the width.
        zones = unary_union([line.buffer(2*width,cap_style='square',join_style='bevel')
                             for line in lines]).intersection(available)
        accepted = []
        for poly in getattr(zones,'geoms',[zones]):
            if poly.geom_type!='Polygon' or poly.is_empty or poly.interiors:
                continue
            simpler = poly.simplify(min(.04,width/5))
            if available.covers(simpler):
                poly = simpler
            length = sum(line.intersection(poly).length for line in lines)
            if length<2*width or poly.area<2*width*length:
                continue
            add(net,1,poly)
            accepted.append(poly)
        if accepted:
            available = available.difference(safe_buffer(unary_union(accepted),gap))
        summary.append(dict(net=net,padCount=sum(p['net']==net for p in pads),
                            traceWidthMm=width,traceLengthMm=audit['netMetrics'][net]['lengthMm'],
                            topZoneCount=len(accepted),outlineAreaMm2=round(sum(p.area for p in accepted),4)))
    if not any(s['topZoneCount'] for s in summary):
        raise ValueError('没有可用的顶层电源走线区域，请检查网络命名和布局')
    return plan,dict(ground=ground,groundLayers=sorted(enabled-{1}),supplies=summary,
                     fillVerified=False,referencePlaneVerified=False,currentCapacityVerified=False)
