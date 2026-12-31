"""Conservative offline GND fill for solid, single-contour, one-zone layers."""
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from src.project.outline import MM, parse_path
from src.project.geometry import compact, uid

# POURED uses tenths of the numeric coordinates used in POUR paths.
UNIT = 10*MM


def ring(coords):
    result = []
    for x,y in coords:
        if result:
            result.append('L')
        result.extend((round(x/UNIT,7),round(-y/UNIT,7)))
    return result


def decode(item):
    rings = [[(x*UNIT,-y*UNIT) for x,y in parse_path(p)[0]] for p in item['path']]
    return Polygon(rings[0],rings[1:])


def xy(v,key):
    return v[key+'X']*MM,-v[key+'Y']*MM


def fill_layer(v,rows,pads,gap,spoke):
    z = v['layerId']
    if v['netName']!='GND' or v['pourType']['pourType']!='SOLID' or len(v['path'])!=1:
        raise ValueError('只支持单轮廓 GND 实心铺铜')
    area = Polygon([(x*MM,-y*MM) for x,y in parse_path(v['path'][0])[0]])
    foreign,ground,thermal,arms = [],[],[],[]
    for pad in pads:
        if z!=1 and not pad['both']:
            continue
        g = box(*pad['rect'])
        if pad['net']!='GND':
            foreign.append(g)
            continue
        ground.append(g)
        thermal.append(g.buffer(spoke,join_style='mitre'))
        x,y = pad['xy']
        l,t,r,b = g.bounds
        arms.extend([box(l-2*spoke,y-spoke/2,r+2*spoke,y+spoke/2),
                     box(x-spoke/2,t-2*spoke,x+spoke/2,b+2*spoke)])
    for h,p in rows:
        if h['type']=='LINE' and p['layerId']==z:
            g = LineString([xy(p,'start'),xy(p,'end')]).buffer(p['width']*MM/2)
        elif h['type']=='VIA':
            g = Point(xy(p,'center')).buffer(p['viaDiameter']*MM/2)
        else:
            continue
        (ground if p['netName']=='GND' else foreign).append(g)
    other = unary_union(foreign)
    plane = area.difference(other.buffer(gap+.007))
    plane = plane.difference(unary_union(thermal).difference(unary_union(arms)))
    # Remove thin slivers, then keep only pieces touching routed ground.
    plane = plane.buffer(-.08).buffer(.08).intersection(plane)
    contact = unary_union(ground)
    pieces = []
    for g in getattr(plane,'geoms',[plane]):
        if g.is_empty or g.geom_type!='Polygon' or g.intersection(contact).area<.005:
            continue
        g = orient(g.simplify(.001),sign=1)
        item = dict(strokeWidth=0,fill=True,id=uid(),
                    path=[ring(loop.coords) for loop in [g.exterior,*g.interiors]])
        poly = decode(item)
        if not poly.is_valid or not area.buffer(.002).covers(poly) or poly.distance(other)<gap:
            raise ValueError(f'层 {z} 铜面转换或净距校验失败')
        pieces.append(item)
    if not pieces:
        raise ValueError(f'层 {z} 无相连地铜')
    return pieces


def ground_records(rows,pads,gap=.305,spoke=.254):
    if gap<=0 or spoke<=0:
        raise ValueError('铜面间距与热焊盘辐条宽度必须为正')
    if any(h['type']=='POURED' for h,_ in rows):
        raise ValueError('仅对未铺铜的新工程生成离线候选')
    result = {}
    for h,v in rows:
        if h['type']=='POUR':
            z = v['layerId']
            if z in result:
                raise ValueError('同层多区域需由原生编辑器重建')
            result[z] = (dict(type='POURED',id=compact(['POURED',h['id']])),
                         dict(pourFill=fill_layer(v,rows,pads,gap,spoke)))
    return result
