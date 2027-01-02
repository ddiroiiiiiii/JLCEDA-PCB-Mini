"""Offline, self-contained engineering acceptance report."""
import argparse
import base64
from datetime import datetime
from html import escape
import json
from pathlib import Path
import xml.etree.ElementTree as ET


FILES = dict(inspect='inspect.json', plan='reduced/shrink_plan.json',
             replacements='resolved/resolved-replacements.json', layout='layout.json',
             build='project/build.json', export='mfg/export.json',
             preview_svg='preview.svg', assembly_svg='project/assembly.svg')
CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
CSS = """
*{box-sizing:border-box}body{background:#edf2f5;color:#163248;margin:0 auto;
max-width:1120px;padding:3%;font:15px/1.65 'Microsoft YaHei',sans-serif;overflow-wrap:anywhere}
header,section{padding:24px;background:white;border-radius:14px;margin-bottom:16px}
header{background:#102f43;color:white;border-top:6px solid #17bea6}
h1,h2,h3{margin:0 0 12px;line-height:1.4}h2{font-size:20px;border-left:4px solid #149989;padding-left:12px}
small{color:#aed6e0}b{float:right;border:1px solid;border-radius:20px;padding:2px 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}
article{background:#f0f7f7;border-radius:8px;padding:14px;color:#456575}
strong{display:block;font-size:19px;color:#056a65}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:8px;text-align:left;
border-bottom:1px solid #dae5eb;vertical-align:top}th{background:#f2f6fa}tr,article,figure{break-inside:avoid}
aside,.warn{color:#a44016;background:#fff3e4;padding:10px;margin:6px 0}
figure{margin:15px 0}img{width:100%;max-height:76vh;object-fit:contain}
@page{size:A4;margin:13mm}@media print{body{background:white;padding:0;font-size:10pt}
header,section{padding:10px;border:1px solid #ccd9df}header,small{color:#163248}
.grid{grid-template-columns:repeat(3,1fr)}strong{font-size:12pt}th,td{font-size:9pt;padding:4px}
h2,h3{break-after:avoid}img{max-height:190mm}}
"""


def _read(root, key, value):
    if value is None and root:
        path = root / FILES[key]
        if not path.is_file():
            path = root / path.name
        if path.is_file():
            value = path
    if key.endswith('_svg'):
        return value
    if value is None:
        return {}
    data = value if isinstance(value, dict) else json.loads(Path(value).read_text('utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError(f'{key} 需要 JSON 对象')
    return data


def _image(path):
    xml = Path(path).read_text('utf-8-sig')
    if '<!DOCTYPE' in xml:
        raise ValueError('SVG 禁止文档类型声明')
    root = ET.fromstring(xml)
    ns = '{http://www.w3.org/2000/svg}'
    if root.tag not in ('svg', ns+'svg'):
        raise ValueError('需要 SVG 根元素')
    allowed = set('svg g path rect line circle ellipse polyline polygon text tspan title desc defs clipPath marker'.split())
    for node in root.iter():
        for child in list(node):
            if child.tag.removeprefix(ns) not in allowed:
                node.remove(child)
        for key, value in list(node.attrib.items()):
            if (key.startswith('{') or key.lower().startswith('on') or
                    key.lower() in ('style', 'href', 'src') or 'url(' in value.lower()):
                del node.attrib[key]
    if root.tag == 'svg':
        root.set('xmlns', ns[1:-1])
    payload = base64.b64encode(ET.tostring(root, encoding='utf-8')).decode('ascii')
    return 'data:image/svg+xml;base64,' + payload


def _text(value):
    if value is None:
        return '未提供'
    if isinstance(value, bool):
        return '通过' if value else '未通过'
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False) if value else '无'
    return escape(str(value))


def _count(value):
    return len(value) if isinstance(value, (list, dict)) else value


def _table(rows, headers=()):
    head = ''.join(f'<th>{_text(h)}</th>' for h in headers)
    body = ''.join('<tr>'+''.join(f'<td>{_text(v)}</td>' for v in row)+'</tr>' for row in rows)
    return '<table>'+('<thead><tr>'+head+'</tr></thead>' if head else '')+'<tbody>'+body+'</tbody></table>'


def _dimensions(size):
    if isinstance(size, dict):
        size = [size.get('width'), size.get('height')]
    if isinstance(size, (list, tuple)) and len(size) == 2 and all(isinstance(n,(int,float)) for n in size):
        return size


def generate_report(out, *, title=None, inspect=None, plan=None, replacements=None, layout=None,
                    build=None, export=None, preview_svg=None, assembly_svg=None, pipeline_dir=None,
                    overwrite=False, pipeline_summary=None):
    root = Path(pipeline_dir) if pipeline_dir is not None else None
    if root and not root.is_dir():
        raise ValueError('报告输入目录不存在')
    inputs = locals().copy()
    data = {key: _read(root, key, inputs[key]) for key in FILES}
    if pipeline_summary is None and root and (root/'summary.json').is_file():
        pipeline_summary = _read(None, 'summary', root/'summary.json')
    run = pipeline_summary or {}
    src, cut, parts, fit, pcb, mfg = (data[k] for k in ('inspect','plan','replacements','layout','build','export'))
    title = title or src.get('boardName') or src.get('title') or parts.get('boardName') or 'PCB 工程验收总报告'
    stack = pcb.get('stackup') or {}
    silk = pcb.get('silkscreen') or {}
    wire = pcb.get('wireAudit') or {}
    mech = fit.get('constraints', {}).get('mechanical') or fit.get('mechanical') or {}
    audit = mfg.get('pass', mfg.get('passed'))
    kept, dropped = cut.get('keptRefs'), cut.get('droppedRefs')
    total = pcb.get('componentCount', fit.get('componentCount', _count(kept)))
    before = src.get('componentCount')
    if before is None and kept is not None and dropped is not None:
        before = len(kept)+len(dropped)
    original = _dimensions(src.get('boardMm') or cut.get('originalBoardMm'))
    size = _dimensions(pcb.get('sizeMm') or fit.get('sizeMm') or cut.get('targetSizeMm'))
    reduction = cut.get('areaReductionPercent')
    if original and size and all(original):
        reduction = round(100*(1-size[0]*size[1]/(original[0]*original[1])), 2)
    size_label = ' × '.join(map(str,size))+' mm' if size else None
    if reduction is not None:
        size_label = (size_label or '')+f' · 面积缩减 {reduction}%'
    applied = 'replacedComponents' in pcb
    changes = pcb.get('replacedComponents', []) if applied else [
        item for item in parts.get('items', []) if item.get('resolvedLcsc') and item.get('approved', True)]
    placed = silk.get('placed', fit.get('silkscreenPlaced', run.get('silkscreenPlaced')))
    unresolved = silk.get('unresolved', fit.get('silkscreenUnresolved', run.get('silkscreenUnresolved')))
    step = mfg.get('step') or {}
    disconnected = pcb.get('connectionErrors') or pcb.get('ratlineCount')
    issues = [disconnected, pcb.get('otherDrcErrors'), pcb.get('rightAngleCount')]
    issues.extend([wire.get('widthViolations'), unresolved, step.get('missing'), parts.get('unresolvedRefs'),
                   mfg.get('bom',{}).get('missingLcsc'), mfg.get('bom',{}).get('missingMpn'),
                   mfg.get('cpl',{}).get('outOfBounds')])
    warnings = [w for d in (src,cut,parts,fit,pcb,mfg) for w in d.get('warnings',[])]
    warnings.extend(w for w in run.get('warnings',[]) if w not in warnings)
    if run.get('failedStage'):
        warnings.append(f"流水线失败阶段 {run['failedStage']} · {run.get('error') or run.get('issues') or run.get('status')}")
    if step.get('missing'):
        warnings.append(f"STEP 缺失器件 · {step['missing']}")
    checks = (fit.get('feasible'),pcb.get('schDrcPassed'),pcb.get('drcPassed'),pcb.get('routed'),
              wire.get('passed'),step.get('complete'),audit)
    status = '需复核' if warnings or any(issues) or False in checks else '已汇总'
    sections = []
    chunks = []

    def section(name, content):
        sections.append(name)
        chunks.append(f'<section><h2>{escape(name)}</h2>{content}</section>')

    def ratio(n, d):
        return f'{n}/{d}' if n is not None and d is not None else n

    routed = pcb.get('routed')
    cards = [
        ('板框尺寸' if pcb or fit else '目标板框尺寸', size_label),
        ('原板尺寸', ' × '.join(map(str,original))+' mm' if original else None),
        ('器件数 · 原板 → 保留', f'{before} → {total}' if None not in (before,total) else total if total is not None else before),
        ('真实换封装' if applied else '已解析封装 · 未确认建板', len(changes) if applied or parts else None),
        ('板层叠层', str(stack['targetLayers'])+' 层' if 'targetLayers' in stack else None),
        ('机械圆角 / 固定孔', f"R{mech.get('cornerRadiusMm',0)} mm · "+
         ('4 × '+str(mech['screw']) if mech.get('screw') else '无固定孔') if mech else None),
        ('丝印位号可见', ratio(placed,total)), ('原理图 DRC', pcb.get('schDrcPassed')),
        ('布通率', '100%' if routed is True and not disconnected else
         '未布通或待核验' if routed is not None else None),
        ('走线 / 过孔', f"{pcb.get('trackCount','—')} / {pcb.get('viaCount','—')}"),
        ('PCB DRC', pcb.get('drcPassed')), ('生产包审计', audit)]
    counts = pcb.get('sideCounts') or {}
    placement = mfg.get('cpl') or {}
    def side_rows(top,bottom):
        return [('双面 SMT',f'顶面 {top} / 底面 {bottom}')] if bottom else []
    build_faces = side_rows(counts.get('T',0),counts.get('B'))
    export_faces = side_rows(placement.get('top',0),placement.get('bottom'))
    cards.extend(build_faces or export_faces)
    section('工程总览', '<div class="grid">'+''.join(
        f'<article>{label}<strong>{_text(value)}</strong></article>' for label,value in cards)+'</div>'+
        ''.join(f'<aside>告警 · {_text(w)}</aside>' for w in warnings))
    if cut:
        modules = cut.get('droppedModules')
        if modules is None and dropped is not None and 'modules' in src:
            modules = [m.get('name') or m.get('id') for m in src['modules']
                       if m.get('refs') and set(m['refs']).issubset(dropped)]
        section('功能裁剪明细', _table([('保留器件数',_count(kept)),('裁剪器件数',_count(dropped)),
                                    ('移除模块',modules),('移除位号',dropped),('自动裁剪原因',cut.get('autoDropped'))]))
    if applied or parts:
        rows = [(i.get('ref'),i.get('oldPackage',i.get('package')),i.get('oldLcsc',i.get('lcsc')),
                 i.get('newPackage') or i.get('resolvedAttrs',{}).get('Supplier Footprint') or i.get('targetPackage'),
                 i.get('newLcsc',i.get('resolvedLcsc')),i.get('newMpn',i.get('resolvedMpn'))) for i in changes]
        section('真实封装替换对照表', ('建板记录' if applied else '仅列出库解析结果，未确认建板')+
                _table(rows,('位号','原封装','原 LCSC','新封装','新 LCSC','新 MPN'))+
                '未解析位号 · '+_text(parts.get('unresolvedRefs')))
    figures = ''.join(f'<figure><h3>{name}</h3><img alt="{name}" src="{_image(data[key])}"></figure>'
                      for key,name in [('preview_svg','布局图'),('assembly_svg','位号装配图')] if data[key])
    if figures:
        section('可视化工程图', figures)
    if pcb:
        section('布线、叠层、铺铜与 DRC 实测核验', _table(build_faces+[
            ('离线核验',pcb.get('offlineVerified')),('叠层代号',stack.get('stackupCode')),
            ('标称板厚 mm',stack.get('nominalThicknessMm')),('各层走线数',pcb.get('tracksByLayer')),
            ('铺铜来源',pcb.get('pourSource')),('铺铜区域数',_count(pcb.get('pourPlan'))),
            ('泪滴数量',(pcb.get('teardrops') or {}).get('count')),
            ('DRC 自动修复',(pcb.get('drcRepair') or {}).get('rounds')),
            ('飞线数',pcb.get('ratlineCount')),('直角数',pcb.get('rightAngleCount')),
            ('线宽审计 wireAudit',wire.get('passed')),('检查线段',wire.get('checkedSegments')),
            ('颈缩数',wire.get('neckDownCount')),('线宽违规数',_count(wire.get('widthViolations'))),
            ('线宽违规明细',wire.get('widthViolations')),('未放置位号',unresolved),
            ('原理图 DRC',pcb.get('schDrcPassed')),('PCB DRC',pcb.get('drcPassed')),
            ('连接错误 connectionErrors',pcb.get('connectionErrors')),
            ('其他错误 otherDrcErrors',pcb.get('otherDrcErrors'))]))
    if mfg:
        g, bom, cpl = (mfg.get(k,{}) for k in ('gerber','bom','cpl'))
        present, expected = _count(step.get('present')),step.get('components')
        if present is None and expected is not None and 'missing' in step:
            present = expected-len(step['missing'])
        coverage = f'{present}/{expected} · {100*present/expected:.1f}%' if expected and present is not None else None
        section('生产资料包与 3D 覆盖率', _table(export_faces+[
            ('Gerber 铜层数',g.get('copperLayers')),('Gerber 文件 / 层',g.get('layers',g.get('files'))),
            ('钻孔总数',g.get('holes')),('金属化孔',g.get('pth')),('非金属化孔',g.get('npth')),
            ('孔径分布 mm',g.get('diametersMm')),('BOM 器件数',bom.get('components')),
            ('BOM 缺失 LCSC',bom.get('missingLcsc')),('BOM 缺失 MPN',bom.get('missingMpn')),
            ('CPL 顶面',cpl.get('top')),('CPL 底面',cpl.get('bottom')),('CPL 缺失',cpl.get('missing')),
            ('CPL 越界',cpl.get('outOfBounds')),('STEP 覆盖率',coverage),('STEP 缺失器件',step.get('missing'))]))
    section('验证边界声明','本报告离线汇总输入文件。实机验证范围仅限所附嘉立创原生 DRC 和导出记录。'
            '未提供的数据不能视为通过。尚未覆盖实物打样、焊接、上电、信号完整性及可靠性测试。')
    page = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>{CSS}</style></head><body>
<header><b>{status}</b><small>PCB MINI　 /　 工程验收总报告</small>
<h1>{escape(title)}</h1><small>生成时间　{datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}</small></header>
{''.join(chunks)}</body></html>""".encode('utf-8')
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open('wb' if overwrite else 'xb') as stream:
        stream.write(page)
    return dict(out=str(out), sections=sections, title=title, bytes=len(page))


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py report', description=__doc__)
    parser.add_argument('--dir',dest='pipeline_dir',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--title')
    parser.add_argument('--overwrite',action='store_true')
    for key in FILES:
        parser.add_argument('--'+key.replace('_','-'),type=Path)
    try:
        result = generate_report(**vars(parser.parse_args(argv)))
    except (OSError, ValueError, ET.ParseError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result,ensure_ascii=False))
    return 0
