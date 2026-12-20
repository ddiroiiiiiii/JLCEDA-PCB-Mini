"""Standalone index of the six generated example reports."""
from html import escape
from review import render


def index(cases):
    pairs = [
        ("01","限高收紧后还剩哪些候选？","器件 U1","限高 1.00 mm","限高 0.75 mm"),
        ("02","移动范围够不够？","器件 C1","搜索半径 3.00 mm","搜索半径 0.25 mm"),
        ("03","修正脚序能否消除全部问题？","接口 J1","原始对端脚表","修正对端脚表")]
    if len(cases) != 6:
        raise ValueError("需要六组对照输出")
    html = render([]).split("<header>")[0]
    html += """<style>
    .cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(330px,100%),1fr));gap:15px}
    .cols a{border:1px solid #c8d8df;border-radius:12px;text-decoration:none;padding:16px;display:block}
    .cols a:hover,.cols a:focus{background:#e5f5ef;border-color:#00796a}
    strong{font-size:21px;display:block;margin:5px 0 10px;color:#103950}
    h2{font-size:21px;margin-bottom:15px}summary{cursor:pointer}
    </style><header>JLCEDA-PCB-Mini　 /　公开模拟案例<h1>同一块板，改变一项条件</h1>
    选择下方任一结果，查看明细。每组只改变标题所示的输入。</header>"""
    for j,(num,title,ref,before,after) in enumerate(pairs):
        html += f'<section><h2>{num}　{title}</h2><div class="cols">'
        for k,label in enumerate([before,after]):
            name,sections = cases[2*j+k]
            rows = sections[0][3]
            if j == 0:
                accepted = [r[1] for r in rows if r[2] in ("改焊盘","同封装候选","调整接线")]
                msg = f"{len(accepted)} 个候选 · "+ "、".join(accepted)
            elif j == 1:
                opts = sections[1][3]
                msg = f"{len(opts)} 组位移 · " + (f"最近 {opts[0][3]:.3f} mm" if opts else "网格内无解")
            else:
                msg = f"{sum(r[-1]=='错配' for r in rows)} 处错配 · 段长差 {sections[2][3][0][2]} mm"
            html += (f'<a href="{escape(name)}.html">{ref}　{label}'
                     f'<strong>{escape(msg)}</strong>查看复核表 →</a>')
        html += "</div></section>"
    return html+"<section>#嘉立创EDA AI生态热身赛　·　模拟案例仅用于验证功能</section></html>"
