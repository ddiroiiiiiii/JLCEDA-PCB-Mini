"""Make a new modular sheet from a native netlist and catalog selection."""
import argparse
from datetime import date
from tempfile import TemporaryDirectory
import base64
import io
import json
from pathlib import Path
import shutil
import zipfile

from src.parts.lcsc import Editor, empty_project, check_sources

PAPER = {"A4":(1170,825), "A3":(1655,1170), "A2":(2340,1655)}


def intersects(a,b):
    x,y,w,h=a
    l,t,u,v=b
    return x<l+u and l<x+w and y<t+v and t<y+h


def plan(spec, refs, requested="auto"):
    positions={}
    boxes=[]
    for mod in spec["modules"]:
        x,y,w,h=box=mod["box"]
        if min(x,y)<25 or w<100 or h<80 or any(intersects(box,b) for b in boxes):
            raise ValueError("分区重叠或尺寸无效 "+mod["name"])
        boxes.append(box)
        for ref,(a,b) in mod["parts"].items():
            if ref in positions or not x+10<a<x+w-10 or not y+10<b<y+h-35 or a%5 or b%5:
                raise ValueError("位号重复或锚点越界 "+ref)
            positions[ref]=[a,b]
    if positions.keys()!=set(refs):
        raise ValueError(f"分区与器件不一致 {positions.keys()^set(refs)}")
    for size,(w,h) in PAPER.items():
        if requested not in ("auto",size):
            continue
        if all(x+b<=w-25 and y+t<=h-90 and not intersects([x,y,b,t],[w-725,0,725,205])
               for x,y,b,t in boxes):
            return size,positions
    raise ValueError("超出可用图纸或侵入图签，请调整分区")


def documents(file):
    docs={}
    for line in file.read_text("utf-8-sig").splitlines():
        if not line.strip():
            continue
        h,v=line.split("||",1)
        head=json.loads(h)
        body=json.loads(v.removesuffix("|") or "null")
        if head["type"]=="DOCHEAD":
            current=[]
            docs[body["uuid"]]=current
        current.append((head,body))
    return docs


def page(docs):
    pages=[doc for doc in docs.values() if doc[0][1]["docType"]=="SCH_PAGE"]
    if len(pages)!=1:
        raise ValueError("需要单图页文件")
    return pages[0]


def objects(records):
    attrs={}
    for h,v in records:
        if h["type"]=="ATTR" and v:
            attrs.setdefault(v["parentId"],{})[v["key"]]=v["value"]
    return attrs


def merge(original, catalog, frame, target, plan_data, size, positions):
    # Copy only used library definitions and component instances. No old wires.
    header=page(documents(target))[:3]
    libs={}
    instances=[]
    todo=set(positions)
    sources=[(frame,True,False),(catalog,False,True)]
    if original is not None:
        sources.append((original,False,False))
    for source,is_sheet,is_catalog in sources:
        docs=documents(source)
        libs.update({k:v for k,v in docs.items() if v[0][1]['docType']=='BLOB'})
        records=page(docs)
        attrs=objects(records)
        for head,item in records:
            if head["type"]!="COMPONENT" or not item:
                continue
            ident=head["id"]
            fields=attrs[ident]
            ref=fields.get("Designator")
            if is_sheet:
                if "Width" not in fields:
                    continue
                shift=PAPER[size][0]-int(fields["Width"])
                dx=dy=0
            else:
                if ref not in todo:
                    if is_catalog:
                        raise ValueError("商城选料多出器件 "+str(ref))
                    continue
                if not is_catalog and fields.get("Add into BOM")!="no":
                    raise ValueError("商城选料缺少采购件 "+ref)
                todo.remove(ref)
                x,y=positions[ref]
                sign=1 if item.get("yAxisDirection")=="up" else -1
                dx,dy=x-item["x"],sign*y-item["y"]
                item.update(x=x,y=sign*y)
            for key in ("Device","Symbol","Footprint"):
                device=docs[fields["Device"]]
                props=next(v["attributes"] for h,v in device if h["type"]=="META")
                lib=fields.get(key) or props.get(key)
                if lib:
                    libs[lib]=docs[lib]
            instances.append((head,item))
            for a,v in records:
                if a["type"]!="ATTR" or not v or v["parentId"]!=ident:
                    continue
                key=v["key"]
                if is_sheet:
                    values={"Page Size":size,"Size":size,"Width":str(PAPER[size][0]),
                            "Height":str(PAPER[size][1]),"Drawed":"PCB Mini","Company":"PCB Mini",
                            "Name":plan_data["title"],"Description":plan_data["subtitle"],
                            "Version":"DRAFT","@Project Name":plan_data["title"]}
                    v["value"]=values.get(key,v["value"])
                    if shift and v.get("x") is not None:
                        v["x"]+=shift
                else:
                    for axis,delta in (("x",dx),("y",dy)):
                        if v.get(axis) is not None:
                            v[axis]+=delta
                    if key=="Name" and ref.startswith(("R","C")):
                        v["value"]="={Value}"
                instances.append((a,v))
    if todo:
        raise ValueError("未找到器件 "+str(todo))
    def js(obj):
        return json.dumps(obj,ensure_ascii=False,separators=(",",":"))
    with target.open("w",encoding="utf8",newline="\n") as f:
        for doc in [*libs.values(),header+instances]:
            for i,(h,v) in enumerate(doc,1):
                if h["type"]!="DOCHEAD":
                    h["ticket"]=i
                f.write(js(h)+"||"+(js(v) if v is not None else "")+"|\n")

DRAW = """
const {spec,positions,nets,paper,dimensions}=__CLI__.args;
const comps=await eda.sch_PrimitiveComponent.getAll();
const parts=comps.filter(c=>c.componentType!=="sheet");
if(parts.length!==Object.keys(nets).length || comps.length!==parts.length+1 ||
    (await eda.sch_PrimitiveWire.getAll()).length) throw Error("需要空白接线页及单一图框");
const pending=[];
for(const c of parts){
    const ref=c.designator;
    if(!positions[ref] || positions[ref][0]!==c.x || positions[ref][1]!==c.y)
        throw Error("布局未生效 "+ref);
    const pins=await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
    const [x,y,w,h]=spec.modules.find(m=>Object.hasOwn(m.parts,ref)).box;
    if(pins.length!==Object.keys(nets[ref]).length)throw Error("引脚数不符 "+ref);
    for(const pin of pins){
        const net=nets[ref][pin.pinNumber];
        if(typeof net!=="string")throw Error("未知引脚 "+ref+"."+pin.pinNumber);
        if(!net){pending.push({nc:pin.primitiveId,y:pin.y});continue}
        const len=pins.length===2?45:(pins.length===3?45:65);
        const angle=pin.rotation*Math.PI/180;
        const end=[pin.x+Math.round(Math.cos(angle)*len),pin.y+Math.round(Math.sin(angle)*len)];
        if(end[0]<x+5||end[0]>x+w-5||end[1]<y+5||end[1]>y+h-30)
            throw Error("引线超出分区 "+ref);
        pending.push({coords:[pin.x,pin.y,...end],net});
    }
}
const text=async(x,y,s,size,color,bold=true)=>{
    if(!await eda.sch_PrimitiveText.create(x,y,s,0,color,null,size,bold))throw Error("文字写入失败");
};
const [width,height]=dimensions;
const ink="#153450",teal="#006e69";
await text(35,height-66,spec.title,28,ink);
await text(width-380,height-60,spec.subtitle,12,teal);
for(const [i,m] of spec.modules.entries()){
    const [x,y,w,h]=m.box;
    if(!await eda.sch_PrimitiveRectangle.create(x,y+h,w,h,0,0,"#62939f",null,1))
        throw Error("模块框写入失败");
    await text(x+12,y+h-26,String(i+1).padStart(2,"0")+"   "+m.name,14,teal);
}
const expectedNcYs={};
for(const o of pending){
    if(o.nc){
        expectedNcYs[o.nc]=o.y;
        const updated=await eda.sch_PrimitivePin.modify(o.nc,{noConnected:true});
        if(!updated?.noConnected)throw Error("未接脚标记失败 "+o.nc);
    }else{
        const wire=await eda.sch_PrimitiveWire.create(o.coords,o.net);
        if(!wire || wire.net!==o.net)throw Error("引线创建失败 "+o.net);
    }
}
return {saved:await eda.sch_Document.save(),expectedNcYs};
"""

READ_NETS = """
const list=JSON.parse(await eda.sch_Netlist.getNetlist());
const result={};
for(const c of Object.values(list.components)){
    const ref=c.props.Designator;
    if(!ref||Object.hasOwn(result,ref))throw Error("缺失或重复位号 "+ref);
    const pins={};
    for(const p of Object.values(c.pinInfoMap)){
        if(Object.hasOwn(pins,p.number)) throw Error("重复引脚 "+ref);
        pins[p.number]=p.net;
    }
    result[ref]=pins;
}
return result;
"""


def fix_no_connect(esch_path, expected_ys):
    """Repair NO_CONNECT attr Y-coords flipped by JLCEDA Pro 4.1.128 on y-up components."""
    rows=[]
    fixed=0
    for line in esch_path.read_text("utf-8-sig").splitlines():
        if not line.strip():
            continue
        head_raw,body_raw=line.split("||",1)
        head=json.loads(head_raw)
        if head["type"]=="ATTR":
            body=json.loads(body_raw.removesuffix("|") or "null")
            if body and body.get("key")=="NO_CONNECT":
                target_y=expected_ys.get(body.get("parentId"))
                if target_y is not None and target_y!=0 and body.get("y")==-target_y:
                    body["y"]=target_y
                    fixed+=1
                    line=head_raw+"||"+json.dumps(body,ensure_ascii=False,separators=(",",":"))+"|"
        rows.append(line)
    if fixed:
        esch_path.write_text("\n".join(rows)+"\n",encoding="utf8")
    return fixed


READ_NC_PINS = """
const result={};
for(const c of await eda.sch_PrimitiveComponent.getAll()){
    if(c.componentType==="sheet")continue;
    for(const p of await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId)){
        if(p.noConnected)result[p.primitiveId]=p.y;
    }
}
return result;
"""


def native_frame(root, exe):
    project, page_id = empty_project(root)
    sch = next(iter(json.loads(project.read_text("utf-8"))["profile"]["schematics"]))
    editor = Editor(exe)
    try:
        editor.open(project, page_id)
        editor.run("return await eda.dmt_Schematic.createSchematicPage(__CLI__.args.sch)", sch=sch)
    finally:
        editor.close()
    frame, = [f for f in (root/"sch/Main").glob("*.esch2") if f.name != "Parts.esch2"]
    return frame


def df_pill_pins():
    from src.schematic.circuit_check import schematic
    _, pins = schematic(Path(__file__).resolve().parents[2]/"hardware/DF-Pill")
    return {key: net for key, (_, net) in pins.items()}


def main(argv=None):
    parser=argparse.ArgumentParser(prog="pcb_mini.py schematic",description="生成并验证模块化分区原理图")
    parser.add_argument("--catalog",type=Path,required=True,help="包含 sch/Main/Parts.esch2 的商城选料工程目录")
    parser.add_argument("--frame",type=Path,help="提供图框的空白 .esch2 文件")
    parser.add_argument("--layout",type=Path,required=True,help="分区布局 JSON")
    inputs=parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--df-pill",action="store_true",help="读取并校验随附 DF-Pill 原理图的引脚连接")
    inputs.add_argument("--nets",type=Path,help="pinMap JSON（如 U2.1 -> +3V3/NC）")
    parser.add_argument("--original",type=Path,help="可选：提供非采购占位器件的旧 .esch2")
    parser.add_argument("--paper",default="auto",choices=("auto",*PAPER))
    parser.add_argument("--eda",default="lceda-pro",help="嘉立创专业版客户端路径")
    parser.add_argument("--out",type=Path,required=True,help="输出工程目录（必须不存在）")
    parser.add_argument("--preview",type=Path,help="可选：导出 SVG/PNG 预览的目录")
    args=parser.parse_args(argv)
    if args.out.exists():
        parser.error("输出目录已存在，请换一个新目录")
    raw_nets=df_pill_pins() if args.df_pill else json.loads(args.nets.read_text("utf-8-sig"))
    pin_map=raw_nets.get("pinMap",raw_nets)
    nets={}
    for key,val in pin_map.items():
        if "." in key:
            ref,num=key.split(".",1)
            nets.setdefault(ref,{})[num]="" if val in ("NC",None) else val
        else:
            nets[key]={str(k):("" if v in ("NC",None) else v) for k,v in val.items()}
    spec=json.loads(args.layout.read_text("utf-8-sig"))
    size,pos=plan(spec,nets,args.paper)
    project,page_id=empty_project(args.out)
    target=args.out/"sch/Main/Parts.esch2"
    catalog=args.catalog/"sch/Main/Parts.esch2"
    if args.frame:
        merge(args.original,catalog,args.frame,target,spec,size,pos)
    else:
        scratch=args.out.parent/"temp"/(date.today().isoformat()+"_图框")
        scratch.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=scratch) as folder:
            frame=native_frame(Path(folder)/"Frame",args.eda)
            merge(args.original,catalog,frame,target,spec,size,pos)
    parts_json=args.catalog/"parts.json"
    catalog_items=json.loads(parts_json.read_text("utf-8-sig")).get("catalog",[]) if parts_json.exists() else []
    client=Editor(args.eda)
    try:
        client.open(project,page_id)
        drawn=client.run(DRAW,spec=spec,positions=pos,nets=nets,paper=size,dimensions=PAPER[size])
        if not drawn or drawn.get("saved") is not True:
            raise ValueError("编辑器未确认保存成功")
        nc_ys=drawn.get("expectedNcYs",{})
        client.close()
        fixed=fix_no_connect(target,nc_ys)
        client.open(project,page_id)
        if client.run(READ_NETS)!=nets:
            raise ValueError("重开后网表与目标不一致")
        if nc_ys and client.run(READ_NC_PINS)!=nc_ys:
            raise ValueError("重开后未接脚坐标与引脚不一致")
        drc_ok=client.run("return await eda.sch_Drc.check(true,false,false)")
        drc_detail=client.run("return await eda.sch_Drc.check(true,false,true)")
        if catalog_items:
            check_sources(args.out,catalog_items)
        if args.preview:
            args.preview.mkdir(parents=True,exist_ok=True)
            for kind in ("Svg","Png"):
                raw=client.run("""
const f=await eda.sch_ManufactureData[__CLI__.args.method]();
const b=new Uint8Array(await f.arrayBuffer());
let s='';
for(let i=0;i<b.length;i+=8192)s+=String.fromCharCode(...b.slice(i,i+8192));
return btoa(s);
""",method=f"get{kind}File")
                data=base64.b64decode(raw)
                if data[:2]==b"PK":
                    z=zipfile.ZipFile(io.BytesIO(data))
                    data=max([z.read(n) for n in z.namelist() if n.lower().endswith("."+kind.lower())],key=len)
                (args.preview/f"{args.out.name}.{kind.lower()}").write_bytes(data)
        print(json.dumps(dict(project=str(project),paper=size,fixedNoConnect=fixed,
                              drcPassed=drc_ok,findings=drc_detail),ensure_ascii=False))
        if not drc_ok:
            raise SystemExit(1)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        parser.error(str(exc))
    finally:
        client.close()


if __name__=="__main__":
    main()
