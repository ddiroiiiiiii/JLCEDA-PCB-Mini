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


class SpatialObstacles:
    """Appendable layer buckets with bounds expanded by each core's radius."""

    def __init__(self, items=()):
        self.layers = {}
        for item in items:
            self.append(item)

    def append(self, item):
        _, layer, shape, extra = item
        left, bottom, right, top = shape.bounds
        self.layers.setdefault(layer, []).append(
            (left-extra, bottom-extra, right+extra, top+extra, item))

    def nearby(self, bounds, layer, pad):
        left, bottom, right, top = bounds
        left, bottom, right, top = left-pad, bottom-pad, right+pad, top+pad
        buckets = (self.layers.values() if layer == 12 else
                   (self.layers.get(layer, ()), self.layers.get(12, ())))
        for bucket in buckets:
            for x0, y0, x1, y1, item in bucket:
                if x1 < left or x0 > right or y1 < bottom or y0 > top:
                    continue
                yield item


def _clear(core, radius, net, layer, obstacles, gap):
    if isinstance(obstacles, SpatialObstacles):
        obstacles = obstacles.nearby(core.bounds, layer, radius + gap)
    return all((net and net == other) or (layer != 12 and level not in (12, layer))
               or core.distance(shape) >= radius + extra + gap
               for other, level, shape, extra in obstacles)


def _straight_run(line, far, axis, obstacles):
    """Return extra projected length and the actual centerlines supporting the tip."""
    layer, half = line['layerId'], line['width']/2
    tracks = [LineString(_ends(line))]
    extra = 0
    for net, level, shape, radius in obstacles.nearby((*far, *far), layer, .05):
        if (level != layer or net != _net(line) or radius < half
                or not isinstance(shape, LineString)):
            continue
        start, end = sorted(shape.coords, key=lambda p: math.dist(p, far))
        if math.dist(start, far) > .05:
            continue
        direction = (complex(*end) - complex(*start)) / axis
        if direction.real <= 0 or direction.real < abs(direction)*math.cos(math.radians(2)):
            continue
        extra = max(extra, ((complex(*end) - complex(*far)) / axis).real)
        tracks.append(shape)
    return extra, tracks


def _taper(center, axis, s, r, half, tip, scale):
    eff_half = half*.94
    pos, neg = s + eff_half, s - eff_half
    if pos <= .2 or neg >= -.2:
        return None
    points = []
    for edge in (pos, neg):
        av = abs(edge)
        sign = 1 if edge > 0 else -1
        if av >= r*.96:
            return None
        limit = math.sqrt(r*r-av*av)
        if tip <= limit + .8:
            return None
        x = min(r*(.55 if scale == 1 else .78), limit*(.88 if scale == 1 else .96))
        y = math.sqrt(r*r-x*x)
        if y <= av:
            x = limit*.88
            y = math.sqrt(r*r-x*x)
            if y <= av:
                return None
        control = (r*r-av*y)/x
        max_ctrl = limit + (.50 if scale == 1 else .58)*(tip-limit)
        if control > max_ctrl:
            # Move the contact point to preserve circle tangency at the capped control.
            c = max_ctrl
            d2 = c*c + av*av
            if d2 <= r*r:
                return None
            rt = r*math.sqrt(d2-r*r)
            x = (c*r*r-av*rt)/d2
            y = (av*r*r+c*rt)/d2
            if x <= 0 or y <= av:
                return None
            control = c
        for i in (range(5) if sign == 1 else range(4, -1, -1)):
            t = i/4
            z = center + axis*((1-t)**2*complex(x, sign*y)
                               + 2*t*(1-t)*complex(control, edge)
                               + t*t*complex(tip, edge))
            points.append((round(z.real, 4), round(z.imag, 4)))
    return Polygon(points)


def generate_teardrops(lines, vias, pads, *, clearance_mil=6.0, margin_mil=1.5,
                       board_polygon_mil=None, existing_teardrops=()):
    records = []
    counts = dict(viaCount=0, padCount=0, skippedClearance=0)
    obstacles = [(_net(o), o.get('layerId', 12), *_core(o)) for o in [*lines, *pads]]
    obstacles.extend((_net(v), 12, *_core(v)) for v in vias)
    obstacles = SpatialObstacles(obstacles)
    seen = set()
    emitted_dirs = {}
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
            anchor_shape, anchor_rad = _core(a)
            for line in by_net.get(_net(a), []):
                layer, w = line['layerId'], line['width']
                key = a['id'], line['id'], layer
                if key in seen or (kind == 'padCount' and a['layerId'] not in (12, layer)):
                    continue
                near, far = sorted(_ends(line), key=lambda p: abs(complex(*p)-center))
                seg = complex(*far) - complex(*near)
                if abs(seg) < 4 or d <= 1.18*w or abs(complex(*near)-center) > r+.5:
                    continue
                axis = seg / abs(seg)
                loc_near = (complex(*near)-center) / axis
                u_far = ((complex(*far)-center) / axis).real
                s = loc_near.imag
                if u_far <= loc_near.real or loc_near.real > r*.85:
                    continue
                if abs(s) > min(1.5, max(0, (r-w/2)*.25)):
                    continue
                if any(axis.real*dx + axis.imag*dy > math.cos(math.radians(5))
                       for dx, dy in emitted_dirs.get((a['id'], layer), ())):
                    continue
                reach = r
                if anchor_rad == 0:
                    reach = max(r, max(((complex(*p)-center)/axis).real
                                       for p in anchor_shape.exterior.coords))
                extra, tracks = _straight_run(line, far, axis, obstacles)
                straight = u_far + extra
                exposed = straight - reach
                if exposed < max(4.5, .8*w):
                    continue
                max_tip = min(straight - max(1.8, .45*w), reach + exposed*.72)
                max_len = max_tip - r
                if max_len < max(2.8, .45*w) or (reach > r and max_tip <= reach+.6):
                    continue
                seen.add(key)
                length = min(max_len, max(r*1.1, w*1.8), r*1.6)
                for scale in (1, .65):
                    tip = r + length*scale
                    if reach > r and tip <= reach+.5:
                        continue
                    poly = _taper(center, axis, s, r, w/2, tip, scale)
                    if poly is None or not poly.is_valid or poly.area <= 0:
                        continue
                    coords = list(poly.exterior.coords)
                    if not all(any(track.distance(point) <= w/2-.01 for track in tracks)
                               for point in map(Point, coords[4:6])):
                        continue
                    if board is not None and not board.covers(poly):
                        continue
                    if not _clear(poly, 0, _net(a), layer, obstacles, clearance_mil+margin_mil):
                        continue
                    path = [*coords[0], 'L', *(n for p in coords[1:] for n in p)]
                    records.append((dict(type='TEARDROP', id=uid()),
                                    dict(partitionId='', netName=_net(a), layerId=layer,
                                         path=path, groupId=0, refs=list(key[:2]), locked=False)))
                    obstacles.append((_net(a), layer, poly, 0))
                    emitted_dirs.setdefault((a['id'], layer), []).append((axis.real, axis.imag))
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
