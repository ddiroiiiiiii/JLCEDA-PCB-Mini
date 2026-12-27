"""3-D header and enclosure checks for the DF-Pill board."""
import argparse
import json
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET


from src.pcb.manufacture import MODEL_LAYERS, download, pcb_session


HEADER_Y = {"J1": (2.5, 24), "J3": (28, 36),
            "J4": (4, 12), "J2": (16, 36)}
HEADER_SIDE = {"J1": "left", "J3": "left", "J4": "right", "J2": "right"}


def _obj_text(path):
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".obj")]
            if not names:
                raise ValueError("ZIP 中没有 OBJ 文件")
            return archive.read(names[0]).decode("utf-8", "replace")
    return path.read_text(encoding="utf-8", errors="replace")


def load_obj(path: Path):
    """Read an OBJ (or an OBJ-containing ZIP) into a small, JSON-friendly model."""
    vertices, faces, objects = [], [], []
    current = ""
    material = ""
    for line in _obj_text(path).splitlines():
        fields = line.strip().split()
        if not fields:
            continue
        if fields[0] in ("o", "g"):
            current = fields[1] if len(fields) > 1 else ""
        elif fields[0] == "usemtl":
            material = " ".join(fields[1:])
        elif fields[0] == "v" and len(fields) >= 4:
            vertices.append((float(fields[1]), -float(fields[2]), float(fields[3])))
        elif fields[0] == "f" and len(fields) >= 4:
            raw = []
            for token in fields[1:]:
                try:
                    index = int(token.split("/", 1)[0])
                except ValueError:
                    continue
                index = index - 1 if index > 0 else len(vertices) + index
                if 0 <= index < len(vertices):
                    raw.append(index)
            for i in range(1, len(raw) - 1):
                faces.append({"vertices": (raw[0], raw[i], raw[i + 1]),
                              "object": current, "material": material})
                objects.append(current)
    if not vertices:
        raise ValueError("OBJ 没有顶点")
    xs, ys, zs = zip(*vertices)
    return {"vertices": vertices, "faces": faces, "objects": objects,
            "vertexCount": len(vertices),
            "bounds": {"x": [min(xs), max(xs)], "y": [min(ys), max(ys)],
                       "z": [min(zs), max(zs)]},
            "xRange": [min(xs), max(xs)], "yRange": [min(ys), max(ys)],
            "zRange": [min(zs), max(zs)]}


def _span(values):
    return max(values) - min(values)


def _materials(data):
    vertices = data["vertices"]
    indices = defaultdict(set)
    for face in data.get("faces", []):
        indices[face["material"]].update(face["vertices"])
    if len(indices) <= 1:
        indices = {"": range(len(vertices))}
    materials = []
    for ids in indices.values():
        points = [vertices[i] for i in ids]
        _, ys, zs = zip(*points)
        if min(zs) >= -1.2 and max(zs) <= .05:
            continue
        # 端面浮字可与低矮器件共用材质，先单独检查高区的平面跨度。
        high = [p for p in points if p[2] > 1.3]
        if high and min(_span(axis) for axis in list(zip(*high))[:2]) < .1:
            points = [p for p in points if p[2] <= 1.3]
            if not points:
                continue
        # 与塑体共用材质时，仅裁掉紧贴主体的薄顶端。
        peak = max(p[2] for p in points)
        if peak > 1.3:
            cap = [y for _, y, z in points if z == peak]
            if _span(cap) < .1:
                lower = [z for _, y, z in points if abs(y - cap[0]) >= .1]
                if lower and 0 < peak - max(lower) < .1:
                    limit = max(lower)
                    points = [p for p in points if p[2] <= limit]
        materials.append(points)
    return materials


def _measure(materials):
    measured = {}
    for ref, (lo, hi) in HEADER_Y.items():
        left = HEADER_SIDE[ref] == "left"
        points, plastic, pins = [], [], []
        for material in materials:
            region = [(x, y, z) for x, y, z in material
                      if lo <= y <= hi and (x <= 4.5 if left else x >= 20.5)]
            if not region:
                continue
            xs, ys, zs = zip(*region)
            if _span(ys) < .1 and min(zs) > 1.3:
                continue
            points.extend(region)
            if min(zs) < -1.2 or (min(xs) < -.5 if left else max(xs) > 25.5):
                pins.extend(region)
            elif max(zs) > 1.3 and _span(zs) >= 1.5:
                plastic.extend(region)
        if not plastic:
            plastic = [p for p in points if p[2] > 1.25]
        if not plastic:
            raise ValueError("OBJ 缺少排针塑体 " + ref)
        px, py, pz = zip(*plastic)
        bottom = min(pz) if min(pz) <= .5 else max(0., max(pz) - 2.)
        xs = [p[0] for p in pins or points]
        zs = [p[2] for p in points]
        measured[ref] = {
            "side": HEADER_SIDE[ref],
            "plasticX": [min(px), max(px)], "pinX": [min(xs), max(xs)],
            "yRange": [min(py), max(py)], "zRange": [min(zs), max(zs)],
            "plasticHeight": max(pz) - bottom,
            "tailBelowPlastic": max(0., bottom - min(zs)),
        }
    return measured


def measure_headers(obj_data):
    """Measure header envelopes without depending on exporter material names."""
    return _measure(_materials(obj_data))


def _check(name, passed, value=None, detail=None):
    item = {"name": name, "pass": bool(passed)}
    if value is not None:
        item["value"] = value
    if detail:
        item["detail"] = detail
    return item


def _pcb_max(pcb):
    return pcb["thicknessNominal"] * (1 + pcb["thicknessTolerancePct"] / 100)


def shell_boxes(spec: dict, include_lid: bool = True):
    """Build disjoint solids in OBJ coordinates, with the PCB top at Z=0."""
    pcb, cavity = spec["pcb"], spec["cavity"]
    wall = spec["wallThickness"]
    left, front = -pcb["originOffsetX"], pcb["originOffsetY"]
    right, back = left + cavity["width"], front - cavity["length"]
    bottom = -_pcb_max(pcb)
    floor = bottom - spec["standoffBottom"]
    ceil = floor + cavity["height"]
    x0, x1 = left - wall, right + wall
    y0, y1 = back - wall, front + wall
    boxes = [("floor", (x0, y0, floor-wall, x1, y1, floor)),
             ("front", (x0, front, floor, x1, y1, ceil)),
             ("back", (x0, y0, floor, x1, back, ceil))]

    for side, x in (("left", x0), ("right", right)):
        windows = [w for w in spec["windows"] if w["side"] == side]
        # 分段后取开窗的补集，错位、重叠或越界的窗口也不产生反向盒。
        cuts = {0, cavity["length"]}
        for w in windows:
            cuts.update(v for v in (w["yMin"], w["yMax"]) if 0 < v < cavity["length"])
        edges = sorted(cuts)
        for i, (a, b) in enumerate(zip(edges, edges[1:])):
            gaps = sorted((w["zMinFromPcbTop"], w["zMaxFromPcbTop"])
                          for w in windows if w["yMin"] <= a and w["yMax"] >= b)
            z = floor
            for j, (lo, hi) in enumerate(gaps + [(ceil, ceil)]):
                if hi < lo:
                    raise ValueError(f"{side} 侧开窗高度范围错误")
                if z < min(lo, ceil):
                    boxes.append((f"{side}-{i}-{j}", (x, front-b, z, x+wall, front-a, min(lo, ceil))))
                z = max(z, hi)

    for i, x in enumerate((5.5, pcb["width"]-8)):
        for j, y in enumerate((1.5, pcb["length"]-4)):
            boxes.append((f"standoff-{i}-{j}", (x, -y-2.5, floor, x+2.5, -y, bottom)))
    if include_lid:
        boxes.append(("lid", (x0, y0, ceil, x1, y1, ceil+wall)))
    return boxes


def verify_shell_clearance(boxes, headers, spec):
    """Touching faces are allowed. Only positive overlap on all axes interferes."""
    pcb = spec["pcb"]
    parts = [(0, -pcb["length"], -_pcb_max(pcb), pcb["width"], 0, 0)]
    for h in headers.values():
        a, b = h["yRange"]
        for key, lo, hi in (("plasticX", 0, h["plasticHeight"]), ("pinX", .5, 1.3)):
            x, end = h[key]
            parts.append((x, -b, lo, end, -a, hi))
    return not any(all(min(box[i+3], part[i+3]) - max(box[i], part[i]) > 1e-6
                       for i in range(3)) for _, box in boxes for part in parts)


def _facets(box):
    # 循环选轴保持右手系，负方向面反转绕序。
    for axis in range(3):
        u, v = (axis+1) % 3, (axis+2) % 3
        for sign in (-1, 1):
            normal = [0, 0, 0]
            normal[axis] = sign
            corners = []
            for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                point = list(box[:3])
                point[axis] = box[axis + (3 if sign > 0 else 0)]
                point[u], point[v] = box[u+3*a], box[v+3*b]
                corners.append(" ".join(f"{n:.12g}" for n in point))
            if sign < 0:
                corners.reverse()
            for i in (1, 2):
                yield " ".join(map(str, normal)), (corners[0], corners[i], corners[i+1])


def export_shell_stl(spec_path: Path, out_path: Path, include_lid: bool = True):
    if out_path.exists():
        raise ValueError("STL 输出文件已存在")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    boxes = shell_boxes(spec, include_lid)
    name = "DF-Pill-Header-SlimShell-v1"
    with out_path.open("x", encoding="ascii") as stream:
        stream.write(f"solid {name}\n")
        for _, box in boxes:
            for normal, vertices in _facets(box):
                stream.write(f"  facet normal {normal}\n    outer loop\n")
                for vertex in vertices:
                    stream.write(f"      vertex {vertex}\n")
                stream.write("    endloop\n  endfacet\n")
        stream.write(f"endsolid {name}\n")
    outer = [round(max(b[i+3] for _, b in boxes) - min(b[i] for _, b in boxes), 9)
             for i in range(3)]
    return dict(path=str(out_path), boxCount=len(boxes), triangles=12*len(boxes),
                outerMm=outer, includeLid=include_lid)


def check_enclosure(obj_path: Path, spec_path: Path, components_count=None,
                    untrimmed=False):
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    data = load_obj(obj_path)
    materials = _materials(data)
    headers = _measure(materials)
    pcb = spec["pcb"]
    cavity = spec["cavity"]
    ox, oy = pcb["originOffsetX"], pcb["originOffsetY"]
    checks = []
    board_w, board_l = pcb["width"], pcb["length"]
    checks.append(_check("pcbInCavity", ox >= .5 and oy >= .5 and
                         cavity["width"] - ox - board_w >= .5 and
                         cavity["length"] - oy - board_l >= .5))
    clearances = {}
    for ref, h in headers.items():
        left = ox + h["plasticX"][0]
        right = ox + h["plasticX"][1]
        clearances[ref] = min(left, cavity["width"] - right)
    checks.append(_check("plasticWallClearance",
                         min(clearances.values()) >= spec["minPlasticWallClearance"],
                         clearances))
    windows = {w["ref"]: w for w in spec["windows"]}
    margins = {}
    for ref, h in headers.items():
        w = windows.get(ref)
        if not w or w["side"] != h["side"]:
            margins[ref] = -1
            continue
        lo, hi = oy + h["yRange"][0], oy + h["yRange"][1]
        margins[ref] = min(lo - w["yMin"], w["yMax"] - hi)
    checks.append(_check("windowAlignment",
                         min(margins.values()) >= spec["minWindowMarginY"], margins))
    top = max(max(p[2] for group in materials for p in group),
              max(h["plasticHeight"] for h in headers.values()))
    pcb_max = _pcb_max(pcb)
    top = round(top, 6)
    trimmed_height = round(top + pcb_max + spec["trimTailMax"], 6)
    cavity_used = round(spec["standoffBottom"] + pcb_max + top, 6)
    for h in headers.values():
        h["untrimmedTailBelowPcb"] = round(max(0., h["tailBelowPlastic"] - pcb_max), 6)
    untrimmed_tail = max(h["untrimmedTailBelowPcb"] for h in headers.values())
    bottom_clear = spec["standoffBottom"] - (untrimmed_tail if untrimmed else spec["trimTailMax"])
    checks.append(_check("bottomTailClearance", bottom_clear >= spec["minBottomTailClearance"], bottom_clear))
    top_clear = round(cavity["height"] - cavity_used, 6)
    checks.append(_check("topClearance", top_clear >= spec["minTopClearance"], top_clear))
    checks.append(_check("windowHeight", all(w["zMaxFromPcbTop"] >= top and
                                             w["zMinFromPcbTop"] <= 0 for w in windows.values())))
    checks.append(_check("shellSolidClearance", verify_shell_clearance(shell_boxes(spec), headers, spec)))
    wall = spec["wallThickness"]
    plug = spec["matingPlug"]

    def width(key):
        return max(h[key][1] for h in headers.values()) - min(h[key][0] for h in headers.values())

    result = {
        "pass": all(c["pass"] for c in checks),
        "boardMm": [board_w, board_l, pcb_max],
        "model3dMm": {"vertexCount": data["vertexCount"], **data["bounds"]},
        "headers": headers, "heightMm": {
            "pcbMax": pcb_max, "topMax": top, "bareTrimmedHeight": trimmed_height,
            "cavityUsedTrimmed": cavity_used, "topClearance": top_clear,
            "standoffBottom": spec["standoffBottom"], "trimTailMax": spec["trimTailMax"],
            "untrimmedTailBelowPcb": untrimmed_tail,
            "untrimmedBottomClearance": spec["standoffBottom"] - untrimmed_tail,
            "trimmedBottomClearance": spec["standoffBottom"] - spec["trimTailMax"],
        },
        "windows": spec["windows"],
        "enclosureMm": {
            "outerWidth": cavity["width"] + 2 * wall,
            "outerLength": cavity["length"] + 2 * wall,
            "outerHeight": cavity["height"] + 2 * wall,
            "wallThickness": wall, "pcbOffset": [ox, oy],
            "cavityWidth": cavity["width"], "cavityLength": cavity["length"],
            "cavityHeight": cavity["height"], "bareBoardPinWidth": round(width("pinX"), 3),
            "matingCableWidthReference": round(width("plasticX") + 2 *
                (plug["plugDepth"] + plug["wireBendAllowance"]), 3)},
        "checks": checks,
    }
    if components_count is not None:
        result["components"] = components_count
        checks.append(_check("componentCount", components_count == 14, components_count))
        result["pass"] = all(c["pass"] for c in checks)
    return result


def svg_bytes(report):
    e = report["enclosureMm"]
    h = report["heightMm"]
    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width="1120",
                     height="620", viewBox="0 0 1120 620")

    def label(x, y, text, size=16):
        ET.SubElement(svg, "text", x=str(x), y=str(y), fill="#16344a",
                      **{"font-family": "sans-serif", "font-size": str(size)}).text = text

    def rect(x, y, w, length, color):
        ET.SubElement(svg, "rect", x=str(x), y=str(y), width=str(w), height=str(length),
                      fill=color, stroke="#405666")

    rect(0, 0, 1120, 620, "white")
    headers = report["headers"]
    bw, bl, thickness = report["boardMm"]
    ox, oy = e["pcbOffset"]
    wall, ow, ol = e["wallThickness"], e["outerWidth"], e["outerLength"]
    cw, cl, ch = e["cavityWidth"], e["cavityLength"], e["cavityHeight"]
    shell, board, gold, body = "#c9d4dc", "#9cdccc", "#efb747", "#425375"
    label(32, 36, "DF-Pill  /  顶视图", 22)
    label(32, 64, f"外框 {ow:g} × {ol:g} mm   内腔 {cw:g} × {cl:g} mm")
    extent = max(ow, e["bareBoardPinWidth"])
    scale = min(440 / ol, 370 / extent)
    x, y = 252 - cw * scale / 2, 85 + wall * scale
    rect(x-wall*scale, 85, ow*scale, ol*scale, shell)
    rect(x, y, cw*scale, cl*scale, "white")
    for w in report["windows"]:
        edge = -wall if w["side"] == "left" else cw
        rect(x+edge*scale, y+w["yMin"]*scale, wall*scale,
             (w["yMax"]-w["yMin"])*scale, "#fff2b2")
    x += ox * scale
    y += oy * scale
    rect(x, y, bw*scale, bl*scale, board)
    rect(x+(bw-7)*scale/2, y+(bl-7)*scale/2, 7*scale, 7*scale, "#eefafa")
    label(x+bw*scale/2-11, y+bl*scale/2+5, "U2")
    for ref, header in headers.items():
        lo, hi = header["yRange"]
        for key, color in [("pinX", gold), ("plasticX", body)]:
            start, end = header[key]
            rect(x+start*scale, y+lo*scale, (end-start)*scale, (hi-lo)*scale, color)
        label(33 if header["side"] == "left" else 453, y+(lo+hi)*scale/2, ref)
    label(32, 558, f'PCB {bw:g} × {bl:g} mm   针尖总宽 {e["bareBoardPinWidth"]:.2f} mm')
    label(32, 588, "浅黄为开窗，金色为针脚，深蓝为塑体")

    label(515, 36, "X-Z  /  端面剖视图", 22)
    label(515, 76, f'内腔高度 {ch:.2f} mm   顶部净空 {h["topClearance"]:.2f} mm')
    stand, trim = h["standoffBottom"], h["trimTailMax"]
    scale = min(540 / extent, 230 / e["outerHeight"])
    x, floor = 802 - cw*scale/2, 300
    rect(x-wall*scale, floor-(ch+wall)*scale, ow*scale, e["outerHeight"]*scale, shell)
    rect(x, floor-ch*scale, cw*scale, ch*scale, "white")
    x += ox*scale
    base = floor-stand*scale
    top = base-thickness*scale
    for pos in (.25, .75):
        rect(x+(bw*pos-1)*scale, base, 2*scale, stand*scale, shell)
    rect(x, top, bw*scale, thickness*scale, board)
    for ref in ("J1", "J2"):
        header = headers[ref]
        start, end = header["pinX"]
        rect(x+start*scale, top-1.25*scale, (end-start)*scale, .5*scale, gold)
        start, end = header["plasticX"]
        height = header["plasticHeight"]
        rect(x+start*scale, top-height*scale, (end-start)*scale, height*scale, body)
        pin = x+(end if ref == "J1" else start)*scale
        rect(pin-.25*scale, base, .5*scale, trim*scale, gold)
        ET.SubElement(svg, "line", x1=str(pin-scale), x2=str(pin+scale),
                      y1=str(base+trim*scale), y2=str(base+trim*scale), stroke="#16344a")
        ET.SubElement(svg, "line", x1=str(pin), x2=str(pin), y1=str(base+trim*scale),
                      y2=str(base+header["untrimmedTailBelowPcb"]*scale), stroke="#bf382a",
                      **{"stroke-dasharray": "4 2", "stroke-width": "3"})
    label(515, 390, f'支撑柱 {stand:.2f} mm   PCB {thickness:.2f} mm   排针塑体 {headers["J1"]["plasticHeight"]:.2f} mm')
    label(515, 430, f'剪脚后余量 {trim:.2f} mm   裸板总高 {h["bareTrimmedHeight"]:.2f} mm')
    label(515, 470, f'红虚线为未剪脚位置   底部净空 {h["untrimmedBottomClearance"]:.2f} mm')
    return ET.tostring(svg, encoding="utf-8")


def render_svg(report, out_path: Path):
    if Path(out_path).exists():
        raise ValueError("SVG 输出文件已存在")
    with Path(out_path).open("xb") as stream:
        stream.write(svg_bytes(report))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pcb_mini.py check3d")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--obj", type=Path)
    group.add_argument("--source", type=Path)
    parser.add_argument("--enclosure", type=Path, default=Path("hardware/DF-Pill/enclosure.json"))
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--eda", default="lceda-pro")
    parser.add_argument("--untrimmed", action="store_true")
    parser.add_argument("--shell-stl", type=Path)
    parser.add_argument("--open-top", action="store_true")
    args = parser.parse_args(argv)
    if args.open_top and not args.shell_stl:
        parser.error("--open-top 需要 --shell-stl")
    outputs = [p.resolve() for p in (args.preview, args.shell_stl) if p]
    if len(set(outputs)) != len(outputs) or any(p.exists() for p in outputs):
        raise ValueError("输出文件已存在或路径重复")
    if args.source:
        if any(p.is_relative_to(args.source.resolve()) for p in outputs):
            raise ValueError("输出文件不能写入源工程")
        with pcb_session(args.source, args.out, args.eda) as client:
            comps = client.run("""
const comps = await eda.pcb_PrimitiveComponent.getAll();
return comps.map(c => c.getState_Model3D());
""")
            if not comps or len(comps) != 14 or not all(comps):
                raise ValueError("PCB 应有 14 颗器件且均已绑定 3D 模型")
            path = args.out / "STM32-Routed-obj.zip"
            download(client, path, "get3DFile", "STM32-Routed", "obj", MODEL_LAYERS, "Parts", False)
        report = check_enclosure(path, args.enclosure, components_count=len(comps),
                                 untrimmed=args.untrimmed)
    else:
        report = check_enclosure(args.obj, args.enclosure, untrimmed=args.untrimmed)
    if args.shell_stl:
        report["shellStl"] = export_shell_stl(args.enclosure, args.shell_stl, not args.open_top)
    if args.preview:
        render_svg(report, args.preview)
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    if not report["pass"]:
        raise SystemExit(1)
