"""Offline manufacturing-package audit and the guarded online export wrapper."""
import base64
import csv
import io
import json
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


def audit(mfg_dir: Path, bom_ref: Path | None = None):
    folder = Path(mfg_dir)
    if not folder.is_dir():
        raise ValueError("生产资料目录不存在")
    ref = _reference(bom_ref or DEFAULT_BOM)
    gerber = _audit_gerber(folder)
    bom_file = next((p for p in folder.iterdir() if "bom" in p.name.lower() and p.suffix.lower() in (".csv", ".txt")), None)
    if not bom_file:
        raise ValueError("缺少 BOM CSV")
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
def pcb_session(source, out, exe):
    from src.parts.lcsc import Editor
    source = Path(source).resolve()
    if not out or Path(out).exists() or Path(out).resolve().is_relative_to(source):
        raise ValueError("请用 --out 指定源工程外尚不存在的输出目录")
    projects = list(source.glob("*.eprj3"))
    if len(projects) != 1:
        raise ValueError("源工程应包含一个 eprj3 文件")
    project = projects[0]
    pcbs = json.loads(project.read_text("utf-8-sig"))["profile"]["pcbs"]
    if len(pcbs) != 1:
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
""", page=next(iter(pcbs)))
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


def export_package(source: Path, out: Path, exe: str, bom_ref: Path | None = None):
    with pcb_session(source, out, exe) as client:
        for suffix, method, args in [
            ("Gerber.zip", "getGerberFile", ()),
            ("BOM.csv", "getBomFile", ("csv",)),
            ("BOM.xlsx", "getBomFile", ("xlsx",)),
            ("CPL.csv", "getPickAndPlaceFile", ("csv", "mm")),
            ("CPL.xlsx", "getPickAndPlaceFile", ("xlsx", "mm")),
            ("iBOM.html", "getInteractiveBomFile", ()),
            ("PcbInfo.txt", "getPcbInfoFile", ()),
        ]:
            path = Path(out) / ("STM32-Routed_" + suffix)
            download(client, path, method, path.stem, *args)
        download(client, Path(out) / "STM32-Routed.step", "get3DFile",
                 "STM32-Routed", "step", MODEL_LAYERS, "Outfit", False)
    return audit(out, bom_ref)
