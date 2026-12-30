"""Deterministic local refinement on signal pin half-perimeter wirelength."""
from collections import defaultdict

from src.project.geometry import rotate
from src.project.inspect import power


def pin_offsets(parts):
    offsets = {}
    for ref,part in parts.items():
        nets = part['pinNets']
        pads = part['geometry']['pads']
        missing = set(nets)-{pad['pin'] for pad in pads}
        if missing:
            raise ValueError(f'{ref} 缺少封装焊盘 {sorted(missing)}')
        coords = defaultdict(list)
        for pad in pads:
            net = nets.get(pad['pin'])
            if net and not power(net):
                coords[net].append(pad['center'])
        offsets[ref] = dict(coords)
    return offsets


def placed(offsets, pose):
    x,y,angle = pose
    return {net:[(x+dx,y+dy) for dx,dy in (rotate(pt,angle) for pt in points)]
            for net,points in offsets.items()}


def span(points):
    xs,ys = zip(*points)
    return max(xs)-min(xs)+max(ys)-min(ys)


def hpwl(offsets, poses):
    nets = defaultdict(list)
    for r,pos in poses.items():
        for n,points in placed(offsets[r],pos).items():
            nets[n].extend(points)
    return round(sum(span(pts) for pts in nets.values()),5)


def components(rules,offsets):
    links = defaultdict(set)
    for rule in rules['proximity']:
        r,t = rule['ref'],rule['target']
        links[r].add(t)
        links[t].add(r)
    seen = set()
    for root in sorted(links):
        if root in seen:
            continue
        group = set()
        stack = [root]
        while stack:
            r = stack.pop()
            if r not in group:
                group.add(r)
                stack.extend(links[r]-group)
        seen.update(group)
        if group.isdisjoint(rules['fixed']) and any(offsets[r] for r in group):
            yield sorted(group)


DIRECTIONS = ((0,0),(1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1))


def improve_group(parts,offsets,poses,rules,legal,group):
    def area(r):
        l,t,u,b = parts[r]['geometry']['box']
        return (u-l)*(b-t)

    pivot = max(group,key=area)
    nets = sorted({n for r in group for n in offsets[r]})
    peers = {n:[] for n in nets}
    for r,pos in poses.items():
        if r not in group:
            for n,pts in placed(offsets[r],pos).items():
                if n in peers:
                    peers[n].extend(pts)

    def cost(candidate):
        points = {n:pts.copy() for n,pts in peers.items()}
        for r in group:
            for n,pts in placed(offsets[r],candidate[r]).items():
                points[n].extend(pts)
        return round(sum(span(pts) for pts in points.values()),7)

    grid = rules['grid']
    best = cost(poses)
    for step in sorted({max(1,round(s/grid)) for s in (4,2,1,.5,grid)},reverse=True):
        for _ in range(32):
            winner = None
            cx,cy,_ = poses[pivot]
            for da in (0,90,180,270):
                if any((poses[r][2]+da)%360 not in rules['rotations'] for r in group):
                    continue
                rotated = {}
                for r in group:
                    x,y,a = poses[r]
                    dx,dy = rotate((x-cx,y-cy),da)
                    rotated[r] = (cx+dx,cy+dy,(a+da)%360)
                for i,j in DIRECTIONS:
                    candidate = {r:(round(x+i*step*grid,7),round(y+j*step*grid,7),a)
                                 for r,(x,y,a) in rotated.items()}
                    score = cost(candidate)
                    if score>=best:
                        continue
                    current = poses | candidate
                    if all(legal(r,current[r],current) for r in group):
                        best,winner = score,current
            if winner is None:
                break
            poses = winner
    return poses


def improve(parts, offsets, initial, rules, legal):
    poses = improve_single(offsets,initial,rules,legal)
    if rules.get('proximity'):
        for group in components(rules,offsets):
            poses = improve_group(parts,offsets,poses,rules,legal,group)
        poses = improve_single(offsets,poses,rules,legal)
    return poses


def improve_single(offsets, initial, rules, legal):
    poses = dict(initial)
    locs = {r:placed(offsets[r],p) for r,p in poses.items()}
    grid = rules['grid']
    movable = sorted((r for r in poses if r not in rules['fixed'] and offsets[r]),
                     key=lambda r:(-len(offsets[r]),r))
    for step in sorted({max(1,round(s/grid)) for s in (2,1,.5,grid)},reverse=True):
        for r in movable:
            x,y,a = poses[r]
            peers = {n:[pt for other,pins in locs.items() if other!=r for pt in pins.get(n,())]
                     for n in offsets[r]}

            def cost(pins):
                return round(sum(span(peers[n]+pts) for n,pts in pins.items()),7)

            best = cost(locs[r])
            for angle in rules['rotations']:
                for dx,dy in DIRECTIONS:
                    pose = (round((round(x/grid)+dx*step)*grid,7),
                            round((round(y/grid)+dy*step)*grid,7),angle)
                    pins = placed(offsets[r],pose)
                    score = cost(pins)
                    if score<best and legal(r,pose,poses):
                        poses[r],locs[r],best = pose,pins,score
    return poses
