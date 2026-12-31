"""Transfer source POUR definitions, never the stale POURED copper."""
import json

from shapely.geometry import Polygon, box
from src.project.geometry import mil
from src.project.inspect import MM
from src.project.outline import parse_path, region
from src.project.power_pour import contour


def inherit(rows,nets,enabled,board,c,inset):
    w,h = c['size']
    window = box(inset,inset,w-inset,h-inset)
    boundary = region(c,inset)
    if boundary is not None:
        window = window.intersection(boundary)
    for rect in c['keepouts']:
        window = window.difference(box(*rect))
    result = []
    for header,v in rows:
        if header['type']!='POUR' or v.get('netName') not in nets or v.get('layerId') not in enabled:
            continue
        name = v.get('name') or f'POUR{len(result)+1}'
        paths = v.get('path',[])
        if not paths:
            raise ValueError(f'{name} 缺少铺铜路径，请核对源工程或用 --pour none')
        if len(paths)>1:
            raise ValueError(f'{name} 含复合铺铜路径，请手动复核或用 --pour none')
        points,_ = parse_path(paths[0])
        source = Polygon([((x*MM-board['minX'])*w/board['width'],
                           (board['maxY']-y*MM)*h/board['height']) for x,y in points])
        if not source.is_valid or source.is_empty:
            raise ValueError(f'{name} 源铺铜轮廓无效')
        shape = window.intersection(source)
        if shape.is_empty:
            raise ValueError(f'{name} 裁剪后铺铜消失，请复核布局')
        if shape.equals(shape.envelope):
            x,y,u,b = shape.bounds
            path = ['R',mil(x),-mil(y),mil(u-x),mil(b-y),0,0]
        else:
            path = contour(shape)
        style = v.get('pourType') or dict(pourType='SOLID',fineness=8)
        method = style['pourType']
        result.append(dict(netName=v['netName'],layerId=v['layerId'],name=name,
                           priority=v.get('order',len(result)+1),width=v.get('width',10),
                           keepIsland=v.get('keepIsland',False),pourType=style,rect=path,
                           fillMethod=v.get('fillMethod') or dict(GRID45='45grid',GRID='90grid').get(method,method.lower())))
    return result


def selectors(rows,plan):
    active = {p['netName'] for p in plan}
    for h,v in rows:
        if h['type']=='RULE_SELECTOR':
            try:
                key = json.loads(h['id'])
            except (ValueError,TypeError):
                continue
            if any(key==['RULE_SELECTOR',['NET',n]] for n in active):
                yield h,v
