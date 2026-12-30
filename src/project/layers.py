"""Two-plane orthogonal grid search. Transitions imply physical plated vias."""
from array import array
from heapq import heappop, heappush
from math import ceil, floor

from src.project.geometry import SLOT_TRACK, SLOT_RING, SLOT_DRILL
from src.project.outline import blocked_cells

EPS = 1e-7


def runs(trace):
    if 'runs' in trace:
        if 'points' in trace or not isinstance(trace['runs'],list) or not trace['runs']:
            raise ValueError('分层走线记录无效')
        return trace['runs']
    return [dict(layer='T',points=trace['points'])]


def bounds(a,b):
    return min(a[0],b[0]),min(a[1],b[1]),max(a[0],b[0]),max(a[1],b[1])


def search(seeds,end,planes,via_blocked,limits,via_limits,step,penalty,simplify):
    def legal(cell):
        x,y,l = cell
        lo,mx,my = limits
        return lo<=x<=mx and lo<=y<=my and (x,y) not in planes[l]
    def snap(pt):
        return round(pt[0]/step),round(pt[1]/step)
    ex,ey = snap(end['xy'])
    dest = {(ex,ey,z) for z in range(2 if end.get('through') else 1) if legal((ex,ey,z))}
    if not dest:
        dest = set(end.get('access',()))
    if not dest:
        return None
    xl,xh = min(x for x,_,_ in dest),max(x for x,_,_ in dest)
    yl,yh = min(y for _,y,_ in dest),max(y for _,y,_ in dest)
    def heuristic(x,y):
        return max(xl-x,x-xh,0)+max(yl-y,y-yh,0)
    # Store parent indices densely. Keep (x,y,z) tie-breaking identical to
    # the tuple-based queue, including when two planes have equal priority.
    stride = planes[0].width
    size = stride*planes[0].height
    prev = array('i',[-1])*(2*size)
    dist = [float('inf')]*(2*size)
    blocked = [plane.data for plane in planes]
    via_mask = via_blocked.data
    queue = []
    for src in sorted(seeds):
        if legal(src):
            x,y,z = src
            idx = y*stride+x+z*size
            dist[idx] = 0
            heappush(queue,(heuristic(x,y),0,x,y,z,idx))
    low,high_x,high_y = via_limits
    lo,mx,my = limits
    while queue:
        _,neg,x,y,z,idx = heappop(queue)
        if -neg!=dist[idx]:
            continue
        if (x,y,z) in dest:
            cells = []
            while idx>=0:
                plane,pos = divmod(idx,size)
                j,i = divmod(pos,stride)
                cells.append((i,j,plane))
                idx = prev[idx]
            cells.reverse()
            break
        pos = idx-z*size
        mask = blocked[z]
        cost = 1-neg
        for u,v,nxt in ((x+1,y,idx+1),(x-1,y,idx-1),(x,y+1,idx+stride),(x,y-1,idx-stride)):
            if lo<=u<=mx and lo<=v<=my and cost<dist[nxt] and not mask[nxt-z*size]:
                prev[nxt],dist[nxt] = idx,cost
                heappush(queue,(cost+heuristic(u,v),-cost,u,v,z,nxt))
        if (prev[idx]>=0 and low<=x<=high_x and low<=y<=high_y and not via_mask[pos]
                and not blocked[1-z][pos]):
            nxt = pos+(1-z)*size
            cost = penalty-neg
            if cost<dist[nxt]:
                prev[nxt],dist[nxt] = idx,cost
                heappush(queue,(cost+heuristic(x,y),-cost,x,y,1-z,nxt))
    else:
        return None
    legs = []
    for x,y,z in cells:
        layer = 'TB'[z]
        if not legs or legs[-1]['layer']!=layer:
            legs.append(dict(layer=layer,points=[]))
        legs[-1]['points'].append((round(x*step,7),round(y*step,7)))
    a,b = seeds[cells[0]],end['xy']
    first,last = legs[0]['points'],legs[-1]['points']
    first[:0] = [a,(first[0][0],a[1])]
    last.extend([(last[-1][0],b[1]),b])
    for leg in legs:
        leg['points'] = simplify(leg['points'])
        if len(leg['points'])<2:
            return None
    return legs


def add_pin(seeds,pad,step):
    x,y = pad['xy']
    for z in range(2 if pad.get('through') else 1):
        seeds[round(x/step),round(y/step),z] = (x,y)


def add_tracks(seeds,legs,step):
    """Use only grid points lying on an actual copper centerline in this plane."""
    for leg in legs:
        z = 'TB'.index(leg['layer'])
        for a,b in zip(leg['points'],leg['points'][1:]):
            l,t,r,bottom = bounds(a,b)
            for i in range(ceil((l-EPS)/step),floor((r+EPS)/step)+1):
                for j in range(ceil((t-EPS)/step),floor((bottom+EPS)/step)+1):
                    x,y = round(i*step,7),round(j*step,7)
                    if l<=x<=r and t<=y<=bottom and abs((b[0]-a[0])*(y-a[1])-(b[1]-a[1])*(x-a[0]))<=EPS:
                        seeds.setdefault((i,j,z),(x,y))


def dual_route(c,pads,r,order,simplify,retained=()):
    step,gap = r['grid'],r['clearance']
    via = r['viaDiameter']/2
    def radius_of(n):
        return r.get('widths',{}).get(n,r['width'])/2
    w,h = c['size']
    def limits(rad):
        e = r['edge']+rad
        return ceil(e/step),floor((w-e)/step),floor((h-e)/step)
    via_lim = limits(via)
    paths = list(retained)
    vias = {(path['net'],tuple(leg['points'][0])) for path in retained for leg in path['runs'][1:]}
    cache = {}
    via_outside = blocked_cells(c,r,via)
    for net in order:
        radius = radius_of(net)
        lim = limits(radius)
        if radius not in cache:
            cache[radius] = blocked_cells(c,r,radius)
        outside = cache[radius]
        planes = [outside.copy(),outside.copy()]
        no_via = via_outside.copy()
        obstacles = [[],[]]
        def block(rect,layers,extra,foreign):
            if foreign:
                for layer in layers:
                    planes[layer].block(rect,gap+radius+extra+step/2-EPS,step)
                    obstacles[layer].append((rect,gap+radius+extra))
            no_via.block(rect,gap+via+extra-EPS,step)
        for p in pads:
            block(p['rect'],(0,1) if p.get('both') else (0,),0,p['net']!=net)
        # Conservative grid envelopes, exact continuous shapes in verify().
        for shape,margin in c.get('slots',()):
            rect = shape.bounds
            clearance = margin+radius+SLOT_TRACK
            for layer in (0,1):
                planes[layer].block(rect,clearance+step/2-EPS,step)
                obstacles[layer].append((rect,clearance))
            no_via.block(rect,margin+max(via+SLOT_RING,r['viaDrill']/2+SLOT_DRILL)-EPS,step)
        for rect in c['keepouts']:
            block(rect,(0,1),0,True)
        for path in paths:
            if path['net']!=net:
                for leg in path['runs']:
                    pts = leg['points']
                    for a,b in zip(pts,pts[1:]):
                        # Keep the corridor around a pre-routed diagonal, not its whole bounding box.
                        dx,dy = b[0]-a[0],b[1]-a[1]
                        pieces = max(1,ceil(abs(dx)/step)) if dx and dy else 1
                        start = a
                        for i in range(1,pieces+1):
                            end = (a[0]+dx*i/pieces,a[1]+dy*i/pieces) if i<pieces else b
                            block(bounds(start,end),('TB'.index(leg['layer']),),radius_of(path['net']),True)
                            start = end
        for n,pt in sorted(vias):
            block(bounds(pt,pt),(0,1),via,n!=net)
        def access(p):
            from shapely.geometry import LineString, box
            x,y = p['xy']
            initial = round(x/step),round(y/step)
            lo,mx,my = lim
            result = []
            for z in range(2 if p.get('through') else 1):
                if initial not in planes[z] and lo<=initial[0]<=mx and lo<=initial[1]<=my:
                    continue
                left,top,right,bottom = p['rect']
                cells = [(i,j) for i in range(max(lo,ceil(left/step)),min(mx,floor(right/step))+1)
                         for j in range(max(lo,ceil(top/step)),min(my,floor(bottom/step))+1)
                         if (i,j) not in planes[z]]
                cells.sort(key=lambda k:(abs(k[0]*step-x)+abs(k[1]*step-y),k))
                for i,j in cells[:40]:
                    u,v = round(i*step,7),round(j*step,7)
                    escape = LineString([(x,y),(u,y),(u,v)])
                    if any(escape.distance(box(*rect))<margin-EPS for rect,margin in obstacles[z]
                           if rect[0]-margin<=max(x,u) and rect[2]+margin>=min(x,u)
                           and rect[1]-margin<=max(y,v) and rect[3]+margin>=min(y,v)):
                        continue
                    result.append((i,j,z))
                    if len(result)>=4:
                        break
            return result
        def seed_pin(seeds,p):
            add_pin(seeds,p,step)
            for cell in access(p):
                seeds[cell] = p['xy']
        budget = r['limits'].get(net,{}).get('maxVias',float('inf'))
        budget -= sum(n==net for n,_ in vias)
        pins = {p['xy']:p for p in pads if p['net']==net}
        pending = set(pins)
        seeds = {}
        tree = {min(pending)}
        seed_pin(seeds,pins[min(pending)])
        # Retained routes were built from this same root. Only seed copper
        # already connected to it, never an unverified imported fragment.
        for path in retained:
            if path['net']==net:
                add_tracks(seeds,path['runs'],step)
                endpoint = tuple(path['runs'][-1]['points'][-1])
                tree.add(endpoint)
                seed_pin(seeds,pins[endpoint])
        pending -= tree
        while pending:
            _,_,b = min((abs(x-u)+abs(y-v),(x,y),(u,v))
                        for x,y in tree for u,v in pending)
            cost = max(1,ceil(r['viaPenalty']/step))
            disabled = (1,0,0)
            target = dict(pins[b],access=access(pins[b]))
            legs = search(seeds,target,planes,no_via,lim,via_lim if budget else disabled,step,cost,simplify)
            if legs and len(legs)-1>budget:
                legs = search(seeds,target,planes,no_via,lim,disabled,step,cost,simplify)
            pending.remove(b)
            if not legs:
                continue
            new = [leg['points'][0] for leg in legs[1:]]
            if any(abs(x-u)<2*via+gap-EPS and abs(y-v)<2*via+gap-EPS
                   for i,(x,y) in enumerate(new) for u,v in new[:i]):
                continue
            budget -= len(new)
            for pt in new:
                vias.add((net,pt))
                block(bounds(pt,pt),(0,1),via,False)
            tree.add(b)
            add_tracks(seeds,legs,step)
            seed_pin(seeds,pins[b])
            paths.append(dict(net=net,runs=legs))
    return paths
