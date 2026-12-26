"""Bounded multi-part search for a specified board trim. Never writes EDA data."""
from collections import defaultdict
from math import hypot
from shapely import Polygon, box, union_all
from shapely.affinity import translate
from pcb_mini import number
from src.space.pcb_space import MIL
from src.pcb.layout_review import zone
from src.parts.selection import positive
from src.space.shrink import TOL, evaluate


def impact(raw, moves):
    nets = defaultdict(list)
    active = set()
    unknown = []
    for c in raw["components"]:
        ref = c["designator"]
        dx,dy = moves.get(ref,(0,0))
        for p in c.get("pads",[]):
            net = p.get("net")
            if not net or p.get("netAmbiguous"):
                if dx or dy:
                    unknown.append(f'{ref}.{p.get("padNumber","?")}')
                continue
            if dx or dy:
                active.add(net)
            x,y = number(p["x"])*MIL,number(p["y"])*MIL
            nets[net].append((x,y,x+dx,y+dy))
    rows = []
    for name in sorted(active):
        pts = nets[name]
        if len(pts)<2:
            rows.append([name,len(pts),None,None,None])
            continue
        spans = [max(a)-min(a) for a in zip(*pts)]
        old,new = sum(spans[:2]),sum(spans[2:])
        rows.append([name,len(pts),round(old,4),round(new,4),round(new-old,4)])
    return rows,unknown


def solve(raw,board,cfg):
    sc = cfg["shrink"]
    spec = cfg["optimize"]
    result = evaluate(raw,board,sc)
    trim = next((p for p in result["plans"] if p["name"]==spec["plan"]),None)
    if not trim or not trim["valid"]:
        raise ValueError("裁切方案不存在或轮廓断开")
    x = trim["x"]
    end = x+trim["width"]
    original = Polygon(board["outline"])
    l,b,r,t = original.bounds
    target = original.intersection(box(x,b,end,t))
    step = positive(spec["step_mm"])
    radius = positive(spec["radius_mm"])
    gap = number(spec["gap_mm"])
    if gap<0 or radius/step>40:
        raise ValueError("器件净距不得为负，每方向最多 40 步")
    expanded = target.buffer(TOL)
    parts = {p["ref"]:p for p in board["parts"]}
    rawparts = {c["designator"]:c for c in raw["components"]}
    allowed = spec["movable"]
    if not isinstance(allowed,list) or len(set(allowed))!=len(allowed) or len(allowed)>12:
        raise ValueError("移动白名单需为不重复的位号列表，最多 12 件")
    movable = set(allowed)
    follow = spec.get("follow",{})
    if not movable<=parts.keys() or not follow.keys()<=movable:
        raise ValueError("白名单或随板边移动的器件不存在")
    if any(rawparts[k].get("locked") for k in movable):
        raise ValueError("白名单包含锁定器件")
    if any(side not in ("left","right") for side in follow.values()):
        raise ValueError("随动边只能是 left 或 right")
    obstacles = []
    for z in spec.get("zones",[]):
        if "owner" in z or z.get("side","*") not in ("*","T","B"):
            raise ValueError("缩板搜索当前仅支持固定禁区")
        geom,rad = zone(z)
        obstacles.append((z.get("side","*"),geom,rad))
    shapes = {ref:box(*p["bounds"]) for ref,p in parts.items()}
    pads = defaultdict(list)
    for ref,c in rawparts.items():
        if c.get("availability",{}).get("pads","available")!="available" or not c.get("pads"):
            if ref in movable:
                raise ValueError(f"{ref} 缺少可用焊盘，不能移动")
            continue
        for p in c["pads"]:
            if not all(p.get(key) is not None for key in ("x","y","width","height")):
                if ref in movable:
                    raise ValueError(f"{ref} 焊盘尺寸不全")
                continue
            cx,cy = number(p["x"])*MIL,number(p["y"])*MIL
            w,h = positive(p["width"])*MIL/2,positive(p["height"])*MIL/2
            pads[ref].append(box(cx-w,cy-h,cx+w,cy+h))
    # Include pad projection in the collision envelope even if the supplied bbox is small.
    env = {ref:union_all([shape,*pads[ref]]).envelope for ref,shape in shapes.items()}
    def clash(a,b,extra=0):
        d = a.distance(b)
        return d+TOL<gap+extra or (d<=TOL and a.intersection(b).area>1e-10)

    def face(ref):
        return parts[ref]["side"]

    fixed = set(parts)-movable
    n = int(radius/step+TOL)
    grid = sorted(((i*step,j*step) for i in range(-n,n+1) for j in range(-n,n+1)
                   if hypot(i,j)*step<=radius+TOL),key=lambda d:(hypot(*d),abs(d[1]),d))
    choices = {}
    edge = result["edge"]
    for ref in sorted(movable):
        side = follow.get(ref)
        if side:
            shift = x-l if side=="left" else end-r
            if not (env[ref].bounds[0]<=l+TOL if side=="left" else env[ref].bounds[2]>=r-TOL):
                raise ValueError(f"{ref} 原包络未触及指定边")
            candidates = [(shift,0)] if abs(shift)<=radius+TOL else []
        else:
            candidates = grid
        others = [env[k] for k in sorted(fixed) if face(ref)==face(k)]
        blocks = [(shape,rad) for layer,shape,rad in obstacles if layer in ("*",face(ref))]
        choices[ref] = []
        for dx,dy in candidates:
            moved = translate(env[ref],dx,dy)
            if side:
                # Only the explicitly chosen edge may retain an existing overhang.
                if not expanded.covers(moved.intersection(box(x,moved.bounds[1],end,moved.bounds[3]))):
                    continue
                if ((side=="right" and moved.bounds[0]<x-TOL)
                        or (side=="left" and moved.bounds[2]>end+TOL)):
                    continue
            elif not expanded.covers(moved):
                continue
            if any(not target.covers(q) or q.distance(target.boundary)+TOL<edge
                   for q in (translate(g,dx,dy) for g in pads[ref])):
                continue
            if any(clash(moved,g) for g in others) or any(clash(moved,g,a) for g,a in blocks):
                continue
            choices[ref].append((dx,dy,moved))
            if len(choices[ref])>=48:
                break

    order = sorted(movable,key=lambda q:(len(choices[q]),q))
    best = None
    visited = 0
    def search(i,placed,cost):
        nonlocal best,visited
        if visited>=20000 or (best and cost>=best[0]-1e-10):
            return
        visited+=1
        if i==len(order):
            best = cost,dict(placed)
            return
        ref = order[i]
        for dx,dy,g in choices[ref]:
            newcost=cost+hypot(dx,dy)
            if visited>=20000 or (best and newcost>=best[0]-1e-10):
                break
            if any(face(ref)==face(k) and clash(g,h) for k,(_,_,h) in placed.items()):
                continue
            placed[ref]=(dx,dy,g)
            search(i+1,placed,newcost)
            del placed[ref]
    search(0,{},0)
    moves = {} if not best else {k:(dx,dy) for k,(dx,dy,_) in best[1].items() if hypot(dx,dy)>TOL}
    def stats(shifts):
        geom = {k:translate(g,*shifts[k]) if k in shifts else g for k,g in env.items()}
        conflicts = []
        for i,k in enumerate(geom):
            for other in list(geom)[:i]:
                if face(k)==face(other) and clash(geom[k],geom[other]):
                    conflicts.append(f"{k} / {other}")
        for k,g in geom.items():
            for layer,shape,rad in obstacles:
                if layer in ("*",face(k)) and clash(g,shape,rad):
                    conflicts.append(f"{k} / 禁区")
        cuts = [k for k,g in geom.items() if g.difference(target).area-env[k].difference(original).area>1e-7]
        hits = sum(translate(p,*shifts.get(k,(0,0))).difference(target).area-p.difference(original).area>1e-7
                   for k in pads for p in pads[k])
        coverage = [union_all([g for k,g in geom.items() if face(k)==side]).intersection(target).area/target.area
                    for side in ("T","B")]
        return [len(cuts),None if "焊盘" in result["missing"] else hits,len(conflicts),*[f"{v:.2%}" for v in coverage]],cuts,conflicts

    before = stats({})
    after = stats(moves) if best else None
    rows = [["原位置",*before[0]]]
    if after:
        rows.append(["候选位置",*after[0]])
    details = [[ref,face(ref),round(dx,6),round(dy,6),round(parts[ref]["x"]+dx,6),
                round(parts[ref]["y"]+dy,6)] for ref,(dx,dy) in sorted(moves.items())]
    label = "未找到可行组合" if not best else ("得到局部平移候选" if moves else "白名单器件无需移动")
    if not movable:
        label = "全部固定，仅作为裁切基线"
        rows = rows[:1]
    elif after and after[1]:
        label = "固定器件仍有外伸，局部候选未解决全部切入"
    blocked = [k for k in order if not choices[k]]
    desc = (f'{trim["name"]} · 目标 {trim["width"]:g} mm · {label}。板内覆盖率按同面包络并集计算。'
            f'移动半径 {radius:g} mm，步长 {step:g} mm，包络净距 {gap:g} mm，移动件焊盘预留 {edge:.5f} mm。')
    if blocked:
        desc += " 无独立可行位置："+"、".join(blocked)+"。"
    if result["base"] and min(result["base"])+TOL < edge:
        desc += " 原板铜对象的侧距已有预留不足，移动结果不代表整板净距通过。"
    if result["missing"]:
        desc += " 缺少数据："+"、".join(result["missing"])+"。"
    if after:
        desc += " 仍增加外伸：" + ("、".join(after[1]) or "无") + "。仍有包络冲突：" + ("、".join(after[2]) or "无")+"。"
    nets,unknown = impact(raw,moves)
    wires = f'原位裁切影响直段 {trim["counts"][2] if trim["counts"][2] is not None else "未知"}、过孔 {trim["counts"][3] if trim["counts"][3] is not None else "未知"}。未移动铜线，涉及的网络需重新布线与 DRC。'
    if unknown:
        wires += " 未明确网络的移动焊盘："+"、".join(unknown)+"。"
    sections = [
        ("自动布局对比",desc,["目标板框","新增外伸件","新增切入焊盘","包络冲突","顶面覆盖","底面覆盖"],rows),
        ("平移清单","单位 mm。未列入移动白名单的器件全部固定。随动接口保持原外伸量；其装配和开盖空间仍需验证。",
         ["位号","面","ΔX","ΔY","新 X","新 Y"],details),
        ("移动影响的网络",wires+" 按焊盘中心的最小轴向矩形半周长估算跨度，不等于实际线长。",
         ["网络","焊盘数","原跨度 mm","新跨度 mm","变化 mm"],nets)]
    return sections


def comparison(board, cfg, moves, left):
    """Compare positions using one scale, with the proposed cuts dashed."""
    from html import escape
    data = {r[0]:(r[2],r[3]) for r in moves}
    x0,y0,x1,y1 = board["bounds"]
    width = min(positive(cfg["shrink"]["width_mm"]),x1-x0)
    extents = [board["bounds"]]
    for p in board["parts"]:
        l,b,r,t = p["bounds"]
        dx,dy = data.get(p["ref"],(0,0))
        extents.extend([(l,b,r,t),(l+dx,b+dy,r+dx,t+dy)])
    l,b,r,t = [f(axis) for f,axis in zip((min,min,max,max),zip(*extents))]
    scale = min(482/(r-l),355/(t-b))
    def x(a):
        return 260+(a-(l+r)/2)*scale
    def y(a):
        return 198-(a-(b+t)/2)*scale
    points = " ".join(f"{x(a):.3f},{y(c):.3f}" for a,c in board["outline"])
    panels=[]
    for side,face in (("T","顶面"),("B","底面")):
        if not any(p["ref"] in data and p["side"]==side for p in board["parts"]):
            continue
        for after in (False,True):
            items=[f'<polygon points="{points}" stroke="#41766d" fill="#e1f1eb"/>']
            for p in sorted(board["parts"],key=lambda p:p["ref"] in data):
                if p["side"]!=side:
                    continue
                key=p["ref"]
                a,c,u,v=p["bounds"]
                dx,dy=data.get(key,(0,0)) if after else (0,0)
                w,h=(u-a)*scale,(v-c)*scale
                color = ("#007763" if after else "#c2522a") if key in data else "#486276"
                if key in data and after:
                    items.append(f'<rect x="{x(a)}" y="{y(v)}" width="{w}" height="{h}" stroke="#ba4121" fill="none" stroke-dasharray="4 2"/>')
                size=min(13,h*.62,w/(len(key)*.75+.2))
                items.append(f'<g><title>{escape(key)}　Δ ({dx:g}, {dy:g}) mm</title>'
                             f'<rect x="{x(a+dx)}" y="{y(v+dy)}" width="{w}" height="{h}" rx="1.5" fill="{color}" fill-opacity=".88" stroke="white"/>'
                             f'<text x="{x((a+u)/2+dx)}" y="{y((c+v)/2+dy)}" text-anchor="middle" dominant-baseline="central" fill="white" font-size="{size}">{escape(key)}</text></g>')
            for q in (left,left+width):
                items.append(f'<path d="M{x(q)} 8 V388" stroke="#b64328" stroke-width="1.5" stroke-dasharray="5 3"/>')
            label="候选位置" if after else "原位置"
            panels.append(f'<div><b>{face} · {label}</b><svg width="100%" viewBox="0 0 520 395">{"".join(items)}</svg></div>')
    if not panels:
        return ""
    return ('<section><h2>器件位置变化</h2><p>橙色为移动前，绿色为移动后，红色虚框保留原位。竖虚线标出目标板边。底面从顶面看，未镜像。图中省略铜线与焊盘。</p>'
            '<div style="display:grid;grid-template-columns:repeat(2,minmax(310px,1fr));gap:14px">'
            +"".join(panels)+"</div></section>")
