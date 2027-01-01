"""Deterministic rectangular packing with fixed anchors and explicit keepouts."""
import argparse
import json
from math import ceil, floor, hypot
from pathlib import Path
import re
from zipfile import BadZipFile

from src.project.geometry import finite, replacement_info, project_geometry, rotate, transform
from src.project.inspect import board_source, power
from src.project.outline import contains, effective
from src.project.optimize import hpwl, improve, pin_offsets

EPS = 1e-6
SIDE_ENTRY_RE = re.compile(
    r'TYPE-?C|USB|WAFER|SH1\.0|GH1\.25|MX1\.25|JST|PH2\.0|XH2\.54|HY2\.0|RJ45|HDMI|FPC|FFC|TF-01|MICRO.?SD|SMA|IPEX',
    re.I)


def side_entry_vector(ref, part):
    """Return unit cardinal opening direction in 0-deg footprint frame for side-entry connectors."""
    pads = part['geometry']['pads']
    if len(pads) < 3:
        return None
    text = ' '.join(str(part.get(k) or '') for k in ('mpn', 'footprintName', 'value', 'lcsc'))
    is_conn = (part.get('module') == 'headers_connectors'
               or bool(re.match(r'^(J|CN|USB)\d', ref, re.I))
               or bool(SIDE_ENTRY_RE.search(text)))
    if not is_conn:
        return None
    l, t, r, b = part['geometry']['box']
    bcx, bcy = (l + r) / 2, (t + b) / 2
    pcx = sum((p['box'][0] + p['box'][2]) / 2 for p in pads) / len(pads)
    pcy = sum((p['box'][1] + p['box'][3]) / 2 for p in pads) / len(pads)
    dx, dy = bcx - pcx, bcy - pcy
    major, minor = max(abs(dx), abs(dy)), min(abs(dx), abs(dy))
    if major < 0.45 or major < 2.0 * minor:
        return None
    if abs(dx) >= abs(dy):
        return (1, 0) if dx > 0 else (-1, 0)
    return (0, 1) if dy > 0 else (0, -1)


def mating_corridor(ref, part, pose, size):
    """Return the board-space rectangle from a side-entry connector's opening out to its facing edge."""
    vec = side_entry_vector(ref, part)
    if vec is None:
        return None
    rx, ry = rotate(vec, pose[2])
    ox, oy = int(round(rx)), int(round(ry))
    l, t, r, b = transform(part['geometry']['box'], *pose)
    w, h = size
    if ox == -1:
        rect = (0.0, t, l, b)
    elif ox == 1:
        rect = (r, t, w, b)
    elif oy == -1:
        rect = (l, 0.0, r, t)
    elif oy == 1:
        rect = (l, b, r, h)
    else:
        return None
    return rect if rect[2] - rect[0] > EPS and rect[3] - rect[1] > EPS else None


def mating_edge_distance(ref, part, pose, size):
    """Distance from a side-entry connector's opening face to the board edge it faces."""
    vec = side_entry_vector(ref, part)
    if vec is None:
        return None
    rx, ry = rotate(vec, pose[2])
    ox, oy = int(round(rx)), int(round(ry))
    l, t, r, b = transform(part['geometry']['box'], *pose)
    w, h = size
    if ox == -1:
        return max(0.0, l)
    if ox == 1:
        return max(0.0, w - r)
    if oy == -1:
        return max(0.0, t)
    if oy == 1:
        return max(0.0, h - b)
    return None


def vector(data, n, label):
    if not isinstance(data,(list,tuple)) or len(data)!=n:
        raise ValueError(f'{label} 需要 {n} 个数')
    return tuple(finite(x,label) for x in data)


def resolve_anchors(spec,parts,original,size,fixed):
    """Resolve axis references to footprint origins, keeping pad and body frames distinct."""
    if not isinstance(spec,dict):
        raise ValueError('anchors 应为位号到相对位置的映射')
    resolved = {}
    for ref,rule in spec.items():
        if ref not in parts or ref in fixed:
            raise ValueError(f'{ref} 位号未知或与 fixed 重复')
        if not isinstance(rule,dict) or rule.keys()-{
                'left','right','centerX','top','bottom','centerY','angle','pin'}:
            raise ValueError(f'{ref} 相对定位字段无效')
        part = parts[ref]
        angle = finite(rule.get('angle',part['rotation']),ref)
        offset = (0,0)
        if 'pin' in rule:
            pin = rule['pin']
            matches = [p for p in part['geometry']['pads'] if p['pin']==str(pin)]
            if len(matches)!=1:
                raise ValueError(f'{ref} 需要唯一的定位焊盘 {pin}')
            offset = matches[0]['center']
        old = rotate(offset,part['rotation'])
        new = rotate(offset,angle)
        xy = []
        for i,keys in enumerate((('left','right','centerX'),('top','bottom','centerY'))):
            choices = rule.keys() & set(keys)
            if len(choices)!=1:
                raise ValueError(f'{ref} 每轴只能指定一项 {keys}')
            key = next(iter(choices))
            fraction = (0,1,.5)[keys.index(key)]
            distance = rule[key]
            if distance=='source':
                delta = part['posMm'][i]+old[i]-fraction*original[i]
            else:
                delta = finite(distance,f'{ref}.{key}')*(-1 if fraction==1 else 1)
            xy.append(round(fraction*size[i]+delta-new[i],7))
        resolved[ref] = (*xy,angle)
    return resolved


def datum(parts,ref,pin,pose):
    x,y,angle = pose
    if pin is None:
        return x,y
    pads = [p for p in parts[ref]['geometry']['pads'] if str(p['pin'])==pin]
    if len(pads)!=1:
        raise ValueError(f'{ref} 需要唯一的定位焊盘 {pin}')
    dx,dy = rotate(pads[0]['center'],angle)
    return x+dx,y+dy


def proximity_rules(spec,parts):
    if not isinstance(spec,list):
        raise ValueError('proximity 应为数组')
    rules = []
    required = {'ref','target','maxDistanceMm'}
    for i,item in enumerate(spec):
        label = f'proximity[{i}]'
        if not isinstance(item,dict):
            raise ValueError(f'{label} 应为对象')
        missing = required-item.keys()
        unknown = item.keys()-required-{'metric','pin','targetPin'}
        if missing or unknown:
            raise ValueError(f'{label} 缺少字段 {sorted(missing)}，未知字段 {sorted(unknown)}')
        rule = {'metric':'euclidean',**item}
        if rule['metric'] not in ('euclidean','manhattan'):
            raise ValueError(f'{label} 距离类型 metric 无效')
        if finite(rule['maxDistanceMm'],label+'.maxDistanceMm')<=0:
            raise ValueError(f'{label} 最大距离必须为正')
        if rule['ref']==rule['target']:
            raise ValueError(f'{label} 不能引用自身')
        for key,pin in (('ref','pin'),('target','targetPin')):
            ref = rule[key]
            if not isinstance(ref,str) or ref not in parts:
                raise ValueError(f'{label}.{key} 未知位号 {ref}')
            if pin in rule:
                if type(rule[pin]) not in (int,str) or not str(rule[pin]).strip():
                    raise ValueError(f'{label}.{pin} 焊盘号无效')
                rule[pin] = str(rule[pin])
                datum(parts,ref,rule[pin],(0,0,0))
        rules.append(rule)
    return rules


def distance(rule,p,q):
    dx,dy = p[0]-q[0],p[1]-q[1]
    return hypot(dx,dy) if rule['metric']=='euclidean' else abs(dx)+abs(dy)


def measure(parts,rule,poses):
    r,t = rule['ref'],rule['target']
    if r not in poses or t not in poses:
        return None
    return distance(rule,datum(parts,r,rule.get('pin'),poses[r]),
                    datum(parts,t,rule.get('targetPin'),poses[t]))


def constraints(raw, parts, size, board=None):
    if not isinstance(raw,dict):
        raise ValueError('约束应为 JSON 对象')
    defaults = dict(size=size,edge=0.2,gap=0.2,grid=0.1,fixed={},keepouts=[],
                    overhang=[],heights={},maxHeight=None,rotations=[0,90,180,270],
                    matingClearance=True)
    if 'mechanical' in raw:
        defaults.update(mechanical={},profile=None)
    elif board is not None:
        outline = effective(raw,board)
        if outline:
            defaults['profile'] = outline
    if 'anchors' in raw:
        defaults['anchors'] = {}
    if 'proximity' in raw:
        defaults['proximity'] = []
    unknown = raw.keys()-defaults.keys()
    if unknown:
        raise ValueError(f'未知约束 {sorted(unknown)}')
    c = {**defaults,**raw}
    if 'proximity' in raw:
        c['proximity'] = proximity_rules(raw['proximity'],parts)
    c['size'] = vector(c['size'],2,'size')
    if min(c['size'])<=0 or finite(c['grid'],'grid')<=0:
        raise ValueError('板尺寸与网格需为正')
    if min(finite(c[k],k) for k in ('edge','gap'))<0:
        raise ValueError('间距不能为负')
    for key,kind in [('fixed',dict),('heights',dict),('overhang',list),('keepouts',list),('rotations',list)]:
        if not isinstance(c[key],kind):
            raise ValueError(f'{key} 类型错误')
    for key in ('fixed','heights','overhang'):
        for ref in c[key]:
            if ref not in parts:
                raise ValueError(f'{key} 未知位号 {ref}')
    c['fixed'] = {r:vector(v,3,r) for r,v in c['fixed'].items()}
    c['fixed'].update(resolve_anchors(c.get('anchors',{}),parts,size,c['size'],c['fixed']))
    c['keepouts'] = [vector(x,4,'keepouts') for x in c['keepouts']]
    if any(r<=l or b<=t for l,t,r,b in c['keepouts']):
        raise ValueError('禁布区要求左上角坐标小于右下角')
    if not c['rotations'] or any(finite(a,'rotation') not in (0,90,180,270) for a in c['rotations']):
        raise ValueError('可选角度需为 0、90、180、270')
    if c['maxHeight'] is not None and finite(c['maxHeight'],'maxHeight')<=0:
        raise ValueError('限高需为正')
    for r,h in c['heights'].items():
        if finite(h,r)<=0:
            raise ValueError(f'{r} 高度需为正')
    if 'mechanical' in c:
        from src.project.mechanical import mechanical
        m = mechanical(c['mechanical'],c['size'])
        if 'profile' in raw and raw['profile']!=m['profile']:
            raise ValueError('机械轮廓与参数不符')
        c['profile'] = m['profile']
        c['keepouts'].extend(m['keepouts'])
    return c


def conflict(a,b,gap):
    return (min(a[2]-b[0],b[2]-a[0],a[3]-b[1],b[3]-a[1])+gap>EPS)


def inside(rect,c):
    x,y,r,b = rect
    w,h = c['size']
    return min(x,y,w-r,h-b)>=c['edge']-EPS and contains(c,rect)


def validate(parts, c, poses):
    errors = []
    boxes = {}
    for ref,p in parts.items():
        if ref not in poses:
            errors.append([ref,'未布局'])
            continue
        pose = vector(poses[ref],3,ref)
        if ref in c['fixed'] and pose!=c['fixed'][ref]:
            errors.append([ref,'固定锚点变动'])
        if ref not in c['fixed'] and pose[2]%360 not in c['rotations']:
            errors.append([ref,'不允许的旋转角度'])
        g = p['geometry']
        box = transform(g['box'],*pose)
        if not inside(transform(g['padBox'],*pose),c):
            errors.append([ref,'焊盘超出板边净距'])
        if ref not in c['overhang'] and not inside(box,c):
            errors.append([ref,'封装超出板边净距'])
        for i,rect in enumerate(c['keepouts']):
            if conflict(box,rect,c['gap']):
                errors.append([ref,f'禁布区 {i}'])
        for other,rect in boxes.items():
            if conflict(box,rect,c['gap']):
                errors.append([ref,'间距不足',other])
        if c['maxHeight'] is not None:
            height = c['heights'].get(ref)
            if height is None or height>c['maxHeight']:
                errors.append([ref,'高度未知' if height is None else '超过限高'])
        boxes[ref]=box
    if c.get('matingClearance', True):
        for ref in parts:
            if ref not in poses:
                continue
            corr = mating_corridor(ref, parts[ref], poses[ref], c['size'])
            if not corr:
                continue
            for i, rect in enumerate(c['keepouts']):
                if conflict(corr, rect, 0.0):
                    errors.append([ref, '插拔通道受阻', f'禁布区 {i}'])
            for other, rect in boxes.items():
                if other != ref and conflict(corr, rect, 0.0):
                    errors.append([ref, '插拔通道受阻', other])
    for rule in c.get('proximity',()):
        d = measure(parts,rule,poses)
        if d is not None and d>rule['maxDistanceMm']+EPS:
            errors.append([rule['ref'],'相对距离超限',rule['target']])
    return errors,boxes


def anchors(lo,hi,edges,grid):
    vals = {ceil((lo-EPS)/grid),floor((hi+EPS)/grid)}
    for v in edges:
        vals.update([ceil((v-EPS)/grid),floor((v+EPS)/grid)])
    return sorted(round(i*grid,7) for i in vals if lo-EPS<=i*grid<=hi+EPS)


def placement_order(remaining,rules,order,poses):
    if not rules:
        yield from sorted(remaining,key=order)
        return
    deps = {r:set() for r in remaining}
    links = {r:[] for r in remaining}
    for rule in rules:
        r,t = rule['ref'],rule['target']
        if r in remaining:
            deps[r].add(t)
            links[r].append((t,rule['maxDistanceMm']))
        if t in remaining:
            links[t].append((r,rule['maxDistanceMm']))

    def priority(r):
        tightest = min((d for peer,d in links[r] if peer in poses),default=float('inf'))
        return tightest,order(r)

    while remaining:
        ready = [r for r in remaining if deps[r].isdisjoint(remaining)]
        r = min(ready,key=priority) if ready else min(remaining,key=order)
        remaining.remove(r)
        yield r


def related(r,rules):
    for rule in rules:
        if r==rule['ref']:
            yield rule,rule['target'],rule.get('pin'),rule.get('targetPin')
        elif r==rule['target']:
            yield rule,rule['ref'],rule.get('targetPin'),rule.get('pin')


def active_rules(parts,r,rules,poses):
    for rule,other,pin,peer in related(r,rules):
        if other in poses:
            yield rule,pin,datum(parts,other,peer,poses[other])


def vertical_internal(part,rect,size):
    if part.get('module')!='headers_connectors':
        return False
    l,t,r,b = rect
    return b-t>1.5*(r-l) and min(l,size[0]-r)>1.5


def pack(parts,c,mode,align=False):
    poses = dict(c['fixed'])
    occupied = list(c['keepouts'])
    corridors = []
    check_mating = c.get('matingClearance', True)
    for ref,pose in poses.items():
        occupied.append(transform(parts[ref]['geometry']['box'],*pose))
        if check_mating:
            corr = mating_corridor(ref,parts[ref],pose,c['size'])
            if corr:
                corridors.append(corr)
    width,height = c['size']
    corners = {tuple(pt) for ring in (c.get('profile') or {}).get('rings',[]) for pt in ring}
    if 'mechanical' in c:
        corners = set()
    gap,edge,grid = c['gap'],c['edge'],c['grid']
    from functools import lru_cache

    @lru_cache(maxsize=8192)
    def fits(rect):
        return inside(rect,c)

    def order(r):
        l,t,b,d = parts[r]['geometry']['box']
        return (-(b-l)*(d-t),r) if mode!=2 else (-max(b-l,d-t),r)
    rules = c.get('proximity',())
    for r in placement_order(parts.keys()-poses.keys(),rules,order,poses):
        active = list(active_rules(parts,r,rules,poses))
        reserve = []
        if rules and not active:
            for _,other,pin,_ in related(r,rules):
                x0,y0,x1,y1 = parts[other]['geometry']['box']
                reserve.append((pin,min(x1-x0,y1-y0)+gap+edge))
        header = align and parts[r].get('module')=='headers_connectors'
        simple = not active and not reserve and not header
        g = parts[r]['geometry']
        best = None
        for a in c['rotations']:
            l,t,u,b = transform(g['box'],0,0,a)
            left,top,right,bottom = transform(g['padBox'],0,0,a) if r in c['overhang'] else (l,t,u,b)
            x0,x1 = edge-left,width-edge-right
            y0,y1 = edge-top,height-edge-bottom
            centers = []
            for rule,pin,(px,py) in active:
                dx,dy = datum(parts,r,pin,(0,0,a))
                cx,cy = px-dx,py-dy
                limit = rule['maxDistanceMm']
                x0,x1 = max(x0,cx-limit),min(x1,cx+limit)
                y0,y1 = max(y0,cy-limit),min(y1,cy+limit)
                centers.append((rule,(cx,cy)))
            if x0>x1+2*EPS or y0>y1+2*EPS:
                continue
            xe = [v for q in occupied for v in (q[2]+gap-l,q[0]-gap-u)]
            ye = [v for q in occupied for v in (q[3]+gap-t,q[1]-gap-b)]
            if header:
                xe.append((width-u-l)/2)
                ye.append((height-b-t)/2)
            if corners:
                # Include anchors against re-entrant corners and slot edges.
                xe.extend(v for x,_ in corners for v in (x+edge-left,x-edge-right))
                ye.extend(v for _,y in corners for v in (y+edge-top,y-edge-bottom))
            if active:
                xe.extend([(x0+x1)/2]+[pt[0] for _,pt in centers])
                ye.extend([(y0+y1)/2]+[pt[1] for _,pt in centers])
            elif reserve:
                pad = max(need for _,need in reserve)
                xe.extend((pad-l,width-pad-u))
                ye.extend((pad-t,height-pad-b))
                sides = []
                for pin,need in reserve:
                    dx,dy = datum(parts,r,pin,(0,0,a))
                    # Reserve space beyond the package side nearest this pin.
                    margins = (dx-l,u-dx,dy-t,b-dy)
                    sides.append((margins.index(min(margins)),need))
            xs,ys = anchors(x0,x1,xe,grid),anchors(y0,y1,ye,grid)
            for y in ys:
                if simple and best and mode!=1 and y+b>best[0][0]:
                    break
                spans = [(q[0],q[2]) for q in occupied if y+b-q[1]+gap>EPS and q[3]-(y+t)+gap>EPS]
                for x in xs:
                    if simple and best and mode==1 and x+u>best[0][0]:
                        break
                    if any(x+u-lo+gap>EPS and hi-(x+l)+gap>EPS for lo,hi in spans):
                        continue
                    rect = x+l,y+t,x+u,y+b
                    if c.get('profile') and not fits((x+left,y+top,x+right,y+bottom)):
                        continue
                    if check_mating:
                        if any(conflict(rect,q,0.0) for q in corridors):
                            continue
                        corr = mating_corridor(r,parts[r],(x,y,a),c['size'])
                        if corr and any(conflict(corr,q,0.0) for q in occupied):
                            continue
                    score = (rect[2],rect[3]) if mode==1 else (rect[3],rect[2])
                    if active:
                        ds = [distance(rule,(x,y),pt) for rule,pt in centers]
                        if any(d>rule['maxDistanceMm']+EPS for d,(rule,_) in zip(ds,centers)):
                            continue
                        score = (round(sum(ds),7),round(max(ds),7),rect[3],rect[2])
                    elif reserve:
                        space = (rect[0],width-rect[2],rect[1],height-rect[3])
                        deficit = sum(max(0,need-space[i]) for i,need in sides)
                        score = (round(deficit,4),round(score[0],3),round(score[1],3))
                    if header:
                        error = min(abs(x+(l+u-width)/2),abs(rect[0]-edge),abs(width-rect[2]-edge))
                        if align=='horizontal':
                            score = (b-t>u-l,*score)
                        else:
                            score = (vertical_internal(parts[r],rect,c['size']),round(error,5),*score)
                    option = score,(x,y,a),rect
                    if best is None or option<best:
                        best = option
                    if simple:
                        break
                if simple and best and mode!=1 and y+b>=best[0][0]:
                    break
        if best:
            poses[r]=best[1]
            occupied.append(best[2])
            if check_mating:
                corr = mating_corridor(r,parts[r],best[1],c['size'])
                if corr:
                    corridors.append(corr)
    return poses


def source_compact(parts, c):
    """Preserve the source board's functional topology while compacting into the target size."""
    poses = dict(c['fixed'])
    occupied = list(c['keepouts'])
    corridors = []
    check_mating = c.get('matingClearance', True)
    side_conns = {r for r, p in parts.items() if check_mating and side_entry_vector(r, p) is not None}
    for ref, pose in poses.items():
        occupied.append(transform(parts[ref]['geometry']['box'], *pose))
        if check_mating:
            corr = mating_corridor(ref, parts[ref], pose, c['size'])
            if corr:
                corridors.append(corr)
    width, height = c['size']
    gap, edge, grid = c['gap'], c['edge'], c['grid']
    from functools import lru_cache

    @lru_cache(maxsize=8192)
    def fits(rect):
        return inside(rect, c)

    src_boxes = {r: transform(p['geometry']['box'], *p['posMm'], p['rotation']) for r, p in parts.items()}
    min_x = min(b[0] for b in src_boxes.values())
    max_x = max(b[2] for b in src_boxes.values())
    min_y = min(b[1] for b in src_boxes.values())
    max_y = max(b[3] for b in src_boxes.values())
    span_x = max(1e-6, max_x - min_x)
    span_y = max(1e-6, max_y - min_y)
    avail_w = max(1e-6, width - 2 * edge)
    avail_h = max(1e-6, height - 2 * edge)
    kx = min(1.0, avail_w / span_x)
    ky = min(1.0, avail_h / span_y)

    def scaled_center(r):
        sx, sy = parts[r]['posMm']
        tx = edge + (sx - min_x) / span_x * avail_w if max_x > min_x + EPS else width / 2
        ty = edge + (sy - min_y) / span_y * avail_h if max_y > min_y + EPS else height / 2
        return tx, ty

    # Identify host ICs for 2-pin passives/inductors/crystals so satellites stay beside their source pins.
    ics = {r for r, p in parts.items() if p.get('pinCount', len(p['geometry']['pads'])) >= 3}
    by_net = {}
    for ic in ics:
        for net in set((parts[ic].get('pinNets') or {}).values()):
            if net and not re.fullmatch(r'[ADP]?GND|VSS[AD]?', net, re.I):
                by_net.setdefault(net, []).append(ic)
    host = {}
    for r, p in parts.items():
        if r in ics or r in poses:
            continue
        sx, sy = p['posMm']
        candidates_ic = []
        for net in set((p.get('pinNets') or {}).values()):
            if not net or net not in by_net:
                continue
            is_pwr = 1 if power(net) else 0
            for ic in by_net[net]:
                hx, hy = parts[ic]['posMm']
                d = hypot(sx - hx, sy - hy)
                if d <= 14.0:
                    ic_rank = 0 if (parts[ic].get('isMcu') or parts[ic].get('module') == 'power_regulator' or parts[ic].get('pinCount', len(parts[ic]['geometry']['pads'])) >= 6) else 1
                    candidates_ic.append((is_pwr, ic_rank, round(d, 6), ic, sx - hx, sy - hy))
        if candidates_ic:
            candidates_ic.sort()
            _, _, d, ic, dx, dy = candidates_ic[0]
            host[r] = (ic, dx, dy, d)

    def _side_edge_shift(r):
        tx, ty = scaled_center(r)
        a = parts[r]['rotation'] % 360
        l, t, u, b = transform(parts[r]['geometry']['box'], 0, 0, a)
        vec = side_entry_vector(r, parts[r])
        rx, ry = rotate(vec, a)
        ox, oy = int(round(rx)), int(round(ry))
        best_d = 1e9
        if ox in (-1, 1):
            x_opts = anchors(edge - l, width - edge - u, [], grid)
            if not x_opts:
                return round(best_d, 4)
            fx = x_opts[0] if ox == -1 else x_opts[-1]
            for y in anchors(edge - t, height - edge - b, [ty] + [v for q in occupied for v in (q[3] + gap - t, q[1] - gap - b)], grid):
                rect = fx + l, y + t, fx + u, y + b
                if not any(conflict(rect, q, gap) for q in occupied) and (not c.get('profile') or fits(rect)):
                    best_d = min(best_d, hypot(fx - tx, y - ty))
        elif oy in (-1, 1):
            y_opts = anchors(edge - t, height - edge - b, [], grid)
            if not y_opts:
                return round(best_d, 4)
            fy = y_opts[0] if oy == -1 else y_opts[-1]
            for x in anchors(edge - l, width - edge - u, [tx] + [v for q in occupied for v in (q[2] + gap - l, q[0] - gap - u)], grid):
                rect = x + l, fy + t, x + u, fy + b
                if not any(conflict(rect, q, gap) for q in occupied) and (not c.get('profile') or fits(rect)):
                    best_d = min(best_d, hypot(x - tx, fy - ty))
        return round(best_d, 4)

    def order(r):
        l, t, u, b = parts[r]['geometry']['box']
        area = (u - l) * (b - t)
        if r in side_conns:
            return (-1, _side_edge_shift(r), -area, r)
        if r in ics or area >= 8.0:
            return (0, -area, r)
        if r in host:
            return (1, host[r][3], -area, r)
        return (2, -area, r)

    rules = c.get('proximity', ())
    corners = {tuple(pt) for ring in (c.get('profile') or {}).get('rings', []) for pt in ring}
    if 'mechanical' in c:
        corners = set()

    for r in placement_order(parts.keys() - poses.keys(), rules, order, poses):
        g = parts[r]['geometry']
        active = list(active_rules(parts, r, rules, poses))
        if r in host and host[r][0] in poses:
            ic, dx, dy, _ = host[r]
            hx, hy, ha = poses[ic]
            delta_rot = (ha - parts[ic]['rotation']) % 360
            rdx, rdy = rotate((dx, dy), delta_rot)
            scale = min(1.0, max(0.85, (kx + ky) / 2))
            tx, ty = hx + rdx * scale, hy + rdy * scale
        else:
            tx, ty = scaled_center(r)

        orig_rot = parts[r]['rotation'] % 360
        rots = sorted(c['rotations'], key=lambda a: (a % 360 != orig_rot, abs(((a - orig_rot + 180) % 360) - 180)))
        is_side = r in side_conns
        best = None
        for a in rots:
            rot_pen = 0.0 if a % 360 == orig_rot else (1.5 if is_side else 1.2)
            l, t, u, b = transform(g['box'], 0, 0, a)
            left, top, right, bottom = transform(g['padBox'], 0, 0, a) if r in c['overhang'] else (l, t, u, b)
            x0, x1 = edge - left, width - edge - right
            y0, y1 = edge - top, height - edge - bottom
            centers = []
            for rule, pin, (px, py) in active:
                dxp, dyp = datum(parts, r, pin, (0, 0, a))
                cx, cy = px - dxp, py - dyp
                limit = rule['maxDistanceMm']
                x0, x1 = max(x0, cx - limit), min(x1, cx + limit)
                y0, y1 = max(y0, cy - limit), min(y1, cy + limit)
                centers.append((rule, (cx, cy)))
            if x0 > x1 + 2 * EPS or y0 > y1 + 2 * EPS:
                continue
            ct_x = min(max(tx, x0), x1)
            ct_y = min(max(ty, y0), y1)
            xe = [ct_x] + [v for q in occupied for v in (q[2] + gap - l, q[0] - gap - u)]
            ye = [ct_y] + [v for q in occupied for v in (q[3] + gap - t, q[1] - gap - b)]
            if is_side:
                vec = side_entry_vector(r, parts[r])
                rx, ry = rotate(vec, a)
                ox, oy = int(round(rx)), int(round(ry))
                if ox == -1:
                    xe.append(x0)
                    ct_x = x0
                elif ox == 1:
                    xe.append(x1)
                    ct_x = x1
                elif oy == -1:
                    ye.append(y0)
                    ct_y = y0
                elif oy == 1:
                    ye.append(y1)
                    ct_y = y1
            if corners:
                xe.extend(v for x, _ in corners for v in (x + edge - left, x - edge - right))
                ye.extend(v for _, y in corners for v in (y + edge - top, y - edge - bottom))
            if active:
                xe.extend(pt[0] for _, pt in centers)
                ye.extend(pt[1] for _, pt in centers)
            xs = sorted(anchors(x0, x1, xe, grid), key=lambda v: (round(abs(v - ct_x), 7), v))
            ys = sorted(anchors(y0, y1, ye, grid), key=lambda v: (round(abs(v - ct_y), 7), v))
            for y in ys:
                if not is_side and best and abs(y - ty) + rot_pen > best[0][0] + EPS:
                    break
                spans = [(q[0], q[2]) for q in occupied if y + b - q[1] + gap > EPS and q[3] - (y + t) + gap > EPS]
                for x in xs:
                    edge_pen = 0.0
                    if is_side:
                        md = mating_edge_distance(r, parts[r], (x, y, a), c['size']) or 0.0
                        edge_pen = max(0.0, md - edge) * 6.0
                    cost = hypot(x - tx, y - ty) + rot_pen + edge_pen
                    key = (round(cost, 7), y, x)
                    if best and key >= best[0]:
                        if not is_side and abs(x - tx) + rot_pen > best[0][0] + EPS:
                            break
                        continue
                    if any(x + u - lo + gap > EPS and hi - (x + l) + gap > EPS for lo, hi in spans):
                        continue
                    rect = x + l, y + t, x + u, y + b
                    if c.get('profile') and not fits((x + left, y + top, x + right, y + bottom)):
                        continue
                    if check_mating:
                        if any(conflict(rect, q, 0.0) for q in corridors):
                            continue
                        corr = mating_corridor(r, parts[r], (x, y, a), c['size'])
                        if corr and any(conflict(corr, q, 0.0) for q in occupied):
                            continue
                    if active and any(distance(rule, (x, y), pt) > rule['maxDistanceMm'] + EPS for rule, pt in centers):
                        continue
                    best = (key, (x, y, a), rect)
            if best and best[0][0] <= 0.25:
                break
        if best:
            poses[r] = best[1]
            occupied.append(best[2])
            if check_mating:
                corr = mating_corridor(r, parts[r], best[1], c['size'])
                if corr:
                    corridors.append(corr)
    return poses


def fit_project(path, config, shrink=None, check_only=False, replacements=None):
    if not isinstance(config,dict):
        raise ValueError('约束应为 JSON 对象')
    if shrink is not None and (not isinstance(shrink,dict) or not isinstance(shrink.get('keptRefs'),list)):
        raise ValueError('裁剪计划缺少 keptRefs 数组')
    selected = None if shrink is None else shrink['keptRefs']
    path = board_source(path,shrink.get('boardUuid') if shrink else None)
    board,parts,source_id,board_uid = project_geometry(path,selected,replacements)
    if shrink and shrink.get('sourceId')!=source_id:
        raise ValueError('裁剪计划来源不匹配，请用当前工程重新执行 prune')
    if shrink and shrink.get('originalBoardMm') != board:
        raise ValueError('裁剪计划与源板尺寸不符')
    raw = dict(config)
    if shrink:
        if shrink.get('targetSizeMm'):
            raw.setdefault('size',shrink['targetSizeMm'])
        if shrink.get('maxHeightMm') is not None:
            raw.setdefault('maxHeight',shrink['maxHeightMm'])
    c = constraints(raw,parts,[board['width'],board['height']],board)
    original = {r:(*p['posMm'],p['rotation']) for r,p in parts.items()}
    trials = [('original',original)]
    if not check_only:
        trials.extend((name,pack(parts,c,i)) for i,name in enumerate(('rows','columns','longest')))
        trials.append(('sourceCompact',source_compact(parts,c)))
        if any(p.get('module')=='headers_connectors' and r not in c['fixed']
               for r,p in parts.items()):
            trials.extend((name,pack(parts,c,i,'horizontal')) for i,name in enumerate(('alignedAcross','alignedAcrossColumns')))
            trials.extend((name,pack(parts,c,i,True)) for i,name in enumerate(('alignedRows','alignedColumns')))
    offsets = pin_offsets(parts)
    candidates = []

    def legal(ref,pose,current):
        rect = transform(parts[ref]['geometry']['box'],*pose)
        limit = transform(parts[ref]['geometry']['padBox'],*pose) if ref in c['overhang'] else rect
        if not inside(limit,c) or any(conflict(rect,q,c['gap']) for q in c['keepouts']):
            return False
        for rule,pin,peer in active_rules(parts,ref,c.get('proximity',()),current):
            if distance(rule,datum(parts,ref,pin,pose),peer)>rule['maxDistanceMm']+EPS:
                return False
        if any(conflict(rect,transform(parts[r]['geometry']['box'],*pos),c['gap'])
               for r,pos in current.items() if r!=ref):
            return False
        if c.get('matingClearance', True):
            corr = mating_corridor(ref, parts[ref], pose, c['size'])
            if corr:
                if any(conflict(corr, q, 0.0) for q in c['keepouts']):
                    return False
                if any(conflict(corr, transform(parts[r]['geometry']['box'], *pos), 0.0)
                       for r, pos in current.items() if r != ref):
                    return False
                old_pose = current.get(ref)
                if old_pose is not None:
                    old_d = mating_edge_distance(ref, parts[ref], old_pose, c['size']) or 0.0
                    new_d = mating_edge_distance(ref, parts[ref], pose, c['size']) or 0.0
                    if old_d <= c['edge'] + 2.5 and new_d > max(old_d, c['edge'] + 2.5) + EPS:
                        return False
            for r, pos in current.items():
                if r == ref:
                    continue
                other_corr = mating_corridor(r, parts[r], pos, c['size'])
                if other_corr and conflict(rect, other_corr, 0.0):
                    return False
        return True

    for name,poses in trials:
        issues,boxes = validate(parts,c,poses)
        if any(poses==prev['poses'] for prev in candidates):
            continue
        candidates.append(dict(method=name,poses=poses,boxes=boxes,issues=issues,
                               hpwlMm=hpwl(offsets,poses) if len(poses)==len(parts) else None))
    if not check_only:
        for candidate in list(candidates):
            if candidate['issues']:
                continue
            def allowed(r,pose,current):
                if candidate['method'].startswith('aligned') and parts[r].get('module')=='headers_connectors':
                    box = transform(parts[r]['geometry']['box'],*pose)
                    if vertical_internal(parts[r],box,c['size']):
                        return False
                return legal(r,pose,current)
            poses = improve(parts,offsets,candidate['poses'],c,allowed)
            score = hpwl(offsets,poses)
            if score>=candidate['hpwlMm'] or any(x['poses']==poses for x in candidates):
                continue
            issues,boxes = validate(parts,c,poses)
            if not issues:
                candidates.append(dict(method=candidate['method']+'+refine',poses=poses,
                                       boxes=boxes,issues=[],hpwlMm=score))
    if c.get('proximity'):
        for candidate in candidates:
            candidate['proximity'] = []
            for rule in c['proximity']:
                d = measure(parts,rule,candidate['poses'])
                candidate['proximity'].append(dict(rule,distanceMm=None if d is None else round(d,5),
                    passed=d is not None and d<=rule['maxDistanceMm']+EPS))
    candidates.sort(key=lambda x:(bool(x['issues']),-len(x['poses']),len(x['issues']),x['hpwlMm'] or 0))
    if not check_only and not candidates[0]['issues'] and any(
            'assemblyBox' in p['geometry'] for p in parts.values()):
        from src.project.silkscreen import spread, overlap_count, reserve_labels
        best = candidates[0]
        budget = best['hpwlMm']*1.06+1
        def rank(item):
            vertical = sum(vertical_internal(parts[r],box,c['size']) for r,box in item['boxes'].items())
            return vertical,item['hpwlMm']
        best = min((v for v in candidates if not v['issues'] and v['hpwlMm']<=budget),key=rank)
        candidates.insert(0,candidates.pop(candidates.index(best)))
        poses = spread(parts,best['poses'],c,legal)
        spaced = reserve_labels(parts,poses,c,legal)
        if hpwl(offsets,spaced)<=budget:
            poses = spaced
        issues,boxes = validate(parts,c,poses)
        score = hpwl(offsets,poses)
        if (not issues and poses!=best['poses'] and score<=budget
                and overlap_count(parts,poses)<=overlap_count(parts,best['poses'])):
            improved = dict(method=best['method']+'+silk',poses=poses,boxes=boxes,
                            issues=[],hpwlMm=score)
            if c.get('proximity'):
                improved['proximity'] = [dict(rule,distanceMm=round(measure(parts,rule,poses),5),
                                              passed=True) for rule in c['proximity']]
            candidates.insert(0,improved)
    target = 'source' if c['size']==(board['width'],board['height']) else 'newRectangle'
    warnings = []
    if target=='newRectangle' and (board.get('profile') or board.get('outlineError')):
        warnings.append('目标尺寸已改变，使用新矩形。未迁移源板缺口、圆角或开槽，请重新设置机械禁布区。')
    recorded = dict(c)
    if 'mechanical' in c:
        target = 'mechanical'
        recorded['keepouts'] = raw.get('keepouts',[])
        warnings = ['按 mechanical 重建板框和安装孔，请复核原板的其他槽孔。']
    if 'anchors' in c:
        # Save only absolute inputs under fixed. A reader recomputes relative
        # poses independently and validates the candidate against them.
        recorded['fixed'] = {r:v for r,v in c['fixed'].items() if r not in c['anchors']}
    return dict(**replacement_info(parts),sourceId=source_id,boardUuid=board_uid,outlineMode=target,warnings=warnings,keptRefs=sorted(parts),sizeMm=c['size'],componentCount=len(parts),constraints=recorded,
                feasible=not candidates[0]['issues'],candidates=candidates)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py fit')
    parser.add_argument('path',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--constraints',type=Path)
    parser.add_argument('--plan',type=Path)
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--out',type=Path)
    parser.add_argument('--replacements',type=Path)
    parser.add_argument('--corner-radius',type=float,help='板框圆角半径（mm，如 2.0）')
    parser.add_argument('--mounting-holes',choices=('M1.6','M2'),help='四角固定孔规格（如 M2）')
    parser.add_argument('--default-mechanical',action='store_true',help='默认启用 R2.0 圆角与四角 M2 固定孔')
    args = parser.parse_args(argv)
    try:
        config = json.loads(args.constraints.read_text('utf-8-sig')) if args.constraints else {}
        if args.default_mechanical or args.corner_radius is not None or args.mounting_holes is not None:
            mech = dict(config.get('mechanical') or {})
            if args.default_mechanical:
                mech.setdefault('cornerRadiusMm',2.0)
                mech.setdefault('screw','M2')
            if args.corner_radius is not None:
                mech['cornerRadiusMm'] = args.corner_radius
            if args.mounting_holes is not None:
                mech['screw'] = args.mounting_holes
            config['mechanical'] = mech
        shrink = json.loads(args.plan.read_text('utf-8-sig')) if args.plan else None
        report = fit_project(board_source(args.path,args.board),config,shrink,args.check_only,args.replacements)
        if args.out:
            with args.out.open('x',encoding='utf8') as f:
                json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
            report = dict(out=str(args.out),outlineMode=report['outlineMode'],warnings=report['warnings'],feasible=report['feasible'],componentCount=report['componentCount'],
                          issues=report['candidates'][0]['issues'])
        print(json.dumps(report,ensure_ascii=False,separators=(',',':'),allow_nan=False))
        return 0 if report['feasible'] else 1
    except (OSError,ValueError,KeyError,TypeError,BadZipFile) as exc:
        parser.error(str(exc))
