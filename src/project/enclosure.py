"""通用四面开窗外壳。板面坐标 Y 向下，仅实体盒和 STL 使用右手系。"""
import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

from src.pcb.manufacture import MODEL_LAYERS, download, pcb_session
from src.project.geometry import finite, project_geometry, transform
from src.project.inspect import board_source

SIDES = ('left','right','top','bottom')
LO,HI = 'zMinFromPcbTop','zMaxFromPcbTop'
EPS = 1e-4


def _obj_text(path):
    path = Path(path)
    if path.suffix.lower() == '.zip':
        with ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith('.obj')]
            if not names:
                raise ValueError('ZIP 中没有 OBJ 文件')
            return archive.read(names[0]).decode('utf-8', 'replace')
    return path.read_text(encoding='utf-8', errors='replace')


def load_obj(path: Path):
    """Read an OBJ (or an OBJ-containing ZIP) into a small, JSON-friendly model."""
    vertices, faces, objects = [], [], []
    current = ''
    material = ''
    for line in _obj_text(path).splitlines():
        fields = line.strip().split()
        if not fields:
            continue
        if fields[0] in ('o', 'g'):
            current = fields[1] if len(fields) > 1 else ''
        elif fields[0] == 'usemtl':
            material = ' '.join(fields[1:])
        elif fields[0] == 'v' and len(fields) >= 4:
            vertices.append((float(fields[1]), -float(fields[2]), float(fields[3])))
        elif fields[0] == 'f' and len(fields) >= 4:
            raw = []
            for token in fields[1:]:
                try:
                    index = int(token.split('/', 1)[0])
                except ValueError:
                    continue
                index = index - 1 if index > 0 else len(vertices) + index
                if 0 <= index < len(vertices):
                    raw.append(index)
            for i in range(1, len(raw) - 1):
                faces.append({'vertices': (raw[0], raw[i], raw[i + 1]),
                              'object': current, 'material': material})
                objects.append(current)
    if not vertices:
        raise ValueError('OBJ 没有顶点')
    xs, ys, zs = zip(*vertices)
    return {'vertices': vertices, 'faces': faces, 'objects': objects,
            'vertexCount': len(vertices),
            'bounds': {'x': [min(xs), max(xs)], 'y': [min(ys), max(ys)],
                       'z': [min(zs), max(zs)]},
            'xRange': [min(xs), max(xs)], 'yRange': [min(ys), max(ys)],
            'zRange': [min(zs), max(zs)]}


def _check(name, passed, value=None, detail=None):
    item = {'name': name, 'pass': bool(passed)}
    if value is not None:
        item['value'] = value
    if detail:
        item['detail'] = detail
    return item


def _facets(box):
    # 循环选轴保持右手系，负方向面反转绕序。
    for axis in range(3):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        for sign in (-1, 1):
            normal = [0, 0, 0]
            normal[axis] = sign
            corners = []
            for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                point = list(box[:3])
                point[axis] = box[axis + (3 if sign > 0 else 0)]
                point[u], point[v] = box[u + 3 * a], box[v + 3 * b]
                corners.append(' '.join(f'{n:.12g}' for n in point))
            if sign < 0:
                corners.reverse()
            for i in (1, 2):
                yield ' '.join(map(str, normal)), (corners[0], corners[i], corners[i + 1])


def _thickness(path,uid):
    # inspect.load_project 只保留逻辑层，另按同一 PCB 与 ticket 读取物理层。
    layers = {}
    with ExitStack() as stack:
        if path.suffix.lower()=='.epro2':
            archive = stack.enter_context(ZipFile(path))
            streams = [stack.enter_context(archive.open(n)) for n in archive.namelist()
                       if n.lower().endswith('.epru')]
        else:
            root = path if path.is_dir() else path.parent
            files = [path] if path.suffix.lower()=='.epru' else sorted(root.glob('pcb/*.epcb2'))
            streams = [stack.enter_context(f.open('rb')) for f in files]
        for stream in streams:
            selected = False
            for i,line in enumerate(stream):
                if b'DOCHEAD' not in line and b'LAYER_PHYS' not in line:
                    continue
                head,raw = line.decode('utf-8-sig').strip().split('||',1)
                h,v = json.loads(head),json.loads(raw.removesuffix('|') or 'null')
                if h['type']=='DOCHEAD':
                    selected = v['docType']=='PCB' and v['uuid']==uid
                elif selected and h['type']=='LAYER_PHYS':
                    key,ticket = h.get('id',i),h.get('ticket',i)
                    if key not in layers or ticket>=layers[key][0]:
                        layers[key] = ticket,(v or {}).get('thickness',0)
    values = [v for _,v in layers.values()]
    if all(type(v) in (int,float) and v>=0 for v in values):
        mm = sum(values)*.0254
        if .2<=mm<=6:
            return mm
    return 1.6


def _export(source,out,eda):
    with pcb_session(source,out,eda) as client:
        rows = client.run("""
const comps = await eda.pcb_PrimitiveComponent.getAll();
return comps.map(c => ({ref:c.getState_Designator?.() ?? c.designator, model:!!c.getState_Model3D()}));
""")
        download(client,out/'board-obj.zip','get3DFile','board','obj',MODEL_LAYERS,'Parts',False)
    missing = sorted(row['ref'] for row in rows if not row['model'])
    return dict(total=len(rows),present=len(rows)-len(missing),missingRefs=missing)


def _measure(board,obj,fallback,pcb_max,trim):
    points = []
    if obj:
        for x,y,z in load_obj(obj)['vertices']:
            point = x-board['minX'],y+board['maxY'],z
            if not all(map(math.isfinite,point)):
                raise ValueError('OBJ 顶点坐标必须有限')
            points.append(point)
    if points:
        xs,ys,zs = zip(*points)
        top,tail = max(0.,max(zs)),max(0.,-min(zs)-pcb_max)
        over = -min(xs),max(xs)-board['width'],-min(ys),max(ys)-board['height']
    else:
        top,tail,over = fallback,0.,(0.,)*4
    effective = tail if trim is None else min(trim,tail)
    return points,dict(topMaxMm=top,untrimmedBottomMm=tail,effectiveBottomMm=effective,
                       pcbMaxMm=pcb_max,overhangMm=dict(zip(SIDES,[max(0.,v) for v in over])))


def _parts(board,parts,points,m,missing,warnings):
    width,length = board['width'],board['height']
    boxes,holes,ports,solids = {},[],[],{}
    for ref,p in sorted(parts.items()):
        pose = *p['posMm'],p['rotation']
        g = p['geometry']
        boxes[ref] = l,t,r,b = transform(g['box'],*pose)
        holes.extend(transform(pad['box'],*pose) for pad in g['pads'] if pad['drill']>0)
        a,c,d,e = transform(g['padBox'],*pose)
        gaps = l,width-r,t,length-b
        gap = min(gaps)
        edge = gap<.2-1e-6 and min(a,c,width-d,length-e)>=-1e-6
        interface = (gap<=2 and p['module'] in ('usb_interface','headers_connectors','buttons')
                     and not re.fullmatch(r'(?:R|C|L|FB|D|Q|RN)\d+',ref,re.I))
        side = SIDES[gaps.index(gap)] if edge or interface else None
        x0,x1 = l-(3 if side=='left' else .5),r+(3 if side=='right' else .5)
        y0,y1 = t-(3 if side=='top' else .5),b+(3 if side=='bottom' else .5)
        nearby = [(x,y,z) for x,y,z in points if x0<=x<=x1 and y0<=y<=y1]
        local = [point for point in nearby if point[2]>EPS]
        # 板下针脚与上方本体分开包络，避免把整个封装向下延伸到支撑柱。
        bottom = -m['pcbMaxMm']
        tails = [(x,y,max(bottom-m['effectiveBottomMm'],z)) for x,y,z in nearby
                 if z<bottom-EPS]
        if tails and m['effectiveBottomMm']>EPS:
            xs,ys,zs = zip(*tails)
            solids[ref+'/bottom'] = min(xs),-max(ys),min(zs),max(xs),-min(ys),bottom
        # 各方向的板外部分可低于 PCB 顶面，即使顶点分居薄壁两侧也须拦截。
        if side:
            outside = [(x,y,max(bottom-m['effectiveBottomMm'],z)) for x,y,z in nearby
                       if dict(left=x<0,right=x>width,top=y<0,bottom=y>length)[side]]
            if outside:
                xs,ys,zs = zip(*outside)
                left,right = min(xs),max(xs)
                top,base = min(ys),max(ys)
                if side=='left':
                    right = 0
                elif side=='right':
                    left = width
                elif side=='top':
                    base = 0
                else:
                    top = length
                solids[ref+'/outside'] = left,-base,min(0,min(zs)),right,-top,max(0,max(zs))
        height = max((z for _,_,z in local),default=0.)
        if not points:
            height = m['topMaxMm']
        elif side and (not local or ref in missing):
            height = max(3.5,m['topMaxMm'])
            warnings.append(f'{ref} 缺少局部 3D 高度，按 {height:g} mm 估计开窗')
        if side:
            start,end = (t,b) if side in SIDES[:2] else (l,r)
            ports.append(dict(ref=ref,side=side,start=start,end=end,height=height))
        if local:
            xs,ys,_ = zip(*local)
            l,t,r,b = min(l,min(xs)),min(t,min(ys)),max(r,max(xs)),max(b,max(ys))
        if height:
            solids[ref] = l,-b,0,r,-t,height
    return boxes,holes,ports,solids


def _safe(x,y,s,holes):
    return all(math.hypot(max(l-x-s,x-r,0),max(t-y-s,y-b,0))>=.5-1e-9
               for l,t,r,b in holes)


def _feet(w,h,holes):
    size = min(2.5,w/6,h/6)
    step = min(.5,size/2)
    nx,ny = [int(min(10,v/2-size)/step) for v in (w,h)]
    offsets = sorted((i*i+j*j,i*step,j*step) for i in range(nx+1) for j in range(ny+1))
    feet = []
    for right,bottom in ((False,False),(True,False),(False,True),(True,True)):
        for _,dx,dy in offsets:
            x,y = w-size-dx if right else dx,h-size-dy if bottom else dy
            if _safe(x,y,size,holes):
                feet.append(dict(x=x,y=y,size=size))
                break
        else:
            raise ValueError('板角附近找不到与通孔焊盘净距达到 0.5 mm 的支撑位')
    return feet


def _auto(w,h,thickness,m,ports,holes,wall,clearance,top_margin,bottom_margin,window_margin):
    pcb = dict(width=w,length=h,thicknessNominal=thickness,originOffsetX=clearance,
               originOffsetY=clearance)
    base = round(max(bottom_margin,m['effectiveBottomMm']+.3),3)
    depth = base+m['pcbMaxMm']
    cavity = dict(width=round(w+2*clearance,3),length=round(h+2*clearance,3),
                  height=round(depth+m['topMaxMm']+top_margin,3))
    windows = []
    for side in SIDES:
        limit = cavity['length' if side in SIDES[:2] else 'width']
        for p in sorted((p for p in ports if p['side']==side),key=lambda p:p['start']):
            a = max(0,clearance+p['start']-window_margin)
            b = min(limit,clearance+p['end']+window_margin)
            high = round(min(cavity['height']-depth,max(2.5,p['height']+.8)),3)
            if windows and windows[-1]['side']==side and a-windows[-1]['end']<1-1e-9:
                prev = windows[-1]
                prev['end'],prev[HI] = max(prev['end'],b),max(prev[HI],high)
                prev['refs'] = sorted(prev['refs']+[p['ref']])
            elif a<b:
                windows.append(dict(side=side,start=a,end=b,refs=[p['ref']],
                                    zMinFromPcbTop=-.3,zMaxFromPcbTop=high))
    return dict(units='mm',pcb=pcb,cavity=cavity,wallThickness=wall,pcbMaxMm=m['pcbMaxMm'],
                standoffBottom=base,minTopClearance=top_margin,windows=windows,
                standoffs=_feet(w,h,holes))


def _validate(spec,w,h,thickness,holes):
    def fields(row,names):
        if not isinstance(row,dict) or set(row)!=set(names.split()):
            raise ValueError(f'外壳规格字段应为 {names}')

    def positive(row,names):
        for key in names.split():
            if finite(row[key],key)<=0:
                raise ValueError(f'{key} 必须为正数')

    fields(spec,'units pcb cavity wallThickness pcbMaxMm standoffBottom minTopClearance windows standoffs')
    pcb,c = spec['pcb'],spec['cavity']
    fields(pcb,'width length thicknessNominal originOffsetX originOffsetY')
    fields(c,'width length height')
    positive(c,'width length height')
    positive(pcb,'width length thicknessNominal')
    positive(spec,'wallThickness pcbMaxMm standoffBottom')
    for key in ('originOffsetX','originOffsetY'):
        finite(pcb[key],key)
    if spec['units']!='mm' or finite(spec['minTopClearance'],'minTopClearance')<0:
        raise ValueError('外壳单位或最小顶部净距错误')
    if (pcb['width'],pcb['length'],pcb['thicknessNominal'],spec['pcbMaxMm'])!=(
            w,h,thickness,round(thickness*1.1,4)):
        raise ValueError('规格与源板尺寸或板厚不一致')
    if not isinstance(spec['windows'],list):
        raise ValueError('windows 必须为数组')
    for win in spec['windows']:
        fields(win,f'side start end refs {LO} {HI}')
        refs = win['refs']
        limit = c['length' if win['side'] in SIDES[:2] else 'width']
        if (win['side'] not in SIDES or not isinstance(refs,list) or not refs
                or not all(isinstance(r,str) and r.strip() for r in refs)
                or not 0<=finite(win['start'],'start')<finite(win['end'],'end')<=limit
                or finite(win[LO],LO)>=finite(win[HI],HI)):
            raise ValueError(f'开窗范围或位号错误 {refs}')
    feet = spec['standoffs']
    if not isinstance(feet,list) or len(feet)!=4:
        raise ValueError('需要 4 个支撑柱')
    for i,f in enumerate(feet):
        fields(f,'x y size')
        positive(f,'size')
        x,y,s = (finite(f[k],k) for k in ('x','y','size'))
        if (min(x,y,w-x-s,h-y-s)<-1e-8 or not _safe(x,y,s,holes)
                or any(x<g['x']+g['size'] and x+s>g['x'] and y<g['y']+g['size'] and y+s>g['y']
                       for g in feet[:i])):
            raise ValueError(f'支撑柱 {i+1} 越界、重叠或靠近通孔焊盘')


def shell_boxes(spec,include_lid=True):
    pcb,c,wall = spec['pcb'],spec['cavity'],spec['wallThickness']
    left,front = -pcb['originOffsetX'],pcb['originOffsetY']
    right,back = left+c['width'],front-c['length']
    x0,y0,x1,y1 = left-wall,back-wall,right+wall,front+wall
    bottom = -spec['pcbMaxMm']
    floor = bottom-spec['standoffBottom']
    ceil = floor+c['height']
    boxes = [('floor',(x0,y0,floor-wall,x1,y1,floor))]
    for side in SIDES:
        vertical = side in SIDES[:2]
        start,end = (0,c['length']) if vertical else (-wall,c['width']+wall)
        windows = [win for win in spec['windows'] if win['side']==side]
        cuts = sorted({start,end}|{win[k] for win in windows for k in ('start','end')})
        for i,(a,b) in enumerate(zip(cuts,cuts[1:])):
            if vertical:
                l,r = (x0,left) if side=='left' else (right,x1)
                low,high = front-b,front-a
            else:
                l,r = left+a,left+b
                low,high = (front,y1) if side=='top' else (y0,back)
            gaps = sorted((win[LO],win[HI]) for win in windows
                          if win['start']<=a and win['end']>=b)
            z = floor
            for j,(lo,hi) in enumerate(gaps+[(ceil,ceil)]):
                if z<min(lo,ceil)-1e-10:
                    boxes.append((f'{side}-{i}-{j}',(l,low,z,r,high,min(lo,ceil))))
                z = max(z,hi)
    for i,f in enumerate(spec['standoffs']):
        x,y,s = f['x'],f['y'],f['size']
        boxes.append((f'standoff-{i}',(x,-y-s,floor,x+s,-y,bottom)))
    if include_lid:
        boxes.append(('lid',(x0,y0,ceil,x1,y1,ceil+wall)))
    return boxes


def _stl(path,boxes,expected):
    with path.open('x',encoding='ascii') as stream:
        stream.write('solid enclosure\n')
        for _,box in boxes:
            for normal,vertices in _facets(box):
                stream.write(f'  facet normal {normal}\n    outer loop\n')
                for vertex in vertices:
                    stream.write(f'      vertex {vertex}\n')
                stream.write('    endloop\n  endfacet\n')
        stream.write('endsolid enclosure\n')
    lines = path.read_text('ascii').splitlines()
    vertices = [tuple(map(float,line.split()[1:])) for line in lines if line.strip().startswith('vertex ')]
    outer = [round(max(axis)-min(axis),9) for axis in zip(*vertices)]
    count = sum('facet normal' in line for line in lines)
    valid = (count==12*len(boxes)>0 and len(vertices)==3*count and len(outer)==3
             and all(math.isfinite(v) for point in vertices for v in point)
             and all(abs(a-b)<1e-7 for a,b in zip(outer,expected)))
    return dict(boxCount=len(boxes),triangles=count,outerMm=outer,valid=valid)


def _covered(port,spec):
    axis = 'Y' if port['side'] in SIDES[:2] else 'X'
    offset = spec['pcb']['originOffset'+axis]
    a,b = port['start']+offset,port['end']+offset
    # 支持用户把一扇开窗沿壁拆成多个相接窗口。
    for win in sorted(spec['windows'],key=lambda row:row['start']):
        if (win['side']==port['side'] and win['start']<=a+EPS and win[LO]<=EPS
                and win[HI]+.0005>=port['height']):
            a = max(a,win['end'])
    return a>=b-EPS


def _collisions(boxes,solids,points,m):
    hits = {}
    tail = -m['pcbMaxMm']-m['effectiveBottomMm']
    for name,box in boxes:
        refs = [ref for ref,s in solids.items()
                if all(min(box[i+3],s[i+3])-max(box[i],s[i])>EPS for i in range(3))]
        l,b,z0,r,t,z1 = box
        if any(l+EPS<x<r-EPS and b+EPS<-y<t-EPS and z0+EPS<max(tail,z)<z1-EPS
               for x,y,z in points):
            refs.append('OBJ')
        if refs:
            hits[name] = refs
    return hits


def _checks(spec,m,ports,boxes,solids,points,stl):
    pcb,c = spec['pcb'],spec['cavity']
    w,h = pcb['width'],pcb['length']
    x,y = pcb['originOffsetX'],pcb['originOffsetY']
    edge = min(x,y,c['width']-x-w,c['length']-y-h)
    top = c['height']-spec['standoffBottom']-m['pcbMaxMm']-m['topMaxMm']
    bottom = spec['standoffBottom']-m['effectiveBottomMm']
    missed = [p['ref'] for p in ports if not _covered(p,spec)]
    solids = {**solids,'PCB':(0,-h,-m['pcbMaxMm'],w,0,0)}
    hits = _collisions(boxes,solids,points,m)
    return [_check('pcbInCavity',edge>=.3-1e-9,edge),
            _check('topClearance',top>=spec['minTopClearance']-.0005,top),
            _check('bottomClearance',bottom>=.2-1e-9,bottom),
            _check('windowCoverage',not missed,missed),
            _check('shellSolidClearance',not hits,hits),
            _check('stlValid',all(item['valid'] for item in stl.values()))]


def _svg(spec,report,parts):
    root = ET.Element('svg',xmlns='http://www.w3.org/2000/svg',viewBox='0 0 1200 740')
    def label(x,y,text,size=16):
        ET.SubElement(root,'text',x=str(x),y=str(y),fill='#172b42',
                      style=f'font:{size}px sans-serif').text = text

    def rect(x,y,w,h,color,**attrs):
        ET.SubElement(root,'rect',x=str(x),y=str(y),width=str(w),height=str(h),
                      fill=color,stroke='#34495e',**attrs)

    pcb,c,m = spec['pcb'],spec['cavity'],report['measurements']
    w,h,wall = pcb['width'],pcb['length'],spec['wallThickness']
    ox,oy = pcb['originOffsetX'],pcb['originOffsetY']
    width,length,height = report['stl']['closed']['outerMm']
    scale = min(420/width,500/length)
    x,y = 300-width*scale/2,345-length*scale/2
    cx,cy = x+wall*scale,y+wall*scale
    px,py = cx+ox*scale,cy+oy*scale
    label(30,40,'顶视图 · 四面开窗',22)
    rect(x,y,width*scale,length*scale,'#a6b7ca')
    rect(cx,cy,c['width']*scale,c['length']*scale,'white')
    rect(px,py,w*scale,h*scale,'#cbebd8')
    refs = {p['ref'] for p in report['ports']}
    for ref,(l,t,r,b) in parts.items():
        rect(px+l*scale,py+t*scale,(r-l)*scale,(b-t)*scale,
             '#5187ac' if ref in refs else '#acc8ce')
    for f in spec['standoffs']:
        rect(px+f['x']*scale,py+f['y']*scale,f['size']*scale,f['size']*scale,'#d89764')
    for win in spec['windows']:
        side = win['side']
        a,d = win['start']*scale,(win['end']-win['start'])*scale
        if side in SIDES[:2]:
            u,v,dx,dy = x if side=='left' else cx+c['width']*scale,cy+a,wall*scale,d
        else:
            u,v,dx,dy = cx+a,y if side=='top' else cy+c['length']*scale,d,wall*scale
        rect(u,v,dx,dy,'#fff19a',**{'data-side':side})
        label(u,v+dy/2-3,', '.join(win['refs']),13)
    label(80,660,f'PCB  {w:g} × {h:g} mm     开窗 {len(spec["windows"])} 处')
    label(630,40,'X-Z 剖视图 · mm',22)
    depth = spec['standoffBottom']+m['pcbMaxMm']
    ceiling = c['height']-depth
    scale = min(500/width,300/(height+m['untrimmedBottomMm']))
    x,y = 630,100+(ceiling+wall)*scale
    px = x+(wall+ox)*scale
    def section(u,z,span,thick,color):
        rect(u,y-z*scale,span*scale,thick*scale,color)
    section(x,ceiling+wall,width,wall,'#a6b7ca')
    section(x,-depth,width,wall,'#a6b7ca')
    for u in (x,x+(width-wall)*scale):
        section(u,ceiling,wall,c['height'],'#d5dfea')
    for f in spec['standoffs']:
        section(px+f['x']*scale,-m['pcbMaxMm'],f['size'],spec['standoffBottom'],'#d89764')
    section(px,0,w,m['pcbMaxMm'],'#70b78c')
    section(px+w*.25*scale,m['topMaxMm'],w*.5,m['topMaxMm'],'#92bcd8')
    section(px+w*.45*scale,-m['pcbMaxMm'],w*.1,m['effectiveBottomMm'],'#bf8464')
    if report['trimTailMm'] is not None:
        z = y+(m['pcbMaxMm']+m['untrimmedBottomMm'])*scale
        ET.SubElement(root,'path',d=f'M {px} {z} h {w*scale}',stroke='red',**{'stroke-dasharray':'6 4'})
    coverage = report['model3dCoverage']
    ratio = f"{coverage['present']}/{coverage['total']}" if coverage else '未盘点'
    failed = ', '.join(row['name'] for row in report['checks'] if not row['pass'])
    lines = [f'外尺寸  {width:g} × {length:g} × {height:g} mm',
             "内腔  {width:g} × {length:g} × {height:g} mm".format(**c),
             f"顶高 {m['topMaxMm']:g}    顶部净空 {ceiling-m['topMaxMm']:.3f}",
             f"板厚上限 {m['pcbMaxMm']:g}    底面探出 {m['effectiveBottomMm']:g}",
             f"3D 覆盖率 {ratio}    "+('OBJ' if report['verified3d'] else '未完整验证'),
             '检查结果  '+('未通过' if failed else '通过')]
    for i,line in enumerate(lines):
        label(630,455+36*i,line)
    for i in range(0,len(failed),50):
        label(630,675+i//50*20,failed[i:i+50],13)
    data = ET.tostring(root,encoding='utf-8',xml_declaration=True)
    ET.fromstring(data)
    return data


def enclosure(source,out,*,board=None,obj=None,eda=None,fallback_height=None,spec=None,
              wall=1.5,clearance=1.,top_margin=1.,bottom_margin=1.,window_margin=.8,
              thickness=None,trim_tail=None):
    source,out = Path(source).resolve(),Path(out)
    root = source.parent if source.suffix.lower()=='.eprj3' else source
    if out.exists() or out.is_symlink() or out.resolve().is_relative_to(root):
        raise ValueError('请指定源工程外尚不存在的输出目录')
    if sum(v is not None for v in (eda,obj,fallback_height))!=1:
        raise ValueError('必须且只能指定 --obj、--eda 或 --fallback-height 之一')
    if obj is not None and Path(obj).suffix.lower() not in ('.obj','.zip'):
        raise ValueError('模型必须为 OBJ 或 ZIP')
    if eda is not None and not (source.is_dir() or source.suffix.lower()=='.eprj3'):
        raise ValueError('--eda 要求 .eprj3 工程')
    for key,val in dict(wall=wall,clearance=clearance,top_margin=top_margin,
                        bottom_margin=bottom_margin,window_margin=window_margin,
                        thickness=thickness,trim_tail=trim_tail,fallback_height=fallback_height).items():
        if val is None and key in ('thickness','trim_tail','fallback_height'):
            continue
        if (finite(val,key)<0 or key in ('wall','thickness','fallback_height') and val==0
                or key=='clearance' and val<.3):
            raise ValueError(f'{key} 超出允许范围')
    geometry,parts,_,uid = project_geometry(board_source(source,board))
    w,h = geometry['width'],geometry['height']
    thickness = thickness or _thickness(source,uid)
    warnings,coverage,missing = [],None,[]
    if eda is not None:
        coverage = _export(root,out,eda)
        obj = out/'board-obj.zip'
        missing = coverage['missingRefs']
        if missing:
            warnings.append('缺少 3D 模型：'+', '.join(missing))
    if fallback_height is not None:
        warnings.append('估高草案，未验证 3D 实体、底面和板外探出')
    points,m = _measure(geometry,obj,fallback_height,round(thickness*1.1,4),trim_tail)
    boxes,holes,ports,solids = _parts(geometry,parts,points,m,missing,warnings)
    if spec is None:
        spec = _auto(w,h,thickness,m,ports,holes,wall,clearance,top_margin,bottom_margin,window_margin)
    else:
        spec = json.loads(Path(spec).read_text('utf-8-sig'))
    _validate(spec,w,h,thickness,holes)
    if eda is None:
        out.mkdir(parents=True)
    def save(name,data):
        with (out/name).open('x',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=2,allow_nan=False)
            stream.write('\n')

    save('enclosure.json',spec)
    c,wall = spec['cavity'],spec['wallThickness']
    closed = shell_boxes(spec)
    stl = {}
    for name,lid in (('closed',True),('open',False)):
        expected = c['width']+2*wall,c['length']+2*wall,c['height']+(1+lid)*wall
        stl[name] = _stl(out/f'shell-{name}.stl',closed if lid else shell_boxes(spec,False),expected)
    checks = _checks(spec,m,ports,closed,solids,points,stl)
    report = dict(boardUuid=uid,verified3d=bool(points) and not missing,model3dCoverage=coverage,
                  measurements=m,trimTailMm=trim_tail,ports=ports,warnings=warnings,
                  checks=checks,stl=stl)
    report['pass'] = all(row['pass'] for row in checks)
    (out/'enclosure-fit.svg').write_bytes(_svg(spec,report,boxes))
    save('report.json',report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py enclosure',description='通用四面开窗外壳与实体干涉检查，尺寸单位 mm')
    parser.add_argument('source',type=Path)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--board')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--obj',type=Path,help='离线 OBJ 或包含 OBJ 的 ZIP')
    mode.add_argument('--eda',help='嘉立创专业版可执行文件')
    mode.add_argument('--fallback-height',type=float,help='无 OBJ 时估算顶高，仅生成草案')
    parser.add_argument('--spec',type=Path,help='自定义 enclosure.json')
    for name,default in [('wall',1.5),('clearance',1.),('top-margin',1.),('bottom-margin',1.),
                         ('window-margin',.8),('thickness',None),('trim-tail',None)]:
        parser.add_argument('--'+name,type=float,default=default)
    args = parser.parse_args(argv)
    try:
        report = enclosure(**vars(args))
    except (OSError,ValueError,KeyError,TypeError,BadZipFile,OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps({k:report[k] for k in ('pass','verified3d','warnings','checks')},ensure_ascii=False))
    return 0 if report['pass'] else 1
