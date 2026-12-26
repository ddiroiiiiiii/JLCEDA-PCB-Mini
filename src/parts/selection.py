"""Evidence-based candidate comparison. Dimensions in mm, limits inclusive."""
from pcb_mini import number
from pathlib import Path
import csv


def builtin():
    table = {}
    with Path(__file__).resolve().parents[2].joinpath("catalog").joinpath("mlcc.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            code = row["mpn"]
            if code in table:
                raise ValueError("规格库型号重复")
            table[code] = dict(
                function="MLCC", footprint=row["size"],
                pins={"1":"端子","2":"端子"},
                length=float(row["length_mm"]), width=float(row["width_mm"]),
                height_max=float(row["height_max_mm"]),
                exact={"容量_uF":float(row["cap_uF"]), "温度特性":row["dielectric"]},
                min={"额定电压_V":float(row["rated_V"])},
                max={"容差_%":float(row["tolerance_pct"])},
                source=f"https://product.samsungsem.com/mlcc/{code[:-1]}.do")
    return table





def positive(value):
    if number(value) <= 0:
        raise ValueError("尺寸或额定参数必须大于 0")
    return value


def area(spec):
    return positive(spec["length"]) * positive(spec["width"])


def compare(old, new, limit):
    if not old.get("source") or not new.get("source"):
        return "待核实", "缺少规格来源"
    if not old.get("function") or not new.get("function"):
        return "待核实", "功能不明"
    if old["function"] != new["function"]:
        return "排除", "功能不符"
    reasons, missing = [], []
    for key, mode in (("exact", "eq"), ("min", "ge"), ("max", "le")):
        for field, required in old.get(key, {}).items():
            value = new.get(key, {}).get(field)
            if value is None or required is None:
                missing.append(field)
            elif mode == "eq" and value != required:
                reasons.append(f"{field} 不符")
            elif mode == "ge" and number(value) < number(required):
                reasons.append(f"{field} 不足")
            elif mode == "le" and number(value) > number(required):
                reasons.append(f"{field} 过大")
    if not any(old.get(k) for k in ("exact", "min", "max")):
        missing.append("电气要求")
    if new.get("height_max") is None:
        missing.append("最大高度")
    elif positive(new["height_max"]) > limit:
        reasons.append("超高")
    if reasons:
        return "排除", "、".join(reasons)
    for key in ("footprint", "pins", "width", "length"):
        if not old.get(key) or not new.get(key):
            missing.append(key)
    if missing:
        return "待核实", "缺少 " + "、".join(missing)
    if sorted(old["pins"].values()) != sorted(new["pins"].values()):
        return "排除", "引脚功能集合不同"
    if new["pins"] != old["pins"]:
        return "调整接线", "引脚顺序变化，复核焊盘"
    if new["footprint"] != old["footprint"]:
        return "改焊盘", "封装不同"
    return "同封装候选", "核对实物和焊盘图"


def selection(board, config):
    catalog = builtin() if config.get("builtin") is True else {}
    catalog.update(config.get("catalog", {}))
    if not catalog:
        raise ValueError("规格目录为空")
    limit = positive(config["limit_mm"])
    rows, ranked, matched = [], [], 0
    for p in sorted(board["parts"], key=lambda x: -x["area"]):
        mpn = p["device"]
        old = catalog.get(mpn)
        height = old.get("height_max") if old else None
        state = ("未知" if height is None else
                 "超高" if positive(height) > limit else "限高内")
        ranked.append([p["ref"], mpn, p["footprint"], round(p["area"], 4), height, state, old.get("source") if old else None])
        if not old:
            continue
        matched += 1
        for code, new in catalog.items():
            if code == mpn or new.get("function") != old.get("function"):
                continue
            status, reason = compare(old, new, limit)
            delta = None
            if all(s.get(k) for k in ("length", "width") for s in (old, new)):
                delta = round(area(old) - area(new), 5)
            if config.get("smaller_only") and delta is not None and delta <= 0:
                continue
            rows.append([p["ref"], code, status, reason, new.get("height_max"),
                         delta, new.get("source")])
    order = ["同封装候选", "改焊盘", "调整接线", "待核实", "排除"]
    rows.sort(key=lambda r: (order.index(r[2]), r[5] is None, -(r[5] or 0)))
    return [
        ("候选比较", f"限高 {limit:g} mm · 匹配 {matched}/{len(ranked)} 件。正值为标称本体面积节省，不等同于板面积。仅比较已列参数，需复核偏压、温升、实际电气性能和焊盘。",
         ["位号","候选","判定","依据","最大高 mm","节省 mm²","来源"], rows),
        ("器件清单", "按现有包围盒面积降序。高度为本体上限，不含装配余量。",
         ["位号","型号","封装","包围盒 mm²","最大高 mm","高度","原件来源"], ranked)]
