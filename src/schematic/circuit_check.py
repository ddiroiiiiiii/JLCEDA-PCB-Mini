"""Compare only this fixed schematic's unrotated, directly labelled symbols."""
import csv
from collections import Counter
from pathlib import Path

from kiutils.schematic import Schematic
from kiutils.utils.sexpr import parse_sexp


# STM32F103C8T6 LQFP48, pin 1 through 48. "-" means deliberately unused.
MCU = (
    "+3V3 - - - - - NRST GND +3V3 PA0 PA1 PA2 "
    "PA3 PA4 PA5 PA6 PA7 PB0 PB1 PB2 - - GND +3V3 "
    "- - - - - PA9 PA10 - - PA13 GND +3V3 "
    "PA14 - - - - PB6 PB7 BOOT0 - - GND +3V3"
)
CONTRACT = {
    "U2": ("STM32F103C8T6", MCU),
    "J1": ("WIRE", "+3V3 GND NRST BOOT0 PB7 PB6 PA14 PA13 GND +3V3"),
    "J2": ("WIRE", "GND PA3 PA4 PA5 PA6 PA7 PB0 PB1 +3V3"),
    "J3": ("WIRE", "PA0 PA1 PA2"),
    "J4": ("WIRE", "PA10 PA9 GND"),
    "R1": ("10k", "BOOT0 GND"), "R2": ("10k", "PB2 GND"),
    "C1": ("100n", "+3V3 GND"), "C2": ("100n", "+3V3 GND"),
    "C3": ("100n", "GND +3V3"), "C4": ("10n", "GND +3V3"),
    "C5": ("1u", "GND +3V3"), "C6": ("100n", "NRST GND"),
    "C7": ("10u", "+3V3 GND"),
}


def schematic(folder):
    """Validate the DF-Pill design without opening a PCB or BOM."""
    sch = Schematic.from_file(str(folder/"mini.kicad_sch"))
    if sch.graphicalItems or sch.sheets or sch.globalLabels or sch.junctions:
        raise ValueError("仅支持当前单页、直接贴网络标签的原理图")
    nodes = {}
    for item in sch.labels + sch.noConnects:
        key = item.position.X, item.position.Y
        if key in nodes:
            raise ValueError(f"重叠标签 {key}")
        nodes[key] = getattr(item, "text", None)

    library = {s.entryName:s for s in sch.libSymbols}
    devices, pins = {}, {}

    for s in sch.schematicSymbols:
        if s.mirror or s.position.angle:
            raise ValueError("暂不支持旋转或镜像的原理图符号")
        fields = {p.key:p.value for p in s.properties}
        ref = fields["Reference"]
        if ref in devices:
            raise ValueError(f"原理图器件不匹配 {ref}")
        devices[ref] = fields["Value"], fields["Footprint"]
        for unit in library[s.entryName].units:
            for pin in unit.pins:
                name = f"{ref}.{pin.number}"
                xy = (round(s.position.X+pin.position.X,4), round(s.position.Y-pin.position.Y,4))
                if xy not in nodes or name in pins:
                    raise ValueError(f"缺失或重复引脚 {name}")
                pins[name] = (pin.name, nodes.pop(xy))
    if nodes or devices.keys()!=CONTRACT.keys():
        raise ValueError("存在多余标签、器件，或缺少必需器件")
    expected = {}
    for ref,(value,nets) in CONTRACT.items():
        if devices[ref][0]!=value:
            raise ValueError(f"{ref} 应为 {value}")
        for i,net in enumerate(nets.split(),1):
            key = f"{ref}.{i}"
            expected[key] = None if net=="-" else net
            if key not in pins or pins[key][1]!=expected[key]:
                raise ValueError(f"{key} 应接 {net}，实际 {pins.get(key)}")
    if expected.keys()!=pins.keys():
        raise ValueError("存在未定义引脚")
    return devices,pins


def crosscheck(folder, pads):
    specified,pins = schematic(folder)
    board = parse_sexp((folder/"mini.kicad_pcb").read_text("utf8"))
    devices = {}
    for mod in board:
        if mod[0] == "module":
            fields = {t[1]: t[2] for t in mod if t[0]=="fp_text"}
            ref = fields["reference"]
            if ref in devices:
                raise ValueError(f"PCB 重复位号 {ref}")
            devices[ref] = fields["value"], mod[1]
    if specified!=devices:
        raise ValueError("原理图与 PCB 的位号、值或封装不符")
    with (folder/"bom.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    bom = {r["Ref"]:(r["Value"],r["Footprint"]) for r in rows}
    if len(bom)!=len(rows) or bom!=devices or any(
            r["Qty"] != ("0" if r["Ref"].startswith("J") else "1") for r in rows):
        raise ValueError("物料表与 PCB 的位号、值、封装或装配数量不符")

    if pads.keys()!=pins.keys():
        raise ValueError("板图与原理图引脚集合不匹配")
    counts = Counter(pads.values())
    for name,(label,net) in pins.items():
        if net is None:
            if counts[pads[name]]!=1 or pads[name]!=label:
                raise ValueError(f"未连接标记与板图冲突 {name}")
        elif net!=pads[name] or counts[net]<2:
            raise ValueError(f"网络不符 {name} {net} / {pads[name]}")
    return len(rows),sum(net is None for _,net in pins.values())


if __name__=="__main__":
    devices,pins = schematic(Path(__file__).resolve().parents[2]/"hardware/DF-Pill")
    nets = {net for _,net in pins.values() if net is not None}
    nc = sum(net is None for _,net in pins.values())
    print(f"原理图核对通过 · {len(devices)} 位号 · {len(pins)} 引脚 · {len(nets)} 网络 · {nc} 未接脚")
