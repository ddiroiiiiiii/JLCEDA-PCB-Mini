"""Closed board contours in mm. Curves use chords plus an explicit error margin."""
from functools import lru_cache
import math

from shapely import intersects_xy, prepare
from shapely.geometry import box, LineString, Polygon
from shapely.ops import linemerge

MM = .0254
TOL = .005


def arc(a,b,degrees):
    if not 0<abs(degrees)<360:
        raise ValueError('板框圆弧角度无效')
    angle = math.radians(degrees)
    start,end = complex(*a),complex(*b)
    center = (start+end)/2 + (end-start)*.5j/math.tan(angle/2)
    radius = abs(start-center)*MM
    if radius<=0:
        raise ValueError('板框圆弧半径无效')
    # Maximum chord sagitta <= radius * segment_angle**2 / 8.
    count = max(2,math.ceil(abs(angle)*math.sqrt(radius/(8*TOL))))
    if count>4096:
        raise ValueError('板框圆弧超出可解析范围')
    for i in range(1,count):
        alpha = angle*i/count
        z = center+(start-center)*complex(math.cos(alpha),math.sin(alpha))
        yield z.real,z.imag
    yield b


def _rounded_rect_path(x,y,w,h,r):
    h_abs = abs(h)
    r = min(abs(r),abs(w)/2,h_abs/2)
    if r<=0:
        return [(x,y),(x+w,y),(x+w,y-h_abs),(x,y-h_abs),(x,y)],False
    x0,x1 = (x,x+w) if w>=0 else (x+w,x)
    y0,y1 = y,y-h_abs
    raw = [x0+r,y0,'L',x1-r,y0,'ARC',-90,x1,y0-r,
           'L',x1,y1+r,'ARC',-90,x1-r,y1,
           'L',x0+r,y1,'ARC',-90,x0,y1+r,
           'L',x0,y0-r,'ARC',-90,x0+r,y0]
    return parse_path(raw)


def _circle_coords(cx,cy,radius):
    if radius<=0:
        raise ValueError('板框圆弧半径无效')
    r_mm = radius*MM
    count = max(8,math.ceil(2*math.pi*math.sqrt(r_mm/(8*TOL))))
    if count>4096:
        raise ValueError('板框圆弧超出可解析范围')
    pts = [(cx+radius*math.cos(2*math.pi*i/count),
            cy+radius*math.sin(2*math.pi*i/count)) for i in range(count)]
    pts.append(pts[0])
    return pts,True


def parse_path(path):
    if path[:1]==['CIRCLE']:
        if len(path)<4:
            raise ValueError('板框路径不完整')
        _,cx,cy,radius = path[:4]
        return _circle_coords(cx,cy,radius)
    if path[:1]==['R']:
        x,y,w,h = path[1:5]
        extra = path[5:]
        if extra:
            if len(extra)>=2 and extra[0]==0 and isinstance(extra[1],(int,float)) and extra[1]>0:
                return _rounded_rect_path(x,y,w,h,extra[1])
            if any(extra):
                raise ValueError('暂不支持带圆角或旋转参数的矩形')
        return [(x,y),(x+w,y),(x+w,y-abs(h)),(x,y-abs(h)),(x,y)],False
    if len(path)<4:
        raise ValueError('板框路径不完整')
    coords = [tuple(path[:2])]
    curved = False
    i = 2
    while i<len(path):
        if path[i]=='L':
            i+=1
        if i>=len(path):
            raise ValueError('板框路径缺少坐标')
        if path[i] in ('ARC','A'):
            angle,x,y = path[i+1:i+4]
            coords.extend(arc(coords[-1],(x,y),angle))
            curved = True
            i+=4
        else:
            x,y = path[i:i+2]
            if type(x) not in (int,float) or type(y) not in (int,float):
                raise ValueError('不支持的板框路径指令')
            coords.append((x,y))
            i+=2
    return coords,curved


def _snap_open_endpoints(lines, tol=0.02):
    """Bridge microscopic metric/imperial rounding gaps (<= tol mm) between degree-1 open ends."""
    chains = [list(line.coords) for line in lines]
    open_idx = [i for i,pts in enumerate(chains) if pts[0]!=pts[-1]]
    if not open_idx:
        return lines
    used = set()
    # Collect open endpoints as (chain_idx, end_pos_0_or_1, xy)
    ends = []
    for i in open_idx:
        ends.append((i,0,chains[i][0]))
        ends.append((i,1,chains[i][-1]))
    pairs = []
    for a in range(len(ends)):
        ia,ea,pa = ends[a]
        for b in range(a+1,len(ends)):
            ib,eb,pb = ends[b]
            if ia==ib and len(chains[ia])<3:
                continue
            d = math.hypot(pa[0]-pb[0],pa[1]-pb[1])
            if 0<d<=tol:
                pairs.append((d,a,b))
    pairs.sort()
    bridges = []
    for _,a,b in pairs:
        if a in used or b in used:
            continue
        used.add(a)
        used.add(b)
        bridges.append(LineString([ends[a][2],ends[b][2]]))
    if not bridges:
        return lines
    merged = linemerge([*lines,*bridges])
    return [merged] if merged.geom_type=='LineString' else list(merged.geoms)


def profile(records,board):
    segments = []
    seen = set()
    curved = False
    for kind,v in records:
        path = v.get('path')
        if not path:
            if (v['startX'],v['startY'])==(v['endX'],v['endY']) and kind=='LINE':
                continue
            path = [v['startX'],v['startY']]
            if kind=='ARC':
                path += ['ARC',v['angle']]
            path += [v['endX'],v['endY']]
        coords,has_arc = parse_path(path)
        curved |= has_arc
        local = [(round(x*MM-board['minX'],5),round(board['maxY']-y*MM,5)) for x,y in coords]
        if len(local)<2 or (len(local)==2 and local[0]==local[1]):
            continue
        sig = tuple(local) if local[0]<=local[-1] else tuple(reversed(local))
        if sig in seen:
            continue
        seen.add(sig)
        segments.append(LineString(local))
    if not segments:
        raise ValueError('板框未闭合、自交或存在分叉')
    merged = linemerge(segments)
    lines = [merged] if merged.geom_type=='LineString' else list(merged.geoms)
    if lines and not all(line.is_ring for line in lines):
        lines = _snap_open_endpoints(lines)
    if not lines or not all(line.is_ring for line in lines):
        raise ValueError('板框未闭合、自交或存在分叉')
    shells = sorted((Polygon(line) for line in lines),key=lambda p:p.area,reverse=True)
    shape = Polygon(shells[0].exterior,[p.exterior for p in shells[1:]])
    if not shape.is_valid or shape.is_empty or shape.area<=0:
        raise ValueError('需要一个有效外框和互不交叠的内部开槽')
    l,t,r,b = shape.bounds
    if max(abs(l),abs(t),abs(r-board['width']),abs(b-board['height']))>.001:
        raise ValueError('圆弧超出顶点外接矩形，无法确认板框尺寸')
    if shape.equals(box(*shape.bounds)):
        return None
    return dict(rings=[[[x,y] for x,y in ring.coords] for ring in [shape.exterior,*shape.interiors]],
                toleranceMm=TOL if curved else 0,areaMm2=round(shape.area,5))


def effective(raw,board):
    """Retain the source contour at its original size; never scale physical slots."""
    size = tuple(raw.get('size',[board['width'],board['height']]))
    same = size==(board['width'],board['height'])
    if same and board.get('outlineError'):
        raise ValueError('无法验证原板轮廓：'+board['outlineError'])
    original = board.get('profile') if same else None
    if 'profile' in raw and raw['profile']!=original:
        raise ValueError('板框记录与源工程不匹配')
    return original


@lru_cache(maxsize=32)
def _shape(rings,inset):
    poly = Polygon(rings[0],rings[1:])
    if inset:
        poly = poly.buffer(-inset,join_style='mitre')
    prepare(poly)
    return poly


def region(c,inset=0):
    spec = c.get('profile')
    if not spec:
        return None
    rings = tuple(tuple(map(tuple,ring)) for ring in spec['rings'])
    return _shape(rings,inset+spec['toleranceMm'])


def contains(c,rect):
    poly = region(c,c['edge'])
    return poly is None or poly.covers(box(*rect))


class Grid:
    """Row-major occupancy. Rectangle stamping avoids a tuple per blocked point."""
    def __init__(self,width,height,data=None):
        self.width = width
        self.height = height
        self.data = bytearray(width*height) if data is None else data

    def copy(self):
        return Grid(self.width,self.height,self.data.copy())

    def __contains__(self,xy):
        x,y = xy
        return 0<=x<self.width and 0<=y<self.height and self.data[y*self.width+x]!=0

    def block(self,rect,margin,step):
        left,top,right,bottom = rect
        x0 = max(0,math.ceil((left-margin)/step))
        x1 = min(self.width,math.floor((right+margin)/step)+1)
        y0 = max(0,math.ceil((top-margin)/step))
        y1 = min(self.height,math.floor((bottom+margin)/step)+1)
        if x1<=x0 or y1<=y0:
            return
        row = b'\x01'*(x1-x0)
        for pos in range(y0*self.width,y1*self.width,self.width):
            self.data[pos+x0:pos+x1] = row


def blocked_cells(c,r,rad):
    step = r['grid']
    w,h = c['size']
    width,height = math.floor(w/step)+1,math.floor(h/step)+1
    result = Grid(width,height)
    if c.get('profile'):
        poly = region(c,r['edge']+rad+step/2)
        xs = [i*step for i in range(width)]
        for j in range(height):
            outside = ~intersects_xy(poly,xs,j*step)
            result.data[j*width:(j+1)*width] = outside.tobytes()
    return result
