"""Resolve LCSC codes through the installed JLCEDA Pro client."""
import argparse
import csv
import json
import re
import subprocess
import time
import uuid
from pathlib import Path


def empty_project(path):
    """Create just the project and page headers. All devices come from the editor."""
    path.mkdir(parents=True, exist_ok=False)
    folder = path/"sch"/"Main"
    folder.mkdir(parents=True)
    def uid():
        return uuid.uuid4().hex[:16]
    board, sch, page = uid(), uid(), uid()
    stamp = int(time.time()*1000)
    meta = dict(source="", version=str(stamp), updateTime=stamp)
    profile = dict(boards={board:dict(uuid=board,title="Board1",zIndex=1)},
                   schematics={sch:dict(uuid=sch,name="Main",board=board,**meta)},
                   sheets={page:dict(uuid=page,title="Parts",schematic_uuid=sch,zIndex=1,**meta)},
                   pcbs={},panels={},blockSymbols={},simSchematics={},simulations={})
    project = path/(path.name+".eprj3")
    project.write_text(json.dumps(dict(name=path.name,format="folder",boards=[],profile=profile,
                                       config=dict(defaultSheet="",settings={}))),encoding="utf8")
    def document(kind,key,filename,**extra):
        records = [
            (dict(type="DOCHEAD"),dict(docType=kind,client=uid(),uuid=key,user={},editVersion="2.3.0",**meta)),
            (dict(type="META",id="META",ticket=2),dict(title=filename.stem,source="",**extra))]
        if kind=="SCH_PAGE":
            records.append((dict(type="CANVAS",id="CANVAS",ticket=3),dict(originX=0,originY=0)))
        filename.write_text("".join(json.dumps(h)+"||"+json.dumps(v)+"|\n" for h,v in records), encoding="utf8")
    document("SCH",sch,folder/"Main.ecfg",board=board,zIndex=None)
    document("SCH_PAGE",page,folder/"Parts.esch2",schematic=sch,zIndex=1)
    return project,page


def requests(codes, bom=None):
    items = []
    if bom:
        with bom.open(encoding="utf-8-sig", newline="") as f:
            rows = csv.DictReader(f)
            if not {"Ref","LCSC"} <= set(rows.fieldnames or ()):
                raise ValueError("BOM 至少需要 Ref、LCSC 列，每行一个位号")
            for row in rows:
                if row.get("Qty","1") == "0":
                    continue
                if row.get("Qty","1") != "1":
                    raise ValueError("请将合并数量拆为单个位号")
                items.append(dict(ref=(row["Ref"] or "").strip(),code=(row["LCSC"] or "").strip().upper(),
                                  mpn=(row.get("MPN") or "").strip()))
    refs = set()
    for item in items:
        ref = item["ref"]
        if not re.fullmatch(r"[A-Za-z]+[0-9]+",ref) or ref.upper() in refs:
            raise ValueError(f"位号无效或重复 {ref}")
        refs.add(ref.upper())
    items.extend(dict(ref="",code=c.upper(),mpn="") for c in codes)
    if not 1 <= len(items) <= 50:
        raise ValueError("一次需要 1 至 50 个器件")
    for item in items:
        if not re.fullmatch(r"C[1-9][0-9]*",item["code"]):
            raise ValueError(f"{item['ref']} 缺少有效立创 C 编号")
    return items


def select(items, hits):
    refs = {i["ref"].upper() for i in items if i["ref"]}
    for i in items:
        found = [h for h in hits if h["code"]==i["code"] and
                 (not i["mpn"] or h["mpn"]==i["mpn"])]
        if len(found)!=1:
            raise ValueError(f"{i['code']} {i['mpn']} 精确匹配 {len(found)} 条，已停止")
        h = found[0]
        if not all(h.get(k) for k in ("uuid","libraryUuid","symbol","footprint","mpn")):
            raise ValueError(f"{i['code']} 缺少可用的器件、符号、封装或型号")
        i.update(h)
        if not i["ref"]:
            prefix = re.sub("[^A-Za-z]","",h.get("prefix","")) or "X"
            n = 1
            while (prefix+str(n)).upper() in refs:
                n+=1
            i["ref"]=prefix+str(n)
            refs.add(i["ref"].upper())
    return items


LOOKUP = """
const raw=await eda.lib_Device.getByLcscIds(__CLI__.args.codes,undefined,true);
return raw.map(d=>{
    const a=d.otherProperty||{};
    return {code:a["Supplier Part"],mpn:a["Manufacturer Part"],prefix:a.Designator||"",
            vendor:a.Manufacturer,package:a["Supplier Footprint"],uuid:d.uuid,
            libraryUuid:d.libraryUuid,symbol:d.symbolUuid,footprint:d.footprintUuid,
            model:d.model3DUuid||"",modelName:d.model3DName||""};
});
"""

SEARCH = """
const {queries,limit}=__CLI__.args;
const sysLib=await eda.lib_LibrariesList?.getSystemLibraryUuid?.()||"0819f05c4eef4c71ace90d822a990e87";
const out={};
for(const q of queries){
    const hits=await eda.lib_Device.search(q,sysLib,undefined,undefined,limit||20)||[];
    out[q]=hits.map(d=>{
        const a=d.otherProperty||{};
        return {
            code:d.supplierId||a["Supplier Part"]||"",
            mpn:d.manufacturerId||a["Manufacturer Part"]||"",
            mfg:d.manufacturer||a["Manufacturer"]||"",
            prefix:a.Designator||"",
            package:a["Supplier Footprint"]||d.footprintName||"",
            footprintName:d.footprintName||"",
            cls:Array.isArray(d.classification)?d.classification:[],
            jlcClass:a["JLCPCB Part Class"]||"",
            value:a["Value"]||a["Capacitance"]||a["Resistance"]||"",
            tolerance:a["Tolerance"]||"",
            tempCoeff:a["Temperature Coefficient"]||"",
            voltage:a["Voltage Rated"]||a["Voltage-Supply(Max)"]||a["Overload Voltage (Max)"]||"",
            power:a["Power(Watts)"]||"",
            partType:a["Type"]||"",
            has3d:Boolean(d.model3DUuid||a["3D Model"]),
            model:d.model3DUuid||a["3D Model"]||"",
            modelName:d.model3DName||a["3D Model Title"]||"",
            uuid:d.uuid||"",
            libraryUuid:d.libraryUuid||"",
            symbol:d.symbolUuid||"",
            footprint:d.footprintUuid||"",
            description:d.description||a["Description"]||""
        };
    });
}
return out;
"""

PLACE = """
const {page,items}=__CLI__.args;
const current=await eda.dmt_SelectControl.getCurrentDocumentInfo();
if(current?.uuid!==page || (await eda.sch_PrimitiveComponent.getAll()).length)
    throw Error("目标页不匹配或已有器件");
const raw=await eda.lib_Device.getByLcscIds([...new Set(items.map(i=>i.code))],undefined,true);
for(const [index,item] of items.entries()){
    const found=raw.filter(d=>d.uuid===item.uuid && d.libraryUuid===item.libraryUuid &&
        d.otherProperty["Supplier Part"]===item.code && d.otherProperty["Manufacturer Part"]===item.mpn &&
        d.symbolUuid===item.symbol && d.footprintUuid===item.footprint);
    if(found.length!==1)throw Error(item.code+" 放置前复核失败");
    const c=await eda.sch_PrimitiveComponent.create(found[0],250+(index%4)*420,250+Math.floor(index/4)*420);
    if(!c || c.supplierId!==item.code)throw Error(item.code+" 放置失败");
    const updated=await eda.sch_PrimitiveComponent.modify(c.primitiveId,{designator:item.ref});
    if(updated?.designator!==item.ref)throw Error(item.ref+" 位号写入失败");
}
return await eda.sch_Document.save();
"""

READ = """
const rows=[];
for(const c of await eda.sch_PrimitiveComponent.getAll()){
    const pins=await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
    rows.push({ref:c.designator,mpn:c.manufacturerId,code:c.supplierId,
               symbol:c.symbol?.name,footprint:c.footprint?.name,
               pins:pins.map(p=>[p.pinNumber,p.pinName,p.x,p.y,p.rotation])});
}
return rows;
"""


class Editor:
    def __init__(self, exe):
        self.exe=str(exe)
        self.sid=None

    def call(self,*args):
        proc=subprocess.run([self.exe,*args],capture_output=True,timeout=150)
        if not proc.stdout.strip():
            raise ValueError(proc.stderr.decode("utf8","replace")[:400] or "客户端无返回")
        result=json.loads(proc.stdout)
        if not result.get("ok"):
            raise ValueError(result["error"]["message"])
        return result.get("value")

    def run(self,body,**args):
        return self.call("invoke","--session",self.sid,"--timeout","120000","--code",body,
                         "--args",json.dumps(args,ensure_ascii=False,separators=(",",":")))

    def open(self,project=None,page=None):
        options=["--path",str(project.resolve())] if project else []
        session=self.call("open","--headless",*options)
        if not session.get("headless"):
            raise ValueError("需要独立后台会话")
        self.sid=session["sessionId"]
        if page:
            for _ in range(5):
                tab=self.run("return await eda.dmt_EditorControl.openDocument(__CLI__.args.page)",page=page)
                if tab and tab.split("@")[0]==page:
                    return
                time.sleep(1)
            raise ValueError("无法激活新建图页")

    def close(self):
        if self.sid:
            try:
                self.call("session","close","--session",self.sid)
            finally:
                self.sid=None
                time.sleep(0.8)


def search_devices(queries, eda, *, limit=20, client=None):
    """Run one or more LCSC system-library searches inside a single JLCEDA Pro session."""
    unique = list(dict.fromkeys(str(q).strip() for q in queries if str(q).strip()))
    if not unique:
        return {}
    own = client is None
    if own:
        client = Editor(eda)
    try:
        if own:
            client.open()
        for attempt in range(6):
            try:
                return client.run(SEARCH, queries=unique, limit=int(limit)) or {}
            except ValueError as exc:
                if "尚未初始化" in str(exc) and attempt < 5:
                    time.sleep(1.5)
                    continue
                raise
    finally:
        if own:
            client.close()


def verify(items,rows):
    actual={r["ref"]:r for r in rows}
    if len(actual)!=len(rows) or set(actual)!={i["ref"] for i in items}:
        raise ValueError("重开后位号不一致")
    for i in items:
        r=actual[i["ref"]]
        if any(i[k]!=r.get(k) for k in ("code","mpn")) or not all(
            r.get(k) for k in ("symbol","footprint","pins")):
            raise ValueError(f"{i['ref']} 重开后器件或引脚不完整")
    return actual


def check_sources(folder,items):
    """Project UUIDs change on import. Compare the upstream source IDs instead."""
    documents = {}
    devices = {}
    current = None
    with (folder/"sch/Main/Parts.esch2").open(encoding="utf-8-sig") as source:
        for line in source:
            if "||" not in line:
                continue
            head,raw = line.split("||",1)
            kind = json.loads(head)["type"]
            if kind=="DOCHEAD":
                current=json.loads(raw.strip().removesuffix("|"))
            elif kind=="META" and current and current["docType"] in ("DEVICE","FOOTPRINT","SYMBOL"):
                body=json.loads(raw.strip().removesuffix("|"))
                key=body["source"].split("|")[0]
                documents[current["docType"],current["uuid"]]=key
                if current["docType"]=="DEVICE":
                    devices[key]=body["attributes"]
    for item in items:
        attr=devices.get(item["uuid"],{})
        for key in ("symbol","footprint"):
            if documents.get((key.upper(),attr.get(key.title())))!=item[key]:
                raise ValueError(f"{item['ref']} 的 {key} 来源与商城不一致")
        if item.get("model") and attr.get("3D Model","").split("|")[0]!=item["model"]:
            raise ValueError(f"{item['ref']} 未保留商城模型引用")


def main(argv):
    parser=argparse.ArgumentParser(prog="pcb_mini.py parts",description="调用嘉立创专业版商城库，默认只查询")
    parser.add_argument("codes",nargs="*")
    parser.add_argument("--bom",type=Path)
    parser.add_argument("--eda",default="lceda-pro",help="嘉立创专业版客户端路径")
    parser.add_argument("--out",type=Path,help="新建未接线选料工程，目录必须不存在")
    args=parser.parse_args(argv)
    client=Editor(args.eda)
    try:
        items=requests(args.codes,args.bom)
        if args.out and args.out.exists():
            raise ValueError("输出目录已存在，请换一个新目录")
        client.open()
        hits=client.run(LOOKUP,codes=list(dict.fromkeys(i["code"] for i in items)))
        select(items,hits)
        for i in items:
            print(i["ref"],i["code"],i["mpn"],i.get("package",""),i["modelName"] or "无模型名称")
        if not args.out:
            return
        client.close()
        project,page=empty_project(args.out)
        client.open(project,page)
        if client.run(PLACE,page=page,items=[{k:i[k] for k in (
            "ref","code","mpn","uuid","libraryUuid","symbol","footprint")} for i in items]) is not True:
            raise ValueError("编辑器未确认保存成功")
        client.close()
        client.open(project,page)
        data=verify(items,client.run(READ))
        check_sources(args.out,items)
        for ref,row in data.items():
            print(ref,row["footprint"],len(row["pins"]),"pins")
        report=dict(catalog=items,placed=data)
        (args.out/"parts.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print("已重开核对，未接线",project)
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    finally:
        client.close()
