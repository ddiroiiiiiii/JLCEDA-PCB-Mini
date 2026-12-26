"""Read-only pin comparison and line-segment evidence. Never infer connectivity."""
from collections import defaultdict
from shapely import LineString, Polygon, box, union_all
from pcb_mini import number
from src.space.pcb_space import MIL, EPS
from src.parts.selection import positive


def pin_check(data, cfg):
    part = next((c for c in data["components"] if c["designator"] == cfg["ref"]), None)
    if part is None or part.get("availability", {}).get("pads","available") != "available":
        raise ValueError("指定连接器不存在或焊盘未采集")
    actual = defaultdict(list)
    for pad in part["pads"]:
        pin = str(pad["padNumber"])
        net = pad.get("net")
        actual[pin].append(None if pad.get("netAmbiguous") or not net else net)
    expected = cfg.get("expected", {})
    if not isinstance(expected, dict):
        raise ValueError("expected 应为脚号到网络的映射")
    results = []
    for pin in sorted(set(actual)|set(expected), key=lambda k: (len(k),k)):
        values = actual.get(pin, [])
        want = expected.get(pin)
        got = values[0] if len(values) == 1 else None
        if pin not in actual:
            status = "缺脚"
        elif not got or not want:
            status = "待核实"
        else:
            status = "一致" if want == got else "错配"
        results.append([cfg["ref"], pin, want, got, status])
    return ("FPC 引脚对照", "按物理脚号比较。空网、重号和未提供对端定义的脚待核实，不推断 NC 或排线方向。",
            ["位号","脚号","对端要求","本板网络","结果"],results)


def rectangle(coords):
    x,y,u,v = map(number,coords)
    if x >= u or y >= v:
        raise ValueError("区域坐标顺序错误")
    return box(x,y,u,v)


def routing(data, cfg):
    copper = data.get("copper", {})
    availability = copper.get("availability", {})
    known = (data.get("availability",{}).get("copper","available") == "available"
             and availability.get("routing") == "available" and "lines" in copper)
    via_known = availability.get("vias") == "available" and "vias" in copper
    planes = {}
    for layer, spec in cfg.get("ground", {}).items():
        poly = Polygon([(number(x),number(y)) for x,y in spec["outline"]])
        if not poly.is_valid or poly.area <= EPS:
            raise ValueError("参考地投影无效")
        planes[int(layer)] = poly.difference(union_all([rectangle(a) for a in spec.get("voids",[])]))
    zones = [(z["name"],z["layer"],rectangle(z["box"])) for z in cfg.get("forbidden",[])]
    rows, pairs, totals = [], [], {}
    nets = cfg["priority"]
    if not nets or len(nets) != len(set(nets)) or any(not isinstance(n,str) or not n for n in nets):
        raise ValueError("优先网络必须非空且唯一")
    for i, net in enumerate(nets,1):
        lines = [x for x in copper.get("lines",[]) if x["net"] == net] if known else []
        vias = [v for v in copper.get("vias",[]) if v["net"] == net] if via_known else []
        complete = bool(lines and copper.get("arcsAvailable") and "arcs" in copper
                        and not any(a["net"] == net for a in copper["arcs"]))
        layers, widths, blocked, gaps, length = set(), [], set(), 0, 0.
        for line in lines:
            layer = line["layer"]
            layers.add(layer)
            path = LineString([(MIL*number(line[end+"X"]),MIL*number(line[end+"Y"]))
                               for end in ("start","end")])
            width = MIL*positive(line["lineWidth"])
            widths.append(width)
            length += path.length
            region = path.buffer(width/2)
            for name, side, zone in zones:
                if side in (layer,"*") and region.intersects(zone):
                    blocked.add(name)
            if layer in planes and not planes[layer].covers(region):
                gaps += 1
        for via in vias:
            from shapely import Point
            disc = Point(number(via["x"])*MIL,number(via["y"])*MIL).buffer(positive(via["diameter"])*MIL/2)
            for name, side, zone in zones:
                if side == "*" and disc.intersects(zone):
                    blocked.add(name)
        if complete:
            totals[net] = length
        ground = (f"{gaps} 段投影缺口" if gaps else
                  "投影覆盖" if complete and layers <= planes.keys() else "未知")
        keep = ("、".join(sorted(blocked)) if blocked else
                "未发现" if complete and via_known and zones and all(z[1]=="*" for z in zones) else "未知")
        rows.append([i,net,",".join(map(str,sorted(layers))) or None,
                     len(lines) if known else None,round(length,4) if complete else None,
                     round(min(widths),4) if widths else None,len(vias) if via_known else None,
                     keep,ground,cfg.get("advice",{}).get(net)])
    for pair in cfg.get("pairs",[]):
        a,b = pair["nets"]
        if a == b or a not in nets or b not in nets:
            raise ValueError("差分网络对配置错误")
        limit = pair.get("limit_mm")
        if limit is not None and number(limit)<0:
            raise ValueError("阈值不得为负")
        delta = abs(totals[a]-totals[b]) if a in totals and b in totals else None
        status = ("待复核" if delta is None or limit is None else
                  "超限" if delta > limit+EPS else "阈值内")
        pairs.append([a,b,round(delta,4) if delta is not None else None,limit,status])
    sections = [("关键走线", "按配置顺序。直段总长包含分支，不含过孔。无完整直线数据或含圆弧时不报总长。参考地仅校验所给投影，未证明电气连续。",
                 ["顺序","网络","层","直段","总长 mm","最小宽 mm","过孔","禁区命中","参考地","建议"], rows)]
    if pairs:
        sections.append(("差分对复核", "仅比较各网直段总长差。多分支、串阻及引脚路径需单独核实，不能当作端到端时延或阻抗结论。",
                         ["正端","负端","差值 mm","阈值 mm","结果"],pairs))
    return sections
