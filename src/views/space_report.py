"""Offline, self-contained HTML report. Only generated indices enter selectors."""
from html import escape

from src.space.pcb_space import EPS


def flagged(p):
    return bool(p["outside"] > EPS or p["overlaps"])


def panel(data, side):
    parts = data["parts"]
    x0, y0, x1, y1 = data["bounds"]
    for p in parts:
        l, b, r, t = p["bounds"]
        x0, y0, x1, y1 = min(x0,l), min(y0,b), max(x1,r), max(y1,t)
    scale = min(380/(x1-x0), 390/(y1-y0))

    def xy(x, y):
        return 210+(x-(x0+x1)/2)*scale, 214-(y-(y0+y1)/2)*scale

    points = " ".join("%.4f,%.4f" % xy(x,y) for x,y in data["outline"])
    items = []
    for i, p in enumerate(parts):
        if p["side"] != side:
            continue
        l,b,r,t = p["bounds"]
        x,y = xy(l,t)
        w,h = (r-l)*scale,(t-b)*scale
        label = escape(p["ref"])
        size = min(11,h*.68,w/(.75*len(label)))
        color = "warn" if flagged(p) else "ok"
        items.append(f'''<a href="#p{i}" class="{color}"><title>{label} · {escape(p["footprint"])}</title>
        <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="1"/>
        <text x="{x+w/2}" y="{y+h/2}" font-size="{size}">{label}</text></a>''')
    name = "顶层" if side == "T" else "底层"
    return f'''<section><h2>{name} · {len(items)} 件 <b>{data["coverage"][side]:.1%} 覆盖</b></h2>
    <svg viewBox="0 0 420 428" role="img" aria-label="{name}器件分布">
    <polygon points="{points}" fill="#e0efeb" stroke="#22796f" stroke-width="1.6"/>
    {"".join(items)}</svg></section>'''


def render(data):
    x0,y0,x1,y1 = data["bounds"]
    rows = []
    for i, p in sorted(enumerate(data["parts"]), key=lambda item: not flagged(item[1])):
        notes = [f'与 {escape(k)} 重叠 {v:.4g}' for k,v in p["overlaps"].items()]
        if p["outside"] > EPS:
            notes.append(f'板外 {p["outside"]:.4g}')
        rows.append(f'''<tr id="p{i}" class="{"warn" if notes else "ok"}">
        <td><a href="#maps">{escape(p["ref"])}</a></td><td>{p["side"]}</td>
        <td>{escape(p["footprint"])}<br><small>{escape(p["device"])}</small></td>
        <td>{p["x"]:.3f}, {p["y"]:.3f}</td><td>{p["angle"]:g}°</td>
        <td>{p["area"]:.3f}</td><td>{"<br>".join(notes) or "—"}</td></tr>''')
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>空间复核 · JLCEDA-PCB-Mini</title>
<style>
body{{max-width:1060px;margin:auto;padding:3vw;background:#f2f5f6;color:#142e40;font:15px/1.6 "Segoe UI","Microsoft YaHei",sans-serif}}
header,section,article{{border-radius:16px;background:white;padding:20px}}
header{{background:#102f42;color:white}}header small{{color:#79e3ca;letter-spacing:1px}}
h1{{font-size:clamp(21px,3vw,32px);margin:10px 0}}h2{{font-size:18px;margin:0}}b{{float:right;color:#10695c}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr));gap:16px;margin:16px 0}}
svg{{width:100%;display:block}}rect{{fill:#236b71;stroke:#fff;stroke-width:.7}}
.warn rect{{fill:#ba4b22;stroke:#782d13;fill-opacity:.86}}a:hover rect{{fill:#17265b}}
text{{text-anchor:middle;dominant-baseline:central;fill:white;font-weight:600}}
article{{overflow:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap;text-align:left;font-size:14px}}
th,td{{padding:8px;border-bottom:1px solid #dce7eb}}a{{color:#16635c;font-weight:700}}
.warn td:last-child{{color:#a33711;font-weight:600}}tr:target{{background:#ffebbe}}
small,p{{color:#536976}}input:checked~table tr.ok{{display:none}}label{{cursor:pointer}}
@media print{{main{{grid-template-columns:1fr 1fr}}article{{overflow:visible}}table{{font-size:9px}}td,th{{padding:3px;white-space:normal}}tr{{break-inside:avoid}}}}
</style><header><small>JLCEDA-PCB-Mini　 /　空间复核　·　{escape(data["captured"])}</small>
<h1>{len(rows)} 个器件　·　{data["outside"]} 件伸出板边　·　{data["pairs"]} 对同面重叠</h1>
外接尺寸 {x1-x0:.3f} × {y1-y0:.3f} mm　 /　轮廓面积 {data["area"]:.3f} mm²</header>
<p>两面均从顶面俯视，底面未镜像。橙色表示包围盒需复核，点击器件可跳到明细。覆盖率按板内包围盒并集计算。</p>
<main id="maps">{panel(data,"T")}{panel(data,"B")}</main>
<article><input type="checkbox" id="filter"><label for="filter"> 只看需要复核的器件</label>
<p>坐标为原始锚点（mm），面积单位 mm²。T 顶层，B 底层。点击位号返回图示。</p>
<table><thead><tr><th>位号</th><th>面</th><th>封装 / 型号</th><th>X, Y</th><th>角度</th><th>包围盒</th><th>复核面积</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></article>
<p>检查仅覆盖单一外轮廓和同面二维包围盒。接口可能按设计外伸，包围盒可能包含非实体图形。未检查孔槽、实际器件高度、铜层或装配净空，不能据此判定可制造性。</p></html>'''
