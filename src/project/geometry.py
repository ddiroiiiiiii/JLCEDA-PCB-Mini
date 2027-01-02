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
    if not path:
        return []
    if isinstance(path[0],list):
        return [v for segment in path for v in vertices(segment)]
    if path[0]=='R':
        x,y,w,h = path[1:5]
        if any(path[5:]):
            raise ValueError('暂不支持旋转或圆角矩形封装')
        return [(x*MM,-y*MM),((x+w)*MM,(-y+abs(h))*MM)]
    nums = [v for v in path if v!='L']
    if len(nums)%2 or not all(type(n) in (float,int) for n in nums):
        raise ValueError('暂不支持曲线封装外形，请提供矩形包络')
    return [(x*MM,-y*MM) for x,y in zip(nums[::2],nums[1::2])]


# Native slot clearances in mm, measured from the feature boundary.
SLOT_TRACK = .300
SLOT_RING = .152
SLOT_DRILL = .176


def mechanical_paths(kind, v):
    from src.project.outline import parse_path, TOL
    if kind == 'HOLE':
        radius = v.get('radius')
        if radius is None:
            radius = v['diameter']/2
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


def footprint(rows):
    from src.project.outline import parse_path, TOL
    body, pads, ink = [], [], []
    slots = []
    ink_boxes = []
    unknown = False
    for kind, _, v in rows:
        if kind=='HOLE' or (kind=='FILL' and v.get('layerId')==12):
            slots.extend(mechanical_paths(kind,v))
        if kind in ('POLY','FILL') and v.get('layerId')==48:
            body.extend(vertices(v.get('path')))
        if v.get('layerId') in (3,4) and kind in ('POLY','FILL','LINE','ARC'):
            try:
                paths = v['path']
                for path in paths if isinstance(paths[0],list) else [paths]:
                    margin = (v.get('width') or 0)*MM/2
                    if path[0]=='CIRCLE':
                        _,cx,cy,radius = path
                        points = [(cx,cy)]
                        margin += radius*MM
                    else:
                        points,curved = parse_path(path)
                        if curved:
                            margin += TOL
                    start = len(ink)
                    for x,y in points:
                        ink.extend([(x*MM-margin,-y*MM-margin),(x*MM+margin,-y*MM+margin)])
                    ink_boxes.append(bounds(ink[start:]))
            except (KeyError,ValueError,IndexError,TypeError):
                unknown = True
        if kind!='PAD':
            continue
        shape = v['defaultPad']
        pad_type = shape.get('padType')
        if v.get('specialPad'):
            raise ValueError('不支持的焊盘形状')
        x = (v['centerX']+v.get('padOffsetX',0))*MM
        y = -(v['centerY']+v.get('padOffsetY',0))*MM
        angle = v.get('padAngle',0)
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
        else:
            w,h = shape['width']*MM,shape['height']*MM
            if min(w,h)<=0 or pad_type not in ('RECT','OVAL','ELLIPSE'):
                raise ValueError('不支持的焊盘形状')
            box = transform((-w/2,-h/2,w/2,h/2),x,y,angle)
        pads.append(dict(pin=str(v['num']),center=[x,y],box=box,layer=v.get('layerId'),
                         width=w,height=h,angle=angle,shape=pad_type,
                         plated=v.get('plated',False),drill=(v.get('hole') or {}).get('width',0)*MM))
    if not body or not pads:
        raise ValueError('缺少 48 层外形或焊盘')
    outline = bounds(body)
    if outline[2]<=outline[0] or outline[3]<=outline[1]:
        raise ValueError('器件外形无面积')
    padbox = bounds(pt for p in pads for pt in (p['box'][:2],p['box'][2:]))
    box = bounds([outline[:2],outline[2:],padbox[:2],padbox[2:]])
    result = dict(body=outline,padBox=padbox,box=box,pads=pads)
    if slots:
        result['slots'] = slots
    if ink:
        result['inkBoxes'] = ink_boxes
        result['assemblyBox'] = bounds([box[:2],box[2:],*ink])
    if unknown:
        result['unknownSilk'] = True
    return result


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
            if fp not in cache:
                cache[fp] = footprint(docs['FOOTPRINT',fp])
            p['geometry'] = cache[fp]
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
