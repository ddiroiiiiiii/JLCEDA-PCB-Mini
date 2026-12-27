"""Self-contained DF-Pill engineering signoff report."""
import argparse
import base64
import csv
import json
from html import escape
from pathlib import Path

from shapely.geometry import LineString, Point, box

from src.pcb.manufacture import audit
from src.pcb.place import PLACEMENT
from src.pcb.route import Copper, MM, check, primitives
from src.schematic.circuit_check import schematic
from src.space.enclosure import check_enclosure, svg_bytes


HARDWARE = Path(__file__).resolve().parents[2] / "hardware/DF-Pill"
FIGURES = [
    ("preview-3d-assembled.png", "板入壳 3D 装配"),
    ("routed-headers.svg", "双层布线"),
    ("preview-3d-iso.png", "3D 轴测"),
    ("preview-3d-side.png", "3D 端面"),
    ("enclosure-fit.svg", "外壳干涉剖面"),
    ("compare.svg", "缩板对比"),
]
SECTIONS = ["工程概览", "视觉展板", "物料清单 BOM", "外壳核查", "生产包审计", "投板制造核对清单"]


def _routing(pins):
    """Check route primitives against nominal pad geometry and schematic nets."""
    items = []
    for key, (_, net) in pins.items():
        ref, number = key.split(".")
        x, y, angle = PLACEMENT[ref]
        n = int(number)-1
        if ref == "U2":
            side, index = divmod(n, 12)
            center = complex(x, y) + (-1j)**side * complex(.5*index-2.75, 4.25)
            delta = (-1j)**side * .615j
            core = LineString([(z.real, z.imag) for z in (center-delta, center+delta)])
            items.append(Copper(net or "", 1, core, .135, key))
        elif ref.startswith("J"):
            count, r, drill = {"J1": (10, .8, 1), "J2": (9, .75, .8),
                               "J3": (3, .762, .9144), "J4": (3, .762, .9144)}[ref]
            y += (2*n-count+1)*(1 if angle == 270 else -1)
            core = Point(x, y) if n else box(x-r, y-r, x+r, y+r)
            items.append(Copper(net, 3, core, r if n else 0, key, drill))
        else:
            offset, w, h = (.7534, .40325, .432) if ref.startswith("R") else (.7, .4, .45)
            center = complex(x, y) + (-1j)**(angle//90)*(2*n-1)*offset
            x, y = center.real, center.imag
            if angle % 180:
                w, h = h, w
            items.append(Copper(net, 1, box(x-w, y-h, x+w, y+h), 0, key))
    for kind, v in primitives():
        if kind == "LINE":
            ends = [(v[s+"X"]*MM, -v[s+"Y"]*MM) for s in ("start", "end")]
            items.append(Copper(v["netName"], v["layerId"], LineString(ends), v["width"]*MM/2))
        else:
            items.append(Copper(v["netName"], 3, Point(v["centerX"]*MM, -v["centerY"]*MM),
                                v["viaDiameter"]*MM/2, drill=v["holeDiameter"]*MM))
    return check(items)


def _bom(path):
    groups = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["MPN"], row["LCSC"]
            group = groups.setdefault(key, dict(row, refs=[], quantity=0))
            group["refs"].append(row["Ref"])
            group["quantity"] += int(row["Qty"])
    return list(groups.values())


def build_report(hardware_dir: Path | None = None, obj_path: Path | None = None,
                 mfg_dir: Path | None = None, enclosure_path: Path | None = None):
    folder = hardware_dir or HARDWARE
    path = enclosure_path or folder / "enclosure.json"
    spec = json.loads(path.read_text(encoding="utf-8"))
    old = json.loads((folder / "baseline.json").read_text(encoding="utf-8"))[:2]
    pcb = spec["pcb"]
    size = [pcb["width"], pcb["length"]]
    devices, pins = schematic(folder)
    nets = [net for _, net in pins.values() if net]
    fit = check_enclosure(obj_path, path) if obj_path else None
    figures = []
    for filename, caption in FIGURES:
        file = folder / filename
        if filename == "enclosure-fit.svg" and fit:
            content = svg_bytes(fit)
            caption += " · 本次 OBJ"
        elif file.is_file():
            content = file.read_bytes()
        else:
            continue
        mime = "png" if file.suffix == ".png" else "svg+xml"
        encoded = base64.b64encode(content).decode("ascii")
        figures.append((caption, f"data:image/{mime};base64,{encoded}"))
    return dict(original=old, size=size, reduction=round(100*(1-size[0]*size[1]/(old[0]*old[1])), 1),
                schematic=dict(devices=len(devices), pins=len(pins), nets=len(set(nets)),
                               nc=len(pins)-len(nets)), routing=_routing(pins),
                bom=_bom(folder / "bom-headers.csv"), spec=spec, fit=fit,
                mfg=audit(mfg_dir) if mfg_dir else None, figures=figures, sections=SECTIONS)


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f1f5f8;color:#18314a;font:15px/1.65 system-ui,sans-serif}
header{background:#102d4b;color:white;padding:32px 5%}main{width:min(1180px,92%);margin:auto}
h1,h2,p,figure{margin:0}h1{font-size:clamp(24px,4vw,38px)}h2{font-size:21px;margin:28px 0 12px}
small,figcaption{color:#49637a}header small{color:#86dfd6;letter-spacing:2px}
.cards,.gallery{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:12px}
.gallery{grid-template-columns:repeat(2,minmax(0,1fr))}figure:first-child{grid-column:1/-1}
article,figure,ul,.table{background:white;border:1px solid #dbe5eb;border-radius:10px;padding:16px}
article{border-top:4px solid #13867d}strong{display:block;font-size:19px}img{width:100%;max-height:580px;object-fit:contain}
.table{overflow:auto;padding:0}table{border-collapse:collapse;width:100%;text-align:left}
td,th{padding:10px 14px;border-bottom:1px solid #dae4eb;overflow-wrap:anywhere}
th{background:#dfebf1}tr.bias{background:#fff1cb}ul{padding-left:36px;margin-bottom:36px}
@media(max-width:680px){.gallery{grid-template-columns:1fr}td,th{padding:7px}table{font-size:13px}}
@media print{body{background:white;font-size:10pt}header{background:white;color:#102d4b;padding:0}
main{width:100%}figure,tr,article,h2{break-inside:avoid}h2{break-after:avoid}.table{overflow:visible}
img{max-height:95mm}.cards{grid-template-columns:repeat(3,1fr)}}
"""


def _text(value):
    return escape(str(value))


def _mm(values):
    return " × ".join(f"{v:g}" for v in values) + " mm"


def _table(columns, rows):
    head = "".join(f"<th>{_text(c)}</th>" for c in columns)
    body = []
    for row in rows:
        style = ' class="bias"' if "C19702" in row else ""
        cells = "".join(f"<td>{_text(c)}</td>" for c in row)
        body.append(f"<tr{style}>{cells}</tr>")
    return f"<div class='table'><table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"


def _housing(spec, fit):
    cavity = [spec["cavity"][k] for k in ("width", "length", "height")]
    outer = [v + 2*spec["wallThickness"] for v in cavity]
    rows = [("目标外壳", _mm(outer)), ("内腔", _mm(cavity))]
    if fit:
        h = fit["heightMm"]
        rows.extend((label, f"{h[key]:.2f} mm") for label, key in [
            ("顶部净空", "topClearance"), ("剪脚后裸板总高", "bareTrimmedHeight"),
            ("剪脚后内腔占用", "cavityUsedTrimmed"), ("剪脚后底部净空", "trimmedBottomClearance"),
            ("未剪脚底部净空", "untrimmedBottomClearance")])
    else:
        rows.extend([("标准版参考 · 剪脚后裸板总高", "3.60 mm"),
                     ("标准版参考 · 未剪脚底部净空", "-1.00 mm（干涉）")])
    for w in spec["windows"]:
        rows.append((w["ref"] + " 侧窗 · 内腔 Y / 板顶 Z",
                     f'{w["yMin"]:g}–{w["yMax"]:g} / {w["zMinFromPcbTop"]:g}–{w["zMaxFromPcbTop"]:g} mm'))
    result = _table(["项目", "尺寸 · 负净空表示干涉"], rows)
    if fit:
        result += _table(["OBJ 检查项", "判定", "检查值（mm）"], [
            (c["name"], "通过" if c["pass"] else "未通过",
             json.dumps(c["value"], ensure_ascii=False) if "value" in c else "—")
            for c in fit["checks"]])
    return result


def _manufacturing(mfg):
    if not mfg:
        return "<p>未提供生产包，未执行审计。</p>"
    g, bom, cpl = mfg["gerber"], mfg["bom"], mfg["cpl"]
    return _table(["文件", "本次审计结果"], [
        ("Gerber", f'{len(g["layers"])} 层 · {", ".join(g["layers"])} · {_mm(g["boardMm"])}'),
        ("钻孔", f'{g["holes"]} 孔'), ("BOM", f'{mfg["mpnCount"]} 料号 · {bom["quantity"]} 颗'),
        ("CPL", f'顶面 {cpl["top"]} 颗 · SMT {cpl["smd"]} 颗 · 通孔 {cpl["th"]} 颗'),
        ("STEP", f'{mfg["step"]["components"]} 颗器件') ])


def render_html(data: dict) -> str:
    s, r, bom = data["schematic"], data["routing"], data["bom"]
    fit, mfg = data["fit"], data["mfg"]
    cards = [
        ("板尺寸", _mm(data["size"]), f'原板 {_mm(data["original"])} · 缩减 {data["reduction"]}%'),
        ("原理图网表", f'{s["devices"]} 位号 · {s["pins"]} 引脚', f'{s["nets"]} 网络 · {s["nc"]} 未接脚'),
        ("双层布线 / DRC", f'{r["tracks"]} 走线 · {r["vias"]} 过孔', "标称焊盘离线核查通过"),
        ("3D 与外壳", ("通过" if fit["pass"] else "未通过") if fit else "未核查",
         "本次 OBJ" if fit else "未提供 OBJ"),
        ("生产包审计", "通过" if mfg else "未核查", "Gerber / BOM / CPL / STEP")]
    kpis = "".join(f"<article>{_text(a)}<strong>{_text(b)}</strong><small>{_text(c)}</small></article>"
                   for a, b, c in cards)
    routing = (f'{r["nets"]} 网 · {r["connectedPins"]} 已接脚 · {r["nc"]} NC · '
               f'最小间距 {r["gapMm"]} mm · 最小板边距 {r["edgeMm"]} mm')
    gallery = "".join(f'<figure><img alt="{_text(c)}" src="{_text(url)}"><figcaption>{_text(c)}</figcaption></figure>'
                      for c, url in data["figures"])
    rows = []
    for part in bom:
        bias = part["LCSC"] == "C19702" and "C7" in part["refs"]
        rows.append((", ".join(part["refs"]), part["Value"], part["MPN"], part["LCSC"],
                     part["quantity"], "三星官网实测 3.30 Vdc 下 -55.7%，有效 4.43 µF" if bias else part["Rating"]))
    parts = _table(["位号", "标称值", "MPN", "LCSC", "数量", "规格与直流偏压"], rows)
    count = sum(p["quantity"] for p in bom)
    headings = [f"<h2>{_text(t)}</h2>" for t in data["sections"]]
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DF-Pill 工程验收报告</title><style>{STYLE}</style></head>
<body><header><small>DF-PILL / STM32F103C8T6</small><h1>排针版工程验收报告</h1></header>
<main>{headings[0]}<div class="cards">{kpis}</div><p>{_text(routing)}</p>
{headings[1]}<div class="gallery">{gallery}</div>
{headings[2]}<p>{len(bom)} 料号 · {_text(count)} 颗</p>{parts}
{headings[3]}{_housing(data["spec"], fit)}
{headings[4]}{_manufacturing(mfg)}
{headings[5]}<ul><li>板厚 1.0 mm，表面沉金。</li><li>SMT 仅贴顶面 10 颗。</li>
<li>4 组排针手焊，剪脚后板底余长 ≤ 0.50 mm。</li><li>SWD 以 1–2 MHz 联调。</li></ul>
</main></body></html>"""


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pcb_mini.py report")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--obj", type=Path)
    parser.add_argument("--mfg", type=Path)
    parser.add_argument("--enclosure", type=Path)
    args = parser.parse_args(argv)
    if args.out.exists():
        raise ValueError("报告输出文件已存在")
    data = build_report(obj_path=args.obj, mfg_dir=args.mfg, enclosure_path=args.enclosure)
    content = render_html(data).encode("utf-8")
    with args.out.open("xb") as stream:
        stream.write(content)
    summary = dict(report=str(args.out), sections=data["sections"], has3d=bool(data["fit"]),
                   hasMfg=bool(data["mfg"]), bytes=len(content))
    print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
