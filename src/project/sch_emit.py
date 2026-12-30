"""复用工程自带符号，生成与 PCB 同步的原理图。"""
from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil

from src.pcb.place import uid
from src.schematic.schematic_cli import READ_NETS, fix_no_connect, intersects

ID = 'Unique ID'
REF = 'Designator'
PAPERS = {'A4':(1170,825),'A3':(1655,1170)}


def meta(rows):
    return next((v for h,v in rows if h['type']=='META'),{})


def instances(rows):
    children = defaultdict(list)
    for h,v in rows:
        if h['type']=='ATTR':
            children[v['parentId']].append((h,v))
    for h,v in rows:
        if h['type']=='COMPONENT':
            attrs = children[h['id']]
            fields = dict(v.get('attrs') or {})
            fields.update({a['key']:a.get('value') for _,a in attrs})
            yield h,v,attrs,fields


def sync(item,ref,ident,channel=None):
    _,body,attrs,fields = item
    updates = {REF:ref,ID:ident}
    if channel is not None:
        updates['Channel ID'] = channel
    for _,v in attrs:
        if v['key'] in updates:
            v['value'] = updates[v['key']]
    inline = dict(body.get('attrs') or {})
    for key,value in updates.items():
        if key=='Channel ID' or key in inline or key not in fields:
            inline[key] = value
    body['attrs'] = inline
    fields.update(updates)


def bbox(docs,item):
    _,body,_,fields = item
    device = meta(docs.get(('DEVICE',fields.get('Device')),[]))
    symbol = fields.get('Symbol') or (device.get('attributes') or {}).get('Symbol')
    parts = {h['id']:v['BBOX'] for h,v in docs.get(('SYMBOL',symbol),[])
             if h['type']=='PART' and v.get('BBOX')}
    return parts.get(body.get('partId'),next(iter(parts.values()),[-20,-10,20,10]))


def arrange(groups,boxes,paper='auto'):
    if paper!='auto' and paper not in PAPERS:
        raise ValueError('未知图纸规格')
    sizes = ('A4','A3') if paper=='auto' else (paper,)
    # 每个模块尝试不同列数，按行分配格高，再从已放置分区的边缘选择空位。
    cells = {r:(max(100,abs(x2-x1)+92),max(68,abs(y2-y1)+56))
             for r,(x1,y1,x2,y2) in boxes.items()}
    groups = [(g['name'],[r for r in g['refs'] if r in boxes]) for g in groups]
    for _,refs in groups:
        refs.sort(key=lambda r:(-cells[r][1],-cells[r][0],r))
    groups.sort(key=lambda g:-sum(math.prod(cells[r]) for r in g[1]))
    for paper in sizes:
        candidates = [pack_modules(groups,boxes,cells,paper,mode)
                      for mode in ('compact','row','column')]
        def total(plan):
            rects = [m['box'] for m in plan['spec']['modules']]
            return sum(w*h for x,y,w,h in rects)+.25*max(x+w for x,y,w,h in rects)*max(y+h for x,y,w,h in rects)
        if any(candidates):
            return min(filter(None,candidates),key=total)
    raise ValueError(f'原理图分区超出 {paper} 可用范围，需拆页或调整分区')


def pack_modules(groups,boxes,cells,paper,mode):
    width,height = PAPERS[paper]
    modules,positions = [],{}
    for name,refs in groups:
        if not refs:
            continue
        options = []
        placed = [m['box'] for m in modules]
        # Independent columns let a bank of passives sit beside a tall IC.
        for cols in range(1,len(refs)+1):
            stacks = [[] for _ in range(cols)]
            heights = [0]*cols
            for ref in refs:
                j = min(range(cols),key=heights.__getitem__)
                stacks[j].append(ref)
                heights[j] += cells[ref][1]
            y,w = max(heights),0
            anchors = {}
            for stack,used in zip(stacks,heights):
                dx = max(cells[r][0] for r in stack)
                offset = (y-used)/2
                for r in stack:
                    dy = cells[r][1]
                    a,b,c,d = boxes[r]
                    anchors[r] = (w+(dx-a-c)/2,offset+(dy-b-d)/2)
                    offset += dy
                w += dx
            h = y+30
            for x in {25,*(l+u+10 for l,t,u,v in placed)}:
                for y in {25,215,height-90-h,*(t+v+10 for l,t,u,v in placed),*(t+v-h for l,t,u,v in placed)}:
                    box = [x,y,w,h]
                    if y<25 or x+w>width-25 or y+h>height-90 or intersects(box,[width-725,0,725,205]) or any(intersects(box,b) for b in placed):
                        continue
                    score = {'row':(y+h,x+w,w*h),'column':(x+w,y+h,w*h),
                             'compact':(w*h*(1+.08*abs(math.log(w/h))),max((x+w)/width,(y+h)/height),x+y)}[mode]
                    options.append((score,box,anchors))
        if not options:
            break
        _,box,anchors = min(options,key=lambda opt:opt[0])
        parts = {r:[round((box[0]+x)/5)*5,round((box[1]+y)/5)*5] for r,(x,y) in anchors.items()}
        modules.append(dict(name=name,parts=parts,box=box))
        positions.update(parts)
    if positions.keys()==boxes.keys():
        return dict(paper=paper,dimensions=[width,height],positions=positions,spec=dict(modules=modules))



def header(kind,title,**values):
    return [(dict(type='DOCHEAD'),dict(docType=kind,uuid=uid(),client=uid(),user={},editVersion='2.3.0')),
            (dict(type='META',id='META'),dict(title=title,source='',**values))]


def prune(docs,groups,pcb,pages,paper='auto'):
    chosen = {}
    used = set()
    identities = set()
    # 优先分配精确 ID，避免位号回退抢占后续器件。
    available = {i[3].get(ID) for _,items in pages for i in items if i[3].get(ID)}
    for ref,part in sorted(pcb.items(),key=lambda pair:pair[1][3].get(ID) not in available):
        ident = part[3].get(ID)
        candidates = []
        for rank,(_,items) in enumerate(pages):
            for item in items:
                fields = item[3]
                match = bool(ident and fields.get(ID)==ident)
                if (match or fields.get(REF)==ref) and id(item) not in used:
                    candidates.append(((match,-rank,fields.get(REF)==ref),item))
        if not candidates:
            raise ValueError('原理图缺少器件 '+ref)
        item = max(candidates,key=lambda c:c[0])[1]
        used.add(id(item))
        chosen[ref] = deepcopy(item)
        ident = ident or item[3].get(ID) or uid()
        if ident in identities:
            raise ValueError('裁剪原理图器件 Unique ID 重复 '+ref)
        identities.add(ident)
        sync(chosen[ref],ref,ident)
    boxes = {r:bbox(docs,item) for r,item in chosen.items()}
    bodies,vertical = {},{}
    for r,(_,body,_,fields) in chosen.items():
        if body.get('yAxisDirection')!='up':
            l,b,u,t = boxes[r]
            boxes[r] = (l,-t,u,-b)
        bodies[r] = boxes[r]
        vertical[r] = set()
        device = meta(docs.get(('DEVICE',fields.get('Device')),[]))
        symbol = fields.get('Symbol') or (device.get('attributes') or {}).get('Symbol')
        for head,pin in docs.get(('SYMBOL',symbol),[]):
            if head['type']!='PIN' or pin.get('partId')!=body.get('partId'):
                continue
            py = pin['y'] if pin.get('yAxisDirection')=='up' else -pin['y']
            l,b,u,t = boxes[r]
            boxes[r] = (min(l,pin['x']),min(b,py),max(u,pin['x']),max(t,py))
            vertical[r].add(pin.get('rotation',0)%360)
    # Leave room for text beyond vertical stubs and for stacked attributes.
    reserved = {}
    for r,(l,b,u,t) in boxes.items():
        visible = [v['key'] for _,v in chosen[r][2] if v.get('x') is not None and v.get('y') is not None]
        count = sum(k!=REF for k in visible)
        lower = max(0,10*count+(20 if 90 in vertical[r] else 0)-20)
        upper = 10 if 270 in vertical[r] and REF in visible else 0
        reserved[r] = (l,b-lower,u,t+upper)
    draw = arrange(groups,reserved,paper)
    modules = draw['spec']['modules']
    def top(m):
        x,y,w,h = m['box']
        return y+h
    pending = list(modules)
    modules.clear()
    while pending:
        row = [m for m in pending if not any(o['box'][1]>=top(m)-5 for o in pending)]
        if not row:
            cutoff = max(map(top,pending))-45
            row = [m for m in pending if top(m)>=cutoff]
        modules.extend(sorted(row,key=lambda m:(m['box'][0],-top(m))))
        done = {id(m) for m in row}
        pending = [m for m in pending if id(m) not in done]
    sch = header('SCH','Main')
    page = header('SCH_PAGE','Parts',schematic=sch[0][1]['uuid'],zIndex=1)
    page.append((dict(type='CANVAS',id='CANVAS'),dict(originX=0,originY=0)))
    width,height = draw['dimensions']
    frame = next((item for _,items in pages for item in items
                  if item[3].get('Page Size') and item[3].get('Width') and not item[3].get(REF)),None)
    if frame:
        h,v,attrs,fields = deepcopy(frame)
        shift = width-float(fields['Width'])
        values = {'Page Size':draw['paper'],'Size':draw['paper'],'Width':str(width),'Height':str(height)}
        page.append((h,v))
        for head,a in attrs:
            if a['key'] in values:
                a['value'] = values[a['key']]
            if a.get('x') is not None:
                a['x'] += shift
            page.append((head,a))
    else:
        page.append((dict(type='RECT',id=uid()),dict(dotX1=0,dotY1=height,dotX2=width,dotY2=0,
                    radiusX=0,radiusY=0,rotation=0,strokeWidth=1,strokeColor='#445566',
                    fillColor=None,locked=True,yAxisDirection='up')))
    draw['nativeFrame'] = bool(frame)
    for index,module in enumerate(draw['spec']['modules'],1):
        x,y,w,h = module['box']
        module['title'] = f"{index}  {module['name']}"
        page.append((dict(type='RECT',id=uid()),dict(dotX1=x,dotY1=y+h,dotX2=x+w,dotY2=y,
                    radiusX=0,radiusY=0,rotation=0,strokeColor='#62939f',fillColor=None,
                    strokeWidth=1,locked=False,yAxisDirection='up')))
        page.append((dict(type='TEXT',id=uid()),dict(x=x+10,y=y+h-24,rotation=0,
                    value=module['title'],fontSize=14,fontWeight=True,align='LEFT_BOTTOM',
                    color='#006e69',fillColor='#006e69',yAxisDirection='up')))
    for idx,(ref,(h,v,attrs,fields)) in enumerate(chosen.items(),2 if frame else 1):
        sync(pcb[ref],ref,fields[ID],f'$1I{idx}')
        x,y = draw['positions'][ref]
        sign = 1 if v.get('yAxisDirection')=='up' else -1
        v.update(x=x,y=sign*y,rotation=0,isMirror=False)
        page.append((h,v))
        bl,bb,br,bt = bodies[ref]
        cx = round(x+(bl+br)/2,3)
        above = boxes[ref][3]+23 if 270 in vertical[ref] else bt+3
        below = boxes[ref][1]-23 if 90 in vertical[ref] else bb-3
        for head,a in attrs:
            if a.get('x') is not None and a.get('y') is not None:
                designator = a['key']==REF
                direction = a.get('yAxisDirection',v.get('yAxisDirection'))
                ay = y+(above if designator else below)
                a.update(x=cx,y=ay if direction=='up' else -ay,rotation=0,
                         align='CENTER_BOTTOM' if designator else 'CENTER_TOP')
                if not designator:
                    below -= 10
            page.append((head,a))
    return sch,page,draw


def prepare(docs,src,rows,info,external,plan,libraries,paper='auto',redraw=False):
    def valid(kind):
        return [r for (k,_),r in docs.items() if k==kind and meta(r) and
                not any(h['type']=='DELETE_DOC' and v.get('isDelete') for h,v in r)]
    schemas = valid('SCH')
    pages = [(r,list(instances(r))) for r in valid('SCH_PAGE')]
    if not schemas or not pages:
        if external:
            raise ValueError('外部工程缺少有效原理图')
        return None
    pcb = {item[3][REF]:item for item in instances(rows) if item[3].get(REF)}
    ids = {item[3].get(ID) for item in pcb.values()}-{None,''}
    def score(page):
        fields = [i[3] for i in page[1]]
        return len(ids & {a.get(ID) for a in fields}),len(pcb.keys() & {a.get(REF) for a in fields})
    def rank(sch):
        board = meta(src).get('board')
        matches = [score(p) for p in pages if meta(p[0]).get('schematic')==sch[0][1]['uuid']]
        return bool(matches),bool(board and meta(sch).get('board')==board),sum(a for a,b in matches),sum(b for a,b in matches)
    best = max(schemas,key=rank)
    selected = best[0][1]['uuid']
    pages.sort(key=lambda p:(score(p),meta(p[0]).get('schematic')==selected),reverse=True)
    result = dict(schemas=[best],files=[],pages=[])
    if external:
        if plan and not isinstance(plan,dict):
            plan = json.loads(Path(plan).read_text('utf-8-sig'))
        mapping = (plan or {}).get('refMapping',{})
        mapping = {r:mapping.get(r,r) for r in pcb}
        fields = [i[3] for _,items in pages for i in items if i[3].get(REF)]
        lookup = {a[REF]:a.get(ID) for a in fields}
        if (len(fields)!=len(pcb) or set(mapping.values())!=lookup.keys() or
                not all(lookup.values()) or len(set(lookup.values()))!=len(pcb)):
            raise ValueError('外部原理图位号或 Unique ID 与 PCB 无法一一对应')
        for r,new in mapping.items():
            sync(pcb[r],new,lookup[new])
        result.update(mode='external',mapping=mapping,external=Path(external),schemas=schemas)
    elif redraw or len(pcb)<info['componentCount']:
        groups = [g for g in info['modules'] if not g['id'].startswith('other')]
        rest = [r for g in info['modules'] if g['id'].startswith('other') for r in g['refs']]
        if rest:
            from src.project.inspect import power
            parts = {p['ref']:p for p in info['components'] if p['ref'] in pcb}
            by_net = defaultdict(set)
            groups = [dict(g,refs=list(g['refs'])) for g in groups]
            for i,group in enumerate(groups):
                for r in group['refs']:
                    if r in parts:
                        for net in parts[r]['nets']:
                            if not power(net):
                                by_net[net].add(i)
            unmatched = []
            for r in rest:
                if r not in parts:
                    continue
                peers = set().union(*(by_net[n] for n in parts[r]['nets'] if not power(n)))
                if len(peers)==1:
                    groups[peers.pop()]['refs'].append(r)
                else:
                    unmatched.append(r)
            if unmatched:
                groups.append(dict(name='辅助电路',refs=unmatched))
        sch,page,draw = prune(docs,groups,pcb,pages,paper)
        pages = [(page,list(instances(page)))]
        result.update(mode='redrawn' if redraw else 'pruned',schemas=[sch],draw=draw)
    else:
        pages = [p for p in pages if meta(p[0]).get('schematic')==selected]
        if not pages:
            raise ValueError('找不到原理图所属图页')
        lookup = {item[3].get(REF):item[3].get(ID) for _,items in pages for item in items}
        for ref,item in pcb.items():
            if ref not in lookup or (item[3].get(ID) and item[3][ID]!=lookup[ref]):
                raise ValueError('源原理图与 PCB 位号或 Unique ID 不一致 '+ref)
            if lookup[ref] and not item[3].get(ID):
                sync(item,ref,lookup[ref])
        result.update(mode='copied')
    for page,items in pages:
        result['pages'].append(page)
        if not external:
            result['files'].append([*libraries(docs,[i[3] for i in items],page),page])
    return result


def label_wires(docs,sch,pins):
    """Emit labelled straight stubs only for unambiguous single-part symbols."""
    page, = sch['pages']
    positions = sch['draw']['positions']
    modules = {r:m['box'] for m in sch['draw']['spec']['modules'] for r in m['parts']}
    records = []
    def add(kind,**values):
        ident = uid()
        records.append((dict(type=kind,id=ident),values))
        return ident
    seen = set()
    for h,body,_,fields in instances(page):
        ref = fields.get(REF)
        if not ref:
            continue
        device = meta(docs.get(('DEVICE',fields.get('Device')),[]))
        symbol = fields.get('Symbol') or (device.get('attributes') or {}).get('Symbol')
        rows = docs.get(('SYMBOL',symbol),[])
        numbers = {v['parentId']:str(v['value']) for head,v in rows
                   if head['type']=='ATTR' and v.get('key')=='Pin Number'}
        x,y = positions[ref]
        l,b,w,height = modules[ref]
        for head,v in rows:
            if head['type']!='PIN' or v.get('partId')!=body.get('partId'):
                continue
            key = head['id']
            num = numbers.get(key)
            if num not in pins[ref] or (ref,num) in seen:
                raise ValueError(f'{ref} 引脚 {num} 与 PCB 不唯一匹配')
            seen.add((ref,num))
            px = x+v['x']
            py = y+(v['y'] if v.get('yAxisDirection')=='up' else -v['y'])
            net = pins[ref][num]
            if not net:
                add('ATTR',parentId=h['id']+'-'+key,key='NO_CONNECT',x=px,y=py,
                    value='yes',yAxisDirection='up')
                continue
            angle = v.get('rotation',0)%360
            if angle not in (0,90,180,270):
                raise ValueError(f'{ref} 引脚 {num} 不支持斜向引线')
            dx,dy = ((-1,0),(0,-1),(1,0),(0,1))[angle//90]
            distance = 35 if dx else 20
            ex,ey = px+dx*distance,py+dy*distance
            if not (l+3<=ex<=l+w-3 and b+3<=ey<=b+height-33):
                raise ValueError(f'{ref} 引脚 {num} 引线超出分区')
            wire = add('WIRE',zIndex=len(records))
            add('LINE',startX=px,startY=py,endX=ex,endY=ey,lineGroup=wire,yAxisDirection='up')
            add('ATTR',parentId=wire,key='NET',value=net,keyVisible=False,valueVisible=True,
                x=(px+ex)/2,y=(py+ey)/2,rotation=0 if dx else 90,yAxisDirection='up')
            add('ATTR',parentId=wire,key='Relevance',value='[]',x=None,y=None,yAxisDirection='up')
    if seen!={(r,n) for r,ns in pins.items() for n in ns}:
        raise ValueError('原理图符号与 PCB 引脚不完整，无法自动重绘')
    page.extend(records)
    return sum(h['type']=='WIRE' for h,v in records)


def write(root,profile,sch,board,stamp,write_docs):
    if not sch:
        return
    def safe(name):
        if not name or name in ('.','..') or '/' in name or '\\' in name:
            raise ValueError('非法原理图文件名 '+str(name))
        return name
    if 'external' in sch:
        source = sch['external']/'sch'
        if any(f.is_symlink() for f in source.rglob('*')):
            raise ValueError('外部原理图含符号链接')
        configs = {(source/safe(meta(doc).get('title') or meta(doc).get('name') or doc[0][1]['uuid']))
                   for doc in sch['schemas']}
        def exclude(folder,names):
            path = Path(folder)
            return {path.name+'.ecfg'} if path in configs else set()
        shutil.copytree(source,root/'sch',ignore=exclude)
    folders = {}
    for key,docs in [('schematics',sch['schemas']),('sheets',sch['pages'])]:
        for i,doc in enumerate(docs):
            head,data = doc[0][1],meta(doc)
            ident = head['uuid']
            title = safe(data.get('title') or data.get('name') or ident)
            head.update(version=str(stamp),updateTime=stamp)
            entry = dict(uuid=ident,source='',version=str(stamp),updateTime=stamp,board=board)
            profile[key][ident] = entry
            if key=='schematics':
                entry.update(name=title)
                data['board'] = board
                folder = folders[ident] = root/'sch'/title
                folder.mkdir(parents=True,exist_ok=True)
                config = folder/(title+'.ecfg')
                write_docs(config,[doc])
            else:
                parent = data['schematic']
                entry.update(title=title,schematic_uuid=parent,zIndex=data.get('zIndex',i+1))
                if 'external' not in sch:
                    write_docs(folders[parent]/(title+'.esch2'),sch['files'][i])


DRAW = """
const {spec,positions,nets}=__CLI__.args;
const expectedNcYs={};
for(const c of await eda.sch_PrimitiveComponent.getAll()){
    if(c.componentType==="sheet")continue;
    const r=c.designator;
    if(!positions[r] || positions[r][0]!==c.x || positions[r][1]!==c.y)throw Error("布局未生效 "+r);
    const pins=await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
    for(const p of pins){
        const net=nets[r][p.pinNumber];
        if(typeof net!=="string")throw Error("未知引脚 "+r+"."+p.pinNumber);
        if(!net){
            expectedNcYs[p.primitiveId]=p.y;
            if(!(await eda.sch_PrimitivePin.modify(p.primitiveId,{noConnected:true}))?.noConnected)
                throw Error("未接脚标记失败 "+r);
        }else{
            const a=p.rotation*Math.PI/180,len=pins.length<=3?30:35;
            const coords=[p.x,p.y,p.x+Math.round(Math.cos(a)*len),p.y+Math.round(Math.sin(a)*len)];
            const wire=await eda.sch_PrimitiveWire.create(coords,net);
            if(!wire || wire.net!==net)throw Error("引线创建失败 "+net);
        }
    }
}
return {saved:await eda.sch_Document.save(),expectedNcYs};
"""


def verify(client,project,sch,pins,activate):
    actual = {}
    passed,count = True,0
    for page in sch['pages']:
        ident = page[0][1]['uuid']
        activate(client,project,ident)
        if 'draw' in sch:
            drawn = client.run(DRAW,nets=pins,**sch['draw'])
            if not drawn or not drawn.get('saved'):
                raise ValueError('原理图保存失败')
            client.close()
            fix_no_connect(project.parent/'sch/Main/Parts.esch2',drawn.get('expectedNcYs',{}))
            activate(client,project,ident)
        for ref,nets in client.run(READ_NETS).items():
            merged = actual.setdefault(ref,{})
            for pin,net in nets.items():
                if merged.setdefault(pin,net)!=net:
                    raise ValueError(f'跨图页网表冲突 {ref}.{pin}')
        passed &= client.run('return await eda.sch_Drc.check(true,false,false)') is True
        count += len(client.run('return await eda.sch_Drc.check(true,false,true)'))
        client.close()
    if actual!=pins:
        raise ValueError('原理图回读网表与 PCB 不一致')
    return dict(schematicWired=True,schDrcPassed=passed and not count,schFindingsCount=count)
