"""Draw the exact envelope geometry used by layout_review, in board coordinates."""
from html import escape
from shapely import box
from shapely.affinity import translate
from src.pcb.layout_review import zone


def diagrams(board, cfg, options):
    moving = set(cfg["move"])
    group = [p for p in board["parts"] if p["ref"] in moving]
    panels = []
    for side in ("T","B"):
        if not any(p["side"]==side for p in group) and not any(
                z.get("owner") in moving and z.get("side","*") in (side,"*")
                for z in cfg.get("zones", [])):
            continue
        objects = [(p["ref"],p["ref"],box(*p["bounds"]),False)
                   for p in board["parts"] if p["side"]==side]
        for z in cfg.get("zones", []):
            if z.get("side","*") in (side,"*"):
                shape,r = zone(z)
                objects.append((z["name"],z.get("owner"),shape.buffer(r) if r else shape,True))
        offsets = [("原位置",0,0)] + [(f"方案 {row[0]}",row[1],row[2]) for row in options]
        extents = [board["bounds"]]+[translate(g,dx,dy).bounds for _,owner,g,_ in objects
                                     for _,dx,dy in (offsets if owner in moving else offsets[:1])]
        x0,y0,x1,y1 = [fn(axis) for fn,axis in zip((min,min,max,max),zip(*extents))]
        scale = min(480/(x1-x0),380/(y1-y0))

        def xy(x,y):
            return 255+(x-(x1+x0)/2)*scale, 203-(y-(y1+y0)/2)*scale

        def poly(points):
            return " ".join("%.4f,%.4f"%xy(x,y) for x,y in points)

        for title,dx,dy in offsets:
            items = [f'<polygon points="{poly(board["outline"])}" fill="#e1f3ec" stroke="#14736a"/>']
            for name,owner,g,is_zone in sorted(objects,key=lambda o:o[1] in moving):
                active = owner in moving
                if active and (dx or dy):
                    items.append(f'<polygon points="{poly(g.exterior.coords)}" fill="none" stroke="#ac4625" stroke-dasharray="4 3"/>')
                    g = translate(g,dx,dy)
                color = "#8964ac" if is_zone else "#ce542b" if active else "#19566c"
                l,b,r,t = g.bounds
                x,y = xy((l+r)/2,(b+t)/2)
                size = min(13,(t-b)*scale*.6,(r-l)*scale/(len(name)+.4))
                label = escape(name)
                items.append(f'<g><title>{label}</title><polygon points="{poly(g.exterior.coords)}" '
                             f'fill="{color}" fill-opacity=".83" stroke="white" stroke-width=".6"/>'
                             f'<text x="{x}" y="{y}" fill="white" text-anchor="middle" '
                             f'dominant-baseline="central" font-size="{size}">{label}</text></g>')
            face = "顶层" if side=="T" else "底层"
            panels.append(f'<div><b>{face} · {title}　Δ ({dx:g}, {dy:g}) mm</b>'
                          f'<svg viewBox="0 0 510 406" width="100%" aria-label="{title}">{"".join(items)}</svg></div>')
    return ('<section><h2>平移前后对照</h2><p>同面同尺度，均从顶面看。橙色为移动组，虚线为原位置，紫色为预留区。'
            '无可行方案时仅显示原位置。</p><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:15px">'
            + "".join(panels)+"</div></section>")
