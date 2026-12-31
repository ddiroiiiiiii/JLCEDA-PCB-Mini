"""Offline manufacturing-package audit and the guarded online export wrapper."""
import base64
import csv
import io
import json
import math
from collections import Counter
import re
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BOM = ROOT / "hardware/DF-Pill/bom-headers.csv"


def _csv_rows(path):
    raw = Path(path).read_bytes()
    encodings = ("utf-16", "utf-8-sig", "utf-8") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "utf-16-le")
    for enc in encodings:
        try:
            text = raw.decode(enc)
            if not text or "\x00" in text:
                continue
            dialect = csv.excel_tab if "\t" in text.splitlines()[0] else csv.excel
            rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
            if rows:
                return rows
        except UnicodeError:
            continue
    raise ValueError("无法读取 CSV 文件编码")


def _field(row, *names):
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for name in names:
        if name.lower() in lowered:
            return str(lowered[name.lower()] or "").strip()
    return ""


def _drills(text):
    tools = {k: float(v) for k, v in re.findall(r"T(\d+)C([\d.]+)", text, re.I)}
    counts = {}
    active = None
    for line in text.splitlines():
        selected = re.fullmatch(r"T(\d+)", line.strip(), re.I)
        if selected:
            active = tools.get(selected[1])
        elif re.match(r"\s*X[-+\d.]+Y[-+\d.]+", line, re.I):
            counts[active] = counts.get(active, 0) + 1
    return counts


def _audit_gerber(folder):
    zips = list(Path(folder).glob("*.zip"))
    if not zips:
        raise ValueError("缺少 Gerber ZIP")
    required = {".GTL", ".GBL", ".GTS", ".GBS", ".GTO", ".GBO", ".GTP", ".GKO", ".DRL"}
    entries = {}
    drills = []
    for archive in zips:
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                path = Path(info.filename)
                ext = path.suffix.upper()
                if ext in required:
                    entries[ext] = z.read(info)
                    if ext == ".DRL":
                        counts = _drills(entries[ext].decode("ascii", "ignore"))
                        drills.append(("via" not in path.name.lower(), sum(counts.values()), counts))
    missing = required - set(entries)
    if missing:
        raise ValueError("Gerber ZIP 缺少层 " + ",".join(sorted(missing)))
    gko = entries[".GKO"].decode("ascii", "ignore")
    fmt = re.search(r"%FSLAX(\d)(\d)Y(\d)(\d)\*%", gko, re.I)

    commands = re.sub(r"%[^%]*%|G04[^*]*\*", "", gko)

    def span(axis, digits):
        values = re.findall(axis + r"\s*([-+]?(?:\d+\.?\d*|\.\d+))", commands, re.I)
        if not values:
            raise ValueError("GKO 无法解析板框 " + axis)
        coords = [float(v) if "." in v else int(v) / 10**digits for v in values]
        return max(coords) - min(coords)

    width = span("X", int(fmt[2]) if fmt else 0)
    length = span("Y", int(fmt[4]) if fmt else 0)
    if {round(width, 2), round(length, 2)} != {25.0, 40.0}:
        raise ValueError(f"GKO 板框尺寸错误 {width:.2f}×{length:.2f} mm")
    _, total, counts = max(drills, key=lambda item: item[:2])
    if total != 46:
        raise ValueError(f"DRL 主钻孔数量错误 {total}，应为 46")
    expected = [(.30, 21), (.80, 9), (.9144, 6), (1.00, 10)]
    if None in counts or any(not any(abs(d - a) <= .01 and n == c for d, n in counts.items())
                             for a, c in expected):
        raise ValueError("DRL 孔径档位或数量错误")
    return {"layers": sorted(required), "boardMm": [25.0, 40.0], "holes": 46}


def _reference(bom_ref):
    rows = _csv_rows(bom_ref)
    result = {}
    for row in rows:
        ref = _field(row, "Ref")
        if ref:
            result[ref] = (_field(row, "MPN"), _field(row, "LCSC"), int(_field(row, "Qty") or "1"))
    return result


def _project_data(project, board):
    from src.project.inspect import board_source, inspect_docs, load_project
    title, docs = load_project(board_source(project, board))
    report = inspect_docs(title, docs)
    if not report["boardMm"]:
        raise ValueError("工程缺少 PCB 板框")
    inner = set()
    for kind, key, row in docs["PCB", report["boardUuid"]]:
        if kind != "LAYER" or any(row.get(k) in (False, "false", "0")
                                  for k in ("enabled", "enable", "isEnabled", "use", "isUsed", "isUse")):
            continue
        layer = str(row.get("layerId", key))
        typ = str(row.get("layerType", "")).upper()
        if layer not in ("1", "2") and (typ.startswith("INNER") or typ in
                {"SIGNAL", "COPPER", "PLANE", "POWER", "INTERNAL"} or
                (layer.isdecimal() and 15 <= int(layer) <= 46 and not typ)):
            inner.add(layer)
    if len(inner) not in (0, 2, 4):
        raise ValueError(f"仅支持 2、4 或 6 层 PCB，检测到 {len(inner)} 个内层")
    return report, 2 + len(inner)


def _outline_size(data):
    text = data.decode("ascii", "ignore").upper()
    fmt = re.search(r"%FS([LT])AX(\d)(\d)Y(\d)(\d)", text)
    scale = 25.4 if "%MOIN" in text or "G70*" in text else 1
    commands = re.sub(r"%[^%]*%|G0?4[^*]*\*", "", text)
    size = []
    for axis, index in (("X", 2), ("Y", 4)):
        values = []
        for token in re.findall(axis + r"\s*([-+]?(?:\d+\.?\d*|\.\d+))", commands):
            value = float(token)
            if fmt and "." not in token:
                digits = int(fmt[index+1])
                if fmt[1] == "T":
                    digits = len(token.lstrip("+-")) - int(fmt[index])
                value /= 10**digits
            values.append(value)
        if not values or not all(map(math.isfinite, values)):
            raise ValueError("GKO 无法解析板框 " + axis)
        size.append((max(values) - min(values)) * scale)
    return size


def _drill_summary(files):
    # Compare hits, not just totals. Some exports split vias out of the main file.
    groups = {name: Counter() for name in ("pth", "npth", "via")}
    slots = False
    for name, text in files:
        group = "npth" if "NPTH" in name else "via" if "VIA" in name else "pth"
        scale = 25.4 if "INCH" in text or "M72" in text else 1
        tools = {}
        diameter = None
        x = y = 0
        for raw in text.splitlines():
            line = "".join(raw.partition(";")[0].split())
            tool = re.fullmatch(r"T(\d+)(?:C([\d.]+))?", line)
            if tool:
                if tool[2]:
                    tools[int(tool[1])] = round(float(tool[2])*scale, 6)
                diameter = tools.get(int(tool[1]))
                continue
            start, slot, end = line.partition("G85")
            slots |= bool(slot)
            coords = dict(re.findall(r"([XY])([-+\d.]+)", start))
            if not coords and not slot:
                continue
            x, y = float(coords.get("X", x)), float(coords.get("Y", y))
            groups[group][diameter, x, y, end] += 1
    groups["pth"] |= groups.pop("via")
    result = {"hasSlots": slots, "holes": 0, "diametersMm": {}}
    for kind, hits in groups.items():
        result[kind] = sum(hits.values())
        result["holes"] += result[kind]
        counts = Counter()
        for (diameter, *_), count in hits.items():
            counts[str(diameter) if diameter is not None else "unknown"] += count
        result["diametersMm"][kind] = dict(counts)
    return result


def _project_gerber(folder, outline, copper, cpl):
    required = {".GTL", ".GBL", ".GTS", ".GBS", ".GTO", ".GBO", ".GKO", ".DRL"}
    if cpl["bottomSmd"]:
        required.add(".GBP")
    if cpl["smd"] > cpl["bottomSmd"] or not cpl["bottomSmd"]:
        required.add(".GTP")
    count = max(2, copper - 2)
    inner_sets = ({f".G{i+1}" for i in range(count)}, {f".GL{i+2}" for i in range(count)})
    recognized = required.union(*inner_sets, {".GTP", ".GBP"})
    layers = set()
    drills = []
    size = None
    for archive in folder.glob("*.zip"):
        if archive.name.lower().endswith("_obj.zip"):
            continue
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                path = Path(info.filename)
                ext = path.suffix.upper()
                if not info.file_size or ext not in recognized:
                    continue
                layers.add(ext)
                if ext == ".DRL":
                    drills.append((path.name.upper(), z.read(info).decode("ascii", "ignore").upper()))
                elif ext == ".GKO":
                    if size is not None:
                        raise ValueError("多个 GKO 板框")
                    size = _outline_size(z.read(info))
    if copper in (4, 6):
        required.update(max(inner_sets, key=lambda pair: len(pair & layers)))
    elif any(pair & layers for pair in inner_sets):
        raise ValueError("Gerber 铜层与两层 PCB 不一致")
    if required - layers:
        raise ValueError("Gerber ZIP 缺少层 " + ",".join(sorted(required - layers)))
    if any(abs(v - outline[k]) > .050000001 for v, k in zip(size, ("width", "height"))):
        raise ValueError(f"GKO 板框尺寸错误 {size} mm")
    return dict(layers=sorted(layers), boardMm=size, copperLayers=copper, **_drill_summary(drills))


def _placements(rows, parts, outline):
    stats = dict(top=0, bottom=0, smd=0, th=0, bottomSmd=0, outOfBounds=[])
    seen = set()
    parsed = []
    for row in rows:
        ref = _field(row, "Ref", "Designator", "位号")
        if ref not in parts or ref in seen:
            raise ValueError("CPL 多余或重复位号 " + ref)
        seen.add(ref)
        side = {"t": "top", "top": "top", "b": "bottom", "bottom": "bottom"}.get(
            _field(row, "Layer", "层").lower())
        if not side or side[0].upper() != parts[ref]["layer"]:
            raise ValueError("CPL Layer 错误 " + ref)
        stats[side] += 1
        smd = _field(row, "SMD").lower()
        if smd not in ("yes", "no", "true", "false", "1", "0"):
            raise ValueError("CPL SMD 标记错误 " + ref)
        if smd in ("yes", "true", "1"):
            stats["smd"] += 1
            stats["bottomSmd"] += int(side == "bottom")
        else:
            stats["th"] += 1
        xy = []
        for axis in ("X", "Y"):
            token = _field(row, "Mid "+axis, "Mid"+axis, "Center "+axis, axis, axis+"(mm)",
                           "Mid "+axis+"(mm)", "Mid "+axis+" (mm)", "Center"+axis)
            try:
                value = float(token.lower().removesuffix("mm"))
                if not math.isfinite(value):
                    raise ValueError
            except ValueError:
                raise ValueError(f"CPL {ref} {axis} 坐标无效") from None
            xy.append(value)
        parsed.append((ref, xy[0], xy[1]))
    if seen != parts.keys():
        raise ValueError("CPL 缺少器件 " + ",".join(sorted(parts.keys() - seen)))
    x0, x1 = outline.get("minX", 0.0), outline.get("maxX", outline["width"])
    neg_y = any(y < -.05 for _, _, y in parsed) and "minY" in outline and outline["minY"] < 0
    y0, y1 = (outline["minY"], outline["maxY"]) if neg_y else (0.0, outline["height"])
    for ref, xv, yv in parsed:
        if not (x0 - .05 <= xv <= x1 + .05 and y0 - .05 <= yv <= y1 + .05):
            stats["outOfBounds"].append(ref)
    return stats


def _project_audit(folder, bom_ref, project, board, allow_missing_step=False):
    report, copper = _project_data(project, board)
    parts = {p["ref"]: p for p in report["components"]}
    outline = report["boardMm"]

    def unique(pattern, label):
        paths = [p for p in folder.iterdir() if p.is_file() and re.search(pattern, p.name, re.I)
                 and (not bom_ref or p.resolve() != Path(bom_ref).resolve())]
        if len(paths) != 1:
            raise ValueError(f"需要唯一的 {label} 文件")
        return paths[0]

    actual = _bom_items(unique(r"bom\.(csv|txt)$", "BOM"))
    if actual.keys() != parts.keys():
        raise ValueError("BOM 位号不完整或多余 " + ",".join(sorted(actual.keys() ^ parts.keys())))
    if bom_ref and actual != _bom_items(bom_ref):
        raise ValueError("BOM 型号、立创编号或数量不一致")
    if not bom_ref:
        for ref, (_, code, _) in actual.items():
            if code and parts[ref]["lcsc"] and code != parts[ref]["lcsc"]:
                raise ValueError("BOM 立创编号不一致 " + ref)
    bom = dict(components=len(actual), quantity=len(actual),
               missingLcsc=sorted(r for r, v in actual.items() if not v[1]),
               missingMpn=sorted(r for r, v in actual.items() if not v[0]))
    cpl = _placements(_csv_rows(unique(r"cpl\.(csv|txt)$", "CPL")), parts, outline)
    gerber = _project_gerber(folder, outline, copper, cpl)
    text = unique(r"\.st(ep|p)$", "STEP").read_text("utf-8-sig", errors="replace")
    if not text.startswith("ISO-10303-21;") or not text.rstrip().endswith("END-ISO-10303-21;"):
        raise ValueError("STEP 头尾格式错误")
    products = {s.upper() for s in re.findall(r"\bPRODUCT\s*\(\s*'([^'~]+)[~']", text, re.I)}
    missing = sorted(r for r in parts if r.upper() not in products)
    if missing and not allow_missing_step:
        raise ValueError("STEP 缺少器件 " + ",".join(missing))
    present = sorted(r for r in parts if r not in missing)
    warnings = []
    if missing:
        warnings.append("STEP 缺少器件: " + ",".join(missing))
    result = dict(boardUuid=report["boardUuid"], components=len(parts),
                  mpnCount=len({v[0] for v in actual.values() if v[0]}),
                  gerber=gerber, bom=bom, cpl=cpl,
                  step=dict(components=len(parts), present=present, missing=missing, complete=not missing),
                  warnings=warnings)
    result["pass"] = True
    for key, suffix in (("pcbInfo", "pcbinfo.txt"), ("obj", "_obj.zip")):
        for path in folder.iterdir():
            if path.name.lower().endswith(suffix):
                if not path.is_file() or not path.stat().st_size:
                    raise ValueError(path.name + " 文件为空")
                result[key] = dict(file=path.name, bytes=path.stat().st_size)
    return result


def _bom_items(bom_file):
    bom = _csv_rows(bom_file)
    actual = {}
    for row in bom:
        names = _field(row, "Designator", "Ref", "位号")
        refs = [r.strip() for r in names.split(",")]
        qty = _field(row, "Quantity", "Qty")
        if not qty.isdecimal() or int(qty) != len(refs):
            raise ValueError(f"BOM {names} 数量与位号数不符")
        for name in refs:
            if not name or name in actual:
                raise ValueError(f"BOM 位号为空或重复 {name}")
            actual[name] = (_field(row, "MPN", "Manufacturer Part"),
                            _field(row, "LCSC", "Supplier Part", "立创编号"), 1)
    return actual


def audit(mfg_dir: Path, bom_ref: Path | None = None, *, project=None, board=None, allow_missing_step=False):
    folder = Path(mfg_dir)
    if not folder.is_dir():
        raise ValueError("生产资料目录不存在")
    if project is not None:
        return _project_audit(folder, bom_ref, project, board, allow_missing_step=allow_missing_step)
    ref = _reference(bom_ref or DEFAULT_BOM)
    gerber = _audit_gerber(folder)
    bom_file = next((p for p in folder.iterdir() if "bom" in p.name.lower() and p.suffix.lower() in (".csv", ".txt")), None)
    if not bom_file:
        raise ValueError("缺少 BOM CSV")
    actual = _bom_items(bom_file)
    if set(actual) != set(ref):
        raise ValueError("BOM 位号不完整或多余")
    if actual != ref:
        raise ValueError("BOM 型号、立创编号或数量不一致")
    cpl_file = next((p for p in folder.iterdir() if "cpl" in p.name.lower() and p.suffix.lower() in (".csv", ".txt")), None)
    if not cpl_file:
        raise ValueError("缺少 CPL CSV")
    cpl = _csv_rows(cpl_file)
    if len(cpl) != len(ref) or {_field(r, "Ref", "Designator", "位号") for r in cpl} != set(ref):
        raise ValueError("CPL 位号不完整或多余")
    if any(_field(r, "Layer", "层") not in ("T", "Top", "TOP") for r in cpl):
        raise ValueError("CPL 存在非顶层器件")
    if sum(_field(r, "SMD").lower() == "yes" for r in cpl) != 10 or sum(_field(r, "SMD").lower() == "no" for r in cpl) != 4:
        raise ValueError("CPL SMD 标记数量错误")
    step = next((p for p in folder.iterdir() if p.suffix.lower() == ".step"), None)
    if not step:
        raise ValueError("缺少 STEP 文件")
    text = step.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("ISO-10303-21;") or not text.rstrip().endswith("END-ISO-10303-21;"):
        raise ValueError("STEP 头尾格式错误")
    missing = [ref for ref in ref if not re.search(r"PRODUCT\s*\(\s*'" + re.escape(ref) + r"~", text, re.I)]
    if missing:
        raise ValueError("STEP 缺少器件 " + ",".join(missing))
    return {"pass": True, "components": len(ref), "mpnCount": len({v[0] for v in ref.values()}),
            "gerber": gerber, "bom": {"components": len(actual), "quantity": sum(v[2] for v in actual.values())},
            "cpl": {"top": len(cpl), "smd": 10, "th": 4}, "step": {"components": len(ref)}}


MODEL_LAYERS = ["Component Model", "Via", "Silkscreen", "Wire In Signal Layer"]
CHUNK = 3 * 1024 * 1024


@contextmanager
def pcb_session(source, out, exe, page=None):
    from src.parts.lcsc import Editor
    source = Path(source).resolve()
    if not out or Path(out).exists() or Path(out).resolve().is_relative_to(source):
        raise ValueError("请用 --out 指定源工程外尚不存在的输出目录")
    projects = list(source.glob("*.eprj3"))
    if len(projects) != 1:
        raise ValueError("源工程应包含一个 eprj3 文件")
    project = projects[0]
    pcbs = json.loads(project.read_text("utf-8-sig"))["profile"]["pcbs"]
    if (page is None and len(pcbs) != 1) or (page is not None and page not in pcbs):
        raise ValueError("源工程应包含一个 PCB 文档")
    Path(out).mkdir()
    client = Editor(exe)
    try:
        client.open(project)
        for attempt in range(12):
            if attempt:
                time.sleep(1)
            try:
                ready = client.run("""
const editor = eda.dmt_EditorControl;
const tab = await editor.openDocument(__CLI__.args.page);
return !!tab && await editor.activateDocument(tab) && await editor.waitForDocumentReady(tab);
""", page=page or next(iter(pcbs)))
            except ValueError:
                if attempt == 11:
                    raise
                continue
            if ready:
                break
        else:
            raise ValueError("重试 12 次后 PCB 文档仍未就绪")
        yield client
    finally:
        client.close()


def download(client, path, method, *args):
    try:
        size = client.run("""
const {method, params} = __CLI__.args;
const f = await eda.pcb_ManufactureData[method](...params);
globalThis.__mfg_stash = new Uint8Array(await f.arrayBuffer());
return globalThis.__mfg_stash.length;
""", method=method, params=list(args))
        if not isinstance(size, int) or size <= 0:
            raise ValueError(f"{path.name} 导出为空")
        with path.open("xb") as stream:
            for start in range(0, size, CHUNK):
                end = min(size, start + CHUNK)
                encoded = client.run("""
const {start, end} = __CLI__.args;
const bytes = globalThis.__mfg_stash.subarray(start, end);
let binary = "";
for (let i = 0; i < bytes.length; i += 32768)
    binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
return btoa(binary);
""", start=start, end=end)
                block = base64.b64decode(encoded, validate=True)
                if len(block) != end - start:
                    raise ValueError(f"{path.name} 分块长度错误，偏移 {start}")
                stream.write(block)
    finally:
        client.run("delete globalThis.__mfg_stash;")


def export_package(source: Path, out: Path, exe: str, bom_ref: Path | None = None,
                   *, prefix=None, project=None, include_obj=False, board=None,
                   allow_missing_step=False):
    page = None
    if project is not None:
        report, _ = _project_data(project, board)
        page = report["boardUuid"]
        if prefix is None:
            prefix = report["boardName"]
    if prefix is None:
        prefix = "STM32-Routed"
    if not prefix.strip() or re.search(r'[\\/:*?"<>|\x00-\x1f]', prefix) or prefix.endswith((" ", ".")):
        raise ValueError("无效文件前缀")
    session = pcb_session(source, out, exe, page) if page else pcb_session(source, out, exe)
    with session as client:
        for suffix, method, args in [
            ("Gerber.zip", "getGerberFile", ()),
            ("BOM.csv", "getBomFile", ("csv",)),
            ("BOM.xlsx", "getBomFile", ("xlsx",)),
            ("CPL.csv", "getPickAndPlaceFile", ("csv", "mm")),
            ("CPL.xlsx", "getPickAndPlaceFile", ("xlsx", "mm")),
            ("iBOM.html", "getInteractiveBomFile", ()),
            ("PcbInfo.txt", "getPcbInfoFile", ()),
        ]:
            path = Path(out) / (prefix + "_" + suffix)
            download(client, path, method, path.stem, *args)
        download(client, Path(out) / (prefix + ".step"), "get3DFile",
                 prefix, "step", MODEL_LAYERS, "Outfit", False)
        if include_obj:
            download(client, Path(out) / (prefix + "_OBJ.zip"), "get3DFile",
                     prefix, "obj", MODEL_LAYERS, "Parts", False)
    result = (audit(out, bom_ref, project=project, board=page, allow_missing_step=allow_missing_step)
              if project is not None else audit(out, bom_ref))
    if include_obj:
        obj = Path(out) / (prefix + "_OBJ.zip")
        coverage = {"step": result["step"], "obj": {"file": obj.name, "bytes": obj.stat().st_size}}
        (Path(out) / "model3d-coverage.json").write_text(
            json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
