"""Per-side silkscreen clearance and designators, in board coordinates (mm, y down)."""
from math import hypot

from src.project.geometry import transform, placement_sides, is_through_hole
from src.project.inspect import MM
from src.project.outline import contains


def envelope(g,pose,side='T'):
    return transform(g.get('assemblyBox',g['box']),*pose,side)


def separation(a,b):
    return max(a[0]-b[2],b[0]-a[2],a[1]-b[3],b[1]-a[3])


def spread(parts,initial,c,legal,large=True,sides=None):
    """Keep the electrical placement, allowing short legal translations."""
    poses = dict(initial)
    sides = placement_sides(parts,c.get('sides') if sides is None else sides)
    through = {r for r in poses if is_through_hole(parts[r]['geometry'])}
    boxes = {r:envelope(parts[r]['geometry'],p,sides[r]) for r,p in poses.items()}
    grid = c['grid']
    sizes = {r:min(b[2]-b[0],b[3]-b[1]) for r,b in boxes.items()}
    targets = {r:min(1.8,.65+.18*s) for r,s in sizes.items()}
    steps = (2.4,1.2,.8,.4,.2,.1) if large else (.8,.4,.2,.1)
    for step in sorted({max(1,round(v/grid)) for v in steps},reverse=True):
        for r in sorted(poses.keys()-c['fixed'].keys()):
            x,y,a = poses[r]
            ox,oy,_ = initial[r]
            peers = {q:b for q,b in boxes.items() if q!=r and
                     (sides[q]==sides[r] or q in through or r in through)}
            blocked = [b for q,b in peers.items() if sides[q]==sides[r] or q in through]
            blocked.extend(c.get('keepouts',()))
            def cost(rect,shift):
                # Prefer at least one usable text lane, including beside passives.
                l,t,u,b = rect
                cx,cy = (l+u)/2,(t+b)/2
                length = .3*len(r)+.15
                slots = ((cx-length,t-1.1,cx+length,t-.1),(cx-length,b+.1,cx+length,b+1.1),
                         (l-1.1,cy-length,l-.1,cy+length),(u+.1,cy-length,u+1.1,cy+length))
                room = any(min(a,d,c['size'][0]-e,c['size'][1]-f)>.1 and
                           all(separation((a,d,e,f),other)>=.08 for other in blocked)
                           for a,d,e,f in slots)
                gaps = [(separation(rect,b),min(targets[r],targets[q])) for q,b in peers.items()]
                gaps.extend((separation(rect,b),0) for b in c.get('keepouts',()))
                penalty = sum(max(0,target-d)**2 for d,target in gaps)+.035*shift
                if parts[r].get('module')=='headers_connectors' and rect[2]-rect[0]>rect[3]-rect[1]:
                    penalty += .1*abs(rect[0]+rect[2]-c['size'][0])
                return sum(d<0 for d,_ in gaps),round(penalty+(0 if room or not large else .65),8)
            best = cost(boxes[r],hypot(x-ox,y-oy))
            if best==(0,0):
                continue
            for i,j in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,1),(1,-1),(-1,-1)):
                pose = (round(x+i*step*grid,7),round(y+j*step*grid,7),a)
                shift = hypot(pose[0]-ox,pose[1]-oy)
                if shift>(2.5 if large and sizes[r]<2 and parts[r].get('pinCount')==2 else 1.2):
                    continue
                box = envelope(parts[r]['geometry'],pose,sides[r])
                score = cost(box,shift)
                if score<best and legal(r,pose,poses):
                    poses[r],boxes[r],best = pose,box,score
    if large and overlap_count(parts,poses,sides):
        alt = spread(parts,initial,c,legal,False,sides)
        if overlap_count(parts,alt,sides)<overlap_count(parts,poses,sides):
            return alt
    return poses


def overlap_count(parts,poses,sides=None):
    sides = placement_sides(parts,sides)
    through = {r for r in poses if is_through_hole(parts[r]['geometry'])}
    boxes = {r:envelope(parts[r]['geometry'],p,sides[r]) for r,p in poses.items()}
    return sum(separation(b,boxes[q])<0 for r,b in boxes.items() for q in boxes
               if r<q and (sides[r]==sides[q] or r in through or q in through))


def label_obstacles(boxes,sides,through,r):
    return {q:b for q,b in boxes.items() if sides[q]==sides[r] or q in through}


def choices(box,attr,ref,boxes,c,*,fonts=None,owner=None):
    """Generate centered text outside the owner. Reserve room for stroke and glyph bearings."""
    l,t,r,b = box
    cx,cy = (l+r)/2,(t+b)/2
    width,height = c['size']
    original = attr.get('fontSize') or 40
    for font in fonts or sorted({original,min(32,original),min(24,original)},reverse=True):
        stroke = min((attr.get('strokeWidth') or 6),font/6)
        tw,th = (font*.86*len(ref)+2*stroke)*MM,(font+2*stroke)*MM
        steps = min(28,max(3,int(max(r-l,b-t)/.9)))
        for angle,w,h in ((0,tw,th),(90,th,tw)):
            dx,dy = w/2,h/2
            for gap in (.11,.35,.65,.95,1.25):
                # Include tangencies at the component corners even between grid steps.
                offsets = [.45*i for i in range(-steps,steps+1)]
                for extent in ((b-t)/2+dy,(r-l)/2+dx):
                    offsets.extend((extent+gap,-extent-gap))
                for offset in offsets:
                    positions = [('top',cx+offset,t-gap-dy),('bottom',cx+offset,b+gap+dy),
                                 ('left',l-gap-dx,cy+offset),('right',r+gap+dx,cy+offset)]
                    if owner is not None and offset==0 and gap==.11:
                        positions.append(('middle',cx,cy))
                    for side,x,y in positions:
                        rect = (x-dx,y-dy,x+dx,y+dy)
                        if side=='middle' and (not (l<=rect[0] and rect[2]<=r and t<=rect[1] and rect[3]<=b)
                                               or any(separation(q,rect)<.1 for q in owner)):
                            continue
                        if separation(box,rect)>gap+.001:
                            continue
                        if min(rect[0],rect[1],width-rect[2],height-rect[3])<.15 or not contains(c,rect):
                            continue
                        if any(separation(rect,q)<.1 for q in c.get('keepouts',())):
                            continue
                        nearest = min((separation(rect,q) for k,q in boxes.items() if k!=ref),default=100)
                        if nearest<.1:
                            continue
                        rank = ('top','bottom','middle','left','right').index(side)
                        score = (max(0,gap-nearest),int(offset!=0),rank,int(angle!=0),gap+abs(offset)*.3,-font)
                        yield score,rect,dict(x=round(x/MM,5),y=round(-y/MM,5),angle=angle,mirror=False,reverse=False,
                                             origin='CENTER_MIDDLE',fontSize=font,strokeWidth=stroke,
                                             valueVisible=True,keyVisible=False,layerId=3)


def assign(options):
    # Prefer scarce unambiguous positions first. If a label cannot fit, try
    # relocating its neighbours transactionally, without dropping any label.
    selected = {}
    remaining = dict(options)
    while remaining:
        ref = min(remaining,key=lambda r:(sum(v[0][0]<=1e-6 for v in remaining[r]),len(remaining[r]),r))
        items = remaining.pop(ref)
        if not items:
            continue
        selected[ref] = items[0]
        for r,choices_left in remaining.items():
            remaining[r] = [v for v in choices_left if separation(items[0][1],v[1])>=.12]

    def relocate(ref,current,locked,depth):
        nonlocal budget
        for option in options[ref]:
            if option[0][0]>1e-6 or budget<=0:
                break
            budget -= 1
            conflicts = [q for q,v in current.items() if q!=ref and separation(v[1],option[1])<.12]
            if not conflicts:
                return current | {ref:option}
            if depth==0 or len(conflicts)>2 or locked.intersection(conflicts):
                continue
            trial = current | {ref:option}
            for q in conflicts:
                trial = relocate(q,trial,locked | {ref},depth-1)
                if trial is None:
                    break
            if trial is not None:
                return trial
        return None

    for ref in sorted(options,key=lambda r:(r in selected,len(options[r]),r)):
        if ref in selected and selected[ref][0][0]<=1e-6:
            continue
        budget = 3000
        repaired = relocate(ref,selected,set(),3)
        if repaired is not None:
            selected = repaired
    return selected


def label(rows,parts,poses,c,sides=None):
    sides = placement_sides(parts,c.get('sides') if sides is None else sides)
    through = {r for r in poses if is_through_hole(parts[r]['geometry'])}
    boxes = {r:envelope(parts[r]['geometry'],p,sides[r]) for r,p in poses.items()}
    from src.project.sch_emit import instances
    attrs = {}
    for header,body,children,fields in list(instances(rows)):
        ref = fields.get('Designator')
        if ref not in boxes:
            continue
        candidates = [v for h,v in children if v['key']=='Designator' and v.get('value')==ref]
        if not candidates:
            from src.project.geometry import uid
            attr = dict(parentId=header['id'],key='Designator',value=ref,fontFamily='default',
                        locked=False,mirror=False,reverse=False,zIndex=-1)
            rows.append((dict(type='ATTR',id=uid()),attr))
            candidates.append(attr)
        attrs[ref] = candidates[0]
    options = {}
    for r,v in attrs.items():
        g = parts[r]['geometry']
        owner = [transform(p['box'],*poses[r],sides[r]) for p in g['pads']] if g.get('pads') else None
        options[r] = sorted(choices(boxes[r],v,r,label_obstacles(boxes,sides,through,r),c,fonts=(32,28,24),owner=owner),key=lambda x:x[0])
    def quality(selection):
        return (-len(selection),sum(s[0]>1e-6 for s,_,_ in selection.values()),
                len({v['fontSize'] for _,_,v in selection.values()}),sum(s[1] for s,_,_ in selection.values()),
                sum(s[2] for s,_,_ in selection.values()),sum(s[3] for s,_,_ in selection.values()),
                -sum(v['fontSize'] for _,_,v in selection.values()))
    def select(options):
        variants = [assign({r:[v for v in items if v[2]['fontSize']==size] for r,items in options.items()})
                    for size in (32,28,24)]
        if not any(len(v)==len(options) and quality(v)[1]==0 for v in variants):
            variants.append(assign(options))
        return min(variants,key=quality)
    selected = {}
    for face in ('T','B'):
        selected.update(select({r:v for r,v in options.items() if sides[r]==face}))
    placed = {}
    ambiguous = []
    for ref,attr in attrs.items():
        layer = 4 if sides[ref]=='B' else 3
        if ref not in selected:
            attr.update(valueVisible=False,keyVisible=False,layerId=layer,mirror=False,reverse=False)
            continue
        score,rect,fields = selected[ref]
        if score[0]>1e-6:
            ambiguous.append(ref)
        attr.update(fields,layerId=layer)
        placed[ref] = rect
    return dict(fontsMil={r:v['fontSize'] for r,(_,_,v) in selected.items()},
                sides={r:('top','bottom','middle','left','right')[score[2]] for r,(score,_,_) in selected.items()},
                centeredCount=sum(score[1]==0 for score,_,_ in selected.values()),
                placed=len(placed),angles={r:attrs[r]['angle'] for r in placed},unresolved=sorted(boxes.keys()-placed.keys()),
                checkAssociation=ambiguous,estimatedBoxesMm=placed,
                envelopeConflicts=[[r,s] for r in sorted(boxes) for s in sorted(boxes)
                                   if r<s and (sides[r]==sides[s] or r in through or s in through) and separation(boxes[r],boxes[s])<0],
                unsupportedGraphics=sorted(r for r in boxes if parts[r]['geometry'].get('unknownSilk')))


def reserve_labels(parts,initial,c,legal,sides=None):
    """Find short translations of crowded passives with room for a 24 mil label."""
    poses = dict(initial)
    sides = placement_sides(parts,c.get('sides') if sides is None else sides)
    through = {r for r in poses if is_through_hole(parts[r]['geometry'])}
    boxes = {r:envelope(parts[r]['geometry'],p,sides[r]) for r,p in poses.items()}
    labels = {}
    attr = dict(fontSize=24)
    def free(r,box):
        for score,rect,_ in choices(box,attr,r,label_obstacles(boxes,sides,through,r),c):
            if score[0]<1e-6 and all(separation(rect,b)>=.12 for q,b in labels.items() if sides[q]==sides[r]):
                return rect
    for r in sorted(poses,key=lambda r:(r not in c['fixed'],-len(r),r)):
        rect = free(r,boxes[r])
        if rect:
            labels[r] = rect
    grid = c['grid']
    for r in sorted(poses.keys()-labels.keys()-c['fixed'].keys()):
        if parts[r]['pinCount']!=2 or parts[r].get('module')=='headers_connectors':
            continue
        x,y,a = poses[r]
        step = max(1,round(.3/grid))*grid
        offsets = sorted((i*i+j*j,i,j) for i in range(-8,9) for j in range(-8,9)
                         if 0<hypot(i,j)*step<=2.5)
        rotations = [v for v in c['rotations'] if (v-a)%180]
        trials = [(i,j,a) for _,i,j in offsets]
        trials.extend((i,j,angle) for angle in rotations[:1] for _,i,j in [(0,0,0),*offsets])
        for i,j,angle in trials:
            p = (round(x+i*step,7),round(y+j*step,7),angle)
            box = envelope(parts[r]['geometry'],p,sides[r])
            if any(q!=r and (sides[q]==sides[r] or r in through or q in through) and separation(box,b)<.1 for q,b in boxes.items()):
                continue
            if any(separation(box,b)<.1 for q,b in labels.items()
                   if sides[q]==sides[r] or r in through) or not legal(r,p,poses):
                continue
            rect = free(r,box)
            if rect:
                poses[r],boxes[r],labels[r] = p,box,rect
                break
    return poses


def assembly_map(path,parts,poses,c,report,sides=None):
    """Printable component key alongside the estimated front silkscreen."""
    import xml.etree.ElementTree as ET
    w,h = c['size']
    sides = placement_sides(parts,c.get('sides') if sides is None else sides)
    dual = any(sides[r]=='B' for r in poses)
    boxes = {r:transform(parts[r]['geometry']['box'],*p,sides[r]) for r,p in poses.items()}
    left = min(0,*(b[0] for b in boxes.values()))
    top = min(0,*(b[1] for b in boxes.values()))
    width = max(w,*(b[2] for b in boxes.values()))-left
    height = max(h,*(b[3] for b in boxes.values()))-top
    unit = max(width,height)/40
    page_height = (height+9*unit)*(2 if dual else 1)
    svg = ET.Element('svg',xmlns='http://www.w3.org/2000/svg',width='1500',
                     viewBox=f'0 0 {2*width+9*unit} {page_height}')
    svg.set('font-family','DejaVu Sans, sans-serif')
    def rect(group,box,color):
        x,y,right,bottom = box
        ET.SubElement(group,'rect',x=str(x),y=str(y),width=str(right-x),height=str(bottom-y),fill=color)
    def text(group,x,y,label,size,color,vertical=False):
        t = ET.SubElement(group,'text',transform=f'translate({x} {y}) rotate({-90 if vertical else 0})',
                          fill=color,style=f'font-size:{size}px;text-anchor:middle;dominant-baseline:central')
        t.text = label
    rect(svg,(0,0,2*width+9*unit,page_height),'#f2f5f6')
    titles = (('01 ASSEMBLY / TOP','02 SILK / TOP','03 ASSEMBLY / BOTTOM','04 SILK / BOTTOM')
              if dual else ('01   ASSEMBLY  /  TOP','02   SILK  /  ESTIMATE'))
    for index,title in enumerate(titles):
        row,i = divmod(index,2)
        face = 'B' if row else 'T'
        g = ET.SubElement(svg,'g',transform=f'translate({3*unit-left+i*(width+3*unit)} {5*unit-top+row*(height+9*unit)})')
        text(g,left+width/2,top-2.5*unit,title,min(1.1*unit,width/16),'#183c45')
        if c.get('profile'):
            d = ' '.join('M'+' L'.join(f'{x} {y}' for x,y in ring)+' Z' for ring in c['profile']['rings'])
            ET.SubElement(g,'path',d=d,fill='#0e4547',**{'fill-rule':'evenodd'})
        else:
            rect(g,(0,0,w,h),'#0e4547')
        if 'mechanical' in c:
            from src.project.mechanical import mechanical
            for hole in mechanical(c['mechanical'],c['size'])['holes']:
                x,y = hole['centerMm']
                for key,color in [('padDiameterMm','#eec682'),('diameterMm','#f2f5f6')]:
                    ET.SubElement(g,'circle',cx=str(x),cy=str(y),r=str(hole[key]/2),fill=color)
        for ref,b in boxes.items():
            if sides[ref]!=face and not is_through_hole(parts[ref]['geometry']):
                continue
            rect(g,b,'#9a502a' if not i and ref in report['unresolved'] else '#316868')
            if i:
                for pad in parts[ref]['geometry']['pads']:
                    rect(g,transform(pad['box'],*poses[ref],sides[ref]),'#eec682')
        for ref,(l,t,r,b) in (report['estimatedBoxesMm'] if i else boxes).items():
            if sides[ref]!=face:
                continue
            size = min(1.1*unit,.72*min(r-l,b-t),max(r-l,b-t)/(.85*len(ref)))
            vertical = report['angles'][ref]==90 if i else b-t>r-l
            text(g,(l+r)/2,(t+b)/2,ref,size,'white',vertical)
    text(svg,width+4.5*unit,page_height-2*unit,
         f'{w:g} × {h:g} mm    /    Orange = assembly key only    /    {report["placed"]} of {len(poses)} on silk',
         min(.85*unit,(2*width+8*unit)/48),'#183c45')
    with path.open('xb') as stream:
        ET.ElementTree(svg).write(stream,encoding='utf-8',xml_declaration=True)


def assembly_svg(path, parts, poses, c, silk, sides=None):
    assembly_map(path,parts,poses,c,silk,sides)
