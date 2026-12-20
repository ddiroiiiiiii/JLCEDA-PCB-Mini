"""Reproduce the public examples, including changed conditions."""
import argparse
import json
from pathlib import Path
from pcb_space import read_json
from review import review, render

BASE = Path(__file__).resolve().parent/"examples"


def scenarios():
    notch = read_json(BASE/"notch.json")
    traces = read_json(BASE/"traces.json")
    spec = read_json(BASE/"select.json")
    yield "01-selection", review(notch,spec)
    spec["selection"]["limit_mm"] = .75
    yield "02-height", review(notch,spec)
    plan = read_json(BASE/"layout.json")
    yield "03-layout", review(notch,plan)
    plan["layout"]["radius_mm"] = .25
    yield "04-radius", review(notch,plan)
    nets = read_json(BASE/"nets.json")
    yield "05-signals", review(traces,nets)
    nets["fpc"]["expected"].update({"2":"SCL","3":"SDA"})
    yield "06-pinmap", review(traces,nets)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    folder = parser.parse_args().out
    if folder.exists():
        parser.error("输出路径已存在，请选新目录")
    generate(folder, print)


def generate(folder, log=lambda *args: None):
    folder.mkdir(parents=True)
    from demo_index import index
    cases = list(scenarios())
    for name, sections in cases:
        page = render(sections)
        if name.startswith(("03","04")):
            page = render(sections,read_json(BASE/"notch.json"),read_json(BASE/"layout.json"))
        (folder/(name+".html")).write_text(page,encoding="utf8")
        (folder/(name+".json")).write_text(json.dumps(sections,ensure_ascii=False,indent=2),encoding="utf8")
        if name.startswith(("01","02")):
            msg = "  ".join(f"{r[1]} {r[2]}" for r in sections[0][3])
        elif name.startswith(("03","04")):
            opts = sections[1][3]
            msg = f"原位置 {len(sections[0][3])} 项，候选 {len(opts)} 组"
            msg += f"，首选平移 {opts[0][1:3]} mm" if opts else "，网格内无解"
        else:
            bad = [p[1] for p in sections[0][3] if p[-1]=="错配"]
            msg = f"错配 {bad}，DP/DM 差值 {sections[2][3][0][2]} mm"
        log(name, msg)
    (folder/"index.html").write_text(index(cases),encoding="utf8")
    log(folder/"index.html")


if __name__ == "__main__":
    main()
