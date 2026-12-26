"""Geometry checks for the flat, rectangular DF-Pill prototype only."""
import re
from pathlib import Path
from itertools import combinations
from shapely.geometry import LineString, Point, box

def verify(path):
    text = path.read_text("utf8")
    nets = dict(re.findall(r'^\(net (\d+) "([^"]*)"\)',text,re.M))
    items = []
    pins = {}
    outline = []
    def xy(line, field):
        return tuple(map(float,re.search(r"\("+field+r" ([\d.-]+) ([\d.-]+)\)",line).groups()))
    for line in text.splitlines():
        kind = line.split()[0]
        if kind == "(module":
            origin = xy(line,"at")
        elif kind == "(fp_text" and "reference" in line:
            ref = line.split()[2]
        elif kind == "(pad":
            a,b = xy(line,"at")
            x,y = origin[0]+a,origin[1]+b
            w,h = xy(line,"size")
            n = nets[line.split("(net ")[1].split()[0]]
            pins[ref+"."+line.split()[1]] = n
            items.append((n,"F",box(x-w/2,y-h/2,x+w/2,y+h/2)))
        elif kind in ("(segment","(via"):
            n = nets[re.search(r"\(net (\d+)\)",line)[1]]
            if kind == "(segment":
                geom = LineString([xy(line,"start"),xy(line,"end")])
                items.append((n,re.search(r"\(layer ([FB])",line)[1],geom.buffer(float(line.split("(width ")[1].split(")")[0])/2)))
            else:
                items.append((n,"*",Point(xy(line,"at")).buffer(float(line.split("(size ")[1].split(")")[0])/2)))
        elif kind == "(gr_line":
            outline.append((xy(line,"start"),xy(line,"end")))
    corners = [(0,0),(25,0),(25,40),(0,40),(0,0)]
    if outline!=list(zip(corners,corners[1:])) or len(pins)!=91:
        raise ValueError(("板框或焊盘数量变化",len(pins)))
    edge = min(min(a,b,25-c,40-d) for _,_,g in items for a,b,c,d in [g.bounds])
    if edge < .25:
        raise ValueError("铜到板边不足 0.25 mm")
    groups = list(range(len(items)))
    gap = 100
    for i,j in combinations(range(len(items)),2):
        a,z,g = items[i]
        b,w,h = items[j]
        if z!=w and "*" not in (z,w):
            continue
        d = g.distance(h)
        if a!=b:
            gap = min(d,gap)
            if d < .15-1e-7:
                raise ValueError((a,b,d,g.bounds,h.bounds))
        elif not d:
            old,new = groups[j],groups[i]
            groups = [new if k==old else k for k in groups]
    for n in set(pins.values()):
        if len({groups[i] for i,item in enumerate(items) if item[0]==n})!=1:
            raise ValueError("断网 "+n)
    return pins,gap,edge

if __name__=="__main__":
    from src.schematic.circuit_check import crosscheck
    folder = Path(__file__).resolve().parents[2]/"hardware/DF-Pill"
    pins,gap,edge = verify(folder/"mini.kicad_pcb")
    parts,nc = crosscheck(folder,pins)
    print(f"{parts} references matched, {nc} intentionally unused pins")
    print(f"{len(pins)} pads, {len(set(pins.values()))} nets, gap {gap:.4f} mm, edge {edge:.4f} mm")
