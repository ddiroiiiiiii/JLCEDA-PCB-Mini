"""Rectangular local placement envelopes, relative to the footprint origin (mm, y down)."""
import json
import math
from contextvars import ContextVar
from copy import deepcopy
from uuid import uuid4
from src.project.inspect import fingerprint

# infer_constraints reads geometry internally. Limit its override to the current call.
inference_replacements = ContextVar('inference_replacements', default=None)
from src.project.inspect import MM, load_project, inspect_docs


def mil(mm):
    return round(mm / .0254, 5)


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'))


def uid():
    return uuid4().hex[:16]


def finite(value, label):
    if type(value) not in (float,int) or not math.isfinite(value):
        raise ValueError(f'{label} 必须为有限数')
    return value


def bounds(points):
    xs,ys = zip(*points)
    return tuple(round(finite(v,'坐标'),7) for v in (min(xs),min(ys),max(xs),max(ys)))


def rotate(point, angle):
    x,y = point
    a = math.radians(finite(angle,'角度'))
    return x*math.cos(a)+y*math.sin(a), y*math.cos(a)-x*math.sin(a)


def place_point(point, x, y, angle, side='T'):
    lx, ly = point
    dx, dy = rotate((lx, -ly if side == 'B' else ly), angle)
    return x + dx, y + dy


def is_through_hole(geom):
    return bool(geom.get('slots')) or any(
        p.get('layer') == 12 or (p.get('drill') or 0) > 0 for p in geom.get('pads', ()))


def placement_sides(parts, sides=None):
    return {r: (sides or {}).get(r, p.get('layer', 'T')) for r, p in parts.items()}


def transform(rect, x, y, angle, side='T'):
    l,t,r,b = rect
    return bounds(place_point((i,j),x,y,angle,side) for i in (l,r) for j in (t,b))


def vertices(path):
    from src.project.outline import parse_path, TOL
    if not path:
        return []
    if isinstance(path[0],list):
        return [v for segment in path for v in vertices(segment)]
    if path[0]=='CIRCLE':
        if len(path)<4:
            raise ValueError('圆外形路径不完整')
        _,cx,cy,radius = path[:4]
        r = finite(radius,'圆半径')*MM
        if r<=0:
            raise ValueError('圆外形半径无效')
        x,y = finite(cx,'x')*MM,-finite(cy,'y')*MM
        return [(x-r,y-r),(x+r,y+r)]
    if path[0]=='R':
        x,y,w,h = path[1:5]
        extra = path[5:]
        if extra:
            if not (len(extra)>=2 and extra[0]==0 and isinstance(extra[1],(int,float)) and extra[1]>=0):
                if any(extra):
                    raise ValueError('暂不支持旋转或圆角矩形封装')
        return [(x*MM,-y*MM),((x+w)*MM,(-y+abs(h))*MM)]
    if any(t in ('ARC','A') for t in path):
        pts,curved = parse_path(path)
        margin = TOL if curved else 0
        out = []
        for px,py in pts:
            x,y = finite(px,'x')*MM,-finite(py,'y')*MM
            out.extend([(x-margin,y-margin),(x+margin,y+margin)] if margin else [(x,y)])
        return out
    nums = [v for v in path if v!='L']
    if len(nums)%2 or not all(type(n) in (float,int) for n in nums):
        raise ValueError('暂不支持曲线封装外形，请提供矩形包络')
    return [(x*MM,-y*MM) for x,y in zip(nums[::2],nums[1::2])]


def _primitive_points(kind, v, *, include_width=False):
    from src.project.outline import parse_path, TOL
    width_margin = ((v.get('width') or 0)*MM/2) if include_width else 0
    raw = v.get('path')
    if raw:
        paths = raw if isinstance(raw[0], list) else [raw]
    elif kind in ('LINE','ARC') and all(k in v for k in ('startX','startY','endX','endY')):
        seg = [v['startX'],v['startY']]
        if kind=='ARC':
            seg += ['ARC',v['angle']]
        seg += [v['endX'],v['endY']]
        paths = [seg]
    else:
        return []
    out = []
    for path in paths:
        if path[0]=='CIRCLE':
            _,cx,cy,radius = path[:4]
            m = width_margin + finite(radius,'圆半径')*MM
            x,y = finite(cx,'x')*MM,-finite(cy,'y')*MM
            out.extend([(x-m,y-m),(x+m,y+m)])
        elif path[0]=='R' and not include_width:
            out.extend(vertices(path))
        else:
            pts,curved = parse_path(path)
            m = width_margin + (TOL if curved else 0)
            for px,py in pts:
                x,y = finite(px,'x')*MM,-finite(py,'y')*MM
                out.extend([(x-m,y-m),(x+m,y+m)] if m else [(x,y)])
    return out


# Native slot clearances in mm, measured from the feature boundary.
SLOT_TRACK = .300
SLOT_RING = .152
SLOT_DRILL = .176


def mechanical_paths(kind, v):
    from src.project.outline import parse_path, TOL
    if kind == 'HOLE':
        if v.get('path'):
            path = v['path']
            paths = path if isinstance(path[0], list) else [path]
        else:
            radius = v.get('radius')
            if radius is None:
                dia = v.get('diameter', v.get('holeDiameter'))
                if dia is None and isinstance(v.get('hole'), dict):
                    dia = v['hole'].get('width') or v['hole'].get('diameter')
                if dia is None:
                    raise ValueError('机械孔缺少直径')
                radius = dia/2
            paths = [['CIRCLE', v.get('centerX', v.get('x')), v.get('centerY', v.get('y')), radius]]
    else:
        path = v['path']
        paths = path if isinstance(path[0], list) else [path]
    for path in paths:
        if path[0] == 'CIRCLE':
            _, x, y, radius = path
            if finite(radius, '孔半径') <= 0:
                raise ValueError('机械孔半径无效')
            points, margin = [(x,y)], radius*MM
        else:
            points, curved = parse_path(path)
            margin = TOL if curved else 0
        yield ([(finite(x,'x')*MM,-finite(y,'y')*MM) for x,y in points], margin)


def placed_slots(geometry, pose, side='T'):
    from shapely.geometry import Point, Polygon
    for points, margin in geometry.get('slots', ()):
        coords = [place_point(p,*pose,side) for p in points]
        shape = Point(coords[0]) if len(coords)==1 else Polygon(coords)
        if not shape.is_valid or shape.is_empty:
            raise ValueError('机械槽轮廓无效')
        yield shape, margin


def _pad_shape_box(shape, v, x, y, angle):
    from src.project.outline import parse_path, TOL
    if not isinstance(shape, dict):
        raise ValueError('不支持的焊盘形状')
    pad_type = shape.get('padType')
    if pad_type=='POLYGON':
        raw_path = shape.get('path')
        if not raw_path:
            raise ValueError('不支持的焊盘形状')
        poly_pts = []
        margin = 0
        for path in raw_path if isinstance(raw_path[0],list) else [raw_path]:
            pts,curved = parse_path(path)
            if curved:
                margin = max(margin,TOL)
            poly_pts.extend((finite(px,'x')*MM,-finite(py,'y')*MM) for px,py in pts)
        if not poly_pts:
            raise ValueError('不支持的焊盘形状')
        if angle:
            cx0,cy0 = v['centerX']*MM,-v['centerY']*MM
            poly_pts = [(cx0+dx,cy0+dy) for dx,dy in (rotate((px-cx0,py-cy0),angle) for px,py in poly_pts)]
        l,t,r,b = bounds(poly_pts)
        box = (round(l-margin,7),round(t-margin,7),round(r+margin,7),round(b+margin,7))
        w,h = round(box[2]-box[0],7),round(box[3]-box[1],7)
        if min(w,h)<=0:
            raise ValueError('不支持的焊盘形状')
        return box, w, h, pad_type
    if pad_type in ('ROUND','CIRCLE'):
        dia = shape.get('diameter', shape.get('width'))
        w = (shape.get('width') if shape.get('width') is not None else dia)*MM
        h = (shape.get('height') if shape.get('height') is not None else dia)*MM
        norm_type = 'ELLIPSE'
    else:
        if pad_type not in ('RECT','OVAL','ELLIPSE') or 'width' not in shape or 'height' not in shape:
            raise ValueError('不支持的焊盘形状')
        w,h = shape['width']*MM,shape['height']*MM
        norm_type = pad_type
    if min(w,h)<=0:
        raise ValueError('不支持的焊盘形状')
    return transform((-w/2,-h/2,w/2,h/2),x,y,angle), w, h, norm_type


def _has_area(pts):
    if not pts:
        return False
    b = bounds(pts)
    return b[2] > b[0] and b[3] > b[1]


def footprint(rows):
    body, pads, ink = [], [], []
    slots = []
    ink_boxes = []
    unknown = False
    for kind, _, v in rows:
        if kind=='HOLE' or (kind=='FILL' and v.get('layerId')==12):
            slots.extend(mechanical_paths(kind,v))
        if v.get('layerId')==48 and kind in ('POLY','FILL','LINE','ARC'):
            body.extend(_primitive_points(kind,v,include_width=False))
        if v.get('layerId') in (3,4) and kind in ('POLY','FILL','LINE','ARC'):
            try:
                pts = _primitive_points(kind,v,include_width=True)
                if pts:
                    ink.extend(pts)
                    ink_boxes.append(bounds(pts))
            except (KeyError,ValueError,IndexError,TypeError):
                unknown = True
        if kind!='PAD':
            continue
        shape = v.get('defaultPad')
        x = (v['centerX']+v.get('padOffsetX',0))*MM
        y = -(v['centerY']+v.get('padOffsetY',0))*MM
        angle = v.get('padAngle',0)
        box, w, h, pad_type = _pad_shape_box(shape, v, x, y, angle)
        special = v.get('specialPad')
        if special:
            if not isinstance(special, list):
                raise ValueError('不支持的焊盘形状')
            boxes = [box]
            for sp in special:
                if not isinstance(sp, dict):
                    raise ValueError('不支持的焊盘形状')
                sp_shape = sp.get('pad') if isinstance(sp.get('pad'), dict) else sp
                sp_box, _, _, _ = _pad_shape_box(sp_shape, v, x, y, angle)
                boxes.append(sp_box)
            box = bounds(pt for b in boxes for pt in (b[:2], b[2:]))
            w, h = round(box[2]-box[0], 7), round(box[3]-box[1], 7)
        pads.append(dict(pin=str(v['num']),center=[x,y],box=box,layer=v.get('layerId'),
                         width=w,height=h,angle=angle,shape=pad_type,
                         plated=v.get('plated',False),drill=(v.get('hole') or {}).get('width',0)*MM))
    slot_pts = [(px+dx, py+dy) for pts, margin in slots for px, py in pts
                for dx, dy in ((-margin, -margin), (margin, margin))]
    fallback = None
    mechanical_only = False
    if pads:
        padbox = bounds(pt for p in pads for pt in (p['box'][:2],p['box'][2:]))
        if _has_area(body):
            outline = bounds(body)
        elif _has_area(ink):
            outline = bounds([padbox[:2], padbox[2:], *slot_pts, *ink])
            fallback = 'silkscreen'
        else:
            pts = [padbox[:2], padbox[2:], *slot_pts]
            outline = bounds(pts)
            fallback = 'pads+slots' if slot_pts else 'pads'
    else:
        if _has_area(body):
            outline = bounds(body)
            fallback = 'body'
        elif _has_area(slot_pts):
            outline = bounds(slot_pts)
            fallback = 'hole'
        elif _has_area(ink):
            outline = bounds(ink)
            fallback = 'silkscreen'
        elif body or slots or ink:
            raise ValueError('器件外形无面积')
        else:
            raise ValueError('缺少 48 层外形或焊盘')
        padbox = bounds(slot_pts) if _has_area(slot_pts) else outline
        mechanical_only = True
    if outline[2]<=outline[0] or outline[3]<=outline[1]:
        raise ValueError('器件外形无面积')
    box = bounds([outline[:2],outline[2:],padbox[:2],padbox[2:]])
    result = dict(body=outline,padBox=padbox,box=box,pads=pads)
    if slots:
        result['slots'] = slots
    if ink:
        result['inkBoxes'] = ink_boxes
        result['assemblyBox'] = bounds([box[:2],box[2:],*ink])
    if unknown:
        result['unknownSilk'] = True
    if fallback:
        result['fallbackOutline'] = fallback
    if mechanical_only:
        result['mechanicalOnly'] = True
    return result


def collect_geometry_warnings(parts):
    """Return deduplicated dirty-data fallback warnings collected from parts."""
    out = []
    for ref in sorted(parts):
        for msg in parts[ref].get('geometryWarnings', ()):
            if msg not in out:
                out.append(msg)
    return out


def replacement_info(parts):
    changed = {r: (p['package'], p['geometry']) for r,p in parts.items() if p.get('replaced')}
    for r in changed:
        if parts[r].get('resolvedPins'):
            changed[r] += (parts[r]['pinNets'],)
    return dict(replacedRefs=sorted(changed), replacementsId=fingerprint(changed)) if changed else {}


def project_geometry(path, kept_refs=None, replacements=None, *, selection=None):
    if kept_refs is not None:
        selection = kept_refs
    if replacements is None:
        replacements = inference_replacements.get()
    title, docs = load_project(path)
    report = inspect_docs(title,docs)
    if not report['hasPcb'] or not report['boardMm']:
        raise ValueError('需要有板框的 PCB')
    parts = {p['ref']:p for p in report['components']}
    if selection is not None:
        unknown = set(selection)-parts.keys()
        if not selection or unknown:
            raise ValueError(f'裁剪清单为空或含未知器件 {sorted(unknown)}')
        parts = {r:parts[r] for r in sorted(selection)}
    cache = {}
    for ref,p in parts.items():
        fp = p['footprint']
        if p['layer'] not in ('T','B') or p['posMm'] is None:
            raise ValueError(f'{ref} 需要有坐标的顶面或底面器件')
        try:
            if ('FOOTPRINT', fp) not in docs:
                raise ValueError(f'缺少封装文档 {fp or "(空)"}')
            if fp not in cache:
                cache[fp] = footprint(docs['FOOTPRINT',fp])
            g = cache[fp]
            p['geometry'] = g
            if g.get('mechanicalOnly'):
                fb = g.get('fallbackOutline')
                via = {'body':'48层外形','hole':'机械孔','silkscreen':'丝印轮廓'}.get(fb, fb)
                p['geometryWarnings'] = [f'{ref} 封装 {fp} 无电气焊盘，已按纯机械/标识器件（{via}）兼容']
            elif g.get('fallbackOutline'):
                via = '丝印与焊盘外包络' if g['fallbackOutline'] == 'silkscreen' else '焊盘外包络'
                p['geometryWarnings'] = [f'{ref} 封装 {fp} 缺少 48 层外形，已按{via}兼容']
        except (KeyError,ValueError,TypeError) as exc:
            raise ValueError(f'{ref} 封装 {fp} 解析失败：{exc}') from exc
    if replacements is not None:
        from src.parts.shrink import load_replacements
        approved = load_replacements(replacements, expected_source_id=report['sourceId'],
                                     expected_board_uuid=report['boardUuid'])
        unknown = approved.keys() - {p['ref'] for p in report['components']}
        if unknown:
            raise ValueError(f'替换清单包含未知位号 {sorted(unknown)}')
        for ref in approved.keys() & parts.keys():
            item = approved[ref]
            g = deepcopy(item['targetGeometry'])
            old = {p['pin'] for p in parts[ref]['geometry']['pads']}
            new = {p['pin'] for p in g['pads']}
            if item.get('resolved') is True:
                mapping = item['pinMap']
                nets = parts[ref]['pinNets']
                if (mapping.keys()!=old or not nets.keys()<=old or
                        len(set(mapping.values()))!=len(old) or not set(mapping.values())<=new):
                    raise ValueError(f'{ref} pinMap 与源板或新封装不匹配')
                remapped = dict.fromkeys(sorted(new),'')
                remapped.update({mapping[n]:net for n,net in nets.items()})
                parts[ref].update(pinNets=remapped, resolvedPins=True, footprint=item['resolvedFootprintUuid'],
                                  lcsc=item['resolvedLcsc'], mpn=item['resolvedMpn'])
            elif not old <= new:
                raise ValueError(f'{ref} 替换丢失引脚')
            parts[ref] = dict(parts[ref], geometry=g, package=item['targetPackage'], replaced=True)
    return report['boardMm'],parts,report['sourceId'],report['boardUuid']


def read_geometry(path, selection=None):
    board, parts, _, _ = project_geometry(path,selection)
    return board, parts
