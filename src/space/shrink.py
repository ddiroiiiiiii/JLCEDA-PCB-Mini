"""Compare horizontal board trims without moving any board object."""
from html import escape
from shapely import Polygon, LineString, Point, box
from src.space.pcb_space import MIL
from pcb_mini import number
from src.parts.selection import positive

TOL = 1e-6  # mm, tolerate round-off in exported coordinates


def geometry(raw, board, outline):
    items = []
    missing = []
    def add(kind, name, shape):
        inner = shape.intersection(outline)
        if not inner.is_empty and inner.area > 1e-10:
            items.append((kind,name,inner.bounds,shape))
    for p in board["parts"]:
        add("器件",p["ref"],box(*p["bounds"]))
    pads_complete = True
    for component in raw["components"]:
        if (not component.get("pads") or
                component.get("availability",{}).get("pads","available") != "available"):
            pads_complete = False
            continue
        for idx,pad in enumerate(component["pads"],1):
            if any(pad.get(key) is None for key in ("x","y","width","height")):
                pads_complete = False
                continue
            cx,cy = number(pad["x"])*MIL,number(pad["y"])*MIL
            dx,dy = positive(pad["width"])*MIL/2,positive(pad["height"])*MIL/2
            # Exported width and height already refer to board axes.
            label = f'{component["designator"]}.{pad.get("padNumber") or "#"+str(idx)}'
            add("焊盘",label,box(cx-dx,cy-dy,cx+dx,cy+dy))
    if not pads_complete:
        missing.append("焊盘")
    c = raw.get("copper",{})
    avail = c.get("availability",{})
    ok = raw.get("availability",{}).get("copper","available") == "available"
    if ok and avail.get("routing")=="available" and isinstance(c.get("lines"),list):
        for i, line in enumerate(c["lines"],1):
            coords = [(number(line[k+"X"])*MIL,number(line[k+"Y"])*MIL) for k in ("start","end")]
            shape = LineString(coords).buffer(positive(line["lineWidth"])*MIL/2,quad_segs=32)
            add("直段",f'{line.get("net") or "无网名"} · L{line["layer"]} #{i}',shape)
    else:
        missing.append("直段")
    if ok and avail.get("vias")=="available" and isinstance(c.get("vias"),list):
        for i,v in enumerate(c["vias"],1):
            disc = Point(number(v["x"])*MIL,number(v["y"])*MIL).buffer(positive(v["diameter"])*MIL/2,quad_segs=32)
            add("过孔",f'{v.get("net") or "无网名"} #{i}',disc)
    else:
        missing.append("过孔")
    return items,missing


def evaluate(raw,board,cfg):
    outline = Polygon(board["outline"])
    left,bottom,right,top = outline.bounds
    width = right-left
    target = positive(cfg["width_mm"])
    if target > width+TOL:
        raise ValueError(f"目标宽度超过原始宽度 {width:.6g} mm")
    target = min(target,width)
    items,missing = geometry(raw,board,outline)
    if not items:
        raise ValueError("轮廓内无有效对象，无法估算")
    low = min(it[2][0] for it in items)
    high = max(it[2][2] for it in items)
    before = {p["ref"]:p["outside"] for p in board["parts"] if p["outside"]>1e-9}
    copper = [item for item in items if item[0] != "器件"]
    extrema = None
    if copper:
        leftmost = min(copper,key=lambda i:i[2][0])
        rightmost = max(copper,key=lambda i:i[2][2])
        extrema = (leftmost[1],rightmost[1],rightmost[2][2]-leftmost[2][0])
    positions = [("居中",(left+right-target)/2),("固定左边",left),("固定右边",right-target)]
    # Both sides must keep the original in-board part of every object.
    lo,hi = max(left,high-target),min(right-target,low)
    if lo <= hi+TOL and all(not lo-TOL<=x<=hi+TOL for _,x in positions):
        positions.append(("自适应",(lo+hi)/2))
    interval = None
    rules = raw.get("rules") or {}
    measured = "copperToEdge" in (rules.get("measured") or []) and rules.get("copperToEdgeMil") is not None
    if "edge_mm" in cfg:
        edge,source = number(cfg["edge_mm"]),"配置值"
    elif measured:
        edge,source = number(rules["copperToEdgeMil"])*MIL,"快照实测统一铜到板边规则"
    else:
        edge,source = 0,"未取得实测规则，仅按零净距看切入"
    if edge < 0:
        raise ValueError("侧边预留不得为负")
    if extrema and not missing:
        start = max(left,rightmost[2][2]+edge-target)
        end = min(right-target,leftmost[2][0]-edge)
        if start<=end:
            interval = (start,end)
            if all(not start<=x<=end for _,x in positions):
                positions.append(("铜线与焊盘优先",(start+end)/2))
    # Distinguish loss of margin at a moved edge from existing shortfalls.
    if copper and not missing and edge > 0:
        safe_left = min(leftmost[2][0]-left,edge)
        safe_right = min(right-rightmost[2][2],edge)
        start = max(left,rightmost[2][2]+safe_right-target)
        end = min(right-target,leftmost[2][0]-safe_left)
        if start<=end and all(not start-TOL<=x<=end+TOL for _,x in positions):
            positions.append(("保留原有侧距",(start+end)/2))
    plans = []
    for name,x in positions:
        mask = box(x,bottom,x+target,top)
        new = outline.intersection(mask)
        valid = new.geom_type=="Polygon" and new.area>1e-9 and new.is_valid
        hits = []
        for kind,ref,bounds,shape in items:
            l,r = max(0,x-bounds[0]),max(0,bounds[2]-(x+target))
            if max(l,r)<=TOL:
                continue
            prior = kind=="器件" and ref in before
            lost = shape.intersection(outline).difference(mask).area
            hits.append([name,kind,ref,"外伸增加" if prior else "新增切入",
                         round(l,6),round(r,6),round(lost,7)])
        counts = [None if k in missing else sum(h[1]==k for h in hits) for k in ("器件","焊盘","直段","过孔")]
        status = ("轮廓断开或无效" if not valid else "需调整" if hits else
                  "资料不足" if missing else "已查对象未新增切入")
        margin = None if not extrema or missing else min(leftmost[2][0]-x,x+target-rightmost[2][2])
        if valid and not hits and margin is not None and margin < edge-TOL:
            status = "侧边预留不足"
        left_gap = None if margin is None else leftmost[2][0]-x
        right_gap = None if margin is None else x+target-rightmost[2][2]
        plans.append(dict(left_gap=left_gap,right_gap=right_gap,margin=margin,name=name,x=x,width=target,hits=hits,counts=counts,status=status,
                          area=new.area,valid=valid))
    return dict(source=source,base=(leftmost[2][0]-left,right-rightmost[2][2]) if copper and not missing else None,interval=interval,edge=edge,plans=plans,missing=missing,span=high-low,original=width,target=target,
                extrema=extrema,before=before,left=low,right=high,area=outline.area)


def sections(result):
    rows,issues = [],[]
    for p in result["plans"]:
        rows.append([p["name"],round(p["x"],5),round(p["x"]+p["width"],5),
                     round(p["area"],3),f'{100*(1-p["area"]/result["area"]):.2f}%',
                     *p["counts"],*[None if v is None else round(v,6) for v in (p["left_gap"],p["right_gap"])],p["status"]])
        issues.extend(p["hits"])
    prior = "、".join(result["before"]) or "无"
    note = (f'原宽 {result["original"]:.6g} → 目标 {result["target"]:.6g} mm。原有板外包围盒：{prior}。'
            '对原轮廓做竖直裁切，固定所有器件和走线，只统计原板内部被裁掉的部分。')
    note += f" 采用 {result['edge']:.5f} mm（{result['source']}）。"
    if result["base"]:
        left,right = result["base"]
        note += f" 原板左、右侧距分别为 {left:.6f}、{right:.6f} mm。"
        if min(left,right)<result["edge"]-TOL:
            note += " 原板投影已有预留不足，需核对原生 DRC 和几何精度。"
    if result["interval"]:
        start,end = result["interval"]
        note += f" 仅考虑焊盘框、直段和过孔，按两侧各留 {result['edge']:g} mm，左界可取 [{start:.6f}, {end:.6f}] mm（端点为近似值）。"
    elif result["extrema"] and not result["missing"]:
        note += f" 即使改变左右裁切分配，也无法给所查铜对象两侧各留 {result['edge']:g} mm。"
    else:
        note += " 铜对象采集不完整或为空，不能推算侧距区间。"
    note += " 侧距针对上述铜对象，负数表示被切入；结果不含覆铜、板内孔槽和工艺核验。"
    return [
        ("缩板对照",note,["方案","左界 mm","右界 mm","剩余 mm²","面积减少","器件","焊盘","直段","过孔","左侧距 mm","右侧距 mm","判断"],rows),
        ("新增切入明细","左右列是从原有板内部分切入的水平深度，直段和过孔按快照顺序编号。重叠面积不可直接相加。",
         ["方案","类别","位号或网络","变化","左侧 mm","右侧 mm","新增板外 mm²"],issues)]


def picture(board,result):
    def svg(plan,side):
        ext = [board["bounds"]]+[p["bounds"] for p in board["parts"]]
        l,b,r,t = [f(col) for f,col in zip((min,min,max,max),zip(*ext))]
        k = min(388/(r-l),305/(t-b))
        def x(v):
            return 210+(v-(l+r)/2)*k
        def y(v):
            return 162-(v-(b+t)/2)*k
        pts = " ".join(f"{x(a):.3f},{y(c):.3f}" for a,c in board["outline"])
        parts = [f'<polygon points="{pts}" fill="#e0eee9" stroke="#347868" stroke-width="1.4"/>']
        cut = {h[2] for h in plan["hits"] if h[1]=="器件"}
        for p in board["parts"]:
            if p["side"]!=side:
                continue
            ref=escape(p["ref"])
            a,c,u,v=p["bounds"]
            color = "#bc4423" if p["ref"] in cut else "#937235" if p["ref"] in result["before"] else "#256077"
            size=min(12,(u-a)*k/(len(ref)*.75+.2),(v-c)*k*.72)
            parts.append(f'<g><title>{ref}</title><rect x="{x(a)}" y="{y(v)}" width="{(u-a)*k}" height="{(v-c)*k}" fill="{color}" stroke="white" stroke-width=".6"/>'
                         f'<text x="{x((a+u)/2)}" y="{y((c+v)/2)}" text-anchor="middle" dominant-baseline="central" fill="white" font-size="{size}">{ref}</text></g>')
        for edge,start,end in [(plan["x"],l,plan["x"]),(plan["x"]+plan["width"],plan["x"]+plan["width"],r)]:
            parts.append(f'<rect x="{x(start)}" width="{(end-start)*k}" y="3" height="318" fill="#fc875b" opacity=".16"/>'
                         f'<path d="M{x(edge)} 3 V321" stroke="#be401c" stroke-width="1.5" stroke-dasharray="5 3"/>')
        return '<svg width="100%" viewBox="0 0 420 324">'+"".join(parts)+"</svg>"
    gap = result["span"]-result["target"]
    if gap>TOL:
        msg = f"固定现有对象时，目标还差 {gap:.4f} mm"
    else:
        msg = "已查对象的横向跨度满足目标，仍需核对轮廓与制造净距"
    boundary = ""
    if result["extrema"]:
        a,b,span = result["extrema"]
        boundary = (f"<p>已读取的焊盘外包框、直段和过孔横向跨度 <strong>{span:.4f} mm</strong>。"
                    f"两端对象为 {escape(a)} 和 {escape(b)}。未计板边净距。</p>")
    panels=[]
    for p in result["plans"]:
        faces="".join(f'<div>{"顶面" if side=="T" else "底面"}{svg(p,side)}</div>' for side in ("T","B"))
        margin_note = '' if p['margin'] is None else f'<p>左 {p["left_gap"]:.4f}　右 {p["right_gap"]:.4f} mm</p>'
        if p["margin"] is not None and p["margin"]<result["edge"]-TOL:
            margin_note += '<strong style="color:#a0391c">侧距不足</strong>'
        panels.append(f'<div style="background:#f5f8f8;padding:14px;border-radius:12px"><b>{p["name"]} · {p["status"]}</b>{margin_note}{faces}</div>')
    missing = "、".join(result["missing"]) or "无"
    return f'''<section><h2>缩板预估　{result["original"]:.6g} → {result["target"]:.6g} mm</h2>
<p><strong>{msg}</strong>。已查对象原板内投影跨度 {result["span"]:.5f} mm。未采集类别：{missing}。</p>
{boundary}<p>侧距预留 {result["edge"]:.5f} mm · {result["source"]}</p><p>红色为新增切入或外伸增加，金色为原有外伸。两面均从顶面看，虚线是裁切边界。图中仅画器件，铜线及过孔见表格。</p>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(275px,100%),1fr));gap:12px">{"".join(panels)}</div>
<p>只检查包围盒、焊盘轴向外包框、已采集直段和过孔的近似外形。未检查覆铜、圆弧、孔槽、其他方向净距、装配空间和重新布线。跨度是当前姿态下的几何下界，不能作为可制造板宽。</p></section>'''
