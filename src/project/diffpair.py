"""Coupled differential routing. Complex points are mm in the placement frame."""
import heapq
import itertools
import math

from shapely import line_merge, prepare, union_all
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon, box

from .geometry import mil, placed_slots, rotate, transform
from .mechanical import mechanical
from .wiring import parallel_lengths

MM = .0254
STEP = .2


def _xy(z):
    return z.real, z.imag


def _line(points):
    return LineString([_xy(p) for p in points])


def _center(start, end, free):
    """Eight-way A* with exact off-grid 45 degree connections to the goal."""
    def finish(p):
        dx, dy = _xy(end-p)
        d = min(abs(dx), abs(dy))
        mid = p+complex(math.copysign(d, dx), math.copysign(d, dy))
        for corner in (mid, p+end-mid):
            path = [p, corner, end]
            if free.covers(_line(path)):
                return path

    if not all(free.covers(Point(_xy(z))) for z in (start, end)):
        return None
    direct = finish(start)
    if direct:
        return _line(direct).simplify(1e-8)
    queue = [(abs(end-start), 0, 0, 0j)]
    serial = itertools.count(1)
    cost, parent = {0j: 0}, {0j: None}
    directions = [complex(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]
    while queue and len(cost) < 30000:
        _, g, _, node = heapq.heappop(queue)
        if g != cost[node]:
            continue
        p = start+node*STEP
        tail = finish(p)
        if tail:
            prefix = []
            while parent[node] is not None:
                node = parent[node]
                prefix.append(start+node*STEP)
            return _line(prefix[::-1]+tail).simplify(1e-8)
        for direction in directions:
            nxt = node+direction
            q = start+nxt*STEP
            bend = parent[node] is not None and node-parent[node] != direction
            score = g+abs(direction)*STEP+.25*bend
            if score >= cost.get(nxt, math.inf) or not free.covers(_line([p, q])):
                continue
            cost[nxt], parent[nxt] = score, node
            heapq.heappush(queue, (score+abs(q-end), score, next(serial), nxt))
    return None


def _match(path, delta, pitch):
    """Four chamfers of run c add 2*h + 4*c*(sqrt(2)-2)."""
    for i in sorted(range(len(path)-1), key=lambda i: -abs(path[i+1]-path[i])):
        a, b = path[i:i+2]
        length = abs(b-a)
        c = min(pitch*.45, delta/(4*(math.sqrt(2)-1)))
        height = delta/2+2*c*(2-math.sqrt(2))
        span = 4*c+pitch
        if length < span+.2:
            continue
        u = (b-a)/length
        for fraction in (.5, .25, .75, .1, .9):
            base = a+u*(length-span)*fraction
            for sign in (1, -1):
                offsets = [(0, 0), (c, c), (c, height-c), (2*c, height),
                           (span-2*c, height), (span-c, height-c), (span-c, c), (span, 0)]
                bump = [base+u*complex(x, sign*y) for x, y in offsets]
                yield path[:i+1]+bump+path[i+1:]


def _pads(parts, poses):
    for ref, part in parts.items():
        pose = poses[ref]
        for pad in part['geometry']['pads']:
            center = complex(*pose[:2])+complex(*rotate(pad['center'], pose[2]))
            shape = box(*transform(pad['box'], *pose))
            yield (part['pinNets'].get(pad['pin']) or '', pad.get('layer', 1), shape, center)


def _stations(pads, nets):
    groups = [[p for p in pads if p[0] == net] for net in nets]
    if len(groups[0]) < 2 or len(groups[0]) != len(groups[1]):
        raise ValueError('Need matching pad stations on both nets')
    a, b = max(itertools.combinations(groups[0], 2), key=lambda ab: abs(ab[0][3]-ab[1][3]))
    axis = 1 if abs((a[3]-b[3]).real) >= abs((a[3]-b[3]).imag) else 1j
    for group in groups:
        group.sort(key=lambda p: (p[3]/axis).real)
    return axis, list(zip(*groups))


def _escape(points, axis, direction, pitch):
    local = [p/axis for p in points]
    y = sum(p.imag for p in local)/2
    sign = 1 if local[0].imag > y else -1
    targets = [y+sign*pitch/2, y-sign*pitch/2]
    x = direction*(max(direction*p.real+abs(t-p.imag) for p, t in zip(local, targets))+.25)
    stubs = []
    for p, t in zip(local, targets):
        corner = complex(x-direction*abs(t-p.imag), p.imag)
        stubs.append([p*axis, corner*axis, complex(x, t)*axis])
    return complex(x+direction*.25, y)*axis, sign, stubs


def _attempt(stations, axis, nets, layer, board, obstacles, width, gap, clearance, skew, via_shift):
    # A tiny allowance keeps independently rounded native endpoints at or above pitch.
    pitch = (width+gap+.00005)*MM
    radius = width*MM/2
    corridor = pitch/2+radius+clearance
    foreign = [(z, shape, r) for n, z, shape, r in obstacles if n not in nets and z in (layer, 12)]
    free = board.buffer(-corridor).difference(union_all(
        [shape.buffer(corridor+r+.001) for _, shape, r in foreign]))
    prepare(free)
    paths, leads, vias = [[], []], [[], []], [[], []]
    stops = []
    for k, station in enumerate(stations):
        points = []
        for i, (_, z, shape, p) in enumerate(station):
            if z not in (12, layer):
                side = 1 if (p/axis).imag > (station[1-i][3]/axis).imag else -1
                direction = 1 if k == 0 else -1
                extent = (shape.bounds[2]-shape.bounds[0] if axis == 1
                          else shape.bounds[3]-shape.bounds[1])/2
                spread = max(0, ((20+gap+.01)*MM-abs(((p-station[1-i][3])/axis).imag))/2)
                corner = p+axis*direction*(extent+via_shift)
                via = corner+axis*complex(direction*spread, side*spread)
                leads[i].append((z, [p, corner, via]))
                vias[i].append(via)
                p = via
            points.append(p)
        stops.append(points)

    for first, last in zip(stops, stops[1:]):
        a, sign, left = _escape(first, axis, 1, pitch)
        b, other, right = _escape(last, axis, -1, pitch)
        if sign != other or ((b-a)/axis).real <= 0:
            return
        center = _center(a, b, free)
        if center is None:
            return
        for i in (0, 1):
            # Extend the centerline horizontally at both ends before offsetting bends.
            spine = _line([a-axis*.25, *map(lambda p: complex(*p), center.coords), b+axis*.25])
            offset = line_merge(spine.offset_curve((1-2*i)*sign*pitch/2, join_style='mitre'))
            if offset.geom_type != 'LineString' or offset.is_empty:
                return
            middle = [complex(*p) for p in offset.coords]
            if abs(middle[0]-left[i][-1]) > 1e-6 or abs(middle[-1]-right[i][-1]) > 1e-6:
                return
            paths[i].extend(left[i][:-1]+middle+right[i][-2::-1])

    def native(p):
        return mil(p.real), -mil(p.imag)

    def build(i, route):
        lines, features = [], []
        for z, points in [(layer, route), *leads[i]]:
            anchors = {native(stop[i]) for stop in stops}
            vertices = [native(p) for p in points]
            coords = [vertices[0]]
            start = 0
            for j in range(1, len(vertices)):
                if vertices[j] in anchors or j == len(vertices)-1:
                    if vertices[j] != vertices[start]:
                        coords.extend(list(LineString(vertices[start:j+1]).simplify(.00002).coords)[1:])
                    start = j
            if len(coords) < 2:
                return
            wire = LineString(coords)
            if not wire.is_simple or not wire.length:
                return
            coords = list(wire.coords)
            for (x, y), (s, t) in zip(coords, coords[1:]):
                lines.append(dict(netName=nets[i], layerId=z, width=width,
                                  startX=x, startY=y, endX=s, endY=t))
            features.append((z, _line([complex(x, -y)*MM for x, y in coords]), radius))
        holes = []
        for p in vias[i]:
            x, y = native(p)
            holes.append(dict(netName=nets[i], x=x, y=y, diameter=20., holeDiameter=12.))
            features.append((12, Point(x*MM, -y*MM), 10*MM))
        via_points = [shape for z, shape, _ in features if z == 12]
        if any(a.distance(b) < (20+gap)*MM for a, b in itertools.combinations(via_points, 2)):
            return
        for z, shape, r in features:
            if not board.covers(shape) or board.boundary.distance(shape) < r:
                return
            for n, level, obj, extra in obstacles:
                if z == 12 and n == nets[i] and shape.distance(obj) < r+extra:
                    return
                if n == nets[i] or (z != 12 and level not in (12, z)):
                    continue
                if shape.distance(obj) < r+extra+(gap*MM if n in nets else clearance)-1e-10:
                    return
        length = sum(shape.length/MM for _, shape, _ in features)
        return lines, holes, features, length

    routes = [build(i, path) for i, path in enumerate(paths)]
    if not all(routes):
        return

    def compatible():
        return all(z != 12 and level not in (12, z) or a.distance(b) >= r+s+gap*MM-1e-10
                   for z, a, r in routes[0][2] for level, b, s in routes[1][2])

    delta = routes[0][3]-routes[1][3]
    if abs(delta) > skew:
        i = int(delta > 0)
        simple = [complex(*p) for p in routes[i][2][0][1].coords]
        for candidate in _match(simple, abs(delta)*MM, pitch):
            routes[i] = build(i, candidate)
            if routes[i] and abs(routes[0][3]-routes[1][3]) <= skew and compatible():
                break
        else:
            return
    if compatible():
        return routes


def plan_diff_pairs(parts, poses, c, profile, enabled_layers, *, clearance_mil=6.0, margin_mil=1.5):
    result = dict(lines=[], vias=[], pairs=[], skipped=[])
    pads = list(_pads(parts, poses))
    obstacles = [(net, layer, shape, 0) for net, layer, shape, _ in pads]
    for ref, part in parts.items():
        for slot, margin in placed_slots(part['geometry'], poses[ref]):
            obstacles.append(('', 12, slot, margin))
    mech = mechanical(c['mechanical'], c['size']) if c.get('mechanical') else {}
    outline = c.get('profile') or mech.get('profile')
    board = box(0, 0, *c['size'])
    if outline:
        rings = outline['rings']
        board = board.intersection(Polygon(rings[0], rings[1:]).buffer(-outline.get('toleranceMm', 0)))
    board = board.buffer(-.35)
    for rect in [*c.get('keepouts', []), *mech.get('keepouts', [])]:
        obstacles.append(('', 12, box(*rect), 0))
    routed = set()
    for pair in profile.get('pairs', []):
        names = dict(positive=pair.get('positive'), negative=pair.get('negative'))
        nets = tuple(names.values())
        try:
            if not all(nets) or nets[0] == nets[1]:
                raise ValueError('Invalid net names')
            if routed.intersection(nets):
                raise ValueError('Net already routed')
            axis, stations = _stations(pads, nets)
            width = profile.get('widthBasis', {}).get(nets[0], {}).get('widthMil') or 6.
            gap = max(pair.get('gapMil') or 6., clearance_mil)
            skew = min((pair.get('skewMil') or pair.get('maxSkewMil') or 10.)*.45, 4.5)
            for layer in (1, 16, 17, 2):
                if layer not in enabled_layers:
                    continue
                shifts = (.35, .65, 1.) if any(p[1] not in (layer, 12) for s in stations for p in s) else (.35,)
                for shift in shifts:
                    routes = _attempt(stations, axis, nets, layer, board, obstacles, width, gap,
                                      (clearance_mil+margin_mil)*MM, skew, shift)
                    if not routes:
                        continue
                    tracks = [[(l['layerId'], LineString([(l['startX'], l['startY']),
                                                          (l['endX'], l['endY'])]), width)
                               for l in route[0]] for route in routes]
                    lengths = [r[3] for r in routes]
                    ratio = min(sum(d['parallelMil'] for d in parallel_lengths(tracks[i], tracks[1-i], gap))
                                / lengths[i] for i in range(2))
                    if ratio >= (pair.get('minParallelRatio') or 0):
                        break
                else:
                    continue
                break
            else:
                raise ValueError('No clear coupled route meeting gap and skew limits')
            routed.update(nets)
            for net, (lines, holes, features, _) in zip(nets, routes):
                result['lines'].extend(lines)
                result['vias'].extend(holes)
                obstacles.extend((net, *feature) for feature in features)
            result['pairs'].append(dict(**names, layerId=layer, lengthPosMil=lengths[0],
                                        lengthNegMil=lengths[1], skewMil=abs(lengths[0]-lengths[1]),
                                        parallelRatio=min(1., ratio)))
        except (ValueError, GEOSException, ZeroDivisionError) as exc:
            result['skipped'].append(dict(**names, reason=str(exc)))
    return result
