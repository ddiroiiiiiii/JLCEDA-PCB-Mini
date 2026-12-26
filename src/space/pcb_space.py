"""Read-only geometry analysis of easyeda-agent PCB snapshots."""
import argparse
import csv
import json
import subprocess
from pathlib import Path

from shapely import Polygon, box, union_all
from shapely.validation import explain_validity

from pcb_mini import number

MIL = 0.0254
EPS = 1e-9


def capture(executable, project, folder, copper=False):
    """Capture only an already active PCB. Never switch documents."""
    def run(*args):
        result = subprocess.run([str(executable.resolve()), *args], check=True,
                                stdout=subprocess.PIPE, timeout=90,
                                cwd=folder if folder.exists() else None)
        return json.loads(result.stdout) if args == ("health",) else None

    if folder.exists():
        raise FileExistsError(folder)
    windows = run("health")["found"]["raw"]["windows"]
    ready = [w for w in windows if w["context"].get("projectName") == project
             and w["context"].get("documentType") == "pcb"]
    if len(ready) != 1:
        raise ValueError("需要唯一匹配的已打开 PCB 窗口")
    w, ctx = ready[0], ready[0]["context"]
    folder.mkdir(parents=True, exist_ok=False)
    board, placement = folder / "board.json", folder / "placement.csv"
    flags = ["--window", w["windowId"], "--project", ctx["projectUuid"]]
    extra = ["--include-copper"] if copper else []
    run("pcb", "dump", *flags, *extra, "--out", str(board.resolve()))
    meta = read_json(board)["capture"]
    if not meta.get("identityVerified") or any(
            meta[key] != ctx[key] for key in ("projectUuid", "documentUuid")):
        raise ValueError("快照文档身份不一致")
    run("pcb", "export-placement", *flags, "--doc", ctx["documentUuid"],
        "--unit", "mm", "--out", str(placement.resolve()))
    return board, placement


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def placements(path):
    raw = path.read_bytes()
    text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    lines = text.splitlines()
    if not lines:
        raise ValueError("贴片表为空")
    rows = {}
    for row in csv.DictReader(lines, delimiter="\t" if "\t" in lines[0] else ","):
        ref = row["Designator"]
        if not ref or ref in rows:
            raise ValueError("贴片表位号缺失或重复")
        rows[ref] = row
    return rows


def footprint(part, row):
    for axis in "XY":
        field = row["Ref " + axis].strip()
        if not field.endswith("mm") or abs(number(float(field[:-2])) - part[axis.lower()]) > .001:
            raise ValueError(f"{part['ref']} 锚点与贴片表不符，需使用 mm 表")
    if (row["Layer"] != part["side"] or
            (number(float(row["Rotation"])) - part["angle"]) % 360 != 0):
        raise ValueError(f"{part['ref']} 面别或角度与贴片表不符")
    return row["Footprint"].strip() or "未知"


def analyze(data, rows=None):
    if data.get("capture", {}).get("identityVerified") is False:
        raise ValueError("文档身份校验失败")
    if data.get("unit", "mil") != "mil":
        raise ValueError("仅接受 mil 快照")
    for key in ("outline", "components"):
        if data.get("availability", {}).get(key, "available") != "available":
            raise ValueError(f"{key} 采集不完整")
    if data.get("componentsAvailability", "available") != "available" or not data["components"]:
        raise ValueError("器件缺失或采集不完整")
    outline = data["outline"]
    if outline.get("holes") or outline.get("cutouts"):
        raise ValueError("暂不支持多轮廓和开孔")
    if outline.get("source", "polygon") != "polygon":
        raise ValueError("需要单一多边形轮廓，不能用外接矩形代替")
    board = Polygon([(number(x)*MIL, number(y)*MIL) for x, y in outline["points"]])
    if not board.is_valid or board.area <= EPS:
        raise ValueError("无效板框 " + explain_validity(board))
    parts = []
    refs = set()
    for c in data["components"]:
        ref = c["designator"]
        if not isinstance(ref, str) or not ref.strip() or ref in refs:
            raise ValueError("位号缺失或重复")
        refs.add(ref)
        if c.get("availability", {}).get("bbox", "available") != "available":
            raise ValueError(f"{ref} 缺少包围盒")
        x0, y0, x1, y1 = [number(c["bbox"][k])*MIL for k in ("minX", "minY", "maxX", "maxY")]
        if x0 >= x1 or y0 >= y1 or c["layer"] not in (1, 2):
            raise ValueError(f"{ref} 包围盒或面别无效")
        shape = box(x0, y0, x1, y1)
        part = dict(ref=ref, side={1:"T", 2:"B"}[c["layer"]], angle=number(c["rotation"]),
                    x=number(c["x"])*MIL, y=number(c["y"])*MIL, bounds=list(shape.bounds),
                    area=shape.area, outside=shape.difference(board).area, overlaps={},
                    device=str(c.get("device") or "未知"))
        part["footprint"] = footprint(part, rows[ref]) if rows is not None else "未知"
        parts.append(part)
    if rows is not None and refs != set(rows):
        raise ValueError("贴片表与快照位号集合不符")
    coverage = {}
    for side in ("T", "B"):
        group = [p for p in parts if p["side"] == side]
        shapes = [box(*p["bounds"]) for p in group]
        coverage[side] = union_all(shapes).intersection(board).area / board.area
        for i, a in enumerate(group):
            for j in range(i):
                b = group[j]
                area = shapes[i].intersection(shapes[j]).area
                if area > EPS:
                    a["overlaps"][b["ref"]] = b["overlaps"][a["ref"]] = area
    return dict(outline=list(board.exterior.coords), bounds=list(board.bounds),
                area=board.area, coverage=coverage, parts=parts,
                outside=sum(p["outside"] > EPS for p in parts),
                pairs=sum(len(p["overlaps"]) for p in parts)//2,
                captured=str(data.get("capturedAt") or "模拟数据 / 时间未知"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot", type=Path)
    source.add_argument("--live", type=Path, help="easyeda executable")
    parser.add_argument("--project")
    parser.add_argument("--placement", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--review", type=Path, help="additional design review JSON")
    args = parser.parse_args()
    if args.live and not ({"temp", "private"} & set(args.out.resolve().parts)):
        parser.error("现场采集请使用 temp/ 或 private/ 下的新目录")
    if args.live and (not args.project or args.placement):
        parser.error("--live 需要 --project 且会自动导出贴片表")
    try:
        cfg = read_json(args.review) if args.review else {}
        if args.live:
            snapshot, table = capture(args.live, args.project, args.out, bool({"routing","paths","shrink"} & cfg.keys()))
        else:
            snapshot, table = args.snapshot, args.placement
        raw = read_json(snapshot)
        sheet = placements(table) if table else None
        report = analyze(raw, sheet)
        if args.review:
            from src.views.review import review, render as render_review
            sections = review(raw, cfg, sheet)
            extra_html = render_review(sections,raw,cfg)
            extra_data = json.dumps(sections, ensure_ascii=False, indent=2, allow_nan=False)
        from src.views.space_report import render
        html = render(report)
        if not args.live:
            args.out.mkdir(parents=True, exist_ok=False)
        if args.review:
            (args.out / "review.html").write_text(extra_html, encoding="utf8")
            (args.out / "review.json").write_text(extra_data, encoding="utf8")
            print(args.out / "review.html")
        (args.out / "analysis.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
        (args.out / "report.html").write_text(html, encoding="utf8")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            csv.Error, subprocess.SubprocessError) as exc:
        parser.error(f"分析中止，请检查输入及输出目录。{exc}")
    print(f"{len(report['parts'])} 件 · 越界 {report['outside']} 件 · 同面重叠 {report['pairs']} 对")
    print(args.out / "report.html")
    return int(bool(report["outside"] or report["pairs"]))


if __name__ == "__main__":
    raise SystemExit(main())
