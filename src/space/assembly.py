"""Mechanical envelope checks for the fixed single-sided Mini design."""
import csv
from itertools import combinations
from pathlib import Path

from kiutils.utils.sexpr import parse_sexp
from shapely.geometry import box
from shapely.ops import unary_union


def field(item,key):
    return next(t for t in item if isinstance(t,list) and t[0]==key)


def check_assembly(folder, joint=0.20, wire=3.0, underside=0.20):
    with (folder/"bom.csv").open(encoding="utf-8-sig") as f:
        rows = {r["Ref"]:r for r in csv.DictReader(f)}
    pcb = parse_sexp((folder/"mini.kicad_pcb").read_text("utf8"))
    thickness = float(field(field(pcb,"general"),"thickness")[1])
    if thickness!=1 or min(joint,wire,underside)<0:
        raise ValueError("仅核算 1 mm 板及非负装配余量")
    bodies, heights = {}, {}
    for m in pcb:
        if m[0]!="module":
            continue
        ref=field(m,"fp_text")[2]
        r=rows[ref]
        if field(m,"layer")[1]!="F.Cu" or len(field(m,"at"))!=3:
            raise ValueError(f"{ref} 非顶面或有旋转")
        x,y=map(float,field(m,"at")[1:])
        land=[]
        for pad in (p for p in m if p[0]=="pad"):
            a,b=map(float,field(pad,"at")[1:])
            w,h=map(float,field(pad,"size")[1:])
            land.append(box(x+a-w/2,y+b-h/2,x+a+w/2,y+b+h/2))
        if ref.startswith("J"):
            bodies[ref]=unary_union(land).envelope
            continue
        height=float(r["MaxHeight_mm"])
        if not r["MPN"] or not r["LCSC"] or not 0<height<=5:
            raise ValueError(f"{ref} 订货或高度信息不完整")
        heights[ref]=height
        if ref=="U2":
            w=h=9.2
        else:
            w,h=1.7,.9
            if land[0].centroid.x==land[1].centroid.x:
                w,h=h,w
        bodies[ref]=unary_union(land+[box(x-w/2,y-h/2,x+w/2,y+h/2)]).envelope
    if bodies.keys()!=rows.keys():
        raise ValueError("装配位号不全")
    gap,a,b=min((bodies[a].distance(bodies[b]),a,b) for a,b in combinations(bodies,2))
    if gap<=0 or any(not box(0,0,25,40).covers(g) for g in bodies.values()):
        raise ValueError("器件包络相交或越界")
    high=max(heights,key=heights.get)
    bare=round(thickness*1.10+heights[high]+joint,3)
    total=round(thickness*1.10+max(heights[high]+joint,wire)+underside,3)
    if total>5:
        raise ValueError(f"超出 5 mm 总高限制，预算 {total:g} mm")
    return high,bare,total,round(gap,4),a,b


if __name__=="__main__":
    high,bare,total,gap,a,b=check_assembly(Path(__file__).resolve().parents[2]/"hardware/DF-Pill")
    print(f"{high}: populated {bare:g} mm; wired budget {total:g} mm; min XY gap {gap:g} mm ({a}, {b})")
