"""Step-3 verified board-size recommender: 'keep layers' vs '+2 layers' tiers."""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
from zipfile import BadZipFile

from src.project.build import documents, signal_layers
from src.project.fit import EPS, constraints as parse_constraints, fit_project
from src.project.geometry import is_through_hole, placement_sides, project_geometry, uid
from src.project.infer import infer_constraints, merge_constraints
from src.project.inspect import board_source, inspect_project
from src.project.silkscreen import envelope, label as place_silk, separation


def _source_copper_layers(src_path, board_uuid=None):
    docs = documents(src_path)
    for (kind, key), rows in docs.items():
        if kind == 'PCB' and (board_uuid is None or key == board_uuid):
            n = len(signal_layers(rows))
            if n in (2, 4, 6):
                return n
            return 2 if n <= 2 else (4 if n <= 4 else 6)
    return 2


def _physical_bounds(parts, edge, corner_radius, screw, overhang_refs):
    """Fast lower bound on (min_width, min_height, sum_body_area) before running fit."""
    hole_min = 12.0 if screw == 'M2' else 10.0
    min_span_small = max(hole_min, 2.0 * corner_radius + 4.0)
    req_min_dim = min_span_small
    req_max_dim = min_span_small
    total_body = 0.0
    for ref, p in parts.items():
        g = p['geometry']
        bl, bt, br, bb = g['body']
        total_body += max(0.0, (br - bl) * (bb - bt))
        box = g['padBox'] if ref in overhang_refs else g['box']
        w = box[2] - box[0] + 2.0 * edge
        h = box[3] - box[1] + 2.0 * edge
        lo, hi = min(w, h), max(w, h)
        req_min_dim = max(req_min_dim, lo)
        req_max_dim = max(req_max_dim, hi)
    return req_min_dim, req_max_dim, total_body


def _candidate_grid(orig_w, orig_h, orig_area, parts, base_c, max_points=16):
    """Generate clean integer (or 0.5mm for tiny boards) candidate (W, H) sizes across aspect ratios."""
    edge = float(base_c.get('edge', 0.4))
    mech = base_c.get('mechanical') or {}
    r_corner = float(mech.get('cornerRadiusMm', 2.0))
    screw = mech.get('screw', 'M2')
    overhang = set(base_c.get('overhang') or ())
    min_lo, min_hi, sum_body = _physical_bounds(parts, edge, r_corner, screw, overhang)

    hole_area = 4.0 * (4.4 if screw == 'M2' else 3.6) ** 2
    min_area = max(min_lo * min_hi, sum_body / 0.78 + hole_area * 0.45)

    step = 0.5 if max(orig_w, orig_h) < 22.0 else 1.0
    def snap(v):
        s = round(v / step) * step
        return round(s, 2)

    r0 = orig_w / max(orig_h, 1e-6)
    aspect_mults = (1.0, 1.10, 0.91, 1.22, 0.82, 1.35)
    area_scales = (0.93, 0.88, 0.83, 0.78, 0.73, 0.68, 0.63, 0.58, 0.53, 0.48)

    raw_pairs = set()
    # Include gently trimmed original-aspect sizes first
    for dw, dh in ((0, step), (step, 0), (step, step), (0, 2 * step), (2 * step, 0)):
        w, h = snap(orig_w - dw), snap(orig_h - dh)
        if w > 0 and h > 0:
            raw_pairs.add((w, h))

    for scale in area_scales:
        target_area = orig_area * scale
        if target_area < min_area * 0.92:
            continue
        for mult in aspect_mults:
            aspect = r0 * mult
            w = snap(math.sqrt(target_area * aspect))
            h = snap(target_area / max(w, 1e-6))
            if w > 0 and h > 0:
                raw_pairs.add((w, h))
    # Also try near-square if original board was elongated
    for scale in (0.90, 0.84, 0.78, 0.72, 0.66):
        side = snap(math.sqrt(orig_area * scale))
        if side > 0:
            raw_pairs.add((side, side))

    valid = []
    for w, h in raw_pairs:
        area = round(w * h, 4)
        if area >= orig_area * 0.985 or area < min_area * 0.90:
            continue
        if min(w, h) < min_lo - 0.5 or max(w, h) < min_hi - 0.5:
            continue
        # Avoid wildly distorted aspect ratios relative to source (> 1.65x change)
        aspect_shift = max((w / h) / r0, r0 / (w / h))
        if aspect_shift > 1.65:
            continue
        valid.append((area, round(aspect_shift, 4), w, h))

    valid.sort(key=lambda item: (item[0], item[1], max(item[2], item[3])))
    if len(valid) <= max_points:
        return [(w, h) for _, _, w, h in valid]

    # Sample evenly across area range while always keeping smallest & largest valid candidates
    indices = {0, len(valid) - 1}
    for i in range(1, max_points - 1):
        idx = round(i * (len(valid) - 1) / (max_points - 1))
        indices.add(idx)
    return [valid[i][2:] for i in sorted(indices)]


def _dummy_silk_rows(parts, sides):
    rows = []
    for ref in sorted(parts):
        cid = f'c_{ref}'
        layer = 2 if sides.get(ref) == 'B' else 1
        d_layer = 4 if layer == 2 else 3
        rows.append((dict(type='COMPONENT', id=cid), dict(layerId=layer, attrs={'Designator': ref})))
        rows.append((dict(type='ATTR', id=uid()),
                     dict(parentId=cid, key='Designator', value=ref, layerId=d_layer,
                          fontSize=28, strokeWidth=4.5, valueVisible=True, keyVisible=False)))
    return rows


def _min_clearance_mm(parts, poses, sides):
    through = {r for r in poses if is_through_hole(parts[r]['geometry'])}
    boxes = {r: envelope(parts[r]['geometry'], p, sides[r]) for r, p in poses.items()}
    refs = sorted(boxes)
    gaps = [
        separation(boxes[a], boxes[b])
        for i, a in enumerate(refs)
        for b in refs[i + 1:]
        if sides[a] == sides[b] or a in through or b in through
    ]
    return round(min(gaps), 2) if gaps else None


def _routing_margin(target_layers, area_mm2, hpwl_mm, parts, sides, screw):
    """Estimate autorouting headroom ('宽裕' / '均衡' / '紧凑') from physical copper & wire density."""
    hole_area = 4.0 * (4.2 if screw == 'M2' else 3.4) ** 2
    usable_area = max(25.0, area_mm2 - hole_area)
    face_body = {'T': 0.0, 'B': 0.0}
    for ref, p in parts.items():
        bl, bt, br, bb = p['geometry']['body']
        a = max(0.0, (br - bl) * (bb - bt))
        if is_through_hole(p['geometry']):
            face_body['T'] += a
            face_body['B'] += a
        else:
            face_body[sides.get(ref, 'T')] += a
    max_face_fill = max(face_body.values()) / usable_area

    # Effective signal routing capacity scales strongly with inner planes + adaptive 6 mil tracks
    eff_planes = {2: 1.45, 4: 3.1, 6: 4.6}.get(target_layers, 2.5)
    track_pitch = 0.42 if target_layers == 2 else 0.30
    wire_load = (hpwl_mm * track_pitch) / (eff_planes * usable_area)
    pressure = round(0.58 * max_face_fill + 0.42 * wire_load, 4)

    if target_layers == 2:
        if pressure <= 0.34 and max_face_fill <= 0.44:
            return '宽裕', pressure
        if pressure <= 0.46 and max_face_fill <= 0.54:
            return '均衡', pressure
        return '紧凑', pressure
    if pressure <= 0.36 and max_face_fill <= 0.50:
        return '宽裕', pressure
    if pressure <= 0.50 and max_face_fill <= 0.62:
        return '均衡', pressure
    return '紧凑', pressure


def _evaluate_grid(src, parts, source_sides, grid_sizes, base_c, plan_dict, replacements, target_layers):
    """Evaluate grid sizes with dominance pruning (largest -> smallest gives early upper bounds,
    smallest -> largest skips dominated failures)."""
    # Evaluate from largest to smallest? Actually smallest -> largest lets us skip nothing on pass,
    # while largest -> smallest lets us immediately prune ALL smaller (w <= W and h <= H) when (W, H) fails!
    ordered = sorted(grid_sizes, key=lambda s: (-s[0] * s[1], -max(s)))
    failed_boxes = []
    passed = []
    screw = (base_c.get('mechanical') or {}).get('screw', 'M2')

    for w, h in ordered:
        # Dominance check: if a strictly larger/equal board (fw >= w and fh >= h) already failed,
        # skip unless aspect ratio changed along an overhang axis.
        if any(fw >= w and fh >= h for fw, fh in failed_boxes):
            continue
        cfg = deepcopy(base_c)
        cfg['size'] = [float(w), float(h)]
        report = fit_project(src, cfg, shrink=plan_dict, replacements=replacements)
        if not report['feasible']:
            failed_boxes.append((w, h))
            continue
        best = report['candidates'][0]
        poses = best['poses']
        sides = placement_sides(parts, best.get('sides') or cfg.get('sides'))
        parsed_c = parse_constraints(report['constraints'], parts, [float(w), float(h)])
        silk = place_silk(_dummy_silk_rows(parts, sides), parts, poses, parsed_c, sides=sides)
        if silk['unresolved']:
            # Do not recommend layouts that lose designator visibility
            continue
        min_gap = _min_clearance_mm(parts, poses, sides)
        hpwl = round(float(best['hpwlMm'] or 0.0), 1)
        margin, pressure = _routing_margin(target_layers, w * h, hpwl, parts, sides, screw)
        t_cnt = sum(1 for r in poses if sides.get(r, 'T') == 'T')
        b_cnt = len(poses) - t_cnt
        flips = sum(1 for r in poses if sides.get(r, 'T') != source_sides.get(r, 'T'))
        passed.append(dict(
            sizeMm=[float(w), float(h)],
            areaMm2=round(w * h, 2),
            method=best['method'],
            hpwlMm=hpwl,
            minGapMm=min_gap,
            sideCounts={'T': t_cnt, 'B': b_cnt},
            flippedCount=flips,
            silkPlaced=silk['placed'],
            silkTotal=len(poses),
            routingMargin=margin,
            densityScore=pressure,
            constraints=report['constraints'],
        ))

    passed.sort(key=lambda item: (item['areaMm2'], item['hpwlMm']))
    return passed


def _pick_tier_options(candidates, orig_area, prefix, tier_name, target_layers, add_layers_flag):
    """Select up to 3 distinct representative options: Safe/Roomy, Balanced (Recommended), Compact."""
    if not candidates:
        return []
    # Deduplicate identical areas keeping lowest HPWL
    by_area = {}
    for c in candidates:
        key = round(c['areaMm2'], 1)
        if key not in by_area or (c['flippedCount'], c['hpwlMm']) < (by_area[key]['flippedCount'], by_area[key]['hpwlMm']):
            by_area[key] = c
    ordered = [by_area[k] for k in sorted(by_area, reverse=True)]  # largest (roomiest) -> smallest (tightest)

    chosen = []
    if len(ordered) == 1:
        chosen = [(ordered[0], '均衡推荐')]
    elif len(ordered) == 2:
        chosen = [(ordered[0], '稳妥宽裕'), (ordered[1], '紧凑推荐')]
    else:
        roomy = next((c for c in ordered if c['routingMargin'] == '宽裕'), ordered[0])
        compact = ordered[-1]
        # Pick a balanced middle option meaningfully distinct in area from both ends
        mid_pool = [c for c in ordered if c is not roomy and c is not compact]
        balanced_pool = [c for c in mid_pool if c['routingMargin'] in ('均衡', '宽裕')] or mid_pool
        target_mid_area = (roomy['areaMm2'] + compact['areaMm2']) / 2.0
        balanced = min(balanced_pool, key=lambda c: abs(c['areaMm2'] - target_mid_area))
        for item, tag in ((roomy, '稳妥宽裕'), (balanced, '均衡推荐'), (compact, '紧凑极限')):
            if all(item['sizeMm'] != prev['sizeMm'] for prev, _ in chosen):
                chosen.append((item, tag))

    out = []
    for idx, (item, tag) in enumerate(chosen, 1):
        opt_id = f'{prefix}-{idx}'
        flags = []
        if add_layers_flag:
            flags.extend(['--target-layers', str(target_layers)])
        if target_layers >= 4:
            flags.append('--adaptive-width')
        red = round(100.0 * (1.0 - item['areaMm2'] / orig_area), 1) if orig_area else 0.0
        out.append(dict(
            id=opt_id,
            tier=tier_name,
            tag=tag,
            recommended=('推荐' in tag),
            targetLayers=target_layers,
            sizeMm=item['sizeMm'],
            areaMm2=item['areaMm2'],
            reductionPct=red,
            sideCounts=item['sideCounts'],
            flippedCount=item['flippedCount'],
            hpwlMm=item['hpwlMm'],
            minGapMm=item['minGapMm'],
            silkscreen=f"{item['silkPlaced']}/{item['silkTotal']} (100%)",
            routingMargin=item['routingMargin'],
            densityScore=item['densityScore'],
            method=item['method'],
            buildFlags=flags,
            constraints=item['constraints'],
        ))
    return out


def format_markdown(report):
    """Render a concise Chinese Step-3 comparison table for direct user confirmation."""
    orig = report['originalBoard']
    lines = [
        f"### 推荐缩板尺寸实测对比（原板 `{orig['widthMm']:.1f} × {orig['heightMm']:.1f} mm`，"
        f"`{orig['areaMm2']:.1f} mm²`，`{orig['copperLayers']} 层`，保留 `{report['componentCount']}` 颗，"
        f"默认 `R{report['mechanical']['cornerRadiusMm']:g} + 4×{report['mechanical']['screw']}`，`gap ≥ {report['gapMm']:g} mm`）",
        "",
    ]
    sections = [
        ('keepLayers', f"#### 一、不升层方案（维持原板 {report['sourceLayers']} 层）"),
        ('upgradeLayers', (f"#### 二、+2 层升层方案（升级至 {report['upgradedLayers']} 层，释放内层参考面与细间距自适应线宽）"
                           if report['upgradedLayers'] > report['sourceLayers']
                           else f"#### 二、{report['upgradedLayers']} 层功能优先双面紧凑方案（原板已为 6 层上限）")),
    ]
    for key, title in sections:
        lines.append(title)
        opts = report.get(key) or []
        if not opts:
            lines.append("- 当前约束下未找到满足 100% 丝印与 ≥1.0 mm 间距的缩小尺寸（建议先裁剪可选排针/按键或启用升层方案）。")
            lines.append("")
            continue
        lines.extend([
            "| 方案代号 | 定位 | 尺寸 (mm) | 面积 (mm²) | 面积缩减 | 层数 | 顶/底分布 (翻面数) | 预估线长 HPWL | 丝印可见 | 布线裕量 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for o in opts:
            w, h = o['sizeMm']
            sc = o['sideCounts']
            mark = f"**{o['id']}**" if o['recommended'] else o['id']
            lines.append(
                f"| {mark} | {o['tag']} | `{w:g} × {h:g}` | `{o['areaMm2']:.1f}` | **-{o['reductionPct']:.1f}%** | "
                f"{o['targetLayers']} 层 | `T{sc['T']}/B{sc['B']}` (`flip={o['flippedCount']}`) | "
                f"`{o['hpwlMm']:.1f} mm` | `{o['silkscreen']}` | {o['routingMargin']} |"
            )
        lines.append("")
    if report.get('notes'):
        lines.append("> 说明：" + "；".join(report['notes']))
    return "\n".join(lines)


def recommend_sizes(path, *, board=None, plan=None, replacements=None,
                    constraints_override=None, gap=1.0, corner_radius=2.0,
                    screw='M2', max_evals=16):
    if finite_gap := float(gap):
        if finite_gap < 0.2:
            raise ValueError('gap 过小')
    plan_dict = (plan if isinstance(plan, dict)
                 else json.loads(Path(plan).read_text('utf-8-sig')) if plan is not None else None)
    src = board_source(path, board or (plan_dict.get('boardUuid') if plan_dict else None))
    info = inspect_project(src)
    board_mm, parts, source_id, board_uid = project_geometry(
        src, plan_dict['keptRefs'] if plan_dict else None, replacements
    )
    if not board_mm:
        raise ValueError('源工程缺少板框尺寸，无法计算缩板比例')

    source_layers = _source_copper_layers(Path(path), board_uid)
    upgraded_layers = min(6, source_layers + 2)
    orig_w, orig_h = float(board_mm['width']), float(board_mm['height'])
    orig_area = float((board_mm.get('profile') or {}).get('areaMm2') or round(orig_w * orig_h, 4))
    source_sides = {r: p.get('layer', 'T') for r, p in parts.items()}
    source_has_bottom_smd = any(
        p.get('layer') == 'B' and not is_through_hole(p['geometry']) for p in parts.values()
    )

    inferred = infer_constraints(src, shrink=plan_dict, clusters=True, replacements=replacements)
    override = deepcopy(constraints_override) if isinstance(constraints_override, dict) else (
        json.loads(Path(constraints_override).read_text('utf-8-sig')) if constraints_override else {}
    )
    override.pop('size', None)

    base_c = merge_constraints(inferred['constraints'], override)
    base_c['gap'] = float(override.get('gap', gap))
    mech = dict(base_c.get('mechanical') or {})
    mech.setdefault('cornerRadiusMm', float(corner_radius))
    mech.setdefault('screw', screw)
    base_c['mechanical'] = mech

    notes = list(dict.fromkeys([*info.get('warnings', ()), *inferred.get('warnings', ())]))
    # Only honor hard anchors if user explicitly passed them; inferred-only source corner anchors
    # frequently collide with newly added 4xM2 corner mounting holes on shrunk outlines.
    user_has_anchors = bool(override.get('anchors') or override.get('fixed'))
    if not user_has_anchors and 'anchors' in base_c:
        base_c.pop('anchors', None)
        notes.append('已将原板接口死坐标锚点转为 sourceCompact 自动贴边避孔排布（保留全部 overhang、proximity、sameSide 与插拔通道约束）')

    grid = _candidate_grid(orig_w, orig_h, orig_area, parts, base_c, max_points=max_evals)

    # Track 1: Keep original copper layer count & original single/double-sided posture (flip = 0)
    keep_c = deepcopy(base_c)
    keep_c['autoFlip'] = False
    if not source_has_bottom_smd and not override.get('doubleSided'):
        # Keep SMD parts on Top while still preserving any Bottom through-hole connector side
        th_bottom = {r: 'B' for r, p in parts.items() if p.get('layer') == 'B' and is_through_hole(p['geometry'])}
        if th_bottom:
            keep_c['doubleSided'] = True
            keep_c['sides'] = th_bottom
        else:
            keep_c.pop('doubleSided', None)
            keep_c.pop('sides', None)
    raw_no_flip = _evaluate_grid(src, parts, source_sides, grid, keep_c, plan_dict, replacements, source_layers)
    keep_evals = list(raw_no_flip)
    # On 2-layer boards, avoid recommending overly packed layouts that leave no copper routing channels
    if source_layers == 2:
        safe_2l = [c for c in keep_evals if c['densityScore'] <= 0.44]
        if safe_2l:
            keep_evals = safe_2l
    keep_opts = _pick_tier_options(
        keep_evals, orig_area, f'{source_layers}L', 'keepLayers', source_layers, add_layers_flag=False
    )

    # Track 2: +2 copper layers (e.g. 2L->4L or 4L->6L). Reuse raw_no_flip without re-running fit,
    # then test functional-first double-sided decoupling ONLY on tighter sizes below the no-flip floor.
    screw_spec = mech.get('screw', 'M2')
    up_evals_no_flip = []
    for item in raw_no_flip:
        rec = deepcopy(item)
        sides_map = placement_sides(parts, rec['constraints'].get('sides'))
        margin, pressure = _routing_margin(
            upgraded_layers, rec['areaMm2'], rec['hpwlMm'], parts, sides_map, screw_spec
        )
        rec['routingMargin'] = margin
        rec['densityScore'] = pressure
        up_evals_no_flip.append(rec)

    min_no_flip_area = min((c['areaMm2'] for c in up_evals_no_flip), default=float('inf'))
    smaller_grid = [sz for sz in grid if sz[0] * sz[1] < min_no_flip_area - 0.5]

    up_evals_flip = []
    if smaller_grid:
        from src.project.infer import _is_pure_decoupling
        same_side_refs = {rule['ref'] for rule in (base_c.get('proximity') or ()) if rule.get('sameSide')}
        user_sides = (override.get('sides') or {})
        user_locks = set(override.get('flipLock') or ())
        decouplers = [
            r for r, p in sorted(parts.items())
            if _is_pure_decoupling(r, p)
            and not is_through_hole(p['geometry'])
            and r not in same_side_refs
            and r not in user_sides
            and r not in user_locks
        ]
        up_flip_c = deepcopy(base_c)
        up_flip_c['doubleSided'] = True
        up_flip_c['autoFlip'] = True
        if decouplers and not source_has_bottom_smd:
            sides_seed = dict(up_flip_c.get('sides') or {})
            for r in decouplers:
                sides_seed[r] = 'B'
            up_flip_c['sides'] = sides_seed
        up_evals_flip = _evaluate_grid(
            src, parts, source_sides, smaller_grid, up_flip_c, plan_dict, replacements, upgraded_layers
        )

    merged_up = list(up_evals_no_flip)
    no_flip_areas = {round(c['areaMm2'], 1) for c in up_evals_no_flip}
    for c in up_evals_flip:
        if round(c['areaMm2'], 1) not in no_flip_areas:
            merged_up.append(c)
    merged_up.sort(key=lambda item: (item['areaMm2'], item['flippedCount'], item['hpwlMm']))

    up_prefix = f'{upgraded_layers}L' if upgraded_layers > source_layers else '6L-DS'
    up_opts = _pick_tier_options(
        merged_up, orig_area, up_prefix, 'upgradeLayers', upgraded_layers,
        add_layers_flag=(upgraded_layers > source_layers),
    )

    options_map = {o['id']: o for o in (*keep_opts, *up_opts)}
    report = dict(
        schemaVersion=1,
        sourceId=source_id,
        boardUuid=board_uid,
        boardName=info['boardName'],
        componentCount=len(parts),
        sourceLayers=source_layers,
        upgradedLayers=upgraded_layers,
        gapMm=base_c['gap'],
        mechanical=base_c['mechanical'],
        originalBoard=dict(
            widthMm=round(orig_w, 3),
            heightMm=round(orig_h, 3),
            areaMm2=round(orig_area, 2),
            copperLayers=source_layers,
            doubleSidedSmd=source_has_bottom_smd,
        ),
        evaluatedGridCount=len(grid),
        keepLayers=keep_opts,
        upgradeLayers=up_opts,
        options=options_map,
        notes=notes,
    )
    report['markdown'] = format_markdown(report)
    return report


def extract_option(report_or_path, option_id, constraints_out=None):
    data = (report_or_path if isinstance(report_or_path, dict)
            else json.loads(Path(report_or_path).read_text('utf-8-sig')))
    options = data.get('options') or {}
    if option_id not in options:
        available = ', '.join(sorted(options)) or '无'
        raise ValueError(f'未找到方案代号 {option_id}（可选：{available}）')
    opt = options[option_id]
    if constraints_out is not None:
        out = Path(constraints_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(opt['constraints'], ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return opt


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='pcb_mini.py recommend',
        description='一键实测评估“不升层 vs +2 层升层”推荐缩板尺寸表，并支持按方案代号直接导出 constraints.json',
    )
    parser.add_argument('path', nargs='?', type=Path, help='源工程 .epro2 / .eprj3 / .epru 路径')
    parser.add_argument('--board', help='目标 PCB 名称或 UUID')
    parser.add_argument('--plan', type=Path, help='prune 裁剪计划 JSON')
    parser.add_argument('--replacements', type=Path, help='shrink-parts 解析后的替换清单 JSON')
    parser.add_argument('--constraints', type=Path, help='可选附加约束覆盖 JSON（不含 size）')
    parser.add_argument('--gap', type=float, default=1.0, help='最小器件间距（mm，默认 1.0）')
    parser.add_argument('--corner-radius', type=float, default=2.0, help='板框圆角半径（mm，默认 2.0）')
    parser.add_argument('--mounting-holes', default='M2', choices=('M1.6', 'M2'), help='四角固定孔规格（默认 M2）')
    parser.add_argument('--max-evals', type=int, default=16, help='候选网格采样上限（默认 16）')
    parser.add_argument('--out', type=Path, help='保存完整推荐报告 JSON（含各方案 constraints）')
    parser.add_argument('--markdown', action='store_true', help='直接向终端打印中文 Markdown 对比表')
    parser.add_argument('--from-report', type=Path, help='从已生成的 recommend.json 中提取选定方案')
    parser.add_argument('--select', help='选定的方案代号（如 2L-2 或 4L-2）')
    parser.add_argument('--constraints-out', type=Path, help='将选定方案的 constraints 导出为 JSON 文件')
    args = parser.parse_args(argv)
    try:
        if args.from_report or args.select:
            if not (args.from_report and args.select):
                parser.error('提取方案需同时指定 --from-report 与 --select')
            opt = extract_option(args.from_report, args.select, args.constraints_out)
            summary = {k: opt[k] for k in ('id', 'tier', 'tag', 'targetLayers', 'sizeMm',
                                           'areaMm2', 'reductionPct', 'sideCounts', 'flippedCount',
                                           'hpwlMm', 'routingMargin', 'buildFlags')}
            if args.constraints_out:
                summary['constraintsOut'] = str(args.constraints_out)
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        if not args.path:
            parser.error('请提供源工程路径，或使用 --from-report 与 --select 提取已选方案')

        report = recommend_sizes(
            args.path, board=args.board, plan=args.plan, replacements=args.replacements,
            constraints_override=args.constraints, gap=args.gap,
            corner_radius=args.corner_radius, screw=args.mounting_holes,
            max_evals=args.max_evals,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if args.markdown:
            print(report['markdown'])
        else:
            brief = dict(
                out=str(args.out) if args.out else None,
                originalBoard=report['originalBoard'],
                componentCount=report['componentCount'],
                keepLayers=[{k: o[k] for k in ('id', 'tag', 'sizeMm', 'reductionPct', 'sideCounts', 'hpwlMm', 'routingMargin')}
                            for o in report['keepLayers']],
                upgradeLayers=[{k: o[k] for k in ('id', 'tag', 'sizeMm', 'reductionPct', 'sideCounts', 'hpwlMm', 'routingMargin', 'buildFlags')}
                               for o in report['upgradeLayers']],
            )
            print(json.dumps(brief, ensure_ascii=False, indent=2))
        return 0 if (report['keepLayers'] or report['upgradeLayers']) else 1
    except (OSError, ValueError, KeyError, TypeError, BadZipFile) as exc:
        parser.error(str(exc))
