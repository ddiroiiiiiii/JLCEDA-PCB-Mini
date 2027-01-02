"""Offline board selection and pipeline adapter for the interactive UI."""
import json
import math
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from .fit import fit_project
from .geometry import project_geometry, transform
from .infer import infer_constraints, merge_constraints
from .inspect import board_source, inspect_project, list_boards, power
from .pipeline import config_check, pipeline
from .prune import prune_project, usb_links
from .traces import audit_traces, inputs, net_points, net_priority_tier, plan_traces
from src.views.preview import render


def discover_projects(root: Path | str) -> list[dict]:
    root = Path(root)
    skip = {'.git', '.venv', '__pycache__', 'temp', 'tests', 'node_modules',
            '.pytest_cache', '.tox', '.mypy_cache'}
    groups = {'hardware': '公开示例', 'private': '私有工程'}
    found = []
    is_junction = getattr(os.path, 'isjunction', lambda path: False)
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in skip
                   and not is_junction(Path(folder) / d)]
        for name in files:
            p = Path(folder) / name
            kind = p.suffix.lower()[1:]
            if kind not in ('eprj3', 'epro2', 'epru') or not p.is_file():
                continue
            try:
                with p.open('rb'):
                    absolute = p.resolve()
            except OSError:
                continue
            rel = p.relative_to(root)
            found.append(dict(path=str(rel), absPath=str(absolute), name=p.stem, kind=kind,
                              group=groups.get(rel.parts[0].lower(), '本地工程')))
    return sorted(found, key=lambda item: (item['group'], item['path']))


_REASONS = {
    'mcu_core': '主控及其外围电路，须核实最小运行条件',
    'power': '供电稳压链路，删减前须确认外部供电',
    'power_regulator': '稳压电路，删减前须确认外部供电',
    'clock_reset': '时钟与复位电路，须确认启动条件',
    'usb_interface': 'USB 接口，须确认下载、通信和供电需求',
    'headers_connectors': '外部连接器，须核实引脚引出和机械位置',
    'usb_uart_bridge': '串口桥接芯片，支持原生 USB 时可考虑裁剪',
    'led_rgb': '指示灯，可在无需状态显示时裁剪',
    'buttons': '按键，须确认启动和复位操作仍可完成',
}


def _dimensions(part):
    left, top, right, bottom = part['geometry']['body']
    return right - left, bottom - top


def _areas(parts):
    sizes = [_dimensions(p) for p in parts]
    return math.fsum(map(math.prod, sizes)), [round(max(axis), 6) for axis in zip(*sizes)]


def _edge_parts(parts, original):
    """Detect actual source overhang even when constraint inference is off."""
    width, height = original
    for ref, part in parts.items():
        left, top, right, bottom = transform(part['geometry']['box'], *part['posMm'], part['rotation'])
        if min(left, top, width - right, height - bottom) < -1e-6:
            yield ref


def analyze_board(source: Path | str, board: str | None = None) -> dict:
    boards = list_boards(Path(source))['boards']
    src = board_source(source, board)
    report = inspect_project(src)
    _, parts, identity, _ = project_geometry(src)
    inferred = infer_constraints(src)
    if identity != report['sourceId'] or identity != inferred['sourceId']:
        raise ValueError('分析期间源工程发生变化')
    modules, essential = [], []
    for module in report['modules']:
        key = module['id']
        members = [parts[r] for r in module['refs']]
        mcu = any(p.get('isMcu') for p in members)
        if mcu or key in ('mcu_core', 'power', 'power_regulator', 'clock_reset'):
            tier = 'essential'
            essential.extend(members)
        elif key in ('usb_interface', 'headers_connectors'):
            tier = 'interface'
        else:
            tier = 'optional'
        area, maximum = _areas(members)
        brief = [dict(ref=p['ref'], value=p['value'], package=p['package'] or p['footprint'],
                      mpn=p['mpn'], lcsc=p['lcsc'], isMcu=bool(p.get('isMcu')),
                      areaMm2=round(math.prod(_dimensions(p)), 2)) for p in members]
        modules.append(dict(module, count=len(members), tier=tier, removable=not mcu, defaultDrop=False,
                            suggestedPrune=not mcu and key in ('led_rgb', 'usb_uart_bridge'),
                            areaMm2=round(area, 2), maxPartMm=maximum, parts=brief,
                            pinCount=sum(p['pinCount'] for p in members),
                            reason='主控核心与最小运行电路，禁止裁剪' if mcu else
                            _REASONS.get(key, '请依据原理图确认功能及依赖后再裁剪')))
    total = round(_areas(parts.values())[0], 2)
    core = round(_areas(essential)[0], 2)
    minimum = round(total / .5, 1)
    summary = dict(componentCount=len(essential), areaMm2=core, allBodyAreaMm2=total,
                   recommendedMinAreaMm2=minimum, essentialMinAreaMm2=round(core / .5, 1),
                   recommendedSquareMm=math.ceil(math.sqrt(minimum)))
    c = inferred['constraints']
    all_warnings = list(dict.fromkeys([*report.get('warnings', ()), *inferred['warnings']]))
    info = dict(overhang=c.get('overhang', []), anchors=sorted(c.get('anchors', {})),
                proximityCount=len(c.get('proximity', [])), warnings=all_warnings)
    return dict({k: report[k] for k in ('title', 'boardUuid', 'boardName', 'boardMm', 'componentCount')},
                source=str(source), boards=boards, modules=modules, essentialSummary=summary,
                netCount=len({n for p in parts.values() for n in p['nets']}),
                inferred=info, usbLinks=usb_links(parts, parts.keys()), warnings=all_warnings)


@contextmanager
def _scratch():
    if os.name != 'nt':
        with tempfile.TemporaryDirectory() as folder:
            yield Path(folder)
        return
    # Inherit the parent ACL under restricted Windows tokens.
    folder = Path(tempfile.gettempdir()) / ('advisor-' + uuid.uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


def _prune(src, opts, size, risk):
    with _scratch() as folder:
        args = dict(target_size=size, drop_modules=opts['dropModules'],
                    drop_refs=opts['dropRefs'], keep_refs=opts['keepRefs'])
        allowed = opts['allowUsbDisconnect']
        try:
            plan = prune_project(src, folder / 'plan', allow_usb_disconnect=allowed, **args)
        except ValueError as exc:
            if allowed or '允许断开 USB' not in str(exc):
                raise
            # Inspect the hypothetical cut only. The pipeline config stays blocked.
            plan = prune_project(src, folder / 'diagnostic', allow_usb_disconnect=True, **args)
        for link in plan['usbLinks']:
            if not link['after']:
                risk('warn' if allowed else 'error', 'usb_disconnect', 'USB 数据通道断开',
                     f"{link['connector']} 失去端点 {link['before']}。请保留接收端或开启“允许断开/改原生 USB”，并另行核实接线。")
        return plan


def _trial(src, layout, idx, mode, layers, config, payload, risk):
    _, pads, _ = inputs(src, layout, idx)
    points = net_points(pads)
    nets = sorted({p['net'] for p in pads if p['net']})
    traces = routing = None
    if mode != 'none' and points:
        rules = dict(layers=layers)
        repairs = 2 if mode == 'full' and layers == 2 else 0
        options = dict(rules=rules, attempts=1, repairs=repairs, candidate=idx)
        if mode == 'quick':
            options['nets'] = sorted(points, key=lambda n: (
                bool(power(n)), net_priority_tier(n), -len(points[n]), n))[:6]
        config['routing'] = options
        traces = plan_traces(src, layout, idx, config=rules, selected=options.get('nets'),
                             attempts=1, repairs=repairs)
        audit = audit_traces(src, layout, traces)
        nets = list(traces['nets'])
        connected = len(nets) - len(audit['unrouted'])
        routing = dict(mode=mode, routedNets=connected, totalNets=len(points), selectedNets=nets,
                       connectedRatePct=round(100 * connected / len(nets), 1),
                       violationCount=len(audit['violations']),
                       **{k: audit[k] for k in ('missingLinks', 'viaCount', 'lengthMm', 'passed', 'unrouted', 'omitted')})
        if not audit['passed']:
            risk('warn', 'routing', '试布未通过', '请检查未连通网络、间距和走线限制。')
        if audit['omitted']:
            risk('info', 'sample', '仅试布部分网络', '连通率仅针对所选网络。')
    elif mode != 'none':
        risk('info', 'no_nets', '无可试布网络', '没有包含至少两个焊盘的网络。')
    focus = payload.get('focusNet')
    svg = render(src, layout, traces, idx, payload.get('layer', 'both'), focus if focus in nets else None)
    return routing, nets, svg


def evaluate_plan(source: Path | str, payload: dict) -> dict:
    src = board_source(source, payload.get('board'))
    board, parts, identity, uid = project_geometry(src)
    original = [board['width'], board['height']]
    size = list(payload.get('targetSize', original))
    edge, gap = payload.get('edge', .5), payload.get('gap', .5)
    mode, layers = payload.get('routeMode', 'quick'), payload.get('routeLayers', 2)
    if mode not in ('none', 'quick', 'full') or type(layers) != int or layers not in (1, 2):
        raise ValueError('试布模式或层数无效')
    if len(size) != 2 or any(type(x) not in (float, int) or not math.isfinite(x)
                             for x in [*size, edge, gap]) or min(size) <= 0 or min(edge, gap) < 0:
        raise ValueError('尺寸须为正数，间距须为非负数')
    w, h = size
    raw = dict(size=size, gap=gap, edge=edge)
    if payload.get('mechanical') is not None:
        mechanical = dict(payload['mechanical'])
        if 'mountingHoles' in mechanical:
            screw = mechanical.pop('mountingHoles')
            if mechanical.get('screw', screw) != screw:
                raise ValueError('mountingHoles 与 screw 不一致')
            if screw is not None:
                mechanical['screw'] = screw
        raw['mechanical'] = mechanical
    config = dict(board=uid, constraints=raw, infer=payload.get('infer', True))
    opts = {key: payload.get(key, []) for key in ('dropModules', 'dropRefs', 'keepRefs')}
    opts['allowUsbDisconnect'] = payload.get('allowUsbDisconnect', False)
    if opts['dropModules'] or opts['dropRefs'] or opts['keepRefs']:
        config['prune'] = opts
    inference = config_check(config)
    risks = []

    def risk(level, code, title, detail):
        risks.append(dict(level=level, code=code, title=title, detail=detail))

    risk('info', 'scope', '评估边界', '当前为离线二维封装与试布评估，最终投板须经嘉立创原生 DRC 与实物验证')
    shrink = _prune(src, opts, size, risk) if 'prune' in config else None
    if shrink:
        parts = {r: parts[r] for r in shrink['keptRefs']}
    area, maximum = _areas(parts.values())
    usable = max(0.0, w - 2 * edge) * max(0.0, h - 2 * edge)
    density = round(100 * area / usable, 1) if usable else 999.0
    metrics = dict(componentCount=len(parts), bodyAreaMm2=round(area, 2), maxPartMm=maximum,
                   targetAreaMm2=round(w*h, 6), usableAreaMm2=round(usable, 6),
                   packingDensityPct=density, routing=None)
    oversized = [r for r, p in parts.items()
                 if any(a > b for a, b in zip(sorted(_dimensions(p)), sorted(size)))]
    if oversized:
        risk('error', 'part_size', '单器件超出板框', '旋转后仍无法完整放入板框：' + '、'.join(oversized))
    if area > usable:
        risk('error', 'area_overflow', '器件总面积超过可用面积', f'{area:.2f} > {usable:.2f} mm²')
    elif area > .65 * usable:
        risk('warn', 'density', '布线空间紧张', f'封装占可用面积 {density}%')
    c = raw
    if inference is not None:
        inferred = infer_constraints(src, shrink=shrink, edge=edge, **inference)
        c = merge_constraints(inferred['constraints'], raw)
        for message in inferred['warnings']:
            risk('warn', 'inference', '推断约束需复核', message)
    overhang = sorted(set(_edge_parts(parts, original)).union(c.get('overhang', [])))
    if overhang:
        risk('info', 'overhang', '板边器件', '请核实探出量与天线净空：' + '、'.join(overhang))

    def fit(target):
        result = fit_project(src, dict(c, size=target), shrink)
        if result['sourceId'] != identity:
            raise RuntimeError('评估期间源工程发生变化')
        return result

    try:
        layout = fit(size)
    except ValueError as exc:
        risk('error', 'constraints', '布局约束无法满足', str(exc))
        layout = dict(candidates=[], feasible=False, warnings=[])
    for message in layout['warnings']:
        risk('info', 'outline', '板框变化', message)
    candidates = [dict(index=i, feasible=not item['issues'], method=item['method'],
                       hpwlMm=item['hpwlMm'], issues=item['issues'])
                  for i, item in enumerate(layout['candidates'])]
    valid = [x['index'] for x in candidates if x['feasible']]
    metrics.update(layoutSuccessRatePct=round(100 * len(valid) / max(1, len(candidates)), 1),
                   feasibleCandidates=len(valid), totalCandidates=len(candidates))
    idx, nets, svg = None, [], ''
    if valid:
        requested = payload.get('candidate', 0)
        idx = requested if type(requested) == int and requested in valid else valid[0]
        metrics['routing'], nets, svg = _trial(src, layout, idx, mode, layers, config, payload, risk)
    else:
        risk('error', 'layout', '未找到可行布局', '请放宽板框或调整裁剪及机械约束。')
    nearby = []
    if payload.get('sweepNearby', True):
        for delta in (2, 4, 6, 8):
            target = [round(x + delta, 6) for x in size]
            try:
                trial = fit(target)
                nearby.append(dict(sizeMm=target, feasible=trial['feasible'],
                                   feasibleCandidates=sum(not x['issues'] for x in trial['candidates'])))
            except ValueError as exc:
                nearby.append(dict(sizeMm=target, feasible=False, error=str(exc)))
    levels = {r['level'] for r in risks}
    status = 'impossible' if 'error' in levels else 'tight' if 'warn' in levels else 'feasible'
    original_area = board.get('profile', {}).get('areaMm2', math.prod(original))
    profile = layout.get('constraints', {}).get('profile') or {}
    target_area = profile.get('areaMm2', w*h)
    reduction = round(100 * (1 - target_area / original_area), 1)
    return dict(ok=status != 'impossible', status=status, targetMm=size, originalMm=original,
                areaReductionPct=None if board.get('outlineError') else reduction,
                metrics=metrics, risks=risks, candidates=candidates, selectedCandidate=idx,
                nets=nets, previewSvg=svg, nearbySizes=nearby, config=config,
                shrink=shrink, autoCleaned=shrink['autoDropped'] if shrink else {})


def execute_plan(source: Path | str, payload: dict) -> dict:
    destination = payload.get('outDir')
    if not isinstance(destination, (str, Path)) or not str(destination).strip():
        raise ValueError('请指定非空输出目录')
    path = Path(source).resolve(strict=True)
    root = path if path.is_dir() else path.parent
    out = Path(destination)
    if out.exists() or out.is_symlink() or out.resolve().is_relative_to(root):
        raise ValueError('请指定源工程目录外尚不存在的输出目录')
    out = out.resolve()
    config = payload.get('config')
    if config is None:
        config = evaluate_plan(path, dict(payload, sweepNearby=False))['config']
    summary = pipeline(path, out, config)
    build = None
    ok = summary['exitCode'] == 0
    if ok and payload.get('runBuild') is True:
        from .build import build_project

        def read(name):
            return json.loads((out / name).read_text(encoding='utf8'))

        build = build_project(path, read('layout.json'), out / 'eda-project',
                              board=summary['boardUuid'], candidate=summary['candidate'],
                              traces_report=read('traces.json') if 'routing' in config else None,
                              eda=payload.get('eda'), autoroute=payload.get('autoroute') is True,
                              pour=payload.get('pour'))
        ok = build.get('exitCode', 0) == 0 and build.get('drcPassed', True)
    artifacts = sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file())
    return dict(ok=ok, outDir=str(out), summary=summary, build=build, artifacts=artifacts)
