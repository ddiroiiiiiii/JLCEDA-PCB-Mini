"""Plan incremental native DRC fixes on a private copy of mil-space primitives."""
import heapq
import math
import re
from functools import lru_cache
from statistics import median

from shapely.affinity import rotate
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points

from .teardrop import SpatialObstacles, _clear, _core, _ends, _net


def _distance(explanation, key, fallback):
    param = 'shouldBe' if key == 'clearance' else key
    match = re.search(r'([\d.]+)\s*mil', str(explanation.get('param', {}).get(param)), re.I)
    if match:
        return float(match[1])
    raw = (explanation.get('errData') or {}).get(key)
    if raw is None:
        return fallback
    value = float(raw)
    return value*10 if value < 2.5 else value


def _hole(o):
    d = o.get('holeDiameter') or o.get('drill') or 0
    if isinstance(d, dict):
        d = d.get('width') or 0
    w = o.get('holeWidth') or d or o.get('holeHeight')
    h = o.get('holeHeight') or d or w
    if not w:
        return None
    if min(w, h) <= 0:
        return None
    x, y = o['x'], o['y']
    dx, dy = max(w-h, 0)/2, max(h-w, 0)/2
    if not (dx or dy):
        return Point(x, y), w/2
    axis = LineString([(x-dx, y-dy), (x+dx, y+dy)])
    return rotate(axis, o.get('angle') or 0, origin=(x, y)), min(w, h)/2


def _segment(line, a, b, width=None):
    return dict(layerId=line['layerId'], net=_net(line), width=width or line['width'],
                startX=a[0], startY=a[1], endX=b[0], endY=b[1])


def _items(group, name=''):
    if ' to ' not in name.lower():
        name = group.get('name') or name
    if 'explanation' in group:
        yield name, group['explanation']
    for child in group.get('list') or group.get('items') or ():
        yield from _items(child, name)


def plan_repairs(findings, lines, vias, pads, *, wire_audit=None, profile=None,
                 clearance_mil=6.0, hole_clearance_mil=11.8, margin_mil=1.5,
                 board_polygon_mil=None):
    """Actions are ordered moves first, then replacements and width changes."""
    result = dict(moveVias=[], addVias=[], replaceLines=[], widenLines=[], unresolved=[])
    tracks = {o['id']: dict(o) for o in lines}
    movable = {o['id']: dict(o) for o in vias}
    fixed = {o['id']: o for o in pads}
    objects = {**tracks, **movable, **fixed}
    copper = clearance_mil + margin_mil
    drill = hole_clearance_mil + margin_mil
    moved = set()
    board = board_polygon_mil
    if board is not None and not hasattr(board, 'covers'):
        board = Polygon(board)
    boundary = board.boundary if board is not None else None

    def obstacles(skip=None):
        for o in [*fixed.values(), *movable.values(), *tracks.values()]:
            if o is skip:
                continue
            if 'diameter' in o or (o.get('width') and ('startX' in o or o.get('height'))):
                yield _net(o), 12 if 'diameter' in o else o.get('layerId', 12), *_core(o)
            if 'startX' not in o and (hole := _hole(o)):
                yield _net(o), 12, *hole

    # A snapshot is valid until a repair changes the working primitives.
    @lru_cache(maxsize=1)
    def snapshot():
        return SpatialObstacles(obstacles())

    def hole_index(skip=None):
        return SpatialObstacles((None, 12, *h) for o in [*fixed.values(), *movable.values()]
                                if o is not skip and (h := _hole(o)))

    def safe(o, gap, scene=None):
        core, radius = _core(o)
        if board is not None and (not board.covers(core) or
                                  core.distance(boundary) < clearance_mil + radius):
            return False
        return _clear(core, radius, _net(o), o.get('layerId', 12),
                      snapshot() if scene is None else scene, gap)

    def move(via, blocker, deficit, hole_check, gap, hole_gap):
        old = via['x'], via['y']
        if via['id'] in moved or not _net(via) or via.get('locked'):
            return False
        feature = _hole(blocker) if hole_check else _core(blocker)
        if not feature:
            return False
        foot = nearest_points(feature[0], Point(old))[0]
        angle = math.atan2(old[1]-foot.y, old[0]-foot.x)
        scene = snapshot()
        attached = []
        for line in tracks.values():
            if _net(line) == _net(via):
                flags = [math.dist(p, old) <= .5 for p in _ends(line)]
                if any(flags):
                    if line.get('locked'):
                        return False
                    axis, r = _core(line)
                    line_gap = min(gap, clearance_mil + .25)
                    c0 = min((axis.distance(shape)-r-radius for net, _, shape, radius in
                              scene.nearby(axis.bounds, line['layerId'], r + line_gap + .05)
                              if net != _net(via)),
                             default=math.inf)
                    if c0 >= clearance_mil:
                        line_gap = min(line_gap, max(clearance_mil + .05, c0 - .05))
                    attached.append((line, flags, line_gap))
        holes = hole_index(via)
        # Recompute the displacement as well as the threshold for narrow corridors.
        margins = (margin_mil, .5) if margin_mil > .5 else (margin_mil,)
        for margin, extra in ((m, e) for m in margins for e in (0, .5, 1, 2, 3, 6, 10, 16)):
            relax = margin_mil - margin
            for i in (0, 1, -1, 2, -2, 3, -3, 4):
                theta = angle + i*math.pi/4
                x, y = (round(v+(deficit-relax+extra+.0001)*f, 5)
                        for v, f in zip(old, (math.cos(theta), math.sin(theta))))
                candidate = dict(via, x=x, y=y)
                point = Point(x, y)
                bore = via['holeDiameter']/2
                if (any(point.distance(h) < hr+bore+hole_gap-relax
                        for _, _, h, hr in holes.nearby(point.bounds, 12, bore+hole_gap-relax))
                        or not safe(candidate, gap-relax, scene)):
                    continue
                updates = []
                for line, flags, line_gap in attached:
                    a, b = [(x, y) if flag else p for flag, p in zip(flags, _ends(line))]
                    if math.dist(a, b) < .5:
                        updates.append(dict(id=line['id'], remove=True))
                        continue
                    revised = dict(_segment(line, a, b), id=line['id'])
                    if not safe(revised, line_gap, scene):
                        break
                    updates.append(revised)
                else:
                    via.update(x=x, y=y)
                    moved.add(via['id'])
                    for updated in updates:
                        if updated.get('remove'):
                            del tracks[updated['id']]
                        else:
                            tracks[updated['id']].update(updated)
                    result['moveVias'].append(dict(id=via['id'], oldX=old[0], oldY=old[1],
                                                   newX=x, newY=y, updatedLines=updates))
                    return True
        return False

    replacements = {}

    def record(line, segments):
        key = line['id']
        if key in replacements:
            replacements[key]['newSegments'] = segments
        else:
            replacements[key] = dict(removeId=key, newSegments=segments)
            result['replaceLines'].append(replacements[key])

    def install(line, segments):
        snapshot.cache_clear()
        del tracks[line['id']]
        for segment in segments:
            tracks[object()] = segment
        record(line, segments)

    def replace(line, segments, gap):
        if not all(safe(s, gap) for s in segments):
            return False
        install(line, segments)
        return True

    def shift_vertex(line, pad, v, deficit, gap, copper_gap=None):
        net = _net(line)
        shape, radius = _core(pad)
        c_gap = copper if copper_gap is None else copper_gap
        if not net or Point(v).distance(shape) >= radius + line['width']/2 + gap:
            return False
        if any(_net(o) == net and math.dist(v, (o['x'], o['y'])) <= 1
               for o in [*fixed.values(), *movable.values()]):
            return False
        attached = []
        for other in tracks.values():
            if _net(other) != net or other['layerId'] != line['layerId']:
                continue
            flags = [math.dist(v, p) <= .5 for p in _ends(other)]
            if any(flags):
                if other.get('locked') or 'id' not in other:
                    return False
                attached.append((other, flags))
        if len(attached) < 2:
            return False
        foot = nearest_points(shape, Point(v))[0]
        angle = math.atan2(v[1]-foot.y, v[0]-foot.x)
        for og, ng in dict.fromkeys(((gap, c_gap), (max(clearance_mil+.5, gap-margin_mil+.5), clearance_mil+.05))):
            for extra in (0, 2, 4, 6, 10, 16, 24, 34, 48, 64, 80):
                for i in range(16):
                    theta = angle + i*math.pi/8
                    dest = tuple(round(p+(deficit+extra+.0001)*f, 5)
                                 for p, f in zip(v, (math.cos(theta), math.sin(theta))))
                    updates = []
                    for other, flags in attached:
                        a, b = [dest if flag else p for flag, p in zip(flags, _ends(other))]
                        seg = _segment(other, a, b)
                        if (a == b or LineString((a, b)).distance(shape) < radius + seg['width']/2 + og
                                or not safe(seg, ng)):
                            break
                        updates.append((other, seg))
                    else:
                        for other, seg in updates:
                            other.update(seg)
                            record(other, [seg])
                        return True
        if len(attached) == 2:
            (l1, f1), (l2, f2) = attached
            p1 = _ends(l1)[1] if f1[0] else _ends(l1)[0]
            p2 = _ends(l2)[1] if f2[0] else _ends(l2)[0]
            c1, c2 = complex(*p1), complex(*p2)
            if abs(c2 - c1) > 1:
                u = (c2 - c1) / abs(c2 - c1)
                for og, ng in dict.fromkeys(((gap, c_gap), (max(clearance_mil+.5, gap-margin_mil+.5), clearance_mil+.05))):
                    candidates_pts = []
                    for d in (15., 25., 38., 52., 70., 90.):
                        y_lo, y_hi = min(p1[1], p2[1]) - d, max(p1[1], p2[1]) + d
                        x_lo, x_hi = min(p1[0], p2[0]) - d, max(p1[0], p2[0]) + d
                        candidates_pts.extend([
                            [p1, (p1[0], y_lo), (p2[0], y_lo), p2],
                            [p1, (p1[0], y_hi), (p2[0], y_hi), p2],
                            [p1, (x_lo, p1[1]), (x_lo, p2[1]), p2],
                            [p1, (x_hi, p1[1]), (x_hi, p2[1]), p2],
                            [p1, (x_hi, p1[1]), (x_hi, y_lo), (p2[0], y_lo), p2],
                            [p1, (x_lo, p1[1]), (x_lo, y_lo), (p2[0], y_lo), p2],
                            [p1, (x_hi, p1[1]), (x_hi, y_hi), (p2[0], y_hi), p2],
                            [p1, (x_lo, p1[1]), (x_lo, y_hi), (p2[0], y_hi), p2],
                            [p1, (p1[0], y_hi), (x_lo, y_hi), (x_lo, p2[1]), p2],
                            [p1, (p1[0], y_hi), (x_hi, y_hi), (x_hi, p2[1]), p2],
                            [p1, (p1[0], y_lo), (x_lo, y_lo), (x_lo, p2[1]), p2],
                            [p1, (p1[0], y_lo), (x_hi, y_lo), (x_hi, p2[1]), p2],
                        ])
                        for sign in (1, -1):
                            nrm = sign * u * 1j
                            candidates_pts.append([
                                p1, (round((c1 + d*nrm).real, 5), round((c1 + d*nrm).imag, 5)),
                                (round((c2 + d*nrm).real, 5), round((c2 + d*nrm).imag, 5)), p2,
                            ])
                    for pts in candidates_pts:
                        # Add 45-deg chamfers at internal 90-deg corners to avoid introducing right angles.
                        chamfered = [pts[0]]
                        for prev, cur, nxt in zip(pts, pts[1:], pts[2:]):
                            v1 = complex(prev[0]-cur[0], prev[1]-cur[1])
                            v2 = complex(nxt[0]-cur[0], nxt[1]-cur[1])
                            if abs(v1) > 1e-3 and abs(v2) > 1e-3 and abs((v1.real*v2.real + v1.imag*v2.imag)/(abs(v1)*abs(v2))) < 0.1:
                                ch = min(8.0, abs(v1)*0.3, abs(v2)*0.3)
                                p_a = complex(*cur) + v1/abs(v1)*ch
                                p_b = complex(*cur) + v2/abs(v2)*ch
                                chamfered.extend([(round(p_a.real, 5), round(p_a.imag, 5)),
                                                  (round(p_b.real, 5), round(p_b.imag, 5))])
                            else:
                                chamfered.append(cur)
                        chamfered.append(pts[-1])
                        segs = [_segment(l1, x, y) for x, y in zip(chamfered, chamfered[1:]) if x != y]
                        if segs and not any(LineString(_ends(s)).distance(shape) < radius + s['width']/2 + og or not safe(s, ng) for s in segs):
                            del tracks[l1['id']]
                            del tracks[l2['id']]
                            for s in segs:
                                tracks[object()] = s
                            record(l1, segs)
                            record(l2, [])
                            return True
                # If same-layer bypass is boxed in, try hopping the entire via-to-via chain to an open signal layer.
                plan = profile or {}
                alt_layers = [item['id'] for item in plan.get('layerPlan', [])]
                classes = plan.get('classes', [])
                for cls in classes.values() if isinstance(classes, dict) else classes:
                    if net in cls.get('nets', []) and 'layers' in cls:
                        alt_layers = cls['layers']
                        break
                alt_layers = [lyr for lyr in alt_layers if lyr not in (l1['layerId'], 12)]
                if alt_layers:
                    # Walk outward along degree-2 same-layer tracks from p1 and p2 to check if both ends reach vias.
                    chain = [l1, l2]
                    ends = [p1, p2]
                    for side_idx in (0, 1):
                        while True:
                            pt = ends[side_idx]
                            if any(_net(vv) == net and math.dist(pt, (vv['x'], vv['y'])) <= 1.0 for vv in movable.values()):
                                break
                            nxt_segs = [o for o in tracks.values()
                                        if o not in chain and _net(o) == net and o['layerId'] == l1['layerId']
                                        and 'id' in o and not o.get('locked')
                                        and any(math.dist(pt, ep) <= .5 for ep in _ends(o))]
                            if len(nxt_segs) != 1:
                                break
                            ns = nxt_segs[0]
                            chain.append(ns)
                            ea, eb = _ends(ns)
                            ends[side_idx] = eb if math.dist(pt, ea) <= .5 else ea
                    if all(any(_net(vv) == net and math.dist(pt, (vv['x'], vv['y'])) <= 1.0 for vv in movable.values()) for pt in ends):
                        extra_chain = [o for o in chain if o not in (l1, l2)]
                        for alt in alt_layers:
                            moved_extra = [dict(_segment(o, *_ends(o)), layerId=alt) for o in extra_chain]
                            for og, ng in dict.fromkeys(((gap, c_gap), (max(clearance_mil+.5, gap-margin_mil+.5), clearance_mil+.05))):
                                if any(LineString(_ends(s)).distance(shape) < radius + s['width']/2 + og or not safe(s, ng) for s in moved_extra):
                                    continue
                                for d in (15., 25., 38., 52., 70.):
                                    y_lo, y_hi = min(p1[1], p2[1]) - d, max(p1[1], p2[1]) + d
                                    for pts in ([p1, (p1[0], y_lo), (p2[0], y_lo), p2], [p1, (p1[0], y_hi), (p2[0], y_hi), p2]):
                                        chamfered = [pts[0]]
                                        for prev, cur, nxt in zip(pts, pts[1:], pts[2:]):
                                            v1 = complex(prev[0]-cur[0], prev[1]-cur[1])
                                            v2 = complex(nxt[0]-cur[0], nxt[1]-cur[1])
                                            if abs(v1) > 1e-3 and abs(v2) > 1e-3:
                                                ch = min(8.0, abs(v1)*0.3, abs(v2)*0.3)
                                                pa = complex(*cur) + v1/abs(v1)*ch
                                                pb = complex(*cur) + v2/abs(v2)*ch
                                                chamfered.extend([(round(pa.real, 5), round(pa.imag, 5)), (round(pb.real, 5), round(pb.imag, 5))])
                                            else:
                                                chamfered.append(cur)
                                        chamfered.append(pts[-1])
                                        segs = [dict(_segment(l1, x, y), layerId=alt) for x, y in zip(chamfered, chamfered[1:]) if x != y]
                                        if segs and not any(LineString(_ends(s)).distance(shape) < radius + s['width']/2 + og or not safe(s, ng) for s in segs):
                                            for o in chain:
                                                del tracks[o['id']]
                                            for s in [*moved_extra, *segs]:
                                                tracks[object()] = s
                                            record(l1, segs)
                                            record(l2, [])
                                            for o, ms in zip(extra_chain, moved_extra):
                                                record(o, [ms])
                                            return True
                def _astar_bypass(a_pt, b_pt, layer_id, og, ng, margin_box=220.0, max_visit=4000):
                    step = 8.0
                    half_w = l1['width'] / 2
                    x_min = min(a_pt[0], b_pt[0]) - margin_box
                    x_max = max(a_pt[0], b_pt[0]) + margin_box
                    y_min = min(a_pt[1], b_pt[1]) - margin_box
                    y_max = max(a_pt[1], b_pt[1]) + margin_box
                    if board is not None:
                        bl, bb, br, bt = board.bounds
                        x_min, x_max = max(x_min, bl + clearance_mil + half_w), min(x_max, br - clearance_mil - half_w)
                        y_min, y_max = max(y_min, bb + clearance_mil + half_w), min(y_max, bt - clearance_mil - half_w)
                    # Include the off-grid endpoint connections (up to 3.5 steps).
                    window = (min(x_min, a_pt[0], b_pt[0]), min(y_min, a_pt[1], b_pt[1]),
                              max(x_max, a_pt[0], b_pt[0]), max(y_max, a_pt[1], b_pt[1]))
                    local_obs = SpatialObstacles()
                    for other, level, sh, ex in snapshot().nearby(window, layer_id, 4*step + half_w + max(og, ng)):
                        if other == net or level not in (12, layer_id):
                            continue
                        blocker = sh is shape or (abs(ex - radius) < 1e-3 and sh.equals(shape))
                        local_obs.append((None, level, sh, ex + half_w + (og if blocker else ng)))
                    local_obs.append((None, layer_id, shape, radius + half_w + og))

                    @lru_cache(maxsize=None)
                    def pt_clear(x, y):
                        if not (x_min <= x <= x_max and y_min <= y <= y_max):
                            return False
                        pt = Point(x, y)
                        if board is not None and (not board.covers(pt) or pt.distance(boundary) < clearance_mil + half_w):
                            return False
                        return _clear(pt, 0, None, layer_id, local_obs, 0)

                    def seg_clear(u_pt, v_pt):
                        ls = LineString([u_pt, v_pt])
                        return _clear(ls, 0, None, layer_id, local_obs, 0)

                    g1 = (round(a_pt[0] / step), round(a_pt[1] / step))
                    g2 = (round(b_pt[0] / step), round(b_pt[1] / step))
                    starts = [
                        (g1[0]+dx, g1[1]+dy)
                        for dx in range(-3, 4) for dy in range(-3, 4)
                        if seg_clear(a_pt, ((g1[0]+dx)*step, (g1[1]+dy)*step))
                    ]
                    goals = {
                        (g2[0]+dx, g2[1]+dy)
                        for dx in range(-3, 4) for dy in range(-3, 4)
                        if seg_clear(((g2[0]+dx)*step, (g2[1]+dy)*step), b_pt)
                    }
                    if not starts or not goals:
                        return None
                    pq = []
                    g_score = {}
                    parent = {}
                    for sn in starts:
                        sx, sy = sn[0]*step, sn[1]*step
                        cost0 = math.dist(a_pt, (sx, sy))
                        g_score[sn] = cost0
                        heapq.heappush(pq, (cost0 + math.dist((sx, sy), b_pt), sn))
                    hit = None
                    visited = set()
                    for _ in range(max_visit):
                        if not pq:
                            break
                        _, cur = heapq.heappop(pq)
                        if cur in visited:
                            continue
                        visited.add(cur)
                        if cur in goals:
                            hit = cur
                            break
                        for dx, dy in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
                            nb = (cur[0]+dx, cur[1]+dy)
                            if nb in visited:
                                continue
                            nx, ny = nb[0]*step, nb[1]*step
                            if not pt_clear(nx, ny):
                                continue
                            ng_cost = g_score[cur] + math.hypot(dx, dy)*step
                            if ng_cost < g_score.get(nb, 1e18):
                                g_score[nb] = ng_cost
                                parent[nb] = cur
                                heapq.heappush(pq, (ng_cost + math.dist((nx, ny), b_pt), nb))
                    if hit is None:
                        return None
                    raw_pts = [b_pt]
                    node = hit
                    while node is not None:
                        raw_pts.append((node[0]*step, node[1]*step))
                        node = parent.get(node)
                    raw_pts.append(a_pt)
                    raw_pts.reverse()
                    simp = [raw_pts[0]]
                    idx_p = 0
                    while idx_p < len(raw_pts) - 1:
                        far = len(raw_pts) - 1
                        while far > idx_p + 1 and not seg_clear(raw_pts[idx_p], raw_pts[far]):
                            far -= 1
                        simp.append(raw_pts[far])
                        idx_p = far
                    segs = [dict(_segment(l1, x, y), layerId=layer_id) for x, y in zip(simp, simp[1:]) if x != y]
                    if segs and not any(LineString(_ends(s)).distance(shape) < radius + s['width']/2 + og or not safe(s, ng) for s in segs):
                        return segs
                    return None

                for og, ng in dict.fromkeys(((gap, c_gap), (max(clearance_mil+.5, gap-margin_mil+.5), clearance_mil+.05))):
                    segs = _astar_bypass(p1, p2, l1['layerId'], og, ng)
                    if segs:
                        del tracks[l1['id']]
                        del tracks[l2['id']]
                        for s in segs:
                            tracks[object()] = s
                        record(l1, segs)
                        record(l2, [])
                        return True
                if alt_layers and all(any(_net(vv) == net and math.dist(pt, (vv['x'], vv['y'])) <= 1.0 for vv in movable.values()) for pt in ends):
                    for alt in alt_layers:
                        for og, ng in dict.fromkeys(((gap, c_gap), (max(clearance_mil+.5, gap-margin_mil+.5), clearance_mil+.05))):
                            segs = _astar_bypass(ends[0], ends[1], alt, og, ng, margin_box=180.0)
                            if segs:
                                for o in chain:
                                    del tracks[o['id']]
                                for s in segs:
                                    tracks[object()] = s
                                record(chain[0], segs)
                                for o in chain[1:]:
                                    record(o, [])
                                return True
        return False

    def detour(line, pad, deficit, gap, copper_gap=None):
        shape, radius = _core(pad)
        c_gap = copper if copper_gap is None else copper_gap
        if line['id'] in replacements and LineString(_ends(line)).distance(shape) >= radius + line['width']/2 + gap and safe(line, c_gap):
            return True
        a, b = map(lambda p: complex(*p), _ends(line))
        length = abs(b-a)
        if not length or line.get('locked'):
            return False
        u = (b-a)/length
        normal = u*1j
        if ((complex(pad['x'], pad['y'])-a)/u).imag > 0:
            normal = -normal
        t0 = ((complex(pad['x'], pad['y'])-a)/u).real

        def try_path(path, og, ng, unchanged_ends=0):
            pts = [(round(p.real, 5), round(p.imag, 5)) for p in path]
            segs = [_segment(line, x, y) for x, y in zip(pts, pts[1:]) if x != y]
            if not segs:
                return False
            for idx, s in enumerate(segs):
                if LineString(_ends(s)).distance(shape) < radius + s['width']/2 + og:
                    return False
                is_head = (unchanged_ends & 1) and idx == 0
                is_tail = (unchanged_ends & 2) and idx == len(segs) - 1
                if not (is_head or is_tail) and not safe(s, ng):
                    return False
            install(line, segs)
            return True

        for og, ng in dict.fromkeys(((gap, c_gap), (max(clearance_mil+.5, gap-margin_mil+.5), clearance_mil+.05))):
            for sign in (1, -1):
                nrm = sign * normal
                for extra in (0, 2, 4, 6, 10, 16, 24, 34):
                    d = deficit + extra + .0001
                    for run in (d, 0):
                        if 2*run >= length:
                            continue
                        path = [a, a+run*u+d*nrm, b-run*u+d*nrm, b]
                        if try_path(path, og, ng):
                            return True
                    if length > 90:
                        for half in (25., 45., 70.):
                            t1 = max(0., t0 - half - d)
                            t2 = min(length, t0 + half + d)
                            if t2 - t1 <= 2*d + 2:
                                continue
                            mask = (1 if t1 > 1e-4 else 0) | (2 if t2 < length - 1e-4 else 0)
                            path = ([a] if t1 > 1e-4 else []) + [
                                a + t1*u, a + (t1+d)*u + d*nrm,
                                a + (t2-d)*u + d*nrm, a + t2*u,
                            ] + ([b] if t2 < length - 1e-4 else [])
                            if try_path(path, og, ng, mask):
                                return True
        return any(shift_vertex(line, pad, v, deficit, gap, c_gap) for v in _ends(line))

    jobs = []
    pairs = []
    for category in findings:
        for name, exp in _items(category):
            data = exp.get('errData') or {}
            if exp.get('param', {}).get('type') == 'DifferentPairLengthError':
                pairs.append(exp)
                continue
            ids = [data.get('obj1'), data.get('obj2')]
            jobs.append((name, exp, ids))
    jobs.sort(key=lambda job: not any(i in movable for i in job[2]))
    for name, exp, ids in jobs:
        low_name = name.lower()
        holes = 'hole to hole' in low_name
        track_clear = ('pad to track' in low_name or 'slot region to track' in low_name
                       or 'hole to track' in low_name)
        limit = max(hole_clearance_mil if (holes or 'slot region' in low_name or 'hole to track' in low_name) else clearance_mil,
                    _distance(exp, 'clearance', hole_clearance_mil if holes else clearance_mil))
        deficit = max(0, limit-_distance(exp, 'minDistance', 0)) + margin_mil
        ok = False
        supported = holes or 'pad to via' in low_name or track_clear
        for key, other in ((ids, ids[::-1]) if supported else ()):
            if key in replacements and key not in tracks:
                ok = True
                break
            if other not in objects:
                continue
            if key in movable and (other in fixed or (holes and other in movable)):
                ok = move(movable[key], objects[other], deficit, holes,
                          copper if holes else limit+margin_mil, limit+margin_mil if holes else drill)
            elif key in tracks and other in fixed and not holes:
                ok = detour(tracks[key], fixed[other], deficit, limit+margin_mil)
            if ok:
                snapshot.cache_clear()
                break
        if not ok:
            result['unresolved'].append(dict(name=name, ids=ids, reason='No verified repair'))

    def _try_widen_to(line, cand_width, gap, max_stub=48, step=4):
        if safe(dict(line, width=cand_width), gap):
            snapshot.cache_clear()
            if line['id'] in replacements:
                line['width'] = cand_width
                replacements[line['id']]['newSegments'][0]['width'] = cand_width
                return True
            result['widenLines'].append(dict(id=line['id'], oldWidth=line['width'], newWidth=cand_width))
            line['width'] = cand_width
            return True
        axis = LineString(_ends(line))
        for left, right in sorted(((i, j) for i in range(0, max_stub + 1, step)
                                   for j in range(0, max_stub + 1, step)), key=sum):
            if not 0 < left + right < axis.length:
                continue
            cuts = [0, left, axis.length - right, axis.length]
            pts = [axis.interpolate(d).coords[0] for d in cuts]
            parts = [_segment(line, a, b, cand_width if i == 1 else None)
                     for i, (a, b) in enumerate(zip(pts, pts[1:])) if a != b]
            if replace(line, parts, gap):
                return True
        return False

    def _is_pad_fanout(line):
        axis = LineString(_ends(line))
        if axis.length > 90.0 or not pads:
            return False
        net = _net(line)
        layer = line['layerId']
        p0, p1 = Point(axis.coords[0]), Point(axis.coords[-1])
        same_pad = False
        foreign_near = False
        for o in fixed.values():
            if not (o.get('width') and o.get('height')):
                continue
            if o.get('layerId', 12) not in (12, layer):
                continue
            shape, r = _core(o)
            if _net(o) == net:
                if p0.distance(shape) <= r + 18.0 or p1.distance(shape) <= r + 18.0:
                    same_pad = True
            else:
                if axis.distance(shape) - r <= line['width'] / 2.0 + clearance_mil + 8.0:
                    foreign_near = True
            if same_pad and foreign_near:
                return True
        return False

    def widen(line, target):
        gap = clearance_mil + .5
        if _try_widen_to(line, target, gap, max_stub=48, step=4):
            return True
        # Stepped-down maximum safe width only for short fine-pitch pad fanout corridors
        if _is_pad_fanout(line):
            lo_w = int(math.ceil(line['width'] + 0.999))
            hi_w = int(math.floor(target - 1e-6))
            for cand in range(hi_w, lo_w - 1, -1):
                if cand >= target - 1e-3:
                    continue
                if _try_widen_to(line, float(cand), gap, max_stub=48, step=6):
                    return True
        return False

    for entry in (wire_audit or {}).get('widthViolations', []):
        i = entry.get('index', -1)
        line = tracks.get(lines[i]['id']) if 0 <= i < len(lines) else None
        if not line or line.get('locked') or not entry.get('targetMil') or _net(line) != entry['net'] or (
                entry['targetMil'] > line['width'] and not widen(line, entry['targetMil'])):
            result['unresolved'].append(dict(entry, reason='No verified widening'))

    def meander(line, remaining):
        a, b = (complex(*p) for p in _ends(line))
        length = abs(b-a)
        if length < 25:
            return 0
        u = (b-a)/length
        width = line['width']
        spacing = width + clearance_mil + .5
        step = max(2*(width+copper), 22.)
        # A diagonal separates two non-adjacent legs by its own length.
        c = max(min(step*.25, 8.), spacing/math.sqrt(2) + 1e-7)
        pitch = max(step, 2*c + spacing + 1e-7)
        scene = snapshot()
        neighbors = [(_core(o), _ends(o)) for o in tracks.values()
                     if o is not line and _net(o) == _net(line) and
                     o['layerId'] in (12, line['layerId'])]

        nearby_tracks = SpatialObstacles((ends, 12, *core) for core, ends in neighbors)

        def valid(parts):
            axes = []
            for i, part in enumerate(parts):
                axis, r = _core(part)
                if any(axis.distance(prev) < spacing for prev in axes[:-1]):
                    return False
                axes.append(axis)
                start, end = _ends(part)
                for ends, _, other, radius in nearby_tracks.nearby(axis.bounds, 12, r + clearance_mil + .5):
                    if ((i == 0 and start in ends) or (i == len(parts)-1 and end in ends)):
                        if axis.intersection(other).length > 0:
                            return False
                        continue
                    if axis.distance(other) < r + radius + clearance_mil + .5:
                        return False
                if not safe(part, copper, scene):
                    return False
            return True

        def segments(path):
            return [_segment(line, (p.real, p.imag), (q.real, q.imag))
                    for p, q in zip(path, path[1:]) if abs(p-q) > 1e-8]

        best, gain = None, 0
        for n in range(1, 9):
            span = (2*n-1)*pitch + 2*c
            if span > length:
                break
            loss = 4*c*(2-math.sqrt(2))
            low = 2*c + spacing + 1e-7
            high = min(120., length*.9, (remaining/n + loss)/2)
            if high < low or n*(2*high-loss) <= gain + 1e-7:
                continue
            for sign in (1, -1):
                for fraction in (.5, .25, .75):
                    offset = (length-span)*fraction

                    def candidate(h):
                        path = [a]
                        for j in range(n):
                            x = offset + 2*j*pitch
                            for dx, y in ((0, 0), (c, c), (c, h-c), (2*c, h),
                                          (pitch, h), (pitch+c, h-c),
                                          (pitch+c, c), (pitch+2*c, 0)):
                                path.append(a + u*complex(x+dx, sign*y))
                        path.append(b)
                        return segments(path)

                    # Descend past obstacles, then refine the largest safe height.
                    h = high
                    while h >= low and n*(2*h-loss) > gain + 1e-7:
                        parts = candidate(h)
                        if valid(parts):
                            upper = min(high, h+2)
                            while upper-h > .001:
                                mid = (upper+h)/2
                                trial = candidate(mid)
                                if valid(trial):
                                    h, parts = mid, trial
                                else:
                                    upper = mid
                            best, gain = parts, n*(2*h-loss)
                            break
                        if h == low:
                            break
                        h = max(low, h-2)
        # For a short run or residual skew, collapse the vertical legs
        # into two 45-degree ramps and retain a flat between them.
        factor = 2*(math.sqrt(2)-1)
        h = min(remaining/factor, (length-spacing-1e-7)/2, 120.)
        while h*factor > gain + 1e-7:
            for sign in (1, -1):
                parts = segments([a, a+u*complex(h, sign*h), b+u*complex(-h, sign*h), b])
                if valid(parts):
                    best, gain = parts, h*factor
                    break
            h -= .25
        if best:
            install(line, best)
            result['widenLines'][:] = [w for w in result['widenLines'] if w['id'] != line['id']]
        return gain

    def drop(short, remaining, tol):
        plan = profile or {}
        layers = [item['id'] for item in plan.get('layerPlan', [])]
        classes = plan.get('classes', [])
        for cls in classes.values() if isinstance(classes, dict) else classes:
            if short in cls.get('nets', []) and 'layers' in cls:
                layers = cls['layers']
                break
        if not layers:
            return 0
        diameter = median([v['diameter'] for v in vias] or [24.])
        bore = median([v['holeDiameter'] for v in vias if v.get('holeDiameter')] or [12.])
        drill_gap = hole_clearance_mil + .5
        pitch = max(diameter + clearance_mil + 2, bore + drill_gap)
        holes = hole_index()
        scene = snapshot()
        # Walk both orientations, stopping at electrical junctions.
        incident = {}
        ends = {}
        for key, line in tracks.items():
            if _net(line) == short:
                ends[key] = tuple(complex(*p) for p in _ends(line))
                for z in ends[key]:
                    incident.setdefault(z, []).append(key)
        pinned = {complex(o['x'], o['y']) for o in movable.values()}
        pinned.update(complex(o['x'], o['y']) for o in fixed.values() if _net(o) == short)

        # A T junction can land in the interior of an unsplit trace.
        for joint, keys in incident.items():
            if len(keys) == 2:
                layer = tracks[keys[0]]['layerId']
                if any(k not in keys and tracks[k]['layerId'] == layer and
                       abs(abs(joint-p)+abs(joint-q)-abs(q-p)) < 1e-9
                       for k, (p, q) in ends.items()):
                    pinned.add(joint)

        def chains():
            seen = set()
            for key, (a, b) in ends.items():
                line = tracks[key]
                if line.get('locked'):
                    continue
                for start, end in ((a, b), (b, a)):
                    keys, points = [key], [start, end]
                    while True:
                        token = frozenset(keys)
                        if token not in seen:
                            seen.add(token)
                            yield tuple(keys), tuple(points)
                        joint = points[-1]
                        edges = incident[joint]
                        if len(keys) == 6 or joint in pinned or len(edges) != 2:
                            break
                        nxt = edges[0] if edges[1] == keys[-1] else edges[1]
                        if (nxt in keys or tracks[nxt].get('locked') or
                                tracks[nxt]['layerId'] != line['layerId']):
                            break
                        p, q = ends[nxt]
                        keys.append(nxt)
                        points.append(q if p == joint else p)

        def commit(keys, parts):
            removed = [tracks.pop(k) for k in keys]
            originals = [s for s in removed if 'id' in s]
            consumed = {id(s) for s in removed}
            pending = [] if originals else parts
            for rep in replacements.values():
                updated = []
                for s in rep['newSegments']:
                    if id(s) in consumed:
                        updated.extend(pending)
                        pending = []
                    else:
                        updated.append(s)
                rep['newSegments'] = updated
            for i, s in enumerate(originals):
                record(s, parts if i == 0 else [])
            result['widenLines'][:] = [w for w in result['widenLines'] if w['id'] not in keys]
            for s in parts:
                tracks[object()] = s

        def positions(points, u, length):
            a, b = points[0], points[-1]
            if length >= pitch:
                yield a, b
                for i, p in enumerate(points):
                    for q in points[i+1:]:
                        if abs(q-p) >= pitch:
                            yield p, q
                for inset in (min(24., (length-pitch)/2), (length-pitch)/2):
                    yield a+u*inset, b-u*inset
                for x in range(0, int(length-pitch)+1, 5):
                    yield a+u*x, a+u*(x+pitch)
            for d in (12., 24., 36.):
                for side in (1, -1):
                    offset = u*complex(0, side*d)
                    if length >= pitch:
                        yield a+offset, b+offset
                    if length+2*d >= pitch:
                        yield a+offset-u*d, b+offset+u*d
            for p, q in zip(points, points[1:]):
                for z in (p, (p+q)/2):
                    for radius in (pitch, pitch+8):
                        for i in range(8):
                            yield z, z + radius*complex(math.cos(i*math.pi/4),
                                                        math.sin(i*math.pi/4))

        def xy(z):
            return z.real, z.imag

        def patterns(span, spacing, c, landing):
            # Each template supplies square corners, minimum height and dL/dh.
            # Keep a full clearance between nonadjacent chamfer segments.
            step = max(2*spacing, 18.)
            run = max(step, 2*c+spacing+1e-6)
            for n in range(1, 7):
                stride = span/(2*n-1)
                if stride < run:
                    break

                def direct(h, n=n, stride=stride):
                    path = [0j]
                    for i in range(n):
                        x = 2*i*stride
                        path.extend((complex(x, h), complex(x+stride, h)))
                        if i+1 < n:
                            path.extend((complex(x+stride, 0), complex(x+2*stride, 0)))
                    return path + [complex(span)]

                yield direct, max(landing+c, run if n > 1 else 0), 2*n

            # Fan out along the baseline before folding above both vias.
            # The return runs above the landings, leaving both drills clear.
            for n in range(2, 7):
                rise = max(step, landing+1e-6)
                extent = max(landing+c+1e-6, ((2*n-1)*run-span)/2)
                stride = (span+2*extent)/(2*n-1)

                def expanded(h, n=n, extent=extent, stride=stride, rise=rise):
                    path = [0j, complex(-extent)]
                    for i in range(n):
                        x = 2*i*stride-extent
                        path.extend((complex(x, h), complex(x+stride, h)))
                        if i+1 < n:
                            path.extend((complex(x+stride, rise), complex(x+2*stride, rise)))
                    return path + [complex(span+extent), complex(span)]

                yield expanded, rise+run, 2*n

            # Trade height for horizontal reach in shallow windows.
            reach = landing+c+1e-6

            def wide(h):
                return [0j, complex(-reach), complex(-reach, h),
                        complex(span+reach, h), complex(span+reach), complex(span)]

            yield wide, run, 2
            for height in (run, run+step/2, run+step):
                def lateral(h, height=height):
                    return [0j, complex(-h), complex(-h, height),
                            complex(span+h, height), complex(span+h), complex(span)]
                yield lateral, reach, 4

        stationary = []
        for o in [*fixed.values(), *movable.values()]:
            if 'diameter' in o or (o.get('width') and o.get('height')):
                stationary.append((_net(o), 12 if 'diameter' in o else o.get('layerId', 12), *_core(o)))
        candidates = sorted(chains(), key=lambda item: -abs(item[1][-1]-item[1][0]))
        for keys, points in candidates:
            for gap in dict.fromkeys((max(copper, clearance_mil+.5), clearance_mil+.5)):
                line = tracks[keys[0]]
                original = sum(abs(p-q) for p, q in zip(points, points[1:]))
                source = line['layerId']
                targets = [layer for layer in layers if layer not in (source, 12)]
                a, b = points[0], points[-1]
                length = abs(b-a)
                if not length or not targets:
                    continue
                u = (b-a)/length
                width = line['width']
                # Same-net copper is an obstacle too, except at retained connections.
                neighbors = [(o['layerId'], *_core(o)) for k, o in tracks.items()
                             if k not in keys and _net(o) == short]
                neighbors.extend((layer, shape, r) for net, layer, shape, r in stationary
                                 if net == short)

                nearby_copper = SpatialObstacles((None, *item) for item in neighbors)

                def clear(obj, joints=()):
                    shape, r = _core(obj)
                    layer = obj.get('layerId', 12)
                    # Drill-to-drill clearance applies to vias, copper gap to tracks.
                    if 'startX' in obj and not _clear(shape, r, None, 12, holes, gap):
                        return False
                    if board is not None and (not board.covers(shape) or
                                              shape.distance(boundary) < r+gap):
                        return False
                    for _, _, other, radius in nearby_copper.nearby(shape.bounds, layer, r+gap):
                        if shape.distance(other) >= r+radius+gap:
                            continue
                        if not any(other.distance(Point(j)) <= radius + .5 and
                                   (other.geom_type == 'Polygon' or shape.intersection(other).length == 0)
                                   for j in joints):
                            return False
                    return safe(obj, gap, scene)

                spacing = width+gap
                landing = diameter/2+width/2+gap
                c = spacing/math.sqrt(2) + 1e-6
                for v1, v2 in dict.fromkeys(positions(points, u, length)):
                    span = abs(v2-v1)
                    budget = remaining+original-abs(a-v1)-abs(b-v2)
                    if span < max(pitch-1e-8, diameter+gap) or budget <= span:
                        continue
                    pair = [dict(net=short, x=z.real, y=z.imag, diameter=diameter,
                                 holeDiameter=bore) for z in (v1, v2)]
                    if any(not _clear(Point(xy(z)), bore/2, None, 12, holes, drill_gap)
                           or not clear(v, [xy(z)] if z == j else ())
                           for v, z, j in zip(pair, (v1, v2), (a, b))):
                        continue
                    before = [_segment(line, xy(a), xy(v1))] if a != v1 else []
                    after = [_segment(line, xy(v2), xy(b))] if b != v2 else []
                    if any(not clear(s, [xy(j)]) or
                           LineString(_ends(s)).distance(Point(xy(opposite))) < landing
                           for group, j, opposite in ((before, a, v2), (after, b, v1))
                           for s in group):
                        continue
                    if before and after and LineString(_ends(before[0])).distance(
                            LineString(_ends(after[0]))) < spacing:
                        continue
                    direction = (v2-v1)/span
                    for pattern, low, slope in patterns(span, spacing, c, landing):
                        corners = pattern(low)
                        minimum = (sum(abs(q-p) for p, q in zip(corners, corners[1:]))
                                   - (len(corners)-2)*c*(2-math.sqrt(2)))
                        high = low+(budget-minimum-1e-7)/slope
                        if high < low:
                            continue
                        for layer in targets:
                            template = dict(line, layerId=layer)
                            for side in (1, -1):
                                def trial(h):
                                    path = [v1]
                                    raw = pattern(h)
                                    for p, q, r in zip(raw, raw[1:], raw[2:]):
                                        for neighbor in (p, r):
                                            z = q+c*(neighbor-q)/abs(neighbor-q)
                                            path.append(v1+direction*complex(z.real, side*z.imag))
                                    path.append(v2)
                                    inner, axes = [], []
                                    for i, (p, q) in enumerate(zip(path, path[1:])):
                                        s = _segment(template, xy(p), xy(q))
                                        axis = LineString(_ends(s))
                                        if (not clear(s) or
                                                (i and axis.distance(Point(xy(v1))) < landing) or
                                                (q != v2 and axis.distance(Point(xy(v2))) < landing) or
                                                any(axis.distance(prev) < spacing for prev in axes[:-1])):
                                            return None
                                        axes.append(axis)
                                        inner.append(s)
                                    return before+inner+after

                                floor = max(low, high-(tol-1e-7)/slope)
                                h = high
                                parts = trial(h)
                                while not parts and h > floor:
                                    upper = h
                                    h = max(floor, h-1.)
                                    parts = trial(h)
                                    if parts:
                                        while upper-h > .001:
                                            mid = (upper+h)/2
                                            refined = trial(mid)
                                            if refined:
                                                h, parts = mid, refined
                                            else:
                                                upper = mid
                                if not parts:
                                    continue
                                gain = sum(math.dist(*_ends(s)) for s in parts)-original
                                if not 0 < gain <= remaining or remaining-gain > tol:
                                    continue
                                commit(keys, parts)
                                snapshot.cache_clear()
                                result['addVias'].extend(pair)
                                for v in pair:
                                    movable[object()] = v
                                return gain
        return 0

    for exp in pairs:
        data = exp.get('errData') or {}
        p, n = data.get('net_P'), data.get('net_N')
        tol = _distance(exp, 'clearance', 10.)
        target = min(tol*.45, 4.5)
        lengths = {net: sum(math.dist(*_ends(o)) for o in tracks.values() if _net(o) == net)
                   for net in (p, n)}
        lp, ln = lengths[p], lengths[n]
        remaining = abs(lp-ln)
        if not (lp and ln):
            remaining = _distance(exp, 'width', None)
            lp, ln = data.get('value_P'), data.get('value_N')
        if not p or not n or remaining is None or lp is None or ln is None or (lp == ln and remaining):
            result['unresolved'].append(dict(name='DifferentPairLengthError', ids=[p, n],
                                             reason='Missing differential route lengths'))
            continue
        short = p if float(lp) < float(ln) else n
        candidates = [o for o in tracks.values() if _net(o) == short and 'id' in o
                      and not o.get('locked')]
        for line in sorted(candidates, key=lambda o: math.dist(*_ends(o)), reverse=True):
            if remaining <= target:
                break
            remaining -= meander(line, remaining)
        if remaining > tol:
            remaining -= drop(short, remaining, tol)
        if remaining > tol:
            result['unresolved'].append(dict(name='DifferentPairLengthError', ids=[p, n],
                                             remainingMil=remaining, reason='Insufficient safe space'))
    result['summary'] = {key: len(value) for key, value in result.items()}
    return result
