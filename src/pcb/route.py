"""Fixed DF-Pill header routing. Coordinates in mm, viewed from above."""
import argparse
import json
import shutil
from subprocess import TimeoutExpired
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from shapely.geometry import LineString, Point, box

from src.pcb.place import (Editor, PLACEMENT, audit, compact, documents, mil,
                           objects, uid, validate_pins)

MM = .0254
POWER = "+3V3"
GROUND = "GND"


@dataclass(frozen=True)
class Copper:
    net: str
    layer: int  # 3 is the mask for both sides
    core: object
    radius: float
    pin: str = ""
    drill: float = 0

    @property
    def via(self):
        return self.drill and not self.pin


def pad_shape(ref, p, net):
    x, y, angle = PLACEMENT[ref]
    pos = complex(x, y) + (-1j)**(angle//90) * MM * complex(
        p["centerX"] + p["padOffsetX"], -p["centerY"] - p["padOffsetY"])
    x, y = pos.real, pos.imag
    pad = p["defaultPad"]
    w, h = pad["width"]*MM/2, pad["height"]*MM/2
    if angle % 180:
        w, h = h, w
    hole = p["hole"] or {}
    drill = hole.get("width", 0)*MM
    expected = {"J1": 1, "J2": .8, "J3": .91, "J4": .91}.get(ref, 0)
    if (abs(drill-expected) > .005 or p["layerId"] != (12 if expected else 1)
            or p["padAngle"] or p["specialPad"] or pad.get("radius")
            or (expected and (not p["plated"] or hole["height"] != hole["width"]))):
        raise ValueError("封装孔或焊盘变化 " + ref)
    if pad["padType"] == "RECT":
        core, radius = box(x-w, y-h, x+w, y+h), 0
    elif pad["padType"] in ("OVAL", "ELLIPSE"):
        radius = min(w, h)
        dx, dy = w-radius, h-radius
        core = Point(x, y) if w == h else LineString([(x-dx, y-dy), (x+dx, y+dy)])
    else:
        raise ValueError("未知焊盘 " + ref)
    return Copper(net, 3 if drill else 1, core, radius, ref+"."+p["num"], drill)


def read_board(path):
    docs = documents(path)
    board, = [d for d in docs.values() if d[0][1]["docType"] == "PCB"]
    attrs = objects(board)
    links = {tuple(json.loads(k["id"])[1:]): p["padNet"] for k, p in board
             if k["type"] == "PAD_NET" and p}
    if len(links) != 91:
        raise ValueError("焊盘网络数变化")
    items, pins, libraries = [], {}, {}
    boundary, = [v for k, v in board if k["type"] == "POLY" and v]
    stack = {json.loads(k["id"])[1]: v["thickness"] for k, v in board
             if k["type"] == "LAYER_PHYS" and v}
    if (boundary["layerId"] != 11 or boundary["polyType"] != "BOARD_OUTLINE"
            or boundary["path"] != ["R", 0, 0, mil(25), mil(40), 0, 0]
            or stack.keys() != {1, 2, 3, 4, 5, 6, 7, 8, 361}
            or abs(sum(stack.values())*MM-1) > .00001):
        raise ValueError("板框、层叠或板厚变化")
    for k, v in board:
        if not v:
            continue
        kind = k["type"]
        if kind == "COMPONENT":
            ident = k["id"]
            props = attrs[ident]
            ref = props["Designator"]
            x, y, angle = PLACEMENT[ref]
            if (ref in pins or v["layerId"] != 1 or v["angle"] % 360 != angle
                    or abs(v["x"]-mil(x)) > .001 or abs(v["y"]+mil(y)) > .001):
                raise ValueError("布局变化 " + ref)
            fp = props["Footprint"]
            pads = [(h["id"], p) for h, p in docs[fp] if h["type"] == "PAD" and p]
            model = v["attrs"]["3D Model"]
            if not model or not fp:
                raise ValueError("缺失模型或封装 " + ref)
            libraries[ref] = (fp, props["Device"], model, v["attrs"]["3D Model Transform"], pads)
            pins[ref] = {}
            for key, pad in pads:
                net = links.pop((ident, pad["num"], key))
                pins[ref][pad["num"]] = net
                items.append(pad_shape(ref, pad, net))
        elif kind == "LINE":
            ends = [(v[s+"X"]*MM, -v[s+"Y"]*MM) for s in ("start", "end")]
            if v["layerId"] not in (1, 2) or ends[0] == ends[1]:
                raise ValueError("无效走线")
            items.append(Copper(v["netName"], v["layerId"], LineString(ends), v["width"]*MM/2))
        elif kind == "VIA":
            if v["viaType"] != "NORMAL":
                raise ValueError("仅支持通孔")
            items.append(Copper(v["netName"], 3, Point(v["centerX"]*MM, -v["centerY"]*MM),
                                v["viaDiameter"]*MM/2, drill=v["holeDiameter"]*MM))
        elif kind in ("FILL", "POUR", "PAD", "ARC", "COPPER", "REGION"):
            raise ValueError("存在额外铜对象 " + kind)
    validate_pins(pins)
    return board, items, pins, libraries


def check(items):
    """Exact capsule/rectangle clearances without tessellating circles."""
    nets = {i.net for i in items if i.pin and i.net}
    labels = list(range(len(items)))
    gap = edge = float("inf")
    for i in items:
        a, b, c, d = i.core.bounds
        edge = min(edge, min(a, b, 25-c, 40-d)-i.radius)
        if i.pin:
            continue
        if i.net not in nets:
            raise ValueError("无效铜网络")
        if i.via:
            if abs(i.drill-.30) > 1e-6 or abs(i.radius-.30) > 1e-6:
                raise ValueError("过孔尺寸变化")
        elif 2*i.radius < (.4 if i.net == POWER else .2)-1e-6:
            raise ValueError("线宽不足 " + i.net)
    if edge < .5-1e-6:
        raise ValueError("板边距不足")
    for a, b in combinations(range(len(items)), 2):
        u, v = items[a], items[b]
        if not u.layer & v.layer:
            continue
        distance = u.core.distance(v.core)-u.radius-v.radius
        if not u.net or u.net != v.net:
            gap = min(gap, distance)
            if distance < .2-1e-6:
                raise ValueError(("间距不足", u, v, distance))
        elif distance <= 0:
            if (u.via and (v.pin or v.via)) or (v.via and u.pin):
                raise ValueError(("过孔重叠", u, v))
            old, new = labels[b], labels[a]
            labels = [new if x == old else x for x in labels]
    for net in nets:
        if len({g for g, i in zip(labels, items) if i.net == net}) != 1:
            raise ValueError("断网 " + net)
    tracks = [i for i in items if not i.pin and not i.via]
    return dict(nets=len(nets), connectedPins=sum(bool(i.pin and i.net) for i in items),
                nc=sum(bool(i.pin and not i.net) for i in items),
                gapMm=round(gap, 6), edgeMm=round(edge, 6),
                widthsMm=sorted({round(2*i.radius, 5) for i in tracks}),
                vias=sum(bool(i.via) for i in items), tracks=len(tracks), pour=False)


def verify(path):
    return check(read_board(path)[1])


# Net, layer (0 = through via), centreline vertices. Keep the .40 mm
# U2.9 connection on the rounded end to clear its two 0.5 mm pitch neighbours.
ROUTES = [
    (POWER, 1, [(3, 22), (4.4, 22), (6, 23.6), (7.25, 23.6), (8.05, 22.8), (9.7, 22.8), (9.7, 24.25), (8.95, 25), (8.95, 26.1), (10.65, 27.8), (12.9, 27.8), (12.9, 29.5)]),
    (POWER, 1, [(9.7, 22.8), (10.25, 22.25), (10.25, 19.45), (10.25, 19.15),
                (9.7, 18.6), (9.7, 14.9), (10.6, 14), (10.6, 11.6), (3, 4)]),
    (POWER, 1, [(10.25, 19.45), (11.5, 18.2), (14.3, 18.2), (15.3, 17.2), (17.58, 17.2), (18.15, 17.77), (18.15, 18.2), (18.6, 18.2), (21.6, 18.2), (21.8, 18)]),
    (POWER, 1, [(13.75, 25.13), (13.75, 25.35), (14.5, 26.1)]),
    (POWER, 1, [(14.5, 26.1), (14.35, 26.1), (12.9, 27.55), (12.9, 27.8)]),
    (GROUND, 1, [(13.25, 24.25), (13.25, 22.75)]),
    (GROUND, 0, [(13.25, 22.75)]),
    (GROUND, 1, [(11, 26.1), (10.05, 26.1)]),
    (GROUND, 0, [(10.05, 26.1)]),
    (GROUND, 1, [(15.9, 26.1), (15.9, 27.1), (15.2, 27.8), (14.3, 27.8), (14.3, 29.5)]),
    (GROUND, 0, [(15.9, 27.1)]),
    # Bridge over the three bottom ADC traces to the local analog return.
    (GROUND, 1, [(14.3, 29.5), (14.3, 29.8), (13.6, 30.5), (10.9, 30.5), (8.6, 28.2)]),
    (GROUND, 0, [(8.6, 28.2)]),
    (GROUND, 2, [(8.6, 28.2), (8.6, 27.55), (10.05, 26.1)]),
    (GROUND, 1, [(8.25, 22.2), (6.4, 22.2)]),
    (GROUND, 1, [(6.4, 22.2), (5.2, 21), (4, 21), (3, 20)]),
    (GROUND, 1, [(6.4, 18.05), (5.3, 18.05)]),
    (GROUND, 1, [(18.6, 22.05), (18.6, 23.55)]),
    (GROUND, 0, [(18.6, 23.55)]),
    (GROUND, 1, [(16.75, 17.75), (15.75, 17.75), (15.2, 18.3)]),
    (GROUND, 0, [(15.2, 18.3)]),
    (GROUND, 1, [(18.6, 16.8), (18.6, 15.8)]),
    (GROUND, 0, [(18.6, 15.8)]),
    (GROUND, 1, [(10.25, 15.75), (10.25, 16.95), (10.65, 17.35)]),
    (GROUND, 0, [(10.65, 17.35)]),
    (GROUND, 1, [(9.2, 13.9), (8.2, 13.9)]),
    (GROUND, 0, [(8.2, 13.9)]),
    (GROUND, 2, [(3, 6), (8.2, 6), (22, 6)]),
    (GROUND, 2, [(8.2, 6), (8.2, 13.9), (8.2, 14.9), (10.65, 17.35), (13.25, 17.35), (14.25, 17.35), (15.2, 18.3), (16.1, 18.3), (18.6, 15.8)]),
    (GROUND, 1, [(3, 20), (3.35, 20), (5.3, 18.05)]),
    (GROUND, 2, [(3, 20), (4.3, 18.7), (5.7, 18.7), (8.4, 21.4), (13.25, 21.4)]),
    (GROUND, 2, [(13.25, 17.35), (13.25, 21.4), (13.25, 22.75)]),
    (GROUND, 2, [(18.6, 23.55), (18.6, 24.4), (15.9, 27.1), (15.9, 28.1), (21.8, 34)]),
    (GROUND, 2, [(13.25, 22.75), (13.1, 22.75), (10.05, 25.8), (10.05, 26.1)]),
    ("NRST", 1, [(12.75, 24.25), (12.75, 25.75), (12.4, 26.1)]),
    ("PB2", 1, [(16.75, 19.25), (18, 19.25), (18.6, 19.85), (18.6, 20.55)]),
    ("BOOT0", 1, [(8.25, 20.75), (7, 20.75), (6.4, 20.15), (6.4, 19.55)]),
    ("PA14", 1, [(8.25, 17.25), (6.6, 17.25), (5.35, 16), (3, 16)]),
    ("PA0", 1, [(14.25, 24.25), (14.25, 22.1), (14, 21.85)]),
    ("PA0", 0, [(14, 21.85)]),
    ("PA1", 1, [(14.75, 24.25), (14.75, 21.25), (14.6, 21.1)]),
    ("PA1", 0, [(14.6, 21.1)]),
    ("PA2", 1, [(15.25, 24.25), (15.25, 22.9), (15.45, 22.7)]),
    ("PA2", 0, [(15.45, 22.7)]),
    ("NRST", 1, [(12.75, 24.25), (12.75, 23.2), (11.9, 22.35)]),
    ("NRST", 0, [(11.9, 22.35)]),
    (GROUND, 2, [(21.8, 34), (23.65, 32.15), (23.65, 7.65), (22, 6)]),
    ("PA0", 2, [(14, 21.85), (14, 24.5), (8.5, 30), (3, 30)]),
    ("PA1", 2, [(14.6, 21.1), (14.65, 21.15), (14.65, 25), (7.65, 32), (3, 32)]),
    ("PA2", 2, [(15.45, 22.7), (15.45, 25), (6.45, 34), (3, 34)]),
    ("PA9", 1, [(12.75, 15.75), (12.75, 14.25), (19, 8), (22, 8)]),
    ("PA10", 1, [(12.25, 15.75), (12.25, 13.25)]),
    ("PA10", 0, [(12.25, 13.25)]),
    ("PA10", 2, [(12.25, 13.25), (15.5, 10), (22, 10)]),
    ("PB1", 1, [(16.75, 19.75), (15.95, 19.75), (15.55, 19.35), (15.05, 19.35)]),
    ("PB1", 0, [(15.05, 19.35)]),
    ("PB1", 2, [(15.05, 19.35), (21.15, 19.35), (21.8, 20)]),
    ("PB0", 1, [(16.75, 20.25), (15.4, 20.25), (15.35, 20.2)]),
    ("PB0", 0, [(15.35, 20.2)]),
    ("PB0", 2, [(15.35, 20.2), (20, 20.2), (21.8, 22)]),
    ("PA3", 1, [(16.75, 22.75), (16.75, 26.95), (21.8, 32)]),
    ("PA4", 1, [(16.75, 22.25), (17.835, 22.25), (17.835, 26.035), (21.8, 30)]),
    ("PA7", 1, [(16.75, 20.75), (17.5, 20.75), (18.05, 21.3), (19.25, 21.3),
                (21.8, 23.85), (21.8, 24)]),
    ("PA6", 1, [(16.75, 21.25), (15.7, 21.25), (15.45, 21)]),
    ("PA6", 0, [(15.45, 21)]),
    ("PA6", 2, [(15.45, 21), (17.95, 21), (20.45, 23.5), (20.45, 24.65), (21.8, 26)]),
    ("PA5", 1, [(16.75, 21.75), (15.55, 21.75), (15.45, 21.85)]),
    ("PA5", 0, [(15.45, 21.85)]),
    ("PA5", 2, [(15.45, 21.85), (17.95, 21.85), (19.75, 23.65), (19.75, 25.95), (21.8, 28)]),
    ("PB6", 1, [(8.25, 19.75), (9.25, 19.75), (9.5, 19.5)]),
    ("PB6", 0, [(9.5, 19.5)]),
    ("PB6", 2, [(3, 14), (4, 14), (9.5, 19.5)]),
    ("PB7", 1, [(8.25, 20.25), (9.25, 20.25), (9.5, 20.5)]),
    ("PB7", 0, [(9.5, 20.5)]),
    ("PB7", 2, [(3, 12), (4.8, 12), (6.9, 14.1), (6.9, 15.1), (10.4, 18.6), (10.4, 19.6), (9.5, 20.5)]),
    ("BOOT0", 1, [(6.4, 19.55), (5.25, 19.55)]),
    ("BOOT0", 0, [(5.25, 19.55)]),
    ("BOOT0", 2, [(5.25, 19.55), (4.45, 20.35), (4.45, 22.45), (3.65, 23.25), (2.35, 23.25), (1.55, 22.45), (1.55, 11.45), (3, 10)]),
    ("NRST", 2, [(11.9, 22.35), (6.4, 22.35), (5, 23.75), (2, 23.75), (1, 22.75), (1, 10), (3, 8)]),
    ("PA13", 1, [(3, 18), (1.2, 16.2), (1.2, 3.6), (2.4, 2.4), (4.4, 2.4), (11.6, 9.6), (11.6, 14.67), (10.75, 14.67), (10.75, 15.75)]),
]


def track_width(net, layer, start):
    if net == POWER:
        return .4
    if net == GROUND:
        if layer == 2:
            return .45
        # Only the four U2 ground fanouts need to neck down at 0.5 mm pitch.
        if start not in {(13.25, 24.25), (8.25, 22.2), (16.75, 17.75), (10.25, 15.75)}:
            return .4
    return .22


def primitives():
    for net, layer, points in ROUTES:
        common = dict(partitionId="", groupId=0, locked=False, zIndex=-1, netName=net)
        if not layer:
            (x, y), = points
            yield "VIA", dict(**common, centerX=mil(x), centerY=-mil(y),
                              holeDiameter=mil(.3), viaDiameter=mil(.6), viaType="NORMAL",
                              ruleName="", topSolderExpansion=None, bottomSolderExpansion=None,
                              unusedInnerLayers=[], propagationDelay=0)
        else:
            width = track_width(net, layer, points[0])
            for (x, y), (u, v) in zip(points, points[1:]):
                yield "LINE", dict(**common, layerId=layer, startX=mil(x), startY=-mil(y),
                                   endX=mil(u), endY=-mil(v), width=mil(width))


def live(project, pcb_id, exe, pins):
    client = Editor(exe)
    try:
        client.open(project, pcb_id)
        if not client.run("return await eda.pcb_Document.save()"):
            raise ValueError("保存失败")
        client.close()
        client.open(project, pcb_id)
        ok = client.run("return await eda.pcb_Drc.check(true,false,false)")
        data = client.run("""return [await eda.pcb_PrimitiveComponent.getAll(),
                           await eda.pcb_Drc.check(true,false,true),
                           await eda.pcb_PrimitivePolyline.getAll()]""")
        if ok is not True or data[1] != []:
            raise ValueError(compact(dict(drc=ok, findings=data[1])))
        audit(data, pins)
    finally:
        client.close()


def generate(source, out, exe=None, preview=None):
    source, out = source.resolve(), out.resolve()
    if out.exists() or source in out.parents:
        raise ValueError("请指定源工程外尚不存在的输出目录")
    project, = source.glob("*.eprj3")
    layout, = (source/"pcb").glob("*.epcb2")
    board, pads, pins, libraries = read_board(layout)
    pcb_id, = json.loads(project.read_text("utf-8-sig"))["profile"]["pcbs"]
    if (len(pads) != 91 or board[0][1]["uuid"] != pcb_id
            or next(reversed(documents(layout))) != pcb_id):
        raise ValueError("需要未布线的冻结布局")
    if preview:
        preview = preview.resolve()
        if preview.suffix.lower() != ".svg":
            preview /= out.name+".svg"
        if source in preview.parents or preview.exists():
            raise ValueError("请指定源工程外的新预览文件")
    shutil.copytree(source, out)
    pcb = out/layout.relative_to(source)
    ticket = max(h["ticket"] for h, _ in board)
    # The last record saved by 4.1.128 may lack the final pipe.
    with pcb.open("rb+") as f:
        raw = f.read().rstrip()
        f.seek(len(raw))
        f.write(b"\n" if raw.endswith(b"|") else b"|\n")
        for i, (kind, value) in enumerate(primitives(), ticket+1):
            head = dict(type=kind, ticket=i, id=uid())
            f.write((compact(head)+"||"+compact(value)+"|\n").encode("utf8"))
    project = out/project.name
    _, items, saved, refs = read_board(pcb)
    result = check(items)
    if preview:
        preview.parent.mkdir(parents=True, exist_ok=True)
        render(items, preview)
    if exe:
        live(project, pcb_id, exe, pins)
        _, items, saved, refs = read_board(pcb)
        result = check(items)
        if preview:
            render(items, preview)
    if saved != pins or refs != libraries:
        raise ValueError("重开后封装、模型或焊盘发生变化")
    return dict(project=str(project), **result, drc=True if exe else None,
                findings=[] if exe else None)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pcb_mini.py route", description="排针版冻结布局双层布线")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--eda", help="指定嘉立创客户端以保存、重开并执行严格 DRC")
    parser.add_argument("--preview", type=Path, help="新 SVG 文件或目录")
    args = parser.parse_args(argv)
    try:
        print(compact(generate(args.source, args.out, args.eda, args.preview)))
    except (OSError, KeyError, ValueError, TypeError, TimeoutExpired) as exc:
        parser.error(str(exc))


def render(items, path):
    """Both faces in registration, viewed through the board from the top."""
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 86 52" width="2064" height="1248">',
           '<rect width="86" height="52" fill="#0c1522"/>',
           '<g font-family="Consolas,monospace" fill="#e5edf6" text-anchor="middle">']
    for layer, offset, name, color in [(1, 9, "TOP", "#ff7059"), (2, 52, "BOTTOM", "#36bddf")]:
        svg.extend([f'<g transform="translate({offset} 7)">',
                    f'<text x="12.5" y="-3.6" font-size="1.6" fill="{color}">{name} / L{layer}</text>',
                    '<text x="12.5" y="-1.5" font-size=".85">DF-PILL   /   25 × 40 mm</text>',
                    '<rect width="25" height="40" fill="#172638" stroke="#94a9bc" stroke-width=".12"/>'])
        for i in sorted(items, key=lambda it: bool(it.pin or it.via)):
            if not i.layer & layer:
                continue
            a, b, c, d = i.core.bounds
            x, y = (a+c)/2, (b+d)/2
            ink = ("#f6ce7a" if i.net else "#96a3b5") if i.pin else "#ecf4fa" if i.via else color
            svg.append(f'<g fill="{ink}"><title>{i.pin} {i.net or "NC"}</title>')
            if i.core.geom_type == "LineString":
                (x1, y1), (x2, y2) = i.core.coords
                svg.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                           f'stroke="{ink}" stroke-width="{2*i.radius}" stroke-linecap="round"/>')
            elif i.radius:
                svg.append(f'<circle cx="{x}" cy="{y}" r="{i.radius}"/>')
            else:
                svg.append(f'<rect x="{a}" y="{b}" width="{c-a}" height="{d-b}"/>')
            if i.drill:
                svg.append(f'<circle cx="{x}" cy="{y}" r="{i.drill/2}" fill="#0c1522"/>')
            if i.pin.startswith("J"):
                left = x < 12
                anchor = "end" if left else "start"
                svg.append(f'<text x="{-0.5 if left else 25.5}" y="{y+.27}" font-size=".78" '
                           f'text-anchor="{anchor}">{i.pin} {i.net}</text>')
            svg.append('</g>')
        svg.append('</g>')
    svg.append('<text x="43" y="50" font-size="1">TOP VIEW · BOTH LAYERS   /   GOLD  PAD    GREY  NC    WHITE  VIA</text></g></svg>')
    path.write_text("\n".join(svg), encoding="utf8")
