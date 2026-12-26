"""Create a placement-only PCB for the DF-Pill header sheet in a new project."""
import argparse
import csv
import json
import shutil
from pathlib import Path
from uuid import uuid4

from src.parts.lcsc import Editor
from src.schematic.schematic_cli import READ_NETS, df_pill_pins, documents, objects, page

# Top view, origin at upper left, mm downwards, rotations CCW.
PLACEMENT = {
    "U2": (12.5, 20, 0),
    "J1": (3, 13, 270), "J3": (3, 32, 270),
    "J2": (21.8, 26, 90), "J4": (22, 8, 90),
    "C1": (15.2, 26.1, 0), "C2": (18.6, 17.5, 90),
    "C3": (9.9, 13.9, 0), "C4": (13.6, 27.8, 180),
    "C5": (13.6, 29.5, 180), "C6": (11.7, 26.1, 180),
    "C7": (6.4, 22.9, 90), "R1": (6.4, 18.8, 90),
    "R2": (18.6, 21.3, 270)
}


def mil(mm):
    return round(mm / .0254, 5)


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def uid():
    return uuid4().hex[:16]


def populate(sheet, pcb, nets, props):
    docs = documents(sheet)
    parts = {a["Designator"]: a for a in objects(page(docs)).values()
             if a.get("Designator") and a.get("Convert to PCB") == "yes"}
    if parts.keys() != PLACEMENT.keys() or nets.keys() != parts.keys():
        raise ValueError("布局仅适用于 DF-Pill 的 14 个商城器件")
    rows, = documents(pcb).values()
    if any(h["type"] in ("COMPONENT", "POLY", "LINE", "VIA", "PAD") for h, _ in rows):
        raise ValueError("目标 PCB 已有图元")
    layers = [v for h,v in rows if h["type"] == "LAYER_PHYS" and v]
    core, = [v for v in layers if v.get("material") == "FR4"]
    core["thickness"] = mil(1) - sum(v["thickness"] for v in layers if v is not core)
    if core["thickness"] <= 0:
        raise ValueError("板层厚度不符合 1 mm 双层板")
    libs = {}

    def add(kind, value, ident=None):
        rows.append((dict(type=kind, id=ident or uid()), value))

    common = dict(partitionId="", groupId=0, locked=False, zIndex=-1)
    add("POLY", dict(**common, netName="", layerId=11, width=mil(.05),
                     path=["R",0,0,mil(25),mil(40),0,0], polyType="BOARD_OUTLINE"))
    for ref, label, y in [("J1","J1",4), ("J3","J3 IO",30),
                          ("J2","J2",34), ("J4","J4 UART",10)]:
        left = PLACEMENT[ref][2] == 270
        add("STRING",dict(**common, layerId=3, x=mil(7 if left else 18), y=-mil(y),
                          text=("1 "+label if left else label+" 1"),fontFamily="default",
                          fontSize=mil(.8),strokeWidth=mil(.15),bold=0,italic=0,
                          origin="CENTER_MIDDLE",angle=0,reverse=False,expansion=0,
                          mirror=False,specialColor=None))
    for net in sorted({n for pins in nets.values() for n in pins.values()} - {""}):
        add("NET", dict(netType=None, specialColor=None, retLine=True, differentialName=None,
                        isPositiveNet=False, equalLengthGroupName=None), compact(["NET",net]))
    for ref,(x,y,angle) in PLACEMENT.items():
        a = parts[ref]
        device = a["Device"]
        library = docs[device][1][1]["attributes"]
        fp = a.get("Footprint") or library["Footprint"]
        libs[fp] = docs[fp]
        libs[device] = docs[device]
        data = props[a["Unique ID"]]["props"]
        if data["Designator"] != ref or data["Footprint"] != fp:
            raise ValueError("器件库关联不一致 " + ref)
        libs[data["Symbol"]] = docs[data["Symbol"]]
        pads = [(v["num"], h["id"]) for h,v in docs[fp] if h["type"] == "PAD" and v]
        if sorted(n for n,_ in pads) != sorted(nets[ref]):
            raise ValueError("封装焊盘与引脚不一致 " + ref)
        ident = uid()
        for n, pad in pads:
            add("PAD_NET", dict(partitionId="", padNet=nets[ref][n], padLen=None,
                                propagationDelay=None, attrsMap={}), compact(["PAD_NET",ident,n,pad]))
        attrs = {k:a[k] for k in ("Unique ID","Manufacturer Part","Supplier Part")}
        attrs.update({k:library[k] for k in ("3D Model","3D Model Transform") if library.get(k)})
        attrs.update({k:data[k] for k in ("Symbol","Channel ID","Value") if k in data})
        add("COMPONENT", dict(**common, layerId=1, x=mil(x), y=-mil(y), angle=angle,
                              attrs=attrs, pinSwap=False, pinSwapInfo={}, footprintPrimitives=True), ident)
        for key,val in (("Footprint",fp),("Device",device),("Designator",ref),("Name",data["Name"])):
            add("ATTR",dict(partitionId="",groupID=0,parentId=ident,layerId=3,x=mil(x),y=-mil(y),
                            key=key,value=val,keyVisible=False,valueVisible=False,fontFamily="default",
                            fontSize=30,strokeWidth=5,bold=0,italic=0,origin="LEFT_BOTTOM",angle=0,
                            reverse=False,expansion=0,mirror=False,locked=False,zIndex=-1,specialColor=None))
    with pcb.open("w",encoding="utf8") as out:
        for doc in [*libs.values(),rows]:
            for i,(h,v) in enumerate(doc,1):
                h["ticket"] = i
                out.write(compact(h)+"||"+(compact(v) if v is not None else "")+"|\n")


def validate_pins(nets):
    pins = {f"{r}.{n}": net or None for r, row in nets.items() for n, net in row.items()}
    if pins != df_pill_pins():
        raise ValueError("原理图与 DF-Pill 电气连接不一致")


def audit(data, nets):
    components, findings, outlines = data
    with (Path(__file__).resolve().parents[2]/"hardware/DF-Pill/bom-headers.csv").open(encoding="utf-8-sig") as f:
        bom = {r["Ref"]: r["LCSC"] for r in csv.DictReader(f)}
    if len(components) != len(bom) or {c["designator"] for c in components} != bom.keys():
        raise ValueError("器件位号不完整或重复")
    for c in components:
        ref = c["designator"]
        x,y,angle = PLACEMENT[ref]
        if (c["supplierId"] != bom[ref] or not (c.get("model3D") or {}).get("uuid")
                or abs(c["x"]-mil(x)) > .01 or abs(c["y"]+mil(y)) > .01
                or abs((c["rotation"]-angle+180)%360-180) > .01):
            raise ValueError("型号、位置、方向或模型引用不一致 " + ref)
        pads = {p["padNumber"]: p["net"] for p in c["pads"]}
        if pads != nets[ref] or len(c["pads"]) != len(pads):
            raise ValueError("PCB 焊盘网络不一致 " + ref)
    boundary, = [o["polygon"]["polygon"] for o in outlines if o["layer"] == 11]
    if boundary[:3] != ["R",0,0] or any(abs(boundary[i]*.0254-n)>.001 for i,n in [(3,25),(4,40)]):
        raise ValueError("板框不匹配")
    errors = [e["name"] for e in findings if e["name"] != "Connection Error"]
    if errors:
        raise ValueError("存在非断线 DRC 项 " + str(errors))
    return sum(len(group["list"]) for e in findings for group in e["list"])


def envelope(pcb):
    """Measure the four outward pins from the library top silk centre lines."""
    docs = documents(pcb)
    board, = [d for d in docs.values() if d[0][1]["docType"] == "PCB"]
    fields = objects(board)
    headers = {}
    for h,v in board:
        if h["type"] != "COMPONENT" or not v:
            continue
        props = fields[h["id"]]
        ref = props["Designator"]
        if not ref.startswith("J"):
            continue
        fp = docs[props["Footprint"]]
        one, = [p for k,p in fp if k["type"] == "PAD" and p and p["num"] == "1"]
        # These three SKUs use line paths [x, y, "L", x, y, ...].
        ends = [p["path"][4] for k,p in fp if k["type"] == "POLY" and p
                and p.get("layerId") == 3 and len(p["path"]) == 5 and p["path"][2] == "L"]
        if not ends or min(ends) >= 0 or v["angle"] % 360 not in (90,270):
            raise ValueError("无法识别弯插方向 " + ref)
        left = v["angle"] % 360 == 270
        inset = v["x"]*.0254 if left else 25-v["x"]*.0254
        pin_y = (-v["y"] + (1 if left else -1)*one["centerX"])*.0254
        headers[ref] = dict(side="left" if left else "right", pin1Ymm=round(pin_y,2),
                            projectionMm=round(max(0,-min(ends)*.0254-inset),2))
    if set(headers) != {"J1","J2","J3","J4"}:
        raise ValueError("缺少排针")
    width = 25 + sum(max(h["projectionMm"] for h in headers.values() if h["side"]==side)
                     for side in ("left","right"))
    return dict(headers=headers, estimatedWidthMm=round(width,2))


def generate(source, out, exe):
    source = source.resolve()
    out = out.resolve()
    if out.exists() or source in out.parents:
        raise ValueError("请指定原工程外尚不存在的输出目录")
    project, = source.glob("*.eprj3")
    profile = json.loads(project.read_text("utf-8-sig"))["profile"]
    if profile["pcbs"] or (source/"pcb").exists():
        raise ValueError("请使用仅含原理图的商城工程")
    sheet, = profile["sheets"]
    board, = profile["boards"].values()
    shutil.copytree(source, out)
    f = out/project.name
    c = Editor(exe)
    try:
        c.open(f, sheet)
        nets = c.run(READ_NETS)
        validate_pins(nets)
        props = c.run("return JSON.parse(await eda.sch_Netlist.getNetlist()).components")
        pcb_id = c.run("return await eda.dmt_Pcb.createPcb(__CLI__.args.name)", name=board["title"])
        if not pcb_id:
            raise ValueError("未能创建 PCB")
        c.close()
        c.open(f, pcb_id)
        if not c.run("return await eda.pcb_Document.save()"):
            raise ValueError("无法初始化板层")
        c.close()
        pcb, = (out/"pcb").glob("*.epcb2")
        populate(out/"sch/Main/Parts.esch2",pcb,nets,props)
        c.open(f, pcb_id)
        if not c.run("return await eda.pcb_Document.save()"):
            raise ValueError("布局保存失败")
        c.close()
        c.open(f, pcb_id)
        data = c.run("""return [await eda.pcb_PrimitiveComponent.getAll(),
                    await eda.pcb_Drc.check(true,false,true),
                    await eda.pcb_PrimitivePolyline.getAll()]""")
        count = audit(data,nets)
        print(compact(dict(project=str(f),boardMm=[25,40],components=len(nets), **envelope(pcb),
                           pads=sum(map(len,nets.values())),routed=False,connectionFindings=count)))
    finally:
        c.close()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pcb_mini.py place",description="DF-Pill 弯插排针版布局草案，未布线")
    parser.add_argument("--source",required=True,type=Path,help="schematic 生成的单页工程目录")
    parser.add_argument("--out",required=True,type=Path,help="新的工程目录")
    parser.add_argument("--eda",default="lceda-pro")
    args = parser.parse_args(argv)
    try:
        generate(args.source,args.out,args.eda)
    except (OSError,KeyError,ValueError,TypeError) as exc:
        parser.error(str(exc))
