"""Generate private standalone HTML and JSON from read-only design checks."""
import argparse
import json
from pathlib import Path
from html import escape
from src.space.pcb_space import analyze, placements, read_json
from src.parts.selection import selection


def cell(value):
    s = escape(str(value)) if value is not None else "未知"
    if s.startswith("https://"):
        return f'<td><a href="{s}" rel="noreferrer">规格来源 ↗</a></td>'
    color = ("bad" if s in ("排除","冲突","错配","超高","超限") else
             "note" if s in ("未知","待核实","改焊盘","调整接线","待复核") else "")
    return f'<td class="{color}">{s}</td>'


def render(sections, raw=None, config=None):
    chunks = []
    original_picture = ""
    if config and "shrink" in config and raw is not None:
        from src.space.shrink import picture, evaluate
        board = analyze(raw)
        result = evaluate(raw,board,config["shrink"])
        original_picture = picture(board,result)
        if "optimize" in config:
            from src.space.optimizer import comparison
            moves = next(rows for title,_,_,rows in sections if title=="平移清单")
            left = next(p["x"] for p in result["plans"] if p["name"]==config["optimize"]["plan"])
            chunks.append(comparison(board,config,moves,left))
            priority = ("自动布局对比","平移清单","移动影响的网络")
            sections = sorted(sections,key=lambda s:s[0] not in priority)
    for title, note, headers, rows in sections:
        if title=="缩板对照":
            chunks.append(original_picture)
        if title == "平移候选" and raw is not None and config and "layout" in config:
            from src.views.layout_view import diagrams
            chunks.append(diagrams(analyze(raw),config["layout"],rows))
        head = "".join(f"<th>{escape(x)}</th>" for x in headers)
        body = "".join("<tr>"+"".join(map(cell,row))+"</tr>" for row in rows)
        if not rows:
            body = f'<tr><td colspan="{len(headers)}">无可列出的记录</td></tr>'
        chunks.append(f"<section><h2>{escape(title)}</h2><p>{escape(note)}</p>"
                      f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>小型化设计复核 · JLCEDA-PCB-Mini</title><style>
body{max-width:1180px;margin:3% auto;background:#eff3f6;color:#13354b;font:15px/1.55 'Microsoft YaHei',sans-serif}
header,section{padding:20px 26px;border-radius:14px;margin:16px;background:white;overflow:auto}
header{background:#123750;color:#fff;letter-spacing:1px} h2,h1{margin:0}p{color:#536675}
table{width:100%;text-align:left;border-collapse:collapse;white-space:nowrap}th{background:#e2f4ef}
td,th{padding:9px 12px;border-bottom:1px solid #e6ecf0}tr:hover{background:#f3faf9}
.bad{color:#b12f21;background:#fff0e8}.note{color:#985400;background:#fff7de}a{color:#006b5f}
@media print{section{overflow:visible}table{white-space:normal;font-size:10px}tr{break-inside:avoid}}
</style><header>JLCEDA-PCB-Mini　 /　只读分析<h1>小型化设计复核</h1></header>"""+"".join(chunks)+"</html>"


def review(raw, config, table=None):
    board = analyze(raw, table)
    sections = []
    if "shrink" in config:
        from src.space.shrink import evaluate, sections as shrink_sections
        sections.extend(shrink_sections(evaluate(raw,board,config["shrink"])))
    if "optimize" in config:
        if "shrink" not in config:
            raise ValueError("自动布局需要 shrink 目标宽度")
        from src.space.optimizer import solve
        sections.extend(solve(raw,board,config))
    if "selection" in config:
        sections.extend(selection(board, config["selection"]))
    if "layout" in config:
        from src.pcb.layout_review import layout
        sections.extend(layout(board, raw, config["layout"]))
    if "fpc" in config:
        from src.pcb.nets import pin_check
        sections.append(pin_check(raw, config["fpc"]))
    if "routing" in config:
        from src.pcb.nets import routing
        sections.extend(routing(raw, config["routing"]))
    if "paths" in config:
        from src.pcb.paths_review import paths
        sections.append(paths(raw, config["paths"]))
    if not sections:
        raise ValueError("未指定检查项目")
    return sections


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("--placement", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        raw, cfg = read_json(args.snapshot), read_json(args.config)
        sections = review(raw, cfg,
                          placements(args.placement) if args.placement else None)
        html = render(sections,raw,cfg)
        data = json.dumps(sections, ensure_ascii=False, allow_nan=False, indent=2)
        args.out.mkdir(parents=True, exist_ok=False)
        (args.out/"review.html").write_text(html, encoding="utf8")
        (args.out/"review.json").write_text(data, encoding="utf8")
        for title, _, _, rows in sections:
            print(title, len(rows), "条")
        print(args.out/"review.html")
    except (KeyError, TypeError, AttributeError, ValueError, OSError, OverflowError, IndexError) as e:
        parser.error(f"检查输入或输出路径。{e}")


if __name__ == "__main__":
    main()
