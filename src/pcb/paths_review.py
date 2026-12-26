"""Measure unique paths through named series parts, not whole branched nets."""
from collections import defaultdict
from math import dist
from shapely import LineString, union_all, get_parts
from pcb_mini import number

MIL = .0254
PAD_EPS_MM = .002


def xy(obj, key=""):
    return tuple(number(obj[key+axis])*MIL for axis in ("XY" if key else "xy"))


def pad(data, address):
    ref, pin = address.rsplit(".", 1)
    part = next((c for c in data["components"] if c["designator"] == ref), None)
    if not part or part.get("availability",{}).get("pads","available") != "available":
        raise ValueError(f"{ref} 焊盘不可用")
    found = [p for p in part["pads"] if str(p["padNumber"]) == pin]
    if len(found)!=1 or found[0].get("netAmbiguous") or not found[0].get("net"):
        raise ValueError(f"{address} 脚号或网络不明确")
    return found[0]


def measure(data, start, end):
    a,b = pad(data,start),pad(data,end)
    net = a["net"]
    if net!=b["net"] or a["layer"] != b["layer"]:
        raise ValueError(f"{start} 和 {end} 不在同网同层")
    c = data.get("copper",{})
    avail = c.get("availability",{})
    if (data.get("availability",{}).get("copper","available")!="available"
            or not c.get("arcsAvailable") or not all(k in c for k in ("arcs","vias","lines"))
            or any(avail.get(k)!="available" for k in ("routing","vias"))):
        raise ValueError("铜层采集不完整")
    if any(x["net"]==net for k in ("arcs","vias") for x in c[k]):
        raise ValueError(f"{net} 含弧线或过孔")
    lines = [LineString([xy(s,"start"),xy(s,"end")]) for s in c["lines"]
             if s["net"]==net and s["layer"]==a["layer"]]
    graph = defaultdict(set)
    for segment in get_parts(union_all(lines)):
        coords = list(segment.coords)
        for u,v in zip(coords,coords[1:]):
            graph[u].add(v)
            graph[v].add(u)

    def locate(p):
        hits = [v for v in graph if dist(v,xy(p))<=PAD_EPS_MM]
        if len(hits)!=1:
            raise ValueError(f"{net} 焊盘中心未唯一匹配线节点")
        return hits[0]

    src,dst = locate(a),locate(b)
    if src == dst:
        raise ValueError("起终点重合")
    seen = {src:0.0}
    todo = [(src,None)]
    while todo:
        v, parent = todo.pop()
        for u in graph[v]:
            if u == parent:
                continue
            if u in seen:
                raise ValueError(f"{net} 存在回路")
            seen[u] = seen[v]+dist(u,v)
            todo.append((u,v))
    if dst not in seen:
        raise ValueError(f"{net} 两端未接通")
    return net,seen[dst]


def chain(data, endpoints):
    if not isinstance(endpoints,list) or len(endpoints)<2 or len(endpoints)%2:
        raise ValueError("路径需成对列出每段的起脚、终脚")
    if len(endpoints)!=len(set(endpoints)):
        raise ValueError("路径脚位重复")
    for a,b in zip(endpoints[1::2],endpoints[2::2]):
        if a.rsplit(".",1)[0]!=b.rsplit(".",1)[0]:
            raise ValueError("串接器件两侧位号不同")
    lengths = [measure(data,a,b) for a,b in zip(endpoints[::2],endpoints[1::2])]
    if len(set(n for n,_ in lengths))!=len(lengths):
        raise ValueError("路径包含重复网络")
    return sum(v for _,v in lengths), " + ".join(f"{n} {v:.4f}" for n,v in lengths)


def paths(data, configs):
    rows = []
    for pair in configs:
        values = []
        for sign in ("positive","negative"):
            spec = pair[sign]
            try:
                value,desc = chain(data,spec)
            except ValueError as e:
                value,desc = None,str(e)
            values.append((value,desc))
        (a,da),(b,db) = values
        delta = None if a is None or b is None else round(abs(a-b),4)
        rows.append([pair["name"],da,None if a is None else round(a,4),
                     db,None if b is None else round(b,4),delta])
    return ("指定引脚路径", "单位 mm。仅累加已指定的唯一同层铜线，跳过串接器件本体。焊盘中心匹配半径 0.002 mm，不计时延、阻抗或焊盘内部长度修正。",
            ["路径","正端分段","正端合计","负端分段","负端合计","长度差"],rows)
