"""Bounded rigid translations of selected parts. Geometry only, no board edits."""
from math import hypot
from shapely import box, Point, Polygon
from shapely.affinity import translate
from pcb_mini import number
from src.space.pcb_space import EPS
from src.parts.selection import positive


def zone(spec):
    if "hole" in spec:
        x,y,r = map(number, spec["hole"])
        return Point(x,y), positive(r)
    x,y,u,v = map(number, spec["box"])
    if x >= u or y >= v:
        raise ValueError("禁区坐标顺序错误")
    return box(x,y,u,v), 0


def layout(board, raw, cfg):
    outline = Polygon(board["outline"])
    components = {p["ref"]: p for p in board["parts"]}
    movable = set(cfg["move"])
    if not movable or not movable <= components.keys():
        raise ValueError("移动组为空或位号不存在")
    for c in raw["components"]:
        if c["designator"] in movable and c.get("locked"):
            raise ValueError("锁定器件不可加入移动组")
    fixed = set(cfg.get("fixed", []))
    if movable & fixed or not fixed <= components.keys():
        raise ValueError("固定接口配置错误")
    gap = number(cfg["clearance_mm"])
    step = positive(cfg["step_mm"])
    radius = positive(cfg["radius_mm"])
    if gap < 0 or radius/step > 32:
        raise ValueError("净距不得为负，每方向最多 32 步")
    objects = [(ref,p["side"],box(*p["bounds"]),0,ref,False) for ref,p in components.items()]
    for z in cfg.get("zones", []):
        owner, side = z.get("owner"), z.get("side","*")
        if side not in ("T","B","*") or (owner is not None and owner not in components):
            raise ValueError("禁区面别或归属错误")
        shape, r = zone(z)
        objects.append((z["name"], side, shape, r, owner, True))

    def inspect(dx,dy):
        shapes = [translate(s, dx, dy) if owner in movable else s
                  for _,_,s,_,owner,_ in objects]
        issues = []
        for i,(ref,side,_,r,owner,is_zone) in enumerate(objects):
            a = shapes[i]
            if not is_zone and not outline.covers(a):
                issues.append((ref, "板边", "越界", owner in movable))
            for j in range(i):
                other,face,_,radius2,owner2,zone2 = objects[j]
                if side != face and "*" not in (side,face):
                    continue
                if (owner and owner == owner2) or (owner not in movable and owner2 not in movable):
                    continue
                if is_zone and zone2 and not (owner or owner2):
                    continue
                b = shapes[j]
                dist = a.distance(b) - r - radius2
                if dist < gap-EPS or (dist <= EPS and a.intersection(b).area > EPS):
                    issues.append((ref,other,"冲突",True))
        return [list(x[:3]) for x in issues if x[3]]

    before = inspect(0,0)
    n = int(radius/step+EPS)
    candidates = sorted((hypot(i,j)*step,i,j) for i in range(-n,n+1) for j in range(-n,n+1)
                        if hypot(i,j)*step <= radius+EPS)
    options = []
    for distance,i,j in candidates:
        dx,dy = step*i,step*j
        if distance and inspect(dx,dy):
            continue
        if not distance and before:
            continue
        coords = " · ".join(f"{ref} ({components[ref]['x']+dx:.3f}, {components[ref]['y']+dy:.3f})"
                            for ref in sorted(movable))
        options.append([len(options)+1, round(dx,5), round(dy,5), round(distance,5), coords])
        if len(options) == 3:
            break
    summary = "按位移从小到大，最多三组。" if options else "给定网格内无解，请调整约束或扩大搜索范围。"
    return [
        ("移动组原位置", f"仅复核 {', '.join(sorted(movable))} 及随动禁区。包围盒间净距 {gap:g} mm，板边仅检查越界。",
         ["对象","相邻对象","判定"], before),
        ("平移候选", summary+"不旋转、不改线。未提供的安装孔、装配空间和电气约束未参与。移动后仍须复核布线。",
         ["序号","ΔX mm","ΔY mm","位移 mm","新锚点 (mm)"],options)]
