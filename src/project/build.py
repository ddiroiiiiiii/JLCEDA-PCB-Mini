"""从已复验的布局生成原理图与 PCB 工程，可选原生布线及验收。"""
import argparse
from collections import Counter, defaultdict
import json
import math
from statistics import median
from contextlib import suppress
from pathlib import Path
import re
import subprocess
import time
from zipfile import BadZipFile, ZipFile

from src.parts.lcsc import Editor
from src.project.geometry import compact, mil, uid
from src.project.geometry import project_geometry, transform, finite, placement_sides
from src.project import sch_emit, wiring
from src.project.inspect import MM, board_source, inspect_project, merge_pad_net, power
from src.project.layers import LAYER_IDS, LAYER_NAMES, runs
from src.project.traces import inputs, audit_traces, rules, net_priority_tier

CONFIG = set('CANVAS PRIMITIVE LAYER LAYER_PHYS ACTIVE_LAYER RULE_TEMPLATE RULE '
             'SILK_OPTS D3_ATTRIBUTE PREFERENCE PANELIZE'.split())
COMMON = dict(partitionId='',groupId=0,locked=False,zIndex=-1)


def documents(path):
    """按文档和记录 ID 合并增量记录，包括删除票据。"""
    docs = defaultdict(dict)

    def read(stream):
        rows = None
        for i,line in enumerate(stream,1):
            if not line.strip():
                continue
            head,raw = line.decode('utf-8-sig').strip().split('||',1)
            h,v = json.loads(head),json.loads(raw.removesuffix('|') or 'null')
            kind = h['type']
            if kind=='DOCHEAD':
                rows = docs[v['docType'],v['uuid']]
            if rows is None:
                raise ValueError(f'第 {i} 行缺少文档头')
            key = kind,None if kind=='DOCHEAD' else h.get('id',f'@{i}')
            ticket = h.get('ticket',i)
            if key not in rows or ticket>=rows[key][0]:
                rows[key] = ticket,h,v

    if path.suffix.lower()=='.epro2' and path.is_file():
        with ZipFile(path) as archive:
            name, = [n for n in archive.namelist() if n.lower().endswith('.epru')]
            with archive.open(name) as stream:
                read(stream)
    else:
        root = path if path.is_dir() else path.parent
        files = [path] if path.is_file() and path.suffix.lower() in ('.epru','.epcb2','.esch2') else [
            f for pattern in ('sch/**/*.ecfg','sch/**/*.esch2','pcb/*.epcb2') for f in sorted(root.glob(pattern))]
        for file in files:
            with file.open('rb') as stream:
                read(stream)
    return {key:[(h,v) for _,h,v in rows.values() if v is not None] for key,rows in docs.items()}


def libraries(docs,attributes,records=()):
    needed = set()
    blobs = {u for k,u in docs if k=='BLOB'}
    by_source = {}
    for (kind,duuid),rows in docs.items():
        if kind in ('DEVICE','SYMBOL','FOOTPRINT'):
            for h,v in rows:
                if h['type']=='META':
                    src = str(v.get('source') or '').strip()
                    if src:
                        by_source[(kind,src)] = duuid
                        by_source[(kind,src.split('|',1)[0])] = duuid

    def include(attrs):
        for field in ('Device','Symbol','Footprint'):
            value = attrs.get(field)
            if value and not value.startswith('={'):
                key = (field.upper(),value)
                if key not in docs:
                    mapped = by_source.get(key) or by_source.get((field.upper(),str(value).split('|',1)[0]))
                    if mapped:
                        key = (field.upper(),mapped)
                needed.add(key)

    def scan(value):
        if isinstance(value,dict):
            for k,v in value.items():
                scan(k)
                scan(v)
        elif isinstance(value,list):
            for item in value:
                scan(item)
        elif isinstance(value,str) and blobs:
            for token in re.findall(r'[A-Za-z0-9_-]+',value):
                if token in blobs:
                    needed.add(('BLOB',token))

    for head,body in records:
        scan(body)
    for attrs in attributes:
        include(attrs)
        scan(attrs)
    done = set()
    while needed-done:
        key = min(needed-done)
        done.add(key)
        if key not in docs:
            raise ValueError(f'缺少库文档 {key}')
        for h,v in docs[key]:
            if key[0]=='DEVICE' and h['type']=='META':
                include(v.get('attributes') or {})
            if key[0]!='BLOB' or h['type']=='META':
                scan(h)
                scan(v)
    return [rows for key,rows in docs.items() if key in done]


def translate(v,board):
    dx,dy = -board['minX']/MM,-board['maxY']/MM
    for prefix in ('start','end','mid','center'):
        if prefix+'X' in v and prefix+'Y' in v:
            v[prefix+'X'] += dx
            v[prefix+'Y'] += dy
    path = v.get('path') or []
    if path[:1]==['R']:
        path[1] += dx
        path[2] += dy
        return
    i = 0
    while i<len(path):
        if path[i]=='L':
            i+=1
        if path[i] in ('ARC','A'):
            i+=2
        path[i] += dx
        path[i+1] += dy
        i+=2


def record(kind,value,ident=None):
    return dict(type=kind,id=ident or uid()),value


def silk(v,original,pose,box,size,side='T'):
    v.update(layerId=4 if side=='B' else 3,mirror=False,reverse=False)
    if v.get('x') is None or v.get('y') is None:
        return
    x,y,a = pose
    w,h = size
    delta = a-(original.get('angle') or 0)
    t = math.radians(delta)
    dx,dy = v['x']-original['x'],v['y']-original['y']
    u = mil(x)+dx*math.cos(t)-dy*math.sin(t)
    z = -mil(y)+dx*math.sin(t)+dy*math.cos(t)
    angle = round(((v.get('angle') or 0)+delta)%360)%360
    if 135<=angle<315:
        angle = (angle+180)%360
    if math.hypot(dx,dy)<.001 or not (mil(.5)<=u<=mil(w-.5) and -mil(h-.5)<=z<=-mil(.5)):
        l,top,r,b = transform(box,x,y,a,side=side)
        _,cx,cy = max([(l,l-.6,(top+b)/2),(w-r,r+.6,(top+b)/2),
                       (top,(l+r)/2,top-.6),(h-b,(l+r)/2,b+.6)])
        u,z = mil(max(.5,min(w-.5,cx))),-mil(max(.5,min(h-.5,cy)))
    v.update(x=round(u,5),y=round(z,5),angle=angle)
    for key,default in [('fontSize',40),('strokeWidth',6)]:
        if (v.get(key) or 0)<=0:
            v[key] = default


# Physical thicknesses are stored in mil, in top-to-bottom order.
STACKUPS = {
    4: ('JLC04161H-7628',1.586,(1.378,8.283,.598,41.929,.598,8.283,1.378)),
    6: ('JLC06161H-3313',1.560,(1.378,3.913,.598,21.654,.598,5.118,.598,21.654,.598,3.913,1.378)),
}


def upgrade_stackup(rows,target_layers=None,*,add_layers=False):
    active = signal_layers(rows)
    current = len(active)
    if add_layers and target_layers is not None:
        raise ValueError('--target-layers 与 --add-layers 互斥')
    if target_layers is not None and (type(target_layers)!=int or target_layers not in (2,4,6)):
        raise ValueError('目标层数必须为 2、4 或 6')
    target = min(6,current+2) if add_layers else target_layers or current
    if target<current:
        raise ValueError('禁止降层，以免丢失铜层')
    summary = dict(sourceLayers=current,targetLayers=target,addedLayers=target-current,
                   stackupCode=None,nominalThicknessMm=None)
    if target==current:
        return summary
    if current not in (2,4) or active!={LAYER_IDS[n] for n in LAYER_NAMES[current]}:
        raise ValueError('源板铜层编号不符合标准叠层')
    code,mm,thicknesses = STACKUPS[target]
    copper = [LAYER_IDS[n] for n in LAYER_NAMES[target]]
    existing = {}
    kept = []
    for h,v in rows:
        if h['type']=='LAYER' and str(v.get('layerId')).isdigit() and int(v['layerId']) in copper:
            existing[int(v['layerId'])] = (h,v)
        elif h['type']=='LAYER_PHYS':
            layer = v.get('layerId')
            if layer is None and str(h.get('id','')).startswith('['):
                layer = json.loads(h['id'])[1]
            # Preserve surface finishes, solder mask and silkscreen.
            if str(layer) in ('3','4','5','6','7','8'):
                kept.append((h,v))
        else:
            kept.append((h,v))
    for i,z in enumerate(copper):
        name = 'TopLayer' if z==1 else 'BottomLayer' if z==2 else f'Inner{i}'
        h,v = existing.get(z,record('LAYER',{},compact(['LAYER',z])))
        data = dict(v,layerId=z,use=True,show=True,layerStatus=1)
        if z not in (1,2) or z not in existing:
            data.update(layerType='SIGNAL',name=name,layerName=name)
        kept.append((h,data))
    for i,thickness in enumerate(thicknesses):
        z = 361+i//2 if i%2 else copper[i//2]
        data = dict(layerId=z,thickness=thickness,zIndex=9000 if z==2 else 1000+i,
                    material='FR4' if i%2 else 'Copper')
        kept.append(record('LAYER_PHYS',data,compact(['LAYER_PHYS',z])))
    rows[:] = kept
    return dict(summary,stackupCode=code,nominalThicknessMm=mm)


def signal_layers(rows):
    layers = {1,2}
    for h,v in rows:
        if h['type']=='LAYER' and v.get('layerType') in ('TOP','BOTTOM','SIGNAL','INNER','PLANE'):
            layer = int(v['layerId'])
            if v.get('use',True) and v.get('layerStatus',1)==1:
                layers.add(layer)
            else:
                layers.discard(layer)
    return layers


def extract_routing_profile(src_rows,active_nets,size=None,policy=None,trial=None,*,
                            adaptive_width=False,parts=None,layer_count=None):
    widths = defaultdict(list)
    for h,v in src_rows:
        net,w = v.get('netName'),v.get('width')
        if (h['type']=='LINE' and net in active_nets and v.get('layerId') in (1,2,*range(15,47))
                and isinstance(w,(int,float)) and math.isfinite(w) and w>0):
            widths[net].append(w)
    typical = {n:median(ws) for n,ws in widths.items()}
    classes = []
    basis,pairs,defaults = wiring.resolve(src_rows,set(active_nets),typical,{} if policy is None else policy,
                                          adaptive_width=adaptive_width,parts=parts,layer_count=layer_count)
    inherited = typical or defaults.keys()-{'trackMin','spacingMin'}
    if trial and not inherited and policy is None and not adaptive_width:
        for n in basis:
            width = trial.get('widths',{}).get(n,trial['width'])
            basis[n] = dict(widthMil=mil(width),reason='离线试布规则，源工程未给出线宽，需复核')
        if any(basis[p['positive']]['widthMil']!=basis[p['negative']]['widthMil'] for p in pairs):
            raise ValueError('差分线宽不一致')
    layers = sorted(signal_layers(src_rows),key=lambda z:(z==2,z))
    first = 'H' if size is None or size[1]>=size[0] else 'V'
    directions = (first,'V' if first=='H' else 'H')
    plan = [dict(id=z,dir=directions[i%2]) for i,z in enumerate(layers)]
    for tier,(name,priority) in enumerate([('CRITICAL',30),('PWR',20),('BUS',15),('SIG',10)]):
        nets = sorted(n for n in active_nets if net_priority_tier(n)==tier)
        if not nets:
            continue
        allowed = sorted(layers,key=lambda z:z in (1,2)) if name=='PWR' else layers
        grouped = defaultdict(list)
        for n in nets:
            grouped[basis[n]['widthMil']].append(n)
        for i,(width,group) in enumerate(sorted(grouped.items(),reverse=True)):
            classes.append(dict(name=name if not i else f'{name}_{i+1}',priority=priority,
                                nets=group,width=width,layers=allowed))
    return dict(source='inherited' if inherited else 'guideline',classes=classes,
                adaptiveWidth=bool(adaptive_width),trackMinMil=defaults.get('trackMin'),
                netWidths=typical,layerPlan=plan,widthBasis=basis,pairs=pairs,defaultsMil=defaults)


def pours(rows,nets,size,mode,layers,inset):
    w,h = size
    if finite(inset,'铺铜内缩距离')<0 or 2*inset>=min(size):
        raise ValueError('铺铜内缩距离超出板框')
    enabled = signal_layers(rows)
    selected = None
    if layers=='all':
        selected = sorted(enabled)
    elif layers!='auto':
        ids = [str(LAYER_IDS.get(s.strip(),s.strip())) for s in layers.split(',')]
        if any(not s.isdecimal() or int(s) not in enabled for s in ids):
            raise ValueError('铺铜层未启用或无效 '+layers)
        selected = list(dict.fromkeys(map(int,ids)))
    if mode=='none':
        return 'none',[]
    if mode!='auto' and mode not in nets:
        raise ValueError('铺铜网络不存在 '+mode)
    inherited = {}
    for head,v in rows:
        n,l = v.get('netName'),v.get('layerId')
        if head['type']=='POUR' and n in nets and l in enabled and mode in ('auto',n):
            method = v.get('fillMethod') or (v.get('pourType') or {}).get('pourType','SOLID')
            inherited[n,l] = (dict(GRID45='45grid',GRID='90grid').get(method,method.lower()),
                              v.get('keepIsland',False))
    source = 'explicit' if mode!='auto' else 'inherited' if inherited else 'guideline'
    if not inherited:
        ground = sorted((n for n in nets if re.fullmatch('[ADP]?GND|VSS[AD]?',n,re.I)),
                        key=lambda n:(n!='GND',n))
        if mode=='auto' and not ground:
            return 'none',[]
        n = ground[0] if mode=='auto' else mode
        inherited = {(n,l):('solid',False) for l in (1,2) if l in enabled}
    entries = inherited
    if selected is not None:
        entries = {(n,l):inherited.get((n,l),style) for (n,_),style in inherited.items() for l in selected}
    rect = ['R',mil(inset),-mil(inset),mil(w-2*inset),mil(h-2*inset),0,0]
    return source,[dict(netName=n,layerId=l,fillMethod=m,keepIsland=k,name=f'POUR{i}',priority=i,rect=rect)
                   for i,((n,l),(m,k)) in enumerate(entries.items(),1)]


def _resolved(source):
    from src.parts.shrink import load_replacements, library_docs, _resolve_item
    from src.project.inspect import fingerprint
    error = '请先运行 shrink-parts resolve 拉取真实立创器件库后再执行 build'
    data = source if isinstance(source,dict) else json.loads(Path(source).read_text('utf-8-sig'))
    if (not isinstance(data,dict) or data.get('resolved') is not True or not data.get('libraryProject')
            or not Path(data['libraryProject']).is_dir()):
        raise ValueError(error)
    approved = load_replacements(data)
    docs = library_docs(Path(data['libraryProject']))
    for ref,item in approved.items():
        if item.get('resolved') is not True:
            raise ValueError(error)
        # Reject stale caches or an edited footprint before using the layout.
        checked = dict(item)
        try:
            _resolve_item(checked,dict(lcsc=item['resolvedLcsc'],mpn=item['resolvedMpn'],
                                       pinMap=item['pinMap']),docs)
        except KeyError as exc:
            raise ValueError(error) from exc
        if fingerprint(checked)!=fingerprint(item):
            raise ValueError(f'{ref} 库文档与解析清单不一致，请重新 resolve')
    return approved,docs


def _merge_library(docs,library,changes):
    needed = libraries(library,[dict(Device=i['resolvedDeviceUuid'],Symbol=i['resolvedSymbolUuid'],
                                     Footprint=i['resolvedFootprintUuid']) for i in changes.values()])
    for rows in needed:
        head = rows[0][1]
        key = head['docType'],head['uuid']
        if key in docs and docs[key]!=rows:
            raise ValueError(f'源工程与替换库 UUID 冲突 {key}')
        docs[key] = rows


def _replace_pcb(src,docs,changes,parts):
    replaced,removed,pads = set(),set(),[]
    for item in sch_emit.instances(src):
        ref = str(item[3].get('Designator','')).strip()
        if ref not in changes:
            continue
        ident = item[0]['id']
        replaced.add(ident)
        old = {h['id'] for h,v in item[2]}
        sch_emit.replace_instance(item,changes[ref],docs)
        removed.update(old-{h['id'] for h,v in item[2]})
        # The fourth PAD_NET key is the actual PAD record ID, not its pin number.
        for h,v in docs['FOOTPRINT',parts[ref]['footprint']]:
            if h['type']=='PAD':
                key = compact(['PAD_NET',ident,str(v['num']),h['id']])
                pads.append(record('PAD_NET',dict(partitionId='',padNet='',padLen=None,
                                                  propagationDelay=None,attrsMap={}),key))
    src[:] = [(h,v) for h,v in src if not (
        h['type']=='ATTR' and h['id'] in removed or
        h['type']=='PAD_NET' and json.loads(h['id'])[1] in replaced)]
    src.extend(pads)


def assemble(docs,geometry,poses,size,pcb,board_id,stamp,changes=None,sides=None):
    board,parts,_,source_id = geometry
    sides = placement_sides(parts,sides)
    src = docs['PCB',source_id]
    if changes:
        _replace_pcb(src,docs,changes,parts)
    head = dict(src[0][1])
    head.update(uuid=pcb,version=str(stamp),updateTime=stamp,editVersion=head.get('editVersion') or '4.1.140')
    meta = dict(next((v for h,v in src if h['type']=='META'),{}))
    meta.update(title='PCB1',board=board_id,parent='',zIndex=None,source='')
    rows = [(dict(type='DOCHEAD'),head),record('META',meta,'META')]
    layers = set()
    attrs = defaultdict(dict)
    components = {}
    for h,v in src:
        kind = h['type']
        if kind in CONFIG:
            if kind=='CANVAS':
                v.update(originX=0,originY=0)
            if kind=='LAYER' and v.get('layerType')=='OUTLINE':
                layers.add(str(v.get('layerId',h.get('id'))))
            rows.append((h,v))
        elif kind=='COMPONENT':
            components[h['id']] = v
        elif kind=='ATTR' and v.get('value') and not str(v['value']).startswith('={'):
            attrs[v['parentId']][v['key']] = v['value']
    if not any(h['type']=='CANVAS' for h,v in rows):
        rows.append(record('CANVAS',dict(originX=0,originY=0,unit='mil',gridXSize=5,gridYSize=5,
                                         snapXSize=5,snapYSize=5),'CANVAS'))
    if board.get('profile') and tuple(size)==(board['width'],board['height']):
        for h,v in src:
            if h['type'] in ('POLY','LINE','ARC') and (
                    str(v.get('layerId')) in (layers or {'11'}) or v.get('polyType')=='BOARD_OUTLINE'):
                translate(v,board)
                rows.append((h,v))
    else:
        rows.append(record('POLY',dict(**COMMON,layerId=11,netName='',polyType='BOARD_OUTLINE',
                                       width=mil(.05),path=['R',0,0,*map(mil,size),0,0])))

    refs,links = {},[]
    for ident,v in components.items():
        data = {**(v.get('attrs') or {}),**attrs[ident]}
        ref = str(data.get('Designator','')).strip()
        if ref in poses:
            refs[ident] = ref
            if not data.get('Device') and v.get('deviceUuid'):
                data['Device'] = v['deviceUuid']
            links.extend([data,v.get('attrs') or {},attrs[ident]])
    degree = Counter(n for p in parts.values() for n in p['pinNets'].values())
    cut = len(poses)<sum(bool(attrs[i].get('Designator') or (v.get('attrs') or {}).get('Designator'))
                         for i,v in components.items())
    pins = {ref:{num:net if not cut or power(net) or degree[net]>=2 else ''
                 for num,net in p['pinNets'].items()} for ref,p in parts.items()}
    for net in sorted({n for p in pins.values() for n in p.values() if n}):
        rows.append(record('NET',dict(netType=None,specialColor=None,retLine=True,differentialName=None,
                           isPositiveNet=False,equalLengthGroupName=None),compact(['NET',net])))
    for h,v in src:
        kind = h['type']
        if kind=='PAD_NET':
            _,parent,num,*_ = json.loads(h['id'])
            if parent not in refs:
                continue
            v['padNet'] = pins[refs[parent]][str(num)]
            if 'netName' in v:
                v['netName'] = v['padNet']
        elif kind in ('COMPONENT','ATTR'):
            parent = h['id'] if kind=='COMPONENT' else v['parentId']
            if parent not in refs:
                continue
            v = dict(v)
            ref = refs[parent]
            x,y,a = poses[ref]
            if kind=='COMPONENT':
                v['layerId'] = 2 if sides[ref]=='B' else 1
                v.update(x=mil(x),y=-mil(y),angle=a%360)
            else:
                silk(v,components[parent],poses[ref],parts[ref]['geometry']['box'],size,sides[ref])
        else:
            continue
        rows.append((h,v))
    return libraries(docs,links),rows,pins


def copper(report,audit,size):
    r = rules(report['rules'],size)
    for trace in report['traces']:
        for run in runs(trace):
            pts = run['points']
            for (x,y),(u,v) in zip(pts,pts[1:]):
                yield record('LINE',dict(**COMMON,netName=trace['net'],layerId=LAYER_IDS[run['layer']],
                             startX=mil(x),startY=-mil(y),endX=mil(u),endY=-mil(v),width=mil(r.get('widths',{}).get(trace['net'],r['width']))))
    for via in audit['vias']:
        x,y = via['xy']
        yield record('VIA',dict(**COMMON,netName=via['net'],centerX=mil(x),centerY=-mil(y),
                     viaDiameter=mil(r['viaDiameter']),holeDiameter=mil(r['viaDrill']),viaType='NORMAL',
                     ruleName='',topSolderExpansion=None,bottomSolderExpansion=None,
                     unusedInnerLayers=[],propagationDelay=0))


def write_project(project,pcb,board,stamp,docs,sch):
    profile = dict(boards={board:dict(uuid=board,title='Board1',zIndex=1)},schematics={},sheets={},
                   pcbs={pcb:dict(uuid=pcb,title='PCB1',board=board,parent_uuid='',source='',
                                  version=str(stamp),updateTime=stamp)},
                   panels={},blockSymbols={},owner={},simSchematics={},simulations={})
    info = dict(name=project.stem,format='folder',boards=[],profile=profile,
                config=dict(defaultSheet='',settings={}),default_sheet='')
    project.parent.mkdir(parents=True)
    (project.parent/'pcb').mkdir()
    sch_emit.write(project.parent,profile,sch,board,stamp,write_docs)
    with project.open('x',encoding='utf8') as stream:
        json.dump(info,stream,ensure_ascii=False,indent=2)
    write_docs(project.parent/'pcb/PCB1.epcb2',docs)


def write_docs(path,docs):
    with path.open('x',encoding='utf8') as stream:
        for doc in docs:
            for ticket,(h,v) in enumerate(doc,1):
                h.pop('firstTicket',None)
                h['ticket'] = ticket
                stream.write(compact(h)+'||'+compact(v)+'|\n')


def verify_parts(items,poses,pins,native=False):
    actual = {}
    for item in items:
        if native:
            ref = item['designator']
            x,y = item['x']*MM,-item['y']*MM
            nets = {}
            for pad in item['pads']:
                merge_pad_net(nets, pad['padNumber'], pad.get('net') or '',
                              f"{ref}.{pad['padNumber']}", conflict_label='原生焊盘网络冲突')
        else:
            ref = item['ref']
            x,y = item['posMm']
            nets = item['pinNets']
        actual[ref] = x,y,item['rotation'],nets
    if len(items)!=len(poses) or actual.keys()!=poses.keys():
        raise ValueError('回读位号不一致')
    for ref,(u,v,a) in poses.items():
        x,y,b,nets = actual[ref]
        if not (abs(x-u)<= (.02 if native else .002) and abs(y-v)<= (.02 if native else .002)
                and abs((b-a+180)%360-180)<= (.05 if native else 0)):
            raise ValueError(f'{ref} 回读坐标或旋转不一致')
        if nets!=pins[ref]:
            raise ValueError(f'{ref} 回读焊盘网络不一致')


def activate(client,project,pcb):
    client.open(project)
    for attempt in range(25):
        if attempt:
            time.sleep(1.5)
        try:
            if client.run("""
const editor = eda.dmt_EditorControl;
const tab = await editor.openDocument(__CLI__.args.page);
return !!tab && await editor.activateDocument(tab) && await editor.waitForDocumentReady(tab);
""",page=pcb):
                return
        except ValueError:
            if attempt==24:
                raise
    raise ValueError('重试 25 次后工程文档仍未就绪')


def auto_route(client,keep,timeout,profile,pour_plan=None):
    ground = {p['layerId'] for p in pour_plan or () if p.get('netName')=='GND'}
    protected = {15,18} <= ground
    signals,power = [1,16,17,2],[15,18,16,17,1,2]
    classes = profile['classes']
    if protected and [p['id'] for p in profile['layerPlan']]==[1,15,16,17,18,2]:
        classes = [dict(c,layers=power if c['name'].startswith('PWR') else signals) for c in classes]
    job = client.run("""
const layers = await eda.pcb_Layer.getAllLayers();
const signalLayers = layers.filter(l => l.type === 'SIGNAL' && l.layerStatus === 1);
if (!signalLayers.length) return null;
const mode = __CLI__.args.keep ? EPCB_AutoRoutingExistingPrimitiveMode.KEEP
                               : EPCB_AutoRoutingExistingPrimitiveMode.REMOVE;
const ids = signalLayers.map(l => Number(l.id)).sort((a,b) => (a===2)-(b===2) || a-b);
const dirs = __CLI__.args.first === "H" ? ["H","V"] : ["V","H"];
const protect = __CLI__.args.protectedPlanes && ids.join(",")==="1,15,16,17,18,2";
const signals = protect ? __CLI__.args.signalOrder : ids;
const power = protect ? __CLI__.args.powerOrder : [...ids.filter(z=>z>2),...ids.filter(z=>z<=2)];
const layerPlan = ids.map((id,i) => ({id,dir:dirs[(signals.includes(id) ? signals.indexOf(id) : i)%2]}));
const classes = __CLI__.args.classes.map(c => ({...c, layers:c.name.startsWith("PWR")
  ? power : signals}));
const job = await eda.pcb_Document.startAutoRouting({
  optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,
  existingPrimitiveMode: mode,
  engineConfig: {classes, layers:layerPlan}
});
return job && {jobId:job.jobId,layerPlan,classes};
""",keep=keep,classes=classes,protectedPlanes=protected,signalOrder=signals,powerOrder=power,
        first=profile['layerPlan'][0]['dir'])
    if job and 'layerPlan' in job:
        profile.update(layerPlan=job['layerPlan'],classes=job['classes'])
    if not job:
        raise ValueError('无启用的信号层，无法启动自动布线')
    job_id = job['jobId']
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        status = client.run('return await eda.pcb_Document.getAutoJobStatus(__CLI__.args.jobId)',jobId=job_id)
        if not status:
            raise ValueError('找不到自动布线作业')
        if status['state'] in ('completed','failed','canceled'):
            return status
        time.sleep(max(0,min(1,deadline-time.monotonic())))
    client.run('return await eda.pcb_Document.cancelAutoJob(__CLI__.args.jobId)',jobId=job_id)
    raise ValueError(f'自动布线超时（{timeout} 秒），已请求取消')


def checks(client,pad_boxes=(),profile=None,*,pads=None,clearance_mil=None):
    ok = client.run('return await eda.pcb_Drc.check(true,false,false)')
    findings = client.run('return await eda.pcb_Drc.check(true,false,true)')
    counts = Counter()
    for category in findings:
        counts[category['name']] += sum(len(group['list']) for group in category['list'])
    connections = counts.pop('Connection Error',0)
    query,seen,total = dict(limit=200),set(),0
    while True:
        page = client.run('return await eda.pcb_Document.getRatlines(__CLI__.args)',**query)
        total += len(page['items'])
        if not page['hasMore']:
            break
        cursor = page.get('nextCursor')
        if not cursor or cursor in seen:
            raise ValueError('飞线分页游标无效')
        seen.add(cursor)
        query['cursor'] = cursor
    lines = client.run("""
return (await eda.pcb_PrimitiveLine.getAll()).map(l => ({
  layerId:l.getState_Layer?.() ?? l.layerId ?? l.layer,
  width:l.getState_Width?.() ?? l.width ?? l.lineWidth,
  net:l.getState_Net?.() ?? l.net ?? l.netName,
  startX:l.getState_StartX?.() ?? l.startX, startY:l.getState_StartY?.() ?? l.startY,
  endX:l.getState_EndX?.() ?? l.endX, endY:l.getState_EndY?.() ?? l.endY
}));
""")
    by_layer = Counter()
    joints = defaultdict(list)
    for line in lines if isinstance(lines,list) else ():
        layer = int(line['layerId'])
        if layer not in (1,2,*range(15,47)):
            continue
        by_layer[str(layer)] += 1
        net = line.get('net') or line.get('netName')
        a = line['startX'],line['startY']
        b = line['endX'],line['endY']
        if not net or a==b:
            continue
        for p,q in ((a,b),(b,a)):
            dx,dy = q[0]-p[0],q[1]-p[1]
            length = math.hypot(dx,dy)
            joints[net,layer,p].append((dx/length,dy/length))
    tracks = sum(by_layer.values()) if isinstance(lines,list) else lines
    vias = client.run("""
return (await eda.pcb_PrimitiveVia.getAll()).map(v => [
  v.getState_X?.() ?? v.x, v.getState_Y?.() ?? v.y
]);
""")
    centers = vias if isinstance(vias,list) else []
    angles = junctions = 0
    tolerance = math.sin(math.radians(1))
    for (_,_,(x,y)),neighbors in joints.items():
        # 同一 T 形节点的两对垂直线段只记一个分支点。
        if not any(abs(a*c+b*d)<=tolerance for i,(a,b) in enumerate(neighbors)
                   for c,d in neighbors[:i]):
            continue
        if (len(neighbors)>2 or any(l-2<=x<=r+2 and b-2<=y<=t+2 for l,b,r,t in pad_boxes)
                or any(math.hypot(x-u,y-v)<=2 for u,v in centers)):
            junctions += 1
        else:
            angles += 1
    extras = {}
    if profile and isinstance(lines,list) and lines:
        extras['wireAudit'] = wiring.audit(lines,profile,pads=pads,clearance_mil=clearance_mil)
    return dict(**extras,tracksByLayer=dict(by_layer),rightAngleCount=angles,rightAngleJunctions=junctions,
                drcPassed=ok is True and findings==[],connectionErrors=connections,
                otherDrcErrors=dict(counts),ratlineCount=total,trackCount=tracks,
                viaCount=len(vias) if isinstance(vias,list) else vias)


READ_PADS = """
return (await eda.pcb_PrimitivePad.getAll()).map(p => ({
  id: p.primitiveId,
  net: p.getState_Net?.() || '',
  layer: p.getState_Layer?.() ?? 1,
  x: p.getState_X?.() ?? 0,
  y: p.getState_Y?.() ?? 0,
  rot: p.getState_Rotation?.() ?? 0,
  pad: p.getState_Pad?.() || null,
  hole: p.getState_Hole?.() || null,
}));
"""


def _normalize_live_pads(raw_pads):
    if not isinstance(raw_pads, list):
        return []
    from shapely.geometry import Polygon
    from src.project.outline import parse_path
    out = []
    for p in raw_pads:
        pad = p.get('pad') or []
        hole = p.get('hole') or []
        layer = int(p.get('layer') or 1)
        net = str(p.get('net') or '')
        item = dict(id=p['id'], net=net, netName=net, layerId=layer,
                    x=float(p['x']), y=float(p['y']), angle=float(p.get('rot') or 0))
        shape = str(pad[0]).upper() if pad else 'RECT'
        item['shape'] = shape
        if shape == 'POLYGON' and len(pad) >= 2:
            pts, _ = parse_path(pad[1])
            poly = Polygon(pts)
            l, b, r, t = poly.bounds
            item.update(width=r-l, height=t-b, _polygon=poly, _margin=0.0)
        elif len(pad) >= 3:
            item.update(width=float(pad[1]), height=float(pad[2]))
        else:
            d = float(pad[1]) if len(pad) >= 2 else 10.0
            item.update(width=d, height=d)
        if layer == 12 and hole:
            htype = str(hole[0]).upper()
            if htype == 'SLOT' and len(hole) >= 3:
                w, h = float(hole[1]), float(hole[2])
                item.update(holeWidth=w, holeHeight=h, drill=min(w, h))
            elif len(hole) >= 2 and float(hole[1]) > 0:
                d = float(hole[1])
                item.update(drill=d, holeWidth=d, holeHeight=d)
        out.append(item)
    return out


def _extract_footprint_slots(docs_pcb, pcb_rows):
    """Extract multi-layer (layerId=12) NPTH/slot FILL primitives from component footprints in world mil coords."""
    from shapely.geometry import Point, Polygon
    from src.project.outline import parse_path
    from src.project.sch_emit import instances
    slots = []
    for h, body, _, fields in instances(pcb_rows):
        fp_id = fields.get('Footprint')
        fp_rows = docs_pcb.get(('FOOTPRINT', fp_id)) if fp_id else None
        if not fp_rows:
            continue
        cx, cy = float(body.get('x', 0)), float(body.get('y', 0))
        ang = math.radians(float(body.get('angle', 0)))
        ca, sa = math.cos(ang), math.sin(ang)

        def to_world(lx, ly):
            if body.get('layerId') == 2:
                ly = -ly
            return cx + lx * ca - ly * sa, cy + lx * sa + ly * ca

        for fh, fv in fp_rows:
            if fh['type'] != 'FILL' or fv.get('layerId') != 12:
                continue
            path = fv.get('path') or []
            rings = path if path and isinstance(path[0], list) else [path]
            for ring in rings:
                if not ring:
                    continue
                if isinstance(ring[0], str) and ring[0].upper() == 'CIRCLE' and len(ring) >= 4:
                    wx, wy = to_world(float(ring[1]), float(ring[2]))
                    r = float(ring[3])
                    slots.append(dict(
                        id=h['id'] + fh['id'], net='', netName='', layerId=12,
                        x=wx, y=wy, angle=0.0, shape='CIRCLE',
                        width=2 * r, height=2 * r, drill=2 * r, holeWidth=2 * r, holeHeight=2 * r,
                        _polygon=Point(wx, wy), _margin=r,
                    ))
                else:
                    pts, _ = parse_path(ring)
                    if len(pts) >= 3:
                        wpts = [to_world(px, py) for px, py in pts]
                        poly = Polygon(wpts)
                        l, b, r_, t = poly.bounds
                        slots.append(dict(
                            id=h['id'] + fh['id'], net='', netName='', layerId=12,
                            x=(l + r_) / 2, y=(b + t) / 2, angle=0.0, shape='POLYGON',
                            width=r_ - l, height=t - b,
                            _polygon=poly, _margin=0.0,
                        ))
    return slots


def _board_polygon_mil(pcb_rows):
    from shapely.geometry import Polygon
    from src.project.outline import parse_path
    board = None
    for h, v in pcb_rows:
        if h['type'] == 'POLY' and (v.get('layerId') == 11 or v.get('polyType') == 'BOARD_OUTLINE'):
            path = v.get('path') or []
            for ring in (path if path and isinstance(path[0], list) else [path]):
                pts, _ = parse_path(ring)
                if len(pts) >= 3:
                    poly = Polygon(pts)
                    board = poly if board is None else board.symmetric_difference(poly)
    return board


def _rewrite_pcb_file(pcb_path, docs_map):
    for (kind, _), rows in docs_map.items():
        if kind == 'PCB':
            rows[:] = [(h, v) for h, v in rows if not (h['type'] == 'NET' and h.get('id') == '["NET",""]')]
    tmp = pcb_path.with_suffix('.epcb2.tmp')
    if tmp.exists():
        tmp.unlink()
    write_docs(tmp, list(docs_map.values()))
    tmp.replace(pcb_path)


def _apply_repair_actions(pcb_rows, actions):
    by_id = {h['id']: (h, v) for h, v in pcb_rows if 'id' in h}
    changed = 0
    removed = set()
    added = []
    for mv in actions.get('moveVias', ()):
        entry = by_id.get(mv['id'])
        if entry and entry[0]['type'] == 'VIA':
            entry[1]['centerX'] = mv['newX']
            entry[1]['centerY'] = mv['newY']
            changed += 1
        for ul in mv.get('updatedLines', ()):
            le = by_id.get(ul['id'])
            if le and le[0]['type'] == 'LINE':
                if ul.get('remove'):
                    removed.add(ul['id'])
                else:
                    le[1].update(startX=ul['startX'], startY=ul['startY'], endX=ul['endX'], endY=ul['endY'])
    for via in actions.get('addVias', ()):
        added.append(record('VIA', dict(**COMMON, netName=via.get('net') or via.get('netName') or '',
                                        centerX=float(via['x']), centerY=float(via['y']),
                                        viaDiameter=float(via['diameter']),
                                        holeDiameter=float(via['holeDiameter']),
                                        viaType='NORMAL', ruleName='',
                                        topSolderExpansion=None, bottomSolderExpansion=None,
                                        unusedInnerLayers=[], propagationDelay=0)))
        changed += 1
    for rep in actions.get('replaceLines', ()):
        if rep['removeId'] in by_id:
            removed.add(rep['removeId'])
            for seg in rep.get('newSegments', ()):
                added.append(record('LINE', dict(**COMMON, netName=seg.get('net') or seg.get('netName') or '',
                                                 layerId=int(seg['layerId']), width=float(seg['width']),
                                                 startX=float(seg['startX']), startY=float(seg['startY']),
                                                 endX=float(seg['endX']), endY=float(seg['endY']))))
            changed += 1
    for wd in actions.get('widenLines', ()):
        entry = by_id.get(wd['id'])
        if entry and entry[0]['type'] == 'LINE' and wd['id'] not in removed:
            entry[1]['width'] = float(wd['newWidth'])
            changed += 1
    if removed or added:
        pcb_rows[:] = [(h, v) for h, v in pcb_rows if h.get('id') not in removed] + added
    return changed


def _fix_autoroute_layer_swap(pcb_rows, live_pads):
    """Detect and repair JLCEDA Pro fe-auto's L2 <-> last-inner layer swap on multi-layer double-sided PCBs."""
    bot_pads = [(p.get('net') or p.get('netName') or '', float(p['x']), float(p['y']))
                for p in (live_pads or ()) if int(p.get('layerId') or 0) == 2 and (p.get('net') or p.get('netName'))]
    if len(bot_pads) < 2:
        return None
    inner = signal_layers(pcb_rows) - {1, 2}
    if not inner:
        return None
    last_inner = max(inner)
    by_net = defaultdict(list)
    for net, px, py in bot_pads:
        by_net[net].append((px, py))
    hits = {2: 0, last_inner: 0}
    for h, v in pcb_rows:
        if h['type'] != 'LINE':
            continue
        lid = v.get('layerId')
        if lid not in hits:
            continue
        pts = by_net.get(v.get('netName') or '')
        if not pts:
            continue
        for ex, ey in ((v['startX'], v['startY']), (v['endX'], v['endY'])):
            if any(abs(ex - px) <= 1.5 and abs(ey - py) <= 1.5 for px, py in pts):
                hits[lid] += 1
                break
    if hits[last_inner] < 4 or hits[last_inner] <= hits[2] * 2:
        return None
    swapped = 0
    for h, v in pcb_rows:
        if h['type'] == 'LINE' and v.get('layerId') in (2, last_inner):
            v['layerId'] = 2 if v['layerId'] == last_inner else last_inner
            swapped += 1
    return dict(layers=[2, last_inner], swappedLines=swapped, bottomPadHitsBefore=hits)


def live(exe,project,pcb,poses,pins,autoroute,keep,timeout,profile,plan,sch,parts,*,
         teardrops=True,drc_repair=True,project_title='',sides=None):
    client = Editor(exe)

    def reopen():
        if not client.run('return await eda.pcb_Document.save()'):
            raise ValueError('PCB 保存失败')
        client.close()
        activate(client,project,pcb)
        verify_parts(client.run('return await eda.pcb_PrimitiveComponent.getAll()'),poses,pins,True)

    try:
        attached_sheet = False
        if sch and 'draw' in sch and not sch['draw'].get('nativeFrame'):
            attached_sheet = sch_emit.attach_official_sheet(
                client,project,sch,project_name=project_title or project.stem,write_docs=write_docs)
        result = sch_emit.verify(client,project,sch,sch.get('pins',pins),activate) if sch else {}
        if attached_sheet:
            result['nativeFrame'] = True
        activate(client,project,pcb)
        reopen()
        if autoroute:
            status = auto_route(client,keep,timeout,profile,pour_plan=plan)
            result.update(autoRoute=status,existingPrimitiveMode='keep' if keep else 'remove')
            if status['state']=='completed':
                reopen()
        pcb_path = project.parent/'pcb/PCB1.epcb2'
        clearance_mil = float((profile.get('defaultsMil') or {}).get('spacing') or 6.0)
        live_pads = None
        if autoroute and result.get('autoRoute',{}).get('state')=='completed':
            docs_pcb = documents(pcb_path)
            pcb_rows = docs_pcb['PCB',pcb]
            live_pads = _normalize_live_pads(client.run(READ_PADS)) + _extract_footprint_slots(docs_pcb, pcb_rows)
            swap_fix = _fix_autoroute_layer_swap(pcb_rows, live_pads)
            if swap_fix:
                result['autoRouteLayerSwapFixed'] = swap_fix
                client.close()
                _rewrite_pcb_file(pcb_path,docs_pcb)
                activate(client,project,pcb)
                verify_parts(client.run('return await eda.pcb_PrimitiveComponent.getAll()'),poses,pins,True)
        if autoroute and drc_repair and result.get('autoRoute',{}).get('state')=='completed':
            from src.project.drc_repair import plan_repairs
            repair_rounds = []
            for _ in range(3):
                findings = client.run('return await eda.pcb_Drc.check(true,false,true)') or []
                docs_pcb = documents(pcb_path)
                pcb_rows = docs_pcb['PCB',pcb]
                live_pads = _normalize_live_pads(client.run(READ_PADS)) + _extract_footprint_slots(docs_pcb, pcb_rows)
                copper_lines = [dict(v,id=h['id'],net=v.get('netName') or '')
                                for h,v in pcb_rows
                                if h['type']=='LINE' and v.get('layerId') in (1,2,*range(15,47))]
                vias_list = [dict(id=h['id'],net=v.get('netName') or '',x=v['centerX'],y=v['centerY'],
                                  diameter=v['viaDiameter'],holeDiameter=v['holeDiameter'])
                             for h,v in pcb_rows if h['type']=='VIA']
                wa = wiring.audit(copper_lines,profile,pads=live_pads,clearance_mil=clearance_mil) if copper_lines else None
                if not findings and not (wa and wa.get('widthViolations')):
                    break
                actions = plan_repairs(findings,copper_lines,vias_list,live_pads,
                                       wire_audit=wa,profile=profile,
                                       clearance_mil=clearance_mil,
                                       board_polygon_mil=_board_polygon_mil(pcb_rows))
                repair_rounds.append(actions['summary'])
                if not _apply_repair_actions(pcb_rows,actions):
                    break
                client.close()
                _rewrite_pcb_file(pcb_path,docs_pcb)
                activate(client,project,pcb)
                verify_parts(client.run('return await eda.pcb_PrimitiveComponent.getAll()'),poses,pins,True)
            result['drcRepair'] = dict(rounds=repair_rounds)
        if teardrops and (autoroute or keep):
            from src.project.teardrop import apply_teardrops_to_rows
            docs_pcb = documents(pcb_path)
            pcb_rows = docs_pcb['PCB',pcb]
            if live_pads is None:
                live_pads = _normalize_live_pads(client.run(READ_PADS)) + _extract_footprint_slots(docs_pcb, pcb_rows)
            td = apply_teardrops_to_rows(pcb_rows,pads=live_pads,clearance_mil=clearance_mil)
            if td['count']:
                client.close()
                _rewrite_pcb_file(pcb_path,docs_pcb)
                activate(client,project,pcb)
                verify_parts(client.run('return await eda.pcb_PrimitiveComponent.getAll()'),poses,pins,True)
            result['teardrops'] = {k:v for k,v in td.items() if k!='records'}
        if plan:
            client.run("""
const signalLayers=(await eda.pcb_Layer.getAllLayers()).filter(l=>l.type==="SIGNAL" && l.layerStatus===1);
for(const p of __CLI__.args.plan){
    if(!signalLayers.some(l=>l.id===p.layerId))throw Error("未启用铺铜层 "+p.layerId);
    const poly=eda.pcb_MathPolygon.createPolygon(p.rect);
    if(!poly || !await eda.pcb_PrimitivePour.create(p.netName,p.layerId,poly,p.fillMethod,
        p.keepIsland,p.name,p.priority,10,false))throw Error("铺铜创建失败 "+p.name);
}
return await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
""",plan=[p for p in plan if 'pourType' not in p])
            reopen()
            result.update(pourCount=client.run('return (await eda.pcb_PrimitivePour.getAll()).length'),
                          pouredCount=client.run('return (await eda.pcb_PrimitivePoured.getAll()).length'))
            if result['pourCount']!=len(plan):
                raise ValueError('重开后铺铜边框数与计划不一致')
        if sides is None:
            sides = {r: parts[r].get('layer', 'T') for r in poses}
        pad_boxes = []
        for ref,pose in poses.items():
            for pad in parts[ref]['geometry']['pads']:
                l,top,r,bottom = transform(pad['box'],*pose,side=sides.get(ref, 'T'))
                pad_boxes.append((l/MM,-bottom/MM,r/MM,-top/MM))
        result.update(checks(client,pad_boxes,profile,pads=live_pads,clearance_mil=clearance_mil))
        return result
    finally:
        with suppress(Exception):
            client.close()


def build_project(source,layout,out,*,board=None,candidate=None,traces_report=None,name=None,
                  report=None,eda=None,autoroute=False,keep_traces=None,route_timeout=120,
                  schematic=None,plan=None,no_schematic=False,paper='auto',redraw=False,multi_sheet: bool = False,
                  wire_policy=None,pour=None,pour_layers='auto',pour_inset=.3,
                  target_layers=None,add_layers=False,replacements=None,adaptive_width=False,sync_3d=False,
                  teardrops=True,drc_repair=True,pre_route_diff=True):
    source = board_source(source,board)
    path = source.path.resolve()
    root = path.parent if path.is_file() and path.suffix.lower()=='.eprj3' else path
    out = Path(out)
    if out.exists() or out.is_symlink() or root in out.resolve().parents:
        raise ValueError('请指定源工程外尚不存在的输出目录')
    name = (out.name if name is None else name).strip()
    if not name or '/' in name or '\\' in name or '\0' in name:
        raise ValueError('工程名不能为空或含路径分隔符')
    if report is not None:
        report = Path(report)
        if report.exists() or report.is_symlink() or report.resolve() in (out.resolve(),*out.resolve().parents):
            raise ValueError('报告路径已存在或与输出目录冲突')
        if root in report.resolve().parents or report.resolve() in (
                (out/(name+'.eprj3')).resolve(),(out/'pcb').resolve(),(out/'pcb/PCB1.epcb2').resolve()):
            raise ValueError('报告路径与工程冲突')
    if autoroute and not eda:
        raise ValueError('--autoroute 需要 --eda')
    if sync_3d and not eda:
        raise ValueError('--sync-3d 需要 --eda')
    if keep_traces is not None and not autoroute:
        raise ValueError('保留或替换走线需要 --autoroute')
    if type(route_timeout)!=int or route_timeout<=0:
        raise ValueError('--route-timeout 需要正整数')
    traced = traces_report is not None
    if candidate is None:
        candidate = traces_report['candidate'] if traced else 0
    if traced and candidate!=traces_report['candidate']:
        raise ValueError('布局与走线候选号冲突')
    source = board_source(source,layout.get('boardUuid'))
    approved,library = _resolved(replacements) if replacements is not None else (None,{})
    geometry = project_geometry(source,layout['keptRefs'],approved)
    changes = {r:i for r,i in (approved or {}).items() if r in geometry[1]}
    c,placed_pads,_ = inputs(source,layout,candidate,geometry)
    size = c['size']
    original = geometry[0]
    mode = 'source' if size==(original['width'],original['height']) else 'newRectangle'
    if 'mechanical' in c:
        mode = 'mechanical'
    if layout.get('outlineMode',mode)!=mode:
        raise ValueError('布局板框模式与尺寸不一致')
    poses = layout['candidates'][candidate]['poses']
    sides = placement_sides(geometry[1],layout['candidates'][candidate].get('sides'))
    audit = audit_traces(source,layout,traces_report,geometry) if traced else None
    if audit and audit['violations']:
        raise ValueError(f"走线几何违规 {audit['violations'][0]}")
    pcb,board_id,stamp = uid(),uid(),int(time.time()*1000)
    docs = documents(path)
    if changes:
        _merge_library(docs,library,changes)
    sync3d_report = None
    if sync_3d:
        from src.parts.sync3d import sync_docs_3d
        sync3d_report = sync_docs_3d(docs,eda)
    src = docs['PCB',geometry[3]]
    stackup = upgrade_stackup(src,target_layers,add_layers=add_layers)
    enabled = signal_layers(src)
    if traced and any(LAYER_IDS[leg['layer']] not in enabled
                      for trace in traces_report['traces'] for leg in runs(trace)):
        raise ValueError('走线使用了未启用的铜层，请指定 --target-layers')
    libs,rows,pins = assemble(docs,geometry,poses,size,pcb,board_id,stamp,changes,sides=sides)
    if 'mechanical' in c:
        from src.project.mechanical import mechanical, mounting_pad
        m = mechanical(c['mechanical'],size)
        rows = [(h,v) for h,v in rows if not (h['type'] in ('POLY','LINE','ARC') and
                (str(v.get('layerId'))=='11' or v.get('polyType')=='BOARD_OUTLINE'))]
        rows.extend(record('PAD',mounting_pad(item)) for item in m['holes'])
        for contour in m['paths']:
            rows.append(record('POLY',dict(**COMMON,layerId=11,netName='',polyType='BOARD_OUTLINE',
                                           width=mil(.05),path=contour)))
    nets = {n for part in pins.values() for n in part.values() if n}
    if wire_policy is None and traced:
        wire_policy = traces_report.get('wirePolicy')
    if isinstance(wire_policy,(str,Path)):
        wire_policy = json.loads(Path(wire_policy).read_text('utf-8-sig'))
    profile = extract_routing_profile(src,nets,size,wire_policy,traces_report["rules"] if traced else None,
                                      adaptive_width=adaptive_width,parts=geometry[1],layer_count=stackup['targetLayers'])
    for pair in profile['pairs']:
        pair['endpoints'] = sorted(ref for ref,pads in pins.items()
                                   if {pair['positive'],pair['negative']}<=set(pads.values()))
        for h,v in rows:
            if h['type']!='NET':
                continue
            n = json.loads(h['id'])[1]
            if n in (pair['positive'],pair['negative']):
                v.update(differentialName=pair['positive']+' / '+pair['negative'],
                         isPositiveNet=n==pair['positive'])
    strategy = pour if pour is not None else 'auto' if autoroute else 'inherit'
    power_analysis = None
    if strategy=='power':
        from src.project.power_pour import plan_power
        if autoroute or pour_layers!='auto':
            raise ValueError('电源铺铜使用已有走线并自动分层，不能同时指定自动布线或铺铜层')
        origin = 'power'
        regions,power_analysis = plan_power(c,placed_pads,signal_layers(src),traces_report,audit,profile,pour_inset)
    else:
        if strategy=='inherit' and pour_layers!='auto':
            raise ValueError('继承铺铜使用原图层，请去掉 --pour-layers 或指定铺铜网络')
        origin,regions = pours(src,nets,size,'none' if strategy=='inherit' else strategy,pour_layers,pour_inset)
        # Legacy auto mode also accepts style-only templates with no contour.
        has_contour = any(h['type']=='POUR' and v.get('path') for h,v in src)
        if strategy=='inherit' or (strategy=='auto' and pour_layers=='auto' and has_contour):
            from src.project.inherit_pour import inherit, selectors
            inherited = inherit(src,nets,signal_layers(src),original,c,pour_inset)
            if inherited:
                origin,regions = 'inherited',inherited
                rows.extend(selectors(src,regions))
    if stackup['addedLayers'] and strategy!='none' and 'GND' in nets:
        refs = (15,16) if stackup['targetLayers']==4 else (15,18)
        missing = [z for z in refs if not any(p['layerId']==z and p['netName']=='GND' for p in regions)]
        if missing:
            _,extra = pours(src,nets,size,'GND',','.join(map(str,missing)),pour_inset)
            priority = max((p['priority'] for p in regions),default=0)
            for i,p in enumerate(extra,priority+1):
                p.update(name=f'POUR{i}',priority=i,fillMethod='solid',keepIsland=False)
                if origin=='inherited':
                    p.update(pourType=dict(pourType='SOLID',fineness=8))
                regions.append(p)
            if origin=='none':
                origin = 'guideline'
    if redraw and (no_schematic or schematic):
        raise ValueError('--redraw 需要使用源工程原理图')
    if no_schematic and schematic:
        raise ValueError('--schematic 与 --no-schematic 冲突')
    sch = None
    if not no_schematic:
        if schematic:
            folder = Path(schematic).resolve()
            if not (folder/'sch').is_dir() or folder in out.resolve().parents or (
                    report and folder in report.resolve().parents):
                raise ValueError('外部原理图目录无效或与输出冲突')
            docs = documents(folder)
            if changes:
                _merge_library(docs,library,changes)
        sch = sch_emit.prepare(docs,src,rows,inspect_project(source),schematic,plan,libraries,paper,redraw,multi_sheet,changes)
        if redraw and not sch:
            raise ValueError('缺少可重绘的源原理图')
        if sch and report and (out/'sch').resolve() in (report.resolve(),*report.resolve().parents):
            raise ValueError('报告路径与原理图冲突')
        if schematic:
            mapping = sch['mapping']
            poses = {mapping[r]:v for r,v in poses.items()}
            pins = {mapping[r]:v for r,v in pins.items()}
    if (paper!='auto' or multi_sheet) and (not sch or 'draw' not in sch):
        raise ValueError('--paper / --multi-sheet 仅可用于重新绘制的原理图')
    from src.project.silkscreen import label
    by_ref = geometry[1]
    if schematic:
        by_ref = {mapping[r]:v for r,v in by_ref.items()}
        sides = {mapping[r]:v for r,v in sides.items()}
    silk_report = label(rows,by_ref,poses,c,sides=sides)
    if report and report.resolve()==(out/'assembly.svg').resolve():
        raise ValueError('报告路径与装配图冲突')
    if not eda or origin=='inherited':
        for p in regions:
            method = {'45grid':'GRID45','90grid':'GRID'}.get(p['fillMethod'],p['fillMethod'].upper())
            rows.append(record('POUR',dict(**COMMON,netName=p['netName'],layerId=p['layerId'],
                        name=p['name'],width=p.get('width',10),order=p['priority'],path=[p['rect']],
                        pourType=p.get('pourType',dict(pourType=method,fineness=8)),keepIsland=p['keepIsland'])))
    project = out/(name+'.eprj3')
    result = dict(project=str(project),boardUuid=pcb,candidate=candidate,componentCount=len(poses),
                  sideCounts={z:sum(s==z for s in sides.values()) for z in 'TB'},
                  sizeMm=size,outlineMode=mode,offlineVerified=False,hasSchematic=bool(sch),
                  schematicMode=sch['mode'] if sch else 'none',routingProfile=profile,
                  stackup=stackup,pourSource=origin,pourPlan=regions,silkscreen=silk_report)
    if sync3d_report is not None:
        result['sync3d'] = sync3d_report
    if power_analysis:
        result['powerAnalysis'] = power_analysis
    if sch and 'draw' in sch:
        result.update(schematicWired=False,schematicPaper=sch['draw']['paper'],
                      schematicPageCount=sch['draw']['pageCount'],nativeFrame=sch['draw']['nativeFrame'],schematicModules=sch['draw']['spec']['modules'])
    pre_routed = False
    if autoroute and pre_route_diff and not traced and profile.get('pairs'):
        from src.project.diffpair import plan_diff_pairs
        dp = plan_diff_pairs(geometry[1],poses,c,profile,enabled,
                             clearance_mil=float((profile.get('defaultsMil') or {}).get('spacing') or 6.0))
        result['diffPairPreRoute'] = dict(pairs=dp['pairs'],skipped=dp['skipped'],
                                          lineCount=len(dp['lines']),viaCount=len(dp['vias']))
        if dp['lines'] or dp['vias']:
            for seg in dp['lines']:
                rows.append(record('LINE',dict(**COMMON,netName=seg['netName'],layerId=int(seg['layerId']),
                                               width=float(seg['width']),startX=float(seg['startX']),
                                               startY=float(seg['startY']),endX=float(seg['endX']),
                                               endY=float(seg['endY']))))
            for via in dp['vias']:
                rows.append(record('VIA',dict(**COMMON,netName=via['netName'],centerX=float(via['x']),
                                              centerY=float(via['y']),viaDiameter=float(via['diameter']),
                                              holeDiameter=float(via['holeDiameter']),viaType='NORMAL',
                                              ruleName='',topSolderExpansion=None,bottomSolderExpansion=None,
                                              solderMaskMode='OPEN')))
            pre_routed = True
    result['replacedComponents'] = [
        dict(ref=r,oldLcsc=i['lcsc'],newLcsc=i['resolvedLcsc'],oldPackage=i['package'],
             newPackage=i['resolvedAttrs'].get('Supplier Footprint') or i['targetPackage'],newMpn=i['resolvedMpn'])
        for r,i in sorted(changes.items())]
    if sch and changes:
        # Unmapped symbol terminals are NC. Mechanical pads need no schematic terminal.
        sch_pins = dict(pins)
        for r,item in changes.items():
            ref = mapping[r] if schematic else r
            numbers = sch_emit.pin_numbers(docs['SYMBOL',item['resolvedSymbolUuid']])
            sch_pins[ref] = {n:pins[ref].get(n,'') for n in numbers.values()}
        sch['pins'] = sch_pins
    if not eda and sch and 'draw' in sch and (redraw or changes):
        result['offlineNetLabels'] = sch_emit.label_wires(docs,sch,sch.get('pins',pins))
    if traced:
        lines = list(copper(traces_report,audit,size))
        result['wireAudit'] = wiring.audit([v for h,v in lines if h['type']=='LINE'],profile,traces_report['rules'])
        if result['wireAudit']['widthViolations']:
            raise ValueError('走线与工程线宽依据不符，请按 wire-policy 重新试布')
        rows.extend(lines)
        result.update(unrouted=audit['unrouted'],missingLinks=audit['missingLinks'],omitted=audit['omitted'],
                      limitFailures=audit['limitFailures'],viaCount=audit['viaCount'],
                      trackCount=len(lines)-audit['viaCount'])
    write_project(project,pcb,board_id,stamp,[*libs,rows],sch)
    read = inspect_project(out)
    actual = read['boardMm']
    if (not read['hasPcb'] or read['componentCount']!=len(poses) or not actual or actual.get('outlineError')
            or any(abs(actual[k]-v)>.002 for k,v in zip(('width','height'),size))):
        raise ValueError('回读 PCB 器件数或板框尺寸不一致')
    if 'mechanical' in c:
        if actual.get('profile')!=m['profile']:
            raise ValueError('回读安装孔或圆角板框与设计不符')
        pads = [v for h,v in documents(out)['PCB',pcb] if h['type']=='PAD']
        if pads!=[mounting_pad(item) for item in m['holes']]:
            raise ValueError('回读安装焊盘与设计不符')
        result.update(mountingHoles=m['holes'],cornerRadiusMm=m['cornerRadiusMm'])
    verify_parts(read['components'],poses,pins)
    from src.project.silkscreen import assembly_map
    assembly_map(out/'assembly.svg',by_ref,poses,c,silk_report,sides=sides)
    result['assemblyMap'] = str(out/'assembly.svg')
    result['offlineVerified'] = True
    if eda:
        keep = (traced or pre_routed) if keep_traces is None else keep_traces
        result.update(live(eda,project,pcb,poses,pins,autoroute,keep,route_timeout,profile,regions,sch,by_ref,
                           teardrops=teardrops,drc_repair=drc_repair,
                           sides=sides,project_title=inspect_project(source).get('title') or name))
        result['routed'] = bool((autoroute or traced) and result['ratlineCount']==0
                                and not result['connectionErrors'] and result.get('autoRoute',{}).get('state','completed')=='completed')
    if report is not None:
        report.parent.mkdir(parents=True,exist_ok=True)
        with report.open('x',encoding='utf8') as stream:
            json.dump(result,stream,ensure_ascii=False,indent=2)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py build',description=__doc__)
    parser.add_argument('source',type=Path)
    for key in ('layout','out','traces','report','replacements'):
        parser.add_argument('--'+key,type=Path,required=key in ('layout','out'))
    for key in ('board','name','eda'):
        parser.add_argument('--'+key)
    parser.add_argument('--schematic',type=Path)
    parser.add_argument('--paper',choices=('auto',*sch_emit.PAPERS),default='auto',
                        help='裁剪重绘图纸，自动从 A4 升至 A1，仍放不下则按 A2 分页')
    parser.add_argument('--multi-sheet',action='store_true',help='固定图纸放不下时按模块分页')
    parser.add_argument('--plan',type=Path)
    parser.add_argument('--redraw',action='store_true',help='使用源符号按模块紧凑重绘原理图')
    parser.add_argument('--no-schematic',action='store_true')
    parser.add_argument('--adaptive-width',action='store_true',help='细间距或四层及以上板按工艺下限调整信号线宽')
    parser.add_argument('--sync-3d',action='store_true',help='按 LCSC 编号向国内立创库同步海外/旧版工程缺失或失效的 3D 模型')
    parser.add_argument('--no-teardrops',dest='teardrops',action='store_false',default=True,
                        help='关闭默认泪滴生成（默认自动布线后启用净距校验泪滴）')
    parser.add_argument('--no-drc-repair',dest='drc_repair',action='store_false',default=True,
                        help='关闭自动布线后的原生 DRC 闭环自动修复')
    parser.add_argument('--no-pre-route-diff',dest='pre_route_diff',action='store_false',default=True,
                        help='关闭自动布线前的耦合差分对预布线')
    parser.add_argument('--wire-policy',type=Path,help='逐网线宽及差分对规则 JSON')
    stack = parser.add_mutually_exclusive_group()
    stack.add_argument('--target-layers',type=int,choices=(2,4,6),help='指定目标铜层数，禁止降层')
    stack.add_argument('--add-layers',action='store_true',help='增加两个铜层，最多六层')
    parser.add_argument('--pour',help='inherit（默认）、none、auto、power（已有走线的局部电源铺铜）或网络名')
    parser.add_argument('--pour-layers',default='auto')
    parser.add_argument('--pour-inset',type=float,default=.3)
    parser.add_argument('--candidate',type=int)
    parser.add_argument('--autoroute',action='store_true')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--keep-traces',action='store_true',default=None)
    group.add_argument('--replace-traces',dest='keep_traces',action='store_false')
    parser.add_argument('--route-timeout',type=int,default=120)
    args = vars(parser.parse_args(argv))
    try:
        traces = args.pop('traces')
        args['layout'] = json.loads(args['layout'].read_text('utf-8-sig'))
        if traces:
            args['traces_report'] = json.loads(traces.read_text('utf-8-sig'))
            if not isinstance(args['traces_report'],dict):
                raise ValueError('走线报告必须是 JSON 对象')
        result = build_project(**args)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,BadZipFile,subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(compact(result))
    if 'wireAudit' in result and not result['wireAudit']['passed']:
        return 1
    if not args['eda']:
        return 0
    if result.get('schDrcPassed') is False:
        return 1
    if args['autoroute'] or traces:
        return int(not (result['drcPassed'] and result['routed']))
    return int(bool(result['otherDrcErrors']))
