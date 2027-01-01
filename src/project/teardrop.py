"""Native copper tapers and exact core-to-core clearance tests (mil, y up)."""
import math
from shapely.affinity import rotate
from shapely.geometry import LineString, Point, Polygon, box

from .geometry import uid
from .outline import MM, TOL, parse_path


def _net(obj):
    return obj.get('netName') or obj.get('net') or ''


def _ends(line):
    return [(line[k+'X'], line[k+'Y']) for k in ('start', 'end')]


def _core(obj):
    """Return geometry and round expansion radius; never approximate round caps."""
    if '_polygon' in obj:
        return obj['_polygon'], obj['_margin']
    if 'startX' in obj:
        return LineString(_ends(obj)), obj['width']/2
    x, y = obj['x'], obj['y']
    if 'diameter' in obj:
        return Point(x, y), obj['diameter']/2
    a, b = obj['width']/2, obj['height']/2
    if a == b and str(obj.get('shape')).upper() in ('ROUND', 'CIRCLE', 'ELLIPSE'):
        return Point(x, y), a
    return rotate(box(x-a, y-b, x+a, y+b), obj.get('angle') or 0, origin=(x, y)), 0


def _clear(core, radius, net, layer, obstacles, gap):
    return all((net and net == other) or (layer != 12 and level not in (12, layer))
               or core.distance(shape) >= radius + extra + gap
               for other, level, shape, extra in obstacles)


def _taper(center, end, r, half, length, scale):
    # Intersect the circle tangent with the track edge for a C1 quadratic.
    axis = (complex(*end)-center)
    axis /= abs(axis)
    tip = r + length*scale
    limit = math.sqrt(r*r-half*half)
    x = min(r*(.55 if scale == 1 else .78), limit*(.88 if scale == 1 else .96))
    y = math.sqrt(r*r-x*x)
    if y <= half:
        return None
    control = (r*r-half*y)/x
    if control >= tip:
        x = limit*.98
        y = math.sqrt(r*r-x*x)
        control = (r*r-half*y)/x
    if control >= tip:
        return None
    points = []
    for sign in (1, -1):
        for i in (range(5) if sign == 1 else range(4, -1, -1)):
            t = i/4
            z = center + axis*((1-t)**2*complex(x, sign*y)
                               + 2*t*(1-t)*complex(control, sign*half)
                               + t*t*complex(tip, sign*half))
            points.append((round(z.real, 4), round(z.imag, 4)))
    return Polygon(points)


def generate_teardrops(lines, vias, pads, *, clearance_mil=6.0, margin_mil=1.5,
                       board_polygon_mil=None, existing_teardrops=()):
    records = []
    counts = dict(viaCount=0, padCount=0, skippedClearance=0)
    obstacles = [(_net(o), o.get('layerId', 12), *_core(o)) for o in [*lines, *pads]]
    obstacles.extend((_net(v), 12, *_core(v)) for v in vias)
    seen = set()
    for item in existing_teardrops:
        v = item if isinstance(item, dict) else item[1]
        seen.add((*v['refs'], v['layerId']))
        if v.get('path'):
            obstacles.append((_net(v), v['layerId'], Polygon(parse_path(v['path'])[0]), 0))
    board = None
    if board_polygon_mil is not None:
        board = board_polygon_mil
        if not hasattr(board, 'covers'):
            board = Polygon(board)
        board = board.buffer(-clearance_mil)
    by_net = {}
    for line in lines:
        if _net(line) and line['layerId'] in (1, 2, *range(15, 47)):
            by_net.setdefault(_net(line), []).append(line)
    for kind, anchors in [('viaCount', vias), ('padCount', pads)]:
        for a in anchors:
            d = a['diameter'] if kind == 'viaCount' else min(a['width'], a['height'])
            center = complex(a['x'], a['y'])
            r = d/2
            for line in by_net.get(_net(a), []):
                layer, w = line['layerId'], line['width']
                key = a['id'], line['id'], layer
                if key in seen or (kind == 'padCount' and a['layerId'] not in (12, layer)):
                    continue
                near, far = sorted(_ends(line), key=lambda p: abs(complex(*p)-center))
                size = math.dist(near, far)
                if size < 4 or d <= 1.18*w or abs(complex(*near)-center) > r+1 or complex(*far) == center:
                    continue
                seen.add(key)
                length = min(size*.65, max(r*1.1, w*1.8), r*1.6)
                for scale in (1, .65):
                    poly = _taper(center, far, r, w/2, length, scale)
                    if poly is None or not poly.is_valid or poly.area <= 0:
                        continue
                    if board is not None and not board.covers(poly):
                        continue
                    if not _clear(poly, 0, _net(a), layer, obstacles, clearance_mil+margin_mil):
                        continue
                    coords = list(poly.exterior.coords)
                    path = [*coords[0], 'L', *(n for p in coords[1:] for n in p)]
                    records.append((dict(type='TEARDROP', id=uid()),
                                    dict(partitionId='', netName=_net(a), layerId=layer,
                                         path=path, groupId=0, refs=list(key[:2]), locked=False)))
                    obstacles.append((_net(a), layer, poly, 0))
                    counts[kind] += 1
                    break
                else:
                    counts['skippedClearance'] += 1
    return dict(records=records, count=len(records), **counts)


def apply_teardrops_to_rows(rows, *, pads=None, clearance_mil=6.0, margin_mil=1.5):
    lines, vias, anchors, existing = [], [], list(pads or ()), []
    board = None
    tolerance = 0
    for h, v in rows:
        kind = h['type']
        if kind == 'LINE':
            lines.append(dict(v, id=h['id']))
        elif kind == 'VIA':
            vias.append(dict(v, id=h['id'], x=v.get('x', v.get('centerX')),
                             y=v.get('y', v.get('centerY')), diameter=v.get('viaDiameter', v.get('diameter'))))
        elif kind == 'PAD':
            p = v.get('defaultPad') or v
            if p.get('padType') == 'POLYGON':
                paths = p['path']
                for path in paths if isinstance(paths[0], list) else [paths]:
                    points, curved = parse_path(path)
                    shape = rotate(Polygon(points), v.get('padAngle') or 0,
                                   origin=(v['centerX'], v['centerY']))
                    # Irregular copper blocks foreign tapers but has no known inscribed circle.
                    anchors.append(dict(v, id=h['id'], width=0, height=0, x=v['centerX'],
                                        y=v['centerY'], _polygon=shape, _margin=TOL/MM if curved else 0))
                continue
            anchors.append(dict(v, id=h['id'], x=v.get('centerX', v.get('x'))+(v.get('padOffsetX') or 0),
                                y=v.get('centerY', v.get('y'))+(v.get('padOffsetY') or 0),
                                width=p['width'], height=p['height'], shape=p.get('padType', v.get('shape')),
                                angle=v.get('padAngle', v.get('angle', 0))))
        elif kind == 'TEARDROP':
            existing.append(v)
        elif kind == 'POLY' and (v.get('layerId') == 11 or v.get('polyType') == 'BOARD_OUTLINE'):
            path = v['path']
            for ring in path if isinstance(path[0], list) else [path]:
                points, curved = parse_path(ring)
                if curved:
                    tolerance = TOL/MM
                polygon = Polygon(points)
                board = polygon if board is None else board.symmetric_difference(polygon)
    if tolerance:
        board = board.buffer(-tolerance)
    result = generate_teardrops(lines, vias, anchors, clearance_mil=clearance_mil,
                                margin_mil=margin_mil, board_polygon_mil=board,
                                existing_teardrops=existing)
    rows.extend(result['records'])
    return result
