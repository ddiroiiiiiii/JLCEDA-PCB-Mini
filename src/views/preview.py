"""Self-contained SVG of an offline placement or audited routing plan."""
import argparse
import json
import math
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

from src.project.fit import datum
from src.project.geometry import project_geometry, transform, placement_sides, is_through_hole
from src.project.layers import LAYER_NAMES, runs
from src.project.inspect import board_source
from src.project.traces import audit_traces, inputs

COLORS = {'T':'#ff8c70','B':'#62b9ff','I1':'#4ecb8d','I2':'#a78bfa','I3':'#facc15','I4':'#38bdf8'}
INK = '#152d3b'
MUTED = '#506c7a'
ALERT = '#b02b52'
GAP = '#ff71bc'
BOARD = '#12343c'


def node(parent, tag, **attrs):
    return ET.SubElement(parent,tag,{k.replace('_','-'):str(v) for k,v in attrs.items()})


def text(parent,x,y,value,size=15,fill=INK,**attrs):
    el = node(parent,'text',x=x,y=y,fill=fill,font_size=size,**attrs)
    el.text = str(value)
    return el


def title(el,value):
    node(el,'title').text = value


def rectangle(parent,rect,**attrs):
    l,t,r,b = rect
    return node(parent,'rect',x=l,y=t,width=r-l,height=b-t,**attrs)


def gaps(groups):
    """Minimal straight guides between connected groups, never copper."""
    points = [[tuple(p['xy']) for p in chunk] for chunk in groups]
    joined = points.pop(0)
    while points:
        _,i,a,b = min((math.dist(a,b),i,a,b) for a in joined
                      for i,group in enumerate(points) for b in group)
        yield a,b
        joined.extend(points.pop(i))


def short(value,n=24):
    return value if len(value)<=n else value[:n-1]+'…'


def render(path,layout,report=None,index=None,layer='both',focus=None,replacements=None):
    if layer not in ('both',*COLORS):
        raise ValueError('图层应为 T、B、I1–I4 或 both')
    if report is not None:
        if index is not None and index!=report['candidate']:
            raise ValueError('走线与候选序号不一致')
        index = report['candidate']
    if index is None:
        index = 0
    geometry = project_geometry(board_source(path,layout.get('boardUuid')),layout['keptRefs'],replacements)
    c,pads,_ = inputs(path,layout,index,geometry)
    audit = audit_traces(path,layout,report,geometry) if report is not None else None
    planes = LAYER_NAMES[max(2,report['rules'].get('layers',1))] if report else LAYER_NAMES[2]
    if focus is not None and (focus not in {p['net'] for p in pads if p['net']} or
                              (audit and focus not in report['nets'])):
        raise ValueError('未找到指定网络或该网络未参与试布')
    candidate = layout['candidates'][index]
    poses = candidate['poses']
    w,h = c['size']
    sides = placement_sides(geometry[1],candidate.get('sides'))
    boxes = {ref:transform(p['geometry']['body'],*poses[ref],side=sides[ref])
             for ref,p in geometry[1].items()
             if layer not in ('T','B') or sides[ref]==layer or is_through_hole(p['geometry'])}
    left = min([0]+[b[0] for b in boxes.values()])
    top = min([0]+[b[1] for b in boxes.values()])
    right = max([w]+[b[2] for b in boxes.values()])
    bottom = max([h]+[b[3] for b in boxes.values()])
    scale = min(690/(right-left),690/(bottom-top))
    ox = 413-(right+left)*scale/2
    oy = 490-(bottom+top)*scale/2
    svg = ET.Element('svg',xmlns='http://www.w3.org/2000/svg',width='1200',height='940',
                     viewBox='0 0 1200 940',role='img')
    svg.set('font-family','DejaVu Sans, Noto Sans CJK SC, sans-serif')
    title(svg,'PCB Mini · 离线布局与布线预览')
    rectangle(svg,(0,0,1200,940),fill='#f3f6f7')
    text(svg,45,46,'PCB MINI   /   OFFLINE DESIGN',14,MUTED,font_weight=700,letter_spacing=2)
    heading = '布线预览' if audit else '布局预览'
    text(svg,43,91,heading+'   '+({'both':'双面叠加' if len(planes)==2 else '多层叠加','T':'顶层','B':'底层'}.get(layer,'内层 '+layer)),32,font_weight=700)
    text(svg,1155,86,f'{w:g} × {h:g} mm   /   俯视坐标',19,MUTED,text_anchor='end')
    rectangle(svg,(40,115,786,864),rx=12,fill='white')
    rectangle(svg,(808,115,1160,864),rx=12,fill='white')
    canvas = node(svg,'g',transform=f'translate({ox} {oy}) scale({scale})')
    if c.get('profile'):
        outline = ' '.join('M'+' L'.join(f'{x} {y}' for x,y in ring)+' Z' for ring in c['profile']['rings'])
        node(canvas,'path',id='board-profile',d=outline,fill_rule='evenodd',
             fill=BOARD,stroke='#09252b',stroke_width=1.5/scale)
    else:
        rectangle(canvas,(0,0,w,h),fill=BOARD,stroke='#09252b',stroke_width=1.5/scale)
    for rect in c['keepouts']:
        rectangle(canvas,rect,fill='#c06924',fill_opacity=.42,stroke='#ffc979',
                  stroke_width=1.4/scale,stroke_dasharray=f'{4/scale} {3/scale}')
    if 'mechanical' in c:
        from src.project.mechanical import mechanical
        for hole in mechanical(c['mechanical'],c['size'])['holes']:
            x,y = hole['centerMm']
            for key,color in [('padDiameterMm','#eec682'),('diameterMm','#f2f5f6')]:
                node(canvas,'circle',cx=x,cy=y,r=hole[key]/2,fill=color)
    for ref,rect in boxes.items():
        style = (dict(fill='#38bdf8',stroke='#38bdf8',stroke_dasharray=f'{5/scale} {3/scale}')
                 if sides[ref]=='B' else dict(fill='#637e85',stroke='#8ea7ad'))
        title(rectangle(canvas,rect,fill_opacity=.17,stroke_width=1/scale,**style),ref)
    priority = report['rules'].get('priority',[]) if report else []
    if audit:
        for side in reversed(planes):
            if layer not in ('both',side):
                continue
            group = node(canvas,'g',id='copper-'+side,fill='none',stroke_linecap='round',
                         stroke_linejoin='round',stroke_width=report['rules']['width'])
            for trace in report['traces']:
                net = trace['net']
                for leg in runs(trace):
                    if leg['layer']!=side:
                        continue
                    pts = ' '.join(f'{x},{y}' for x,y in leg['points'])
                    color = '#fff387' if net in priority or net==focus else COLORS[side]
                    title(node(group,'polyline',points=pts,stroke=color,
                               stroke_width=report['rules'].get('widths',{}).get(net,report['rules']['width']),
                               opacity=.2 if focus and net!=focus else .95),net+' / '+side)
    pads_group = node(canvas,'g',id='pads')
    for pad in pads:
        if layer not in ('both',pad['copperLayer']) and not pad['both']:
            continue
        style = dict(fill='#fff79c' if focus and pad['net']==focus else '#e9c981',
                     opacity=.28 if focus and pad['net']!=focus else 1)
        el = rectangle(pads_group,pad['rect'],**style)
        title(el,f"{pad['ref']}.{pad['pin']}  {pad['net'] or 'NC'}")
        if pad['through']:
            x,y = pad['xy']
            node(pads_group,'circle',cx=x,cy=y,r=pad['drill']/2,fill='#071a22')
    if not audit and c.get('proximity'):
        guides = node(canvas,'g',id='proximity',stroke='#4fd1c5',stroke_width=1.6/scale,
                      stroke_dasharray=f'{5/scale} {3/scale}')
        for rule in c['proximity']:
            r,t = rule['ref'],rule['target']
            x,y = datum(geometry[1],r,rule.get('pin'),poses[r],sides[r])
            u,v = datum(geometry[1],t,rule.get('targetPin'),poses[t],sides[t])
            start = r+'.'+rule['pin'] if 'pin' in rule else r
            end = t+'.'+rule['targetPin'] if 'targetPin' in rule else t
            title(node(guides,'line',x1=x,y1=y,x2=u,y2=v),
                  f"邻近约束 {start} → {end} ≤ {rule['maxDistanceMm']:g} mm")
    if audit:
        for via in audit['vias']:
            x,y = via['xy']
            g = node(canvas,'g',opacity=.3 if focus and via['net']!=focus else 1)
            title(g,via['net'])
            node(g,'circle',cx=x,cy=y,r=report['rules']['viaDiameter']/2,fill='#e8f2ed')
            node(g,'circle',cx=x,cy=y,r=report['rules']['viaDrill']/2,fill='#081b20')
        guides = node(canvas,'g',id='missing',stroke=GAP,stroke_width=2.6/scale,fill='none')
        for net,chunks in audit['disconnected'].items():
            if focus and net!=focus:
                continue
            for (x,y),(u,v) in gaps(chunks):
                title(node(guides,'line',x1=x,y1=y,x2=u,y2=v,stroke_dasharray=f'{7/scale} {4/scale}'),net)
                for a,b in [(x,y),(u,v)]:
                    node(guides,'circle',cx=a,cy=b,r=5/scale)
    labels = node(svg,'g',text_anchor='middle',font_weight=700,stroke=BOARD,
                  stroke_width=3,paint_order='stroke')
    for ref,(l,t,r,b) in boxes.items():
        if focus and focus not in geometry[1][ref]['nets']:
            continue
        size = min(15,(r-l)*scale/(.65*max(1,len(ref))),(b-t)*scale*.7)
        if size>=9:
            text(labels,ox+(l+r)*scale/2,oy+(t+b)*scale/2+size*.34,ref,size,'white')
    text(svg,834,159,f"候选 {index}    /    {short(candidate['method'])}",17,font_weight=700)
    status = '布局约束通过'
    if audit:
        status = '所选网络复验通过' if audit['passed'] else '布线复验未通过'
    text(svg,834,198,status,22,ALERT if audit and not audit['passed'] else '#047263',font_weight=700)
    count_b = sum(z=='B' for z in sides.values())
    counts = f'Top {len(poses)-count_b} / Bottom {count_b}' if count_b else len(poses)
    metrics = [('器件',counts),('焊盘',len(pads))]
    if audit:
        metrics.extend([('试布网络',len(report['nets'])),('未试布网络',len(audit['omitted'])),
                        ('走线总长',f"{audit['lengthMm']:.2f} mm"),('过孔',audit['viaCount']),
                        ('缺失连接',audit['missingLinks']),('几何违规',len(audit['violations'])),
                        ('超限项',len(audit['limitFailures']))])
    else:
        metrics.extend([('固定器件',sum(ref in boxes for ref in c['fixed'])),('禁布区',len(c['keepouts'])),
                        ('板边净距',f"{c['edge']:g} mm"),('器件间距',f"{c['gap']:g} mm")])
        if c.get('proximity'):
            metrics.append(('邻近约束',len(c['proximity'])))
    for i,(label,value) in enumerate(metrics):
        y = 245+32*i
        text(svg,834,y,label,16,MUTED)
        text(svg,1132,y,value,16,text_anchor='end',font_weight=700)
    node(svg,'path',d='M834 525 H1134',stroke='#d6e1e4')
    text(svg,834,561,'试布范围内断网' if audit else '固定器件',17,font_weight=700)
    names = audit['unrouted'] if audit else [ref for ref in c['fixed'] if ref in boxes]
    for i,name in enumerate(names[:5] or ['无']):
        title(text(svg,834,592+i*25,short(name,15),15,ALERT if names and audit else MUTED),name)
    if len(names)>5:
        text(svg,834,720,f'另有 {len(names)-5} 项，详见 JSON',14,MUTED)
    text(svg,834,754,'高亮   '+short(focus,13) if focus else ('显示试布范围' if audit else '显示布局'),15,font_weight=700)
    rectangle(svg,(828,775,1140,846),rx=6,fill=BOARD)
    for i,(name,color) in enumerate([('顶层',COLORS['T']),('底层',COLORS['B']),('关键网','#fff387'),
                                     ('焊盘','#e9c981'),('缺口',GAP),('禁布区','#ffc979')]):
        x,y=845+98*(i%3),797+28*(i//3)
        node(svg,'line',x1=x,x2=x+20,y1=y,y2=y,stroke=color,stroke_width=4,
             stroke_dasharray='5 3' if i==4 else 'none')
        text(svg,x+27,y+5,name,14,'white')
    for i,side in enumerate(planes[1:-1]):
        text(svg,845+75*i,868,side,16,COLORS[side],font_weight=700)
    text(svg,43,904,'焊盘和本体显示矩形包络。蓝色虚线框表示底面器件。底层按顶视方向显示，未镜像。',15,MUTED)
    text(svg,1156,904,'非生产文件',15,ALERT,text_anchor='end')
    return ET.tostring(svg,encoding='unicode')


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py preview',description='生成自包含 SVG 工程预览')
    parser.add_argument('path',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--layout',type=Path,required=True)
    parser.add_argument('--traces',type=Path)
    parser.add_argument('--candidate',type=int)
    parser.add_argument('--layer',choices=['both',*COLORS],default='both')
    parser.add_argument('--net')
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--replacements',type=Path)
    args = parser.parse_args(argv)
    try:
        if args.out.suffix.lower()!='.svg':
            raise ValueError('输出需使用 .svg 后缀')
        layout = json.loads(args.layout.read_text('utf-8-sig'))
        report = json.loads(args.traces.read_text('utf-8-sig')) if args.traces else None
        svg = render(board_source(args.path,args.board),layout,report,args.candidate,args.layer,args.net,args.replacements)
        ET.fromstring(svg)
        with args.out.open('x',encoding='utf8') as f:
            f.write(svg)
        print(json.dumps(dict(out=str(args.out),layer=args.layer),ensure_ascii=False))
    except (OSError,ValueError,KeyError,TypeError,ET.ParseError,BadZipFile) as exc:
        parser.error(str(exc))
