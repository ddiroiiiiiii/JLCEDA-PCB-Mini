"""Compare only this fixed schematic's unrotated, directly labelled symbols."""
import csv
from collections import Counter
from pathlib import Path

from kiutils.schematic import Schematic
from kiutils.utils.sexpr import parse_sexp


def crosscheck(folder, pads):
    sch = Schematic.from_file(str(folder/"mini.kicad_sch"))
    if sch.graphicalItems or sch.sheets or sch.globalLabels or sch.junctions:
        raise ValueError("仅支持当前单页、直接贴网络标签的原理图")
    nodes = {}
    for item in sch.labels + sch.noConnects:
        key = item.position.X, item.position.Y
        if key in nodes:
            raise ValueError(f"重叠标签 {key}")
        nodes[key] = getattr(item, "text", None)

    board = parse_sexp((folder/"mini.kicad_pcb").read_text("utf8"))
    devices = {}
    for mod in board:
        if mod[0] == "module":
            fields = {t[1]: t[2] for t in mod if t[0]=="fp_text"}
            ref = fields["reference"]
            if ref in devices:
                raise ValueError(f"PCB 重复位号 {ref}")
            devices[ref] = fields["value"], mod[1]
    with (folder/"bom.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    bom = {r["Ref"]:(r["Value"],r["Footprint"]) for r in rows}
    if len(bom)!=len(rows) or bom!=devices or any(
            r["Qty"] != ("0" if r["Ref"].startswith("J") else "1") for r in rows):
        raise ValueError("物料表与 PCB 的位号、值、封装或装配数量不符")

    library = {s.entryName:s for s in sch.libSymbols}
    counts = Counter(pads.values())
    seen = set()
    for s in sch.schematicSymbols:
        if s.mirror or s.position.angle:
            raise ValueError("暂不支持旋转或镜像的原理图符号")
        fields = {p.key:p.value for p in s.properties}
        ref = fields["Reference"]
        if devices.pop(ref,None)!=(fields["Value"], fields["Footprint"]):
            raise ValueError(f"原理图器件不匹配 {ref}")
        for unit in library[s.entryName].units:
            for pin in unit.pins:
                name = f"{ref}.{pin.number}"
                xy = (round(s.position.X+pin.position.X,4), round(s.position.Y-pin.position.Y,4))
                if xy not in nodes or name not in pads or name in seen:
                    raise ValueError(f"缺失或重复引脚 {name}")
                net = nodes.pop(xy)
                if net is None:
                    if counts[pads[name]]!=1 or pads[name]!=pin.name:
                        raise ValueError(f"未连接标记与板图冲突 {name}")
                elif net!=pads[name] or counts[net]<2:
                    raise ValueError(f"网络不符 {name} {net} / {pads[name]}")
                seen.add(name)
    if devices or nodes or seen!=set(pads):
        raise ValueError("存在未核对的器件、标签或焊盘")
    return len(rows),len(sch.noConnects)
