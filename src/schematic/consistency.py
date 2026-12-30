"""Compare device links in a single-board EasyEDA Pro export, without extraction."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from html import escape
from pathlib import Path
import json
import re
from zipfile import ZipFile, BadZipFile

MAX_BYTES = 64 * 1024 * 1024


def documents(path):
    if path.suffix.lower()==".epru":
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("源码超过 64 MiB")
        payload=path.read_bytes()
    else:
        with ZipFile(path) as z:
            files=[f for f in z.infolist() if f.filename.lower().endswith(".epru")]
            if len(files)!=1 or files[0].file_size>MAX_BYTES:
                raise ValueError("归档需含唯一且不超过 64 MiB 的 .epru")
            payload=z.read(files[0])
    docs={}
    current=None
    for i,line in enumerate(payload.decode("utf-8-sig").splitlines(),1):
        if not line.strip():
            continue
        a,b=line.split("||",1)
        h=json.loads(a)
        kind=h["type"]
        if kind=="DOCHEAD":
            header=json.loads(b.rstrip("|"))
            uid=header["uuid"]
            if (header["docType"],uid) in docs:
                raise ValueError("文档标识重复")
            current={}
            docs[header["docType"],uid]=current
        elif current is None:
            raise ValueError(f"第 {i} 行缺少文档头")
        elif kind in {"META","COMPONENT","ATTR"}:
            key=(kind,h["id"])
            body=json.loads(b.rstrip("|") or "null")
            if body is None:
                current.pop(key,None)
            else:
                current[key]=body
    return docs


def records(doc):
    parts={k:dict(v.get("attrs") or {}) for (kind,k),v in doc.items() if kind=="COMPONENT"}
    for (kind,_),v in doc.items():
        if kind=="ATTR" and v.get("parentId") in parts:
            parts[v["parentId"]][v["key"]]=v.get("value")
    return list(parts.values())


def value_key(value):
    text=str(value).strip().replace("μ","u").replace("µ","u").replace(" ","")
    match=re.fullmatch(r"(\d+(?:\.\d+)?)([pnumkM]?)(F|H|Ω)",text)
    if not match:
        return text
    amount,scale,unit=match.groups()
    return Decimal(amount).scaleb({"p":-12,"n":-9,"u":-6,"m":-3,"":0,"k":3,"M":6}[scale]),unit


def inspect_project(path):
    docs=documents(path)
    groups=defaultdict(dict)
    for (kind,uid),doc in docs.items():
        groups[kind][uid]=doc
    def meta(doc):
        return doc.get(("META","META"),{})
    if len(groups["PCB"])!=1 or len(groups["SCH"])!=1:
        raise ValueError("目前只支持一个 PCB 绑定一个原理图的工程")
    pcb=next(iter(groups["PCB"].values()))
    sid,sch=next(iter(groups["SCH"].items()))
    if not meta(pcb).get("board") or meta(sch).get("board")!=meta(pcb)["board"]:
        raise ValueError("PCB 和原理图绑定不一致")
    pages=[doc for doc in groups["SCH_PAGE"].values() if meta(doc).get("schematic")==sid]
    if not pages:
        raise ValueError("无绑定的原理图页")
    def inventory(docs):
        refs=defaultdict(list)
        for doc in docs:
            for r in records(doc):
                ref=str(r.get("Designator") or "").strip()
                if ref:
                    refs[ref].append(r)
                elif r.get("Unique ID"):
                    raise ValueError("存在带唯一 ID 但缺失位号的器件")
        if not refs:
            raise ValueError("未读到带位号器件")
        return refs
    left,right=inventory(pages),inventory([pcb])
    def details(r):
        link=r.get("DeviceName") or {}
        if isinstance(link,str):
            link=json.loads(link)
        uid=r.get("Device") or link.get("uuid")
        library=meta(groups["DEVICE"].get(uid,{}))
        attr=library.get("attributes") or {}
        fp=r.get("Footprint") or attr.get("Footprint")
        title=attr.get("Manufacturer Part") or library.get("title") or link.get("name")
        return {"器件标识":uid,"型号":title,"实例值":r.get("Value"),"库值":attr.get("Value"),
                "封装":fp,"物料号":attr.get("Supplier Part"),"唯一ID":r.get("Unique ID"),
                "链接矛盾":bool(uid and link.get("uuid") and uid!=link["uuid"])}
    issues,overview=[],[]
    for ref in sorted(set(left)|set(right)):
        a,b=left.get(ref,[]),right.get(ref,[])
        if len(a)!=1 or len(b)!=1:
            status="位号重复" if len(a)>1 or len(b)>1 else "仅 PCB" if not a else "仅原理图"
            issues.append([ref,status,f"{len(a)} 件",f"{len(b)} 件","检查多单元或不转板设置"])
            overview.append([ref,status,None,None,None,None,None,None])
            continue
        x,y=details(a[0]),details(b[0])
        start=len(issues)
        for key in ("唯一ID","器件标识","型号","实例值","库值","封装","物料号"):
            u,v=x[key],y[key]
            if u and v and (value_key(u)!=value_key(v) if key.endswith("值") else u!=v):
                issues.append([ref,key,u,v,"两侧不同"])
        for name,p in (("原理图",x),("PCB",y)):
            if p["链接矛盾"]:
                issues.append([ref,"链接矛盾",x["器件标识"],y["器件标识"],name+" 内两处标识不符"])
            if p["实例值"] and p["库值"] and value_key(p["实例值"])!=value_key(p["库值"]):
                issues.append([ref,"实例与库值",x["实例值"],y["实例值"],f'{name} 库值 {p["库值"]}，核实是否有意覆盖'])
        status="有差异" if len(issues)>start else "已比字段相符"
        if status!="有差异" and not all(p[k] for p in (x,y) for k in ("器件标识","唯一ID","封装","型号")):
            status="待核实"
        overview.append([ref,status,x["型号"],y["型号"],x["实例值"],y["实例值"],x["库值"],y["库值"]])
    counts=Counter(row[1] for row in overview)
    n=len({r[0] for r in issues})
    note=f'原理图 {len(left)} 个位号 · PCB {len(right)} 个位号 · {n} 个差异位号 · {counts["待核实"]} 个关键字段不完整。'
    return [("器件一致性",note+"仅比对属性，未逐网检查。库值与实例不同可能来自有意覆盖，请核对设计要求及 BOM。",
             ["位号","字段","原理图","PCB","说明"],issues),
            ("逐项清单","相符仅指两端均有值且已比对的字段。空白不作一致性证据。仅按唯一位号配对，不合并重复位号。",
             ["位号","状态","原理图型号","PCB 型号","原理图值","PCB 值","原理图库值","PCB 库值"],overview)]


def render_html(sections):
    chunks = []
    for title, note, headers, rows in sections:
        head = "".join(f"<th>{escape(str(x))}</th>" for x in headers)
        body = "".join(
            "<tr>" + "".join(f"<td>{escape('未知' if v is None else str(v))}</td>" for v in row) + "</tr>"
            for row in rows
        ) or f'<tr><td colspan="{len(headers)}">无可列出的记录</td></tr>'
        chunks.append(
            f"<section><h2>{escape(title)}</h2><p>{escape(note)}</p>"
            f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>"
        )
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
        '<title>原理图与 PCB 一致性 · JLCEDA-PCB-Mini</title><style>'
        "body{max-width:1180px;margin:3% auto;background:#eff3f6;color:#13354b;font:15px/1.55 sans-serif}"
        "header,section{padding:20px 26px;border-radius:14px;margin:16px;background:white;overflow:auto}"
        "header{background:#123750;color:#fff}h1,h2{margin:0}p{color:#536675}"
        "table{width:100%;text-align:left;border-collapse:collapse;white-space:nowrap}"
        "th{background:#e2f4ef}td,th{padding:9px 12px;border-bottom:1px solid #e6ecf0}"
        "</style><header>JLCEDA-PCB-Mini / 只读分析<h1>原理图与 PCB 一致性</h1></header>"
        + "".join(chunks)
        + "</html>"
    )


def export(path,out):
    result=inspect_project(path)
    html=render_html(result)
    out.mkdir(parents=True,exist_ok=False)
    (out/"consistency.html").write_text(html,encoding="utf8")
    (out/"consistency.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    return result[0][1].split("仅比对")[0],[out/"consistency.html"]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    try:
        msg,files=export(args.archive,args.out)
        print(msg,files[0])
    except (OSError,ValueError,KeyError,AttributeError,TypeError,BadZipFile) as exc:
        parser.error(str(exc))
