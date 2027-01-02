"""复用工程自带符号，生成与 PCB 同步的原理图。"""
from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil

from src.project.geometry import uid
from src.schematic.schematic_cli import READ_NETS, fix_no_connect, intersects

ID = 'Unique ID'
REF = 'Designator'
PAPERS = {'A4':(1170,825),'A3':(1655,1170),'A2':(2340,1655),'A1':(3310,2340)}
SYSTEM_LIB = '0819f05c4eef4c71ace90d822a990e87'
SHEET_DEVICES = {
    'A4': ('4b872d674c0b4b0e8ede0a73cf1a0316', 'f2baecf085944dad81faf9a0fd6bfcea'),
    'A3': ('25d1e29c59cf4041907f5908f56317a1', '6f8cc47a30c240bbb979c211cee8d9f2'),
    'A2': ('403fe38fcc5c4d09a1443ba4a2edcd5d', '174356fb8deb4a2da0aa9191718b2cac'),
    'A1': ('8b20f4f302a246fda8dceab71edc9d09', '133a1fa22f08420f8c4c8a01505657c9'),
}
MODULE_STROKE_WIDTH = 3
MODULE_STROKE_COLOR = '#CC0000'
MODULE_TITLE_SIZE = 24
MODULE_TITLE_COLOR = '#CC0000'
MODULE_HEADER_HEIGHT = 46


def net_label_font_size(net, pitch=None):
    """Scale schematic net-label font size down for long names or tight pin pitch to avoid overlap."""
    n = len(str(net or ''))
    if n <= 4:
        size = 9
    elif n <= 7:
        size = 8
    elif n <= 10:
        size = 7
    elif n <= 13:
        size = 6
    else:
        size = 5
    if pitch is not None and pitch <= 10.5:
        size = min(size, 7 if n <= 5 else (6 if n <= 9 else 5))
    elif pitch is not None and pitch <= 15.5:
        size = min(size, 8 if n <= 6 else (7 if n <= 10 else 6))
    return size


def format_net_labels(path, wire_pitches=None):
    """Apply adaptive font sizes to WIRE NET attributes saved in a .esch2 file."""
    path = Path(path)
    if not path.is_file():
        return 0
    pitches = wire_pitches or {}
    lines = path.read_text('utf-8-sig').splitlines()
    out = []
    changed = 0
    for line in lines:
        if not line.strip() or '||' not in line:
            out.append(line)
            continue
        head_s, raw = line.split('||', 1)
        h = json.loads(head_s)
        if h.get('type') == 'ATTR':
            tail = raw.endswith('|')
            v = json.loads(raw[:-1] if tail else raw)
            if isinstance(v, dict) and v.get('key') == 'NET' and v.get('value'):
                fs = net_label_font_size(v['value'], pitches.get(v.get('parentId')))
                if v.get('fontSize') != fs:
                    v['fontSize'] = fs
                    changed += 1
                    line = json.dumps(h, ensure_ascii=False, separators=(',', ':')) + '||' + json.dumps(
                        v, ensure_ascii=False, separators=(',', ':')) + ('|' if tail else '')
        out.append(line)
    if changed:
        tmp = path.with_suffix('.esch2.tmp')
        tmp.write_text('\n'.join(out) + '\n', encoding='utf8')
        tmp.replace(path)
    return changed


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


def pin_numbers(rows):
    numbers = {v['parentId']:str(v['value']) for h,v in rows
               if h['type']=='ATTR' and v.get('key')=='Pin Number'}
    return {h['id']:numbers.get(h['id'],str(v.get('number',v.get('pinNumber',''))))
            for h,v in rows if h['type']=='PIN'}


def replace_instance(item, replacement, docs, schematic=False):
    _,body,children,fields = item
    attrs = dict(replacement['resolvedAttrs'])
    mpn = replacement['resolvedMpn']
    attrs.update({'Device':replacement['resolvedDeviceUuid'], 'Symbol':replacement['resolvedSymbolUuid'],
                  'Footprint':replacement['resolvedFootprintUuid'], 'Manufacturer Part':mpn,
                  'Supplier Part':replacement['resolvedLcsc'], 'Add into BOM':'yes', 'Convert to PCB':'yes'})
    for key,default in [('Value',replacement['value']),('Name',mpn),('Supplier','LCSC'),
                        ('Manufacturer',''),('Supplier Footprint',replacement['targetPackage'])]:
        if not attrs.get(key):
            attrs[key] = default
    for key in (REF,ID,'Channel ID'):
        attrs.pop(key,None)
        if key in fields:
            attrs[key] = fields[key]
    for key in ('Device','Footprint','Symbol'):
        field = key.lower()+'Uuid'
        if field in body:
            body[field] = attrs[key]
    if schematic:
        symbol = docs['SYMBOL',attrs['Symbol']]
        parts = {v.get('partId') for h,v in symbol if h['type']=='PIN'}
        if len(parts)!=1:
            raise ValueError(f"{replacement['ref']} 需要单分部符号")
        body['partId'] = parts.pop()
    body['attrs'] = attrs
    fields.clear()
    fields.update(attrs)
    children[:] = [(h,v) for h,v in children if v['key'] in attrs]
    for _,v in children:
        v['value'] = attrs[v['key']]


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
    x1,y1,x2,y2 = parts.get(body.get('partId'),next(iter(parts.values()),[-20,-10,20,10]))
    return min(x1,x2), min(y1,y2), max(x1,x2), max(y1,y2)


_HIDDEN_ATTRS = {
    'Symbol', 'Device', 'Footprint', 'Unique ID', 'Channel ID', 'Add into BOM',
    'Convert to PCB', 'Reuse Block', 'Group ID', 'Datasheet', 'Supplier',
    'Supplier Part', 'Manufacturer', 'Manufacturer Part', 'Supplier Footprint',
    'LCSC Part Name', 'JLCPCB Part Class', 'Description', '3D Model',
    '3D Model Title', '3D Model Transform',
}


def _is_visible_sch_attr(attr):
    key = attr.get('key')
    return (key not in _HIDDEN_ATTRS and attr.get('x') is not None and attr.get('y') is not None
            and attr.get('showValue') is not False
            and (key in (REF, 'Name', 'Value') or attr.get('showValue') is True
                 or attr.get('showKey') is True))


def _display_text(attr, fields, dev_attrs):
    value = attr.get('value')
    for key, fallback in (('Value', 'Val'), ('Manufacturer Part', 'MPN')):
        if value == '={' + key + '}':
            return str(fields.get(key) or dev_attrs.get(key) or fallback)
    return str(value or '')


def arrange(groups,boxes,paper='auto',multi_sheet: bool = False):
    if paper!='auto' and paper not in PAPERS:
        raise ValueError('未知图纸规格')
    sizes = tuple(PAPERS) if paper=='auto' else (paper,)
    # 每个模块尝试不同列数，按行分配格高，再从已放置分区的边缘选择空位。
    cells = {r:(max(100,abs(x2-x1)+92),max(68,abs(y2-y1)+56))
             for r,(x1,y1,x2,y2) in boxes.items()}
    groups = [(g['name'],[r for r in g['refs'] if r in boxes]) for g in groups]
    for _,refs in groups:
        refs.sort(key=lambda r:(-cells[r][1],-cells[r][0],r))
    def _group_rank(g):
        name, items = g
        if any(k in name for k in ('主控', 'MCU', '核心', 'Core')):
            tier = 0
        elif any(k in name for k in ('电源', '稳压', 'Power')):
            tier = 1
        elif any(k in name for k in ('辅助', '其他', 'Other')):
            tier = 3
        else:
            tier = 2
        return (tier, -sum(math.prod(cells[r]) for r in items), name)
    groups.sort(key=_group_rank)
    refs = [r for _,items in groups for r in items]
    if len(refs)!=len(boxes) or set(refs)!=boxes.keys():
        raise ValueError('原理图分区位号重复或缺失')

    def fit(batch,size):
        subset = {r:boxes[r] for _,items in batch for r in items}
        width,height = PAPERS[size]
        if sum(math.prod(cells[r]) for r in subset)>(width-50)*(height-115):
            return None
        top_plan = pack_top_rows(batch,subset,cells,size)
        if top_plan:
            return top_plan
        candidates = [pack_modules(batch,subset,cells,size,mode)
                      for mode in ('compact','row','column')]
        def total(plan):
            rects = [m['box'] for m in plan['spec']['modules']]
            return sum(w*h for x,y,w,h in rects)+.25*max(x+w for x,y,w,h in rects)*max(y+h for x,y,w,h in rects)
        return min(filter(None,candidates),key=total,default=None)

    def combine(plans):
        for i,plan in enumerate(plans,1):
            plan.update(title='Parts' if len(plans)==1 else f'Parts_{i}',zIndex=i,nativeFrame=False)
        return dict(paper=plans[0]['paper'],dimensions=plans[0]['dimensions'],
                    positions={r:xy for plan in plans for r,xy in plan['positions'].items()},
                    spec=dict(modules=[m for plan in plans for m in plan['spec']['modules']]),
                    nativeFrame=False,pageCount=len(plans),pages=plans)

    for size in sizes:
        plan = fit(groups,size)
        if plan:
            return combine([plan])
    if paper!='auto' and not multi_sheet:
        raise ValueError(f'原理图分区超出 {paper} 可用范围，请改用更大图纸或开启 --multi-sheet')

    # Only split modules that cannot fit on an empty page.
    size = 'A2' if paper=='auto' else paper
    batches,plans = [],[]
    for name,items in groups:
        chunks = []
        if items and fit([(name,items)],size):
            chunks.append(items)
            items = []
        while items:
            lo,hi = 0,len(items)
            while lo<hi:
                mid = (lo+hi+1)//2
                if fit([(name,items[:mid])],size):
                    lo = mid
                else:
                    hi = mid-1
            if not lo:
                raise ValueError(f'器件 {items[0]} 超出 {size} 单页可用范围，请改用更大图纸')
            chunks.append(items[:lo])
            items = items[lo:]
        for i,chunk in enumerate(chunks,1):
            title = name if len(chunks)==1 else f'{name} ({i}/{len(chunks)})'
            group = (title,chunk)
            for j,batch in enumerate(batches):
                candidate = fit(batch+[group],size)
                if candidate:
                    batch.append(group)
                    plans[j] = candidate
                    break
            else:
                batches.append([group])
                plans.append(fit([group],size))
    return combine(plans)


def _module_variants(refs, boxes, cells, max_w, pad_x=16, pad_y=12):
    """Build clean column-based bounding options for a module with breathing padding."""
    opts = []
    max_cols = min(len(refs), max(1, int((max_w - 2 * pad_x) // 100)))
    for cols in range(1, max_cols + 1):
        stacks = [[] for _ in range(cols)]
        heights = [0] * cols
        for ref in refs:
            j = min(range(cols), key=heights.__getitem__)
            stacks[j].append(ref)
            heights[j] += cells[ref][1]
        body_h = max(heights)
        col_widths = [max(cells[r][0] for r in st) for st in stacks]
        body_w = sum(col_widths)
        w = body_w + 2 * pad_x
        h = body_h + MODULE_HEADER_HEIGHT + pad_y
        if w > max_w:
            continue
        anchors = {}
        cx = pad_x
        for stack, used, dx in zip(stacks, heights, col_widths):
            # Place parts top-to-bottom within each column (higher y first in y-up coords).
            cy = pad_y + body_h - (body_h - used) / 2
            for r in stack:
                dy = cells[r][1]
                a, b, c_, d = boxes[r]
                cy -= dy
                anchors[r] = (cx + (dx - a - c_) / 2, cy + (dy - b - d) / 2)
            cx += dx
        opts.append(dict(w=w, h=h, body_w=body_w, body_h=body_h, anchors=anchors, cols=cols))
    return opts


def pack_top_rows(groups, boxes, cells, paper):
    """Arrange modules in top-aligned horizontal rows (left-to-right, top-to-bottom) with balanced sheet distribution."""
    width, height = PAPERS[paper]
    x_min, x_max = 35.0, width - 35.0
    y_min, y_max = 35.0, height - 90.0
    usable_w, usable_h = x_max - x_min, y_max - y_min
    tb = [width - 725, 0, 725, 205]
    active_groups = [(name, refs) for name, refs in groups if refs]
    if not active_groups:
        return None
    # Precompute candidate shapes per module.
    per_mod = []
    for name, refs in active_groups:
        variants = _module_variants(refs, boxes, cells, usable_w)
        if not variants:
            return None
        per_mod.append((name, refs, variants))

    # Try both semantic order and core-first + largest-upper order so wide modules sit cleanly in upper rows.
    area_order = sorted(per_mod, key=lambda item: (
        0 if any(k in item[0] for k in ('主控', 'MCU', '核心', 'Core')) else 1,
        -sum(math.prod(cells[r]) for r in item[1]),
        item[0],
    ))
    orderings = [per_mod] if area_order == per_mod else [per_mod, area_order]
    by_name = {n: vs_ for n, _, vs_ in per_mod}

    best_plan = None
    best_score = None
    # Try several target row heights / aspect ratios so modules spread cleanly into balanced rows.
    for mod_seq in orderings:
        for target_h in (usable_h * 0.44, usable_h * 0.56, usable_h * 0.34, usable_h * 0.72, usable_h):
            for aspect_bias in (1.5, 2.2, 1.0):
                chosen = []
                for name, refs, variants in mod_seq:
                    def vscore(v):
                        over_h = max(0.0, v['h'] - target_h) * 3.0
                        ratio_pen = abs(math.log(max(0.2, v['w'] / max(1.0, v['h'])) / aspect_bias)) * 45.0
                        return (over_h + ratio_pen, v['w'] * v['h'])
                    chosen.append((name, refs, min(variants, key=vscore)))

                # Partition into horizontal rows (left-to-right, top-to-bottom).
                min_col_gap = 20.0
                rows = []
                cur_row = []
                cur_w = 0.0
                for item in chosen:
                    w_i = item[2]['w']
                    need = w_i if not cur_row else (cur_w + min_col_gap + w_i)
                    if cur_row and need > usable_w:
                        rows.append(cur_row)
                        cur_row = [item]
                        cur_w = w_i
                    else:
                        cur_row.append(item)
                        cur_w = need
                if cur_row:
                    rows.append(cur_row)

                row_hs = [max(it[2]['h'] for it in row) for row in rows]
                min_row_gap = 20.0
                total_h = sum(row_hs) + min_row_gap * max(0, len(rows) - 1)
                if total_h > usable_h:
                    continue

                spare_y = usable_h - total_h
                row_gap = min(50.0, min_row_gap + spare_y / max(1, len(rows) + 0.5))
                used_y = sum(row_hs) + row_gap * max(0, len(rows) - 1)
                top_pad = min(30.0, max(0.0, (usable_h - used_y) * 0.28))

                cur_top = y_max - top_pad
                modules = []
                positions = {}
                valid = True
                row_fills = []
                for r_idx, (row, rh) in enumerate(zip(rows, row_hs)):
                    row_bottom = cur_top - rh
                    # Only restrict right edge if this row actually dips into the title block band (y < 206).
                    avail_right = (width - 735.0) if row_bottom < 206.0 else x_max
                    row_avail_w = avail_right - x_min
                    sum_w = sum(it[2]['w'] for it in row)
                    if sum_w + min_col_gap * max(0, len(row) - 1) > row_avail_w:
                        narrowed = []
                        for name, refs, _ in row:
                            vs = [v for v in by_name[name]
                                  if v['h'] <= rh + 40 and cur_top - v['h'] >= y_min]
                            if not vs:
                                valid = False
                                break
                            narrowed.append((name, refs, min(vs, key=lambda v: v['w'])))
                        if not valid:
                            break
                        row = narrowed
                        rh = max(it[2]['h'] for it in row)
                        if cur_top - rh < y_min:
                            valid = False
                            break
                        sum_w = sum(it[2]['w'] for it in row)
                        if sum_w + min_col_gap * max(0, len(row) - 1) > row_avail_w:
                            valid = False
                            break

                    n = len(row)
                    spare_x = row_avail_w - sum_w
                    if n == 1:
                        col_gap = 0.0
                        extra_w = min(spare_x, row[0][2]['w'] * 0.25)
                        box_ws = [row[0][2]['w'] + extra_w]
                        cur_x = x_min + (row_avail_w - box_ws[0]) * 0.5 if len(rows) == 1 else x_min
                    else:
                        col_gap = min(44.0, max(min_col_gap, spare_x * 0.35 / (n - 1)))
                        rem_x = max(0.0, spare_x - col_gap * (n - 1))
                        caps = [it[2]['w'] * 0.35 for it in row]
                        cap_sum = sum(caps) or 1.0
                        scale = min(1.0, rem_x / cap_sum)
                        box_ws = [it[2]['w'] + cap * scale for it, cap in zip(row, caps)]
                        leftover = row_avail_w - sum(box_ws) - col_gap * (n - 1)
                        if leftover > 0:
                            col_gap += min(28.0, leftover / (n - 1))
                        cur_x = x_min

                    row_fills.append((sum(box_ws) + col_gap * max(0, n - 1)) / max(1.0, usable_w))
                    for (name, refs, opt), bw in zip(row, box_ws):
                        bh = rh
                        by = cur_top - bh
                        if cur_x + bw > width - 725 and by < 206:
                            bh = max(opt['h'], cur_top - 210)
                            by = cur_top - bh
                        bx = round(cur_x / 5) * 5
                        by = round(by / 5) * 5
                        bw_r = round(bw / 5) * 5
                        bh_r = round((cur_top - by) / 5) * 5
                        box = [bx, by, bw_r, bh_r]
                        if bx < 25 or by < 25 or bx + bw_r > width - 25 or by + bh_r > height - 90 or intersects(box, tb):
                            valid = False
                            break
                        if any(intersects(box, m['box']) for m in modules):
                            valid = False
                            break
                        dx_pad = (bw_r - opt['w']) / 2.0
                        dy_pad = (bh_r - opt['h']) / 2.0
                        parts = {
                            r: [round((bx + ax + dx_pad) / 5) * 5, round((by + ay + dy_pad) / 5) * 5]
                            for r, (ax, ay) in opt['anchors'].items()
                        }
                        modules.append(dict(name=name, parts=parts, box=box))
                        positions.update(parts)
                        cur_x += bw + col_gap
                    if not valid:
                        break
                    cur_top -= rh + row_gap

                if valid and positions.keys() == boxes.keys():
                    fill_var = max(row_fills) - min(row_fills) if len(row_fills) > 1 else 0.0
                    used_frac_y = used_y / usable_h
                    balance_pen = fill_var * 1.5 + abs(used_frac_y - 0.78) * 1.2 + len(rows) * 0.15
                    if best_score is None or balance_pen < best_score:
                        best_score = balance_pen
                        best_plan = dict(paper=paper, dimensions=[width, height],
                                         positions=positions, spec=dict(modules=modules))
    return best_plan


def pack_modules(groups,boxes,cells,paper,mode):
    width,height = PAPERS[paper]
    modules,positions = [],{}
    for name,refs in groups:
        if not refs:
            continue
        options = []
        placed = [m['box'] for m in modules]
        # Independent columns let a bank of passives sit beside a tall IC.
        for cols in range(1,min(len(refs),(width-50)//100)+1):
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
            h = y+MODULE_HEADER_HEIGHT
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


def prune(docs,groups,pcb,pages,paper='auto',multi_sheet: bool = False,replacements=None):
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
        if replacements and ref in replacements:
            replace_instance(chosen[ref],replacements[ref],docs,True)
        else:
            dev_rows = docs.get(('DEVICE',chosen[ref][3].get('Device')),[])
            dev_attrs = (meta(dev_rows).get('attributes') or {})
            dev_name = dev_attrs.get('Name')
            pcb_fp = part[3].get('Footprint')
            dev_fp = dev_attrs.get('Footprint')
            for _,av in chosen[ref][2]:
                if av['key']=='Name' and isinstance(dev_name,str) and dev_name.startswith('={') and av.get('value')!=dev_name:
                    old_name = av.get('value')
                    av['value'] = dev_name
                    chosen[ref][3]['Name'] = dev_name
                    if (part[1].get('attrs') or {}).get('Name')==old_name:
                        part[1]['attrs']['Name'] = dev_name
                        part[3]['Name'] = dev_name
                    for _,pav in part[2]:
                        if pav['key']=='Name' and pav.get('value')==old_name:
                            pav['value'] = dev_name
                            part[3]['Name'] = dev_name
                elif av['key']=='Footprint' and not av.get('value'):
                    target_fp = pcb_fp or dev_fp
                    if target_fp:
                        av['value'] = target_fp
                        chosen[ref][3]['Footprint'] = target_fp
            if pcb_fp and dev_fp and dev_fp!=pcb_fp and ('FOOTPRINT',pcb_fp) in docs:
                for dh,dv in dev_rows:
                    if dh['type']=='META' and isinstance(dv.get('attributes'),dict):
                        dv['attributes']['Footprint'] = pcb_fp
            elif not pcb_fp:
                target_fp = chosen[ref][3].get('Footprint') or dev_fp
                if target_fp and ('FOOTPRINT',target_fp) in docs:
                    part[1].setdefault('attrs',{})['Footprint'] = target_fp
                    part[3]['Footprint'] = target_fp
            sch_name = chosen[ref][3].get('Name')
            if sch_name and not part[3].get('Name'):
                part[1].setdefault('attrs',{})['Name'] = sch_name
                part[3]['Name'] = sch_name
            sch_sym = chosen[ref][3].get('Symbol')
            dev_sym = dev_attrs.get('Symbol')
            if sch_sym and dev_sym and dev_sym!=sch_sym and ('SYMBOL',sch_sym) in docs:
                for dh,dv in dev_rows:
                    if dh['type']=='META' and isinstance(dv.get('attributes'),dict):
                        dv['attributes']['Symbol'] = sch_sym
        sync(chosen[ref],ref,ident)
    boxes = {r:bbox(docs,item) for r,item in chosen.items()}
    bodies,vertical = {},{}
    pins, devices = {}, {}
    for r,(_,body,_,fields) in chosen.items():
        if body.get('yAxisDirection')!='up':
            l,b,u,t = boxes[r]
            boxes[r] = (l,-t,u,-b)
        bodies[r] = boxes[r]
        vertical[r] = set()
        pins[r] = []
        device = meta(docs.get(('DEVICE',fields.get('Device')),[]))
        symbol = fields.get('Symbol') or (device.get('attributes') or {}).get('Symbol')
        devices[r] = device.get('attributes') or {}
        for head,pin in docs.get(('SYMBOL',symbol),[]):
            if head['type']!='PIN' or pin.get('partId')!=body.get('partId'):
                continue
            py = pin['y'] if pin.get('yAxisDirection')=='up' else -pin['y']
            l,b,u,t = boxes[r]
            boxes[r] = (min(l,pin['x']),min(b,py),max(u,pin['x']),max(t,py))
            angle = pin.get('rotation',0)%360
            vertical[r].add(angle)
            pins[r].append((pin['x'], py, angle))
    # Leave room for text beyond vertical stubs and for stacked attributes.
    reserved = {}
    for r,(l,b,u,t) in boxes.items():
        visible = [v['key'] for _,v in chosen[r][2] if _is_visible_sch_attr(v)]
        count = sum(k!=REF for k in visible)
        lower = max(0,14*count+(20 if 90 in vertical[r] else 0)-20)
        upper = 10 if 270 in vertical[r] and REF in visible else 0
        reserved[r] = (l,b-lower,u,t+upper)
    draw = arrange(groups,reserved,paper,multi_sheet)
    sch = header('SCH','Main')
    paper_name = draw.get('paper')
    frame = next((item for _,items in pages for item in items
                  if item[3].get('Page Size') and not item[3].get(REF)
                  and (item[3].get('Width') or str(item[3].get('Page Size')).upper()==paper_name)),None)
    draw['nativeFrame'] = bool(frame)
    draw['sheetSpec'] = None if frame else SHEET_DEVICES.get(paper_name)
    output = []
    for plan in draw.get('pages',[draw]):
        plan['sheetSpec'] = draw['sheetSpec']
        parts = {r:item for r,item in chosen.items() if r in plan['positions']}
        output.append(_emit_page(sch,plan,frame,parts,pcb,bodies,boxes,vertical,pins,devices))
        for ref in parts.keys() & (replacements or {}).keys():
            sync(parts[ref],ref,parts[ref][3][ID],pcb[ref][3]['Channel ID'])
    draw['spec']['modules'] = [m for plan in draw.get('pages',[draw]) for m in plan['spec']['modules']]
    return sch,output[0] if len(output)==1 else output,draw


def _text_obstacles(draw, bodies, pins):
    hard, soft, bounds = [], [], {}
    for module in draw['spec']['modules']:
        x,y,w,h = module['box']
        r,t = x+w,y+h
        soft.extend([(x,t-42,r,t), (x,y,r,y+2), (x,y,x+2,t), (r-2,y,r,t), (x,t-2,r,t)])
        for ref in module['parts']:
            bounds[ref] = (x+2,y+2,r-2,t-42)
    for ref,(x,y) in draw['positions'].items():
        l,b,r,t = bodies[ref]
        hard.append((x+l-1.5,y+b-1.5,x+r+1.5,y+t+1.5))
        for px,py,angle in pins.get(ref, ()):
            # Same outward direction as _label_page.
            dx,dy = ((-1,0),(0,-1),(1,0),(0,1))[int(angle//90)]
            ax,ay = x+px,y+py
            ex,ey = ax+26*dx,ay+26*dy
            soft.append((min(ax,ex)-6,min(ay,ey)-5,max(ax,ex)+6,max(ay,ey)+5))
    return hard, soft, bounds


def _text_anchors(cx, cy, left, right, above, below, designator):
    def centered(dx, dy):
        pair = [(cx+dx,above+dy,'CENTER_BOTTOM'), (cx+dx,below-dy,'CENTER_TOP')]
        return pair if designator else reversed(pair)

    def sides(dy):
        yield right+5,cy+dy,'LEFT_CENTER'
        yield left-5,cy+dy,'RIGHT_CENTER'

    yield from centered(0,0)
    yield from sides(0)
    for dy in (12,24,36):
        yield from centered(0,dy)
    for dx in (15,-15,30,-30):
        for dy in (0,12,24,36):
            yield from centered(dx,dy)
    for dy in (12,-12,24,-24,36,-36):
        yield from sides(dy)


def _module_gaps(bounds, obstacles, w, h, cx, cy):
    """Try nearby free rows inside the module after exhausting the local rings."""
    left,bottom,right,top = bounds
    rows = {bottom,top-h}
    nearby = []
    for l,b,r,t in obstacles:
        if l < right and r > left and b < top and t > bottom:
            rows.update((b-h,t))
            nearby.append((l,b,r,t))
    for y in sorted(rows, key=lambda v:(abs(v+h/2-cy),v)):
        if y < bottom or y+h > top:
            continue
        spans = sorted((l,r) for l,b,r,t in nearby if b < y+h and t > y)
        start = left
        for end,next_start in spans + [(right,right)]:
            if end-start >= w:
                yield min(max(cx,start+w/2),end-w/2),y+1,'CENTER_BOTTOM'
            start = max(start,next_start)


def _place_text(anchors, display, bounds, bodies, corridors, placed):
    # Two units of total padding on each axis.
    w,h = max(16.0,len(display)*6.5),10.5
    def overlap(rect):
        return max(0,min(r,rect[2])-max(l,rect[0])) * max(0,min(t,rect[3])-max(b,rect[1]))

    def candidates():
        first = next(anchors)
        yield first
        yield from anchors
        yield from _module_gaps(bounds,bodies+placed+corridors,w+2,h+2,*first[:2])
        yield from _module_gaps(bounds,bodies+placed,w+2,h+2,*first[:2])

    best = None
    for ax,ay,align in candidates():
        x = ax if align=='LEFT_CENTER' else ax-w if align=='RIGHT_CENTER' else ax-w/2
        y = ay if align=='CENTER_BOTTOM' else ay-h if align=='CENTER_TOP' else ay-h/2
        box = l,b,r,t = x-1,y-1,x+w+1,y+h+1
        if any(l < qr and r > ql and b < qt and t > qb
               for group in (bodies,placed) for ql,qb,qr,qt in group):
            continue
        outside = (r-l)*(t-b)-overlap(bounds)
        penalty = (max(0,outside), sum(map(overlap,corridors)))
        if best is None or penalty < best[0]:
            best = penalty,ax,ay,align,box
            if max(penalty) < 1e-7:
                break
    if best is None:
        # Dense stacks can exhaust every ring. Grow above the occupied column.
        ax = (bounds[0]+bounds[2])/2
        l,r = ax-w/2-1,ax+w/2+1
        ay = max(q[3] for q in bodies+placed+corridors if q[0]<r and q[2]>l)+1
        best = 0,ax,ay,'CENTER_BOTTOM',(l,ay-1,r,ay+h+1)
    _,ax,ay,align,box = best
    placed.append(box)
    return ax,ay,align


def _emit_page(sch,draw,frame,chosen,pcb,bodies,boxes,vertical,pins=None,devices=None):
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
    number = draw.get('zIndex',1)
    page = header('SCH_PAGE',draw.get('title','Parts'),schematic=sch[0][1]['uuid'],zIndex=number)
    page.append((dict(type='CANVAS',id='CANVAS'),dict(originX=0,originY=0)))
    width,height = draw['dimensions']
    if frame:
        h,v,attrs,fields = deepcopy(frame)
        if number > 1:
            new_id = uid()
            h['id'] = new_id
            for head,a in attrs:
                head['id'] = uid()
                a['parentId'] = new_id
        shift = width-float(fields['Width']) if fields.get('Width') else 0
        values = {'Page Size':draw['paper'],'Size':draw['paper'],'Width':str(width),'Height':str(height)}
        for key in values.keys() & (v.get('attrs') or {}).keys():
            v['attrs'][key] = values[key]
        page.append((h,v))
        for head,a in attrs:
            if a['key'] in values:
                a['value'] = values[a['key']]
            if shift and a.get('x') is not None:
                a['x'] += shift
            page.append((head,a))
    else:
        page.append((dict(type='RECT',id='__FALLBACK_FRAME__'),dict(dotX1=0,dotY1=height,dotX2=width,dotY2=0,
                    radiusX=0,radiusY=0,rotation=0,strokeWidth=1,strokeColor='#445566',
                    fillColor=None,locked=True,yAxisDirection='up')))
    draw['nativeFrame'] = bool(frame)
    for index,module in enumerate(draw['spec']['modules'],1):
        x,y,w,h = module['box']
        module['title'] = f"{index}  {module['name']}"
        page.append((dict(type='RECT',id=uid()),dict(dotX1=x,dotY1=y+h,dotX2=x+w,dotY2=y,
                    radiusX=0,radiusY=0,rotation=0,strokeColor=MODULE_STROKE_COLOR,fillColor=None,
                    strokeWidth=MODULE_STROKE_WIDTH,locked=False,yAxisDirection='up')))
        page.append((dict(type='TEXT',id=uid()),dict(x=x+12,y=y+h-34,rotation=0,
                    value=module['title'],fontSize=MODULE_TITLE_SIZE,fontWeight=True,align='LEFT_BOTTOM',
                    color=MODULE_TITLE_COLOR,fillColor=MODULE_TITLE_COLOR,yAxisDirection='up')))
    hard,soft,bounds = _text_obstacles(draw, bodies, pins or {})
    placed_text_boxes = []
    for idx,(ref,(h,v,attrs,fields)) in enumerate(chosen.items(),2 if frame else 1):
        channel = f'${number}I{idx}'
        sync(pcb[ref],ref,fields[ID],channel)
        x,y = draw['positions'][ref]
        sign = 1 if v.get('yAxisDirection')=='up' else -1
        v.update(x=x,y=sign*y,rotation=0,isMirror=False)
        page.append((h,v))
        bl,bb,br,bt = bodies[ref]
        cx = round(x+(bl+br)/2,3)
        above = boxes[ref][3]+23 if 270 in vertical[ref] else bt+3
        below = boxes[ref][1]-23 if 90 in vertical[ref] else bb-3
        cy = round(y+(bb+bt)/2,3)
        visible = [a for _,a in attrs if _is_visible_sch_attr(a)]
        for a in sorted(visible, key=lambda a: a['key'] != REF):
            display = _display_text(a, fields, (devices or {}).get(ref, {}))
            anchors = _text_anchors(cx,cy,x+bl,x+br,y+above,y+below,a['key']==REF)
            ax,ay,align = _place_text(anchors,display,bounds[ref],hard,soft,placed_text_boxes)
            direction = a.get('yAxisDirection',v.get('yAxisDirection'))
            a.update(x=ax,y=ay if direction=='up' else -ay,rotation=0,align=align)
        page.extend(attrs)
    return page


def _same_terminals(docs,item,replacement):
    """Copied wires have fixed endpoints. Redraw if their electrical meaning changes."""
    fields = item[3]
    device = meta(docs.get(('DEVICE',fields.get('Device')),[]))
    old = fields.get('Symbol') or (device.get('attributes') or {}).get('Symbol')

    def terminals(symbol):
        rows = docs.get(('SYMBOL',symbol),[])
        numbers = pin_numbers(rows)
        return {numbers[h['id']]:(v.get('x'),v.get('y') if v.get('yAxisDirection')=='up'
                                   else -v.get('y',0),h['id'])
                for h,v in rows if h['type']=='PIN'}

    before = terminals(old)
    after = terminals(replacement['resolvedSymbolUuid'])
    mapping = replacement['pinMap']
    return (before.keys()==mapping.keys() and set(mapping.values())==after.keys()
            and all(before[n]==after[target] for n,target in mapping.items()))


STRUCTURAL_PCB_ATTRS = frozenset({
    'Designator', 'Unique ID', 'Channel ID', 'Group ID', 'Reuse Block',
    'Footprint', 'FootprintName', 'Device', 'DeviceName', 'Symbol', 'Name',
    'Description', 'Add into BOM', 'Convert to PCB', 'PCB Layer',
    '3D Model', '3D Model Title', '3D Model Transform',
})


def _align_pcb_attrs(docs, rows, pcb, pages):
    """Strip stale PCB-only custom attributes absent from the paired schematic component."""
    sch_by_ref = {}
    for _, items in pages:
        for item in items:
            ref = item[3].get(REF)
            if ref and item[3].get('Convert to PCB') != 'no':
                sch_by_ref[ref] = item
    removed_ids = set()
    for ref, part in pcb.items():
        sch_item = sch_by_ref.get(ref)
        if not sch_item:
            continue
        dev_attrs = meta(docs.get(('DEVICE', sch_item[3].get('Device')), [])).get('attributes') or {}
        sym_uuid = sch_item[3].get('Symbol') or dev_attrs.get('Symbol')
        sym_keys = {v.get('key') for h, v in docs.get(('SYMBOL', sym_uuid), [])
                    if h.get('type') == 'ATTR' and v.get('key')}
        sch_keys = set(dev_attrs) | set(sch_item[3]) | sym_keys
        body_attrs = part[1].get('attrs')
        if isinstance(body_attrs, dict):
            for key in ('Group ID', 'Reuse Block'):
                if key in body_attrs and body_attrs[key] != (sch_item[3].get(key) or ''):
                    body_attrs[key] = sch_item[3].get(key) or ''
                    part[3][key] = body_attrs[key]
            for key in list(body_attrs):
                if key not in STRUCTURAL_PCB_ATTRS and key not in sch_keys:
                    del body_attrs[key]
                    part[3].pop(key, None)
        kept = []
        for ah, av in part[2]:
            key = av.get('key')
            if key not in STRUCTURAL_PCB_ATTRS and key not in sch_keys and not av.get('showValue'):
                removed_ids.add(ah['id'])
                part[3].pop(key, None)
            else:
                kept.append((ah, av))
        part[2][:] = kept
    if removed_ids:
        rows[:] = [(h, v) for h, v in rows if not (h.get('type') == 'ATTR' and h.get('id') in removed_ids)]


def prepare(docs,src,rows,info,external,plan,libraries,paper='auto',redraw=False,multi_sheet: bool = False,replacements=None):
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
        if replacements:
            pcb = {mapping[r]:item for r,item in pcb.items()}
            replacements = {mapping[r]:item for r,item in replacements.items()}
            info = dict(info,modules=[dict(id='external',name='器件',refs=list(pcb))])
            result.pop('external')
            redraw = True
    if replacements and not redraw:
        redraw = any(not _same_terminals(docs,item,replacements[ref])
                     for page,items in pages if meta(page).get('schematic')==selected
                     for item in items if (ref:=item[3].get(REF)) in replacements)
    if redraw or (not external and len(pcb)<info['componentCount']):
        groups = [dict(g,refs=[r for r in g['refs'] if r in pcb])
                  for g in info['modules'] if not g['id'].startswith('other')]
        groups = [g for g in groups if g['refs']]
        rest = [r for g in info['modules'] if g['id'].startswith('other')
                for r in g['refs'] if r in pcb]
        if rest:
            from src.project.inspect import power
            parts = {p['ref']:p for p in info['components'] if p['ref'] in pcb}
            by_net = defaultdict(set)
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
        sch,output,draw = prune(docs,groups,pcb,pages,paper,multi_sheet,replacements)
        generated = [output] if draw['pageCount']==1 else output
        pages = [(page,list(instances(page))) for page in generated]
        result.update(mode='redrawn' if redraw else 'pruned',schemas=[sch],draw=draw)
    elif not external:
        pages = [p for p in pages if meta(p[0]).get('schematic')==selected]
        if not pages:
            raise ValueError('找不到原理图所属图页')
        lookup = {item[3].get(REF):item[3].get(ID) for _,items in pages for item in items}
        for ref,item in pcb.items():
            if ref not in lookup or (item[3].get(ID) and item[3][ID]!=lookup[ref]):
                raise ValueError('源原理图与 PCB 位号或 Unique ID 不一致 '+ref)
            if lookup[ref] and not item[3].get(ID):
                sync(item,ref,lookup[ref])
        if replacements:
            for page,items in pages:
                removed = set()
                for item in items:
                    ref = item[3].get(REF)
                    if ref not in replacements:
                        continue
                    old = {h['id'] for h,v in item[2]}
                    replace_instance(item,replacements[ref],docs,True)
                    removed.update(old-{h['id'] for h,v in item[2]})
                    ident = pcb[ref][3].get(ID) or uid()
                    channel = pcb[ref][3].get('Channel ID') or item[3].get('Channel ID')
                    sync(item,ref,ident,channel)
                    sync(pcb[ref],ref,ident,channel)
                page[:] = [(h,v) for h,v in page if h['type']!='ATTR' or h['id'] not in removed]
        result.update(mode='copied')
    if 'external' not in result:
        _align_pcb_attrs(docs,rows,pcb,pages)
    for page,items in pages:
        result['pages'].append(page)
        if 'external' not in result:
            result['files'].append([*libraries(docs,[i[3] for i in items],page),page])
    return result


def label_wires(docs,sch,pins):
    """Emit labelled straight stubs only for unambiguous single-part symbols."""
    draw = sch['draw']
    seen = set()
    total = sum(_label_page(docs,page,plan,pins,seen)
                for page,plan in zip(sch['pages'],draw.get('pages',[draw]),strict=True))
    if seen!={(r,n) for r,ns in pins.items() for n in ns}:
        raise ValueError('原理图符号与 PCB 引脚不完整，无法自动重绘')
    return total


def _label_page(docs,page,plan,pins,seen):
    positions = plan['positions']
    modules = {r:m['box'] for m in plan['spec']['modules'] for r in m['parts']}
    records = []
    def add(kind,**values):
        ident = uid()
        records.append((dict(type=kind,id=ident),values))
        return ident
    for h,body,_,fields in instances(page):
        ref = fields.get(REF)
        if not ref:
            continue
        device = meta(docs.get(('DEVICE',fields.get('Device')),[]))
        symbol = fields.get('Symbol') or (device.get('attributes') or {}).get('Symbol')
        rows = docs.get(('SYMBOL',symbol),[])
        numbers = pin_numbers(rows)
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
            if not (l+3<=ex<=l+w-3 and b+3<=ey<=b+height-(MODULE_HEADER_HEIGHT-2)):
                raise ValueError(f'{ref} 引脚 {num} 引线超出分区')
            same_side = [math.hypot((v['x']-ov['x']), (v['y']-ov['y']))
                         for oh,ov in rows if oh['type']=='PIN' and oh['id']!=key
                         and ov.get('partId')==body.get('partId') and ov.get('rotation',0)%360==angle]
            pitch = min(same_side) if same_side else None
            wire = add('WIRE',zIndex=len(records))
            add('LINE',startX=px,startY=py,endX=ex,endY=ey,lineGroup=wire,yAxisDirection='up')
            add('ATTR',parentId=wire,key='NET',value=net,keyVisible=False,valueVisible=True,
                fontSize=net_label_font_size(net,pitch),
                x=(px+ex)/2,y=(py+ey)/2,rotation=0 if dx else 90,yAxisDirection='up')
            add('ATTR',parentId=wire,key='Relevance',value='[]',x=None,y=None,yAxisDirection='up')
    page.extend(records)
    return sum(h['type']=='WIRE' for h,v in records)


def attach_official_sheet(client, project, sch, project_name='', write_docs=None):
    """Fetch official JLCEDA Pro Sheet-Symbol_<paper> so redrawn pages always use a real drawing sheet."""
    draw = sch.get('draw') if sch else None
    if not draw or draw.get('nativeFrame') or not draw.get('sheetSpec') or client is None:
        return False
    dev_src_uuid, sym_src_uuid = draw['sheetSpec']
    paper = draw['paper']
    import time
    client.open()
    try:
        sym_text = None
        for attempt in range(4):
            if attempt:
                time.sleep(1.5)
            try:
                sym_text = client.run(
                    'return await eda.lib_Symbol.getDocumentSource(__CLI__.args.s, __CLI__.args.lib);',
                    s=sym_src_uuid, lib=SYSTEM_LIB)
                if sym_text:
                    break
            except ValueError:
                if attempt == 3:
                    raise
    finally:
        client.close()
    if not isinstance(sym_text, str) or '||' not in sym_text:
        return False
    local_sym, local_dev = uid(), uid()
    sym_docs = []
    cur_doc = None
    part_id = 'pid8a0e77bacb214e'
    attr_templates = {}
    for line in sym_text.splitlines():
        if not line.strip():
            continue
        head_s, raw = line.strip().split('||', 1)
        h, v = json.loads(head_s), json.loads(raw.removesuffix('|') or 'null')
        if v is None:
            continue
        if h['type'] == 'DOCHEAD':
            if v.get('docType') == 'SYMBOL':
                v['uuid'] = local_sym
            cur_doc = [(h, v)]
            sym_docs.append(cur_doc)
            continue
        if cur_doc is None:
            continue
        if h['type'] == 'PART':
            part_id = h['id']
        elif h['type'] == 'ATTR' and v.get('key'):
            attr_templates[v['key']] = v
        cur_doc.append((h, v))
    for doc in sym_docs:
        if doc and doc[0][1].get('docType') == 'SYMBOL':
            has_meta = any(h['type'] == 'META' for h, _ in doc)
            if not has_meta:
                doc.append((dict(type='META', id='META'), dict(
                    title=f'Sheet-Symbol_{paper}', description='', tags=[], docType=20,
                    source=f'{sym_src_uuid}|{SYSTEM_LIB}')))
            else:
                for h, v in doc:
                    if h['type'] == 'META':
                        v.update(title=f'Sheet-Symbol_{paper}', docType=20,
                                 source=f'{sym_src_uuid}|{SYSTEM_LIB}')
    dev_rows = [
        (dict(type='DOCHEAD'), dict(docType='DEVICE', uuid=local_dev, client=uid(), user={}, editVersion='4.1.128')),
        (dict(type='META', id='META'), dict(
            title=f'Sheet-Symbol_{paper}', tags=['特殊器件', '图纸'],
            source=f'{dev_src_uuid}|{SYSTEM_LIB}', images=[''],
            attributes={'Symbol': local_sym, 'Page Size': paper, 'Device': '', 'Footprint': '',
                        'Add into BOM': 'no', 'Convert to PCB': 'no',
                        '@Project Name': '', '@Schematic Name': '', '@Page Name': '',
                        '@Page No': '', '@Page Count': '', '@Create Date': '', '@Update Date': '',
                        'Company': '', 'Drawed': '', 'Reviewed': '', 'Part Number': '',
                        'Version': 'V1.0', 'Description': ''})),
    ]
    total_pages = len(sch['pages'])
    for i, page in enumerate(sch['pages']):
        page[:] = [(h, v) for h, v in page if h.get('id') != '__FALLBACK_FRAME__']
        comp_id = uid()
        comp = (dict(type='COMPONENT', id=comp_id),
                dict(partId=part_id, x=0, y=0, rotation=0, isMirror=False, attrs={}, zIndex=None))
        values = {
            'Symbol': local_sym, 'Device': local_dev, 'Footprint': '',
            'Add into BOM': 'no', 'Convert to PCB': 'no',
            'Page Size': paper, '@Project Name': project_name or 'PCB-Mini',
            '@Schematic Name': 'Main', '@Page Name': meta(page).get('title', 'Parts'),
            '@Page No': str(i + 1), '@Page Count': str(total_pages), 'Version': 'V1.0',
        }
        sheet_records = [comp]
        for key, val in values.items():
            tpl = attr_templates.get(key) or {}
            sheet_records.append((dict(type='ATTR', id=uid()), dict(
                parentId=comp_id, key=key, value=val,
                x=tpl.get('x'), y=tpl.get('y'), rotation=tpl.get('rotation', 0),
                color=tpl.get('color'), fontFamily=tpl.get('fontFamily'),
                fontSize=tpl.get('fontSize'), fontWeight=tpl.get('fontWeight'),
                italic=tpl.get('italic'), underline=tpl.get('underline'),
                align=tpl.get('align'), keyVisible=False,
                valueVisible=bool(tpl.get('valueVisible', key not in ('Symbol', 'Device', 'Footprint', 'Add into BOM', 'Convert to PCB'))),
                locked=False, zIndex=tpl.get('zIndex', -1))))
        page.extend(sheet_records)
        if 'files' in sch and i < len(sch['files']):
            sch['files'][i] = [dev_rows, *sym_docs, *sch['files'][i]]
            if project is not None and write_docs is not None:
                parent = next(doc for doc in sch['schemas'] if doc[0][1]['uuid'] == meta(page)['schematic'])
                sch_path = Path(project).parent / 'sch' / meta(parent)['title'] / (meta(page)['title'] + '.esch2')
                tmp = sch_path.with_suffix('.esch2.tmp')
                if tmp.exists():
                    tmp.unlink()
                write_docs(tmp, sch['files'][i])
                tmp.replace(sch_path)
    draw['nativeFrame'] = True
    for plan in draw.get('pages', [draw]):
        plan['nativeFrame'] = True
    return True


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
const wirePitches={};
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
            let minPitch=null;
            for(const o of pins){
                if(o.primitiveId===p.primitiveId || (o.rotation%360)!==(p.rotation%360))continue;
                const d=Math.hypot(p.x-o.x,p.y-o.y);
                if(minPitch===null || d<minPitch)minPitch=d;
            }
            const a=p.rotation*Math.PI/180;
            const baseLen=pins.length<=3?30:35;
            const len=Math.min(45,Math.max(baseLen,Math.ceil((net.length*3.2+10)/5)*5));
            const coords=[p.x,p.y,p.x+Math.round(Math.cos(a)*len),p.y+Math.round(Math.sin(a)*len)];
            const wire=await eda.sch_PrimitiveWire.create(coords,net);
            if(!wire || wire.net!==net)throw Error("引线创建失败 "+net);
            if(wire.primitiveId && minPitch!==null)wirePitches[wire.primitiveId]=minPitch;
        }
    }
}
return {saved:await eda.sch_Document.save(),expectedNcYs,wirePitches};
"""


def _nets_match(actual, pins):
    if actual.keys() != pins.keys():
        return False
    for ref, expected in pins.items():
        got = actual[ref]
        if not got.keys() <= expected.keys():
            return False
        for pin, net in expected.items():
            if pin in got:
                if got[pin] != net:
                    return False
            elif net:
                return False
    return True


def verify(client,project,sch,pins,activate):
    actual = {}
    passed,count = True,0
    draw = sch.get('draw')
    if draw:
        for i,page in enumerate(sch['pages']):
            ident = page[0][1]['uuid']
            activate(client,project,ident)
            plan = draw.get('pages',[draw])[i]
            nets = {r:pins[r] for r in plan['positions']}
            drawn = client.run(DRAW,nets=nets,**plan)
            if not drawn or not drawn.get('saved'):
                raise ValueError('原理图保存失败')
            client.close()
            parent = next(doc for doc in sch['schemas'] if doc[0][1]['uuid']==meta(page)['schematic'])
            path = project.parent/'sch'/meta(parent)['title']/(meta(page)['title']+'.esch2')
            fix_no_connect(path,drawn.get('expectedNcYs',{}))
            format_net_labels(path,drawn.get('wirePitches'))
    multi = len(sch['pages']) > 1
    for i in range(len(sch['pages']) - 1, -1, -1):
        page = sch['pages'][i]
        ident = page[0][1]['uuid']
        activate(client,project,ident)
        last = i == len(sch['pages']) - 1
        checked = False
        if multi and last:
            passed &= client.run('return await eda.sch_Drc.check(true,false,false)') is True
            count += len(client.run('return await eda.sch_Drc.check(true,false,true)'))
            checked = True
        try:
            read_nets = client.run(READ_NETS)
        except ValueError:
            if not last or checked:
                raise
            passed &= client.run('return await eda.sch_Drc.check(true,false,false)') is True
            count += len(client.run('return await eda.sch_Drc.check(true,false,true)'))
            checked = True
            read_nets = client.run(READ_NETS)
        for ref,nets in read_nets.items():
            merged = actual.setdefault(ref,{})
            for pin,net in nets.items():
                if merged.setdefault(pin,net)!=net:
                    raise ValueError(f'跨图页网表冲突 {ref}.{pin}')
        if last and not checked:
            passed &= client.run('return await eda.sch_Drc.check(true,false,false)') is True
            count += len(client.run('return await eda.sch_Drc.check(true,false,true)'))
        client.close()
        if _nets_match(actual, pins):
            break
    if not _nets_match(actual, pins):
        raise ValueError('原理图回读网表与 PCB 不一致')
    return dict(schematicWired=True,schDrcPassed=passed and not count,schFindingsCount=count)
