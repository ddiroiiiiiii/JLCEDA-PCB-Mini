"""Live LCSC online search, strict electrical filtering, and ranking via JLCEDA Pro."""
import argparse
import json
import math
import re
from pathlib import Path

from src.parts.lcsc import search_devices
from src.parts.shrink import CHIPS, capacitance, resistance

_C_CODE_RE = re.compile(r'^C[1-9][0-9]*$')
_USER_CUSTOM_PREFIX = 'C9900'

_PREFERRED_R_MFG = ('UNI-ROYAL', '厚声', 'YAGEO', '国巨', 'FH', '风华', 'RALEC', '旺诠', 'SAMSUNG', '三星', 'ROHM', '罗姆', 'PANASONIC', '松下')
_PREFERRED_C_MFG = ('SAMSUNG', '三星', 'MURATA', '村田', 'TDK', 'YAGEO', '国巨', 'FH', '风华', 'TAIYO', '太诱', 'PSA', '信昌', 'WALSIN', '华新科', 'HRE', '芯声')
_PREFERRED_LED_MFG = ('XINGLIGHT', '成兴光', 'EVERLIGHT', '亿光', 'KENTO', '丽晶', 'HONGLITRONIC', '鸿利', 'NATIONSTAR', '国星', 'HUBEI', 'KEXIN', 'LITE-ON', '光宝', 'ROHM', 'OSRAM')

_LED_COLOR_MAP = {
    'red': ('红', 'RED'),
    'green': ('绿', 'GREEN', 'EMERALD'),
    'blue': ('蓝', 'BLUE'),
    'yellow': ('黄', 'YELLOW', 'AMBER'),
    'white': ('白', 'WHITE'),
}


def norm_package(pkg):
    """Normalize package strings for strict comparison (e.g. R0402 / 0402(1005) -> 0402)."""
    text = str(pkg or '').strip().upper()
    if not text:
        return ''
    m = re.search(r'(?<!\d)(0201|0402|0603|0805|1206)(?!\d)', text)
    if m and not re.search(r'TH|DIP|PLUG|直插|排阻|ARRAY|4P|8P', text):
        return m.group(1)
    # Collapse spaces/underscores and normalize SOT23-5 -> SOT-23-5
    clean = re.sub(r'[\s_]+', '-', text)
    clean = re.sub(r'\b(SOT|SOD|SOP|SSOP|TSSOP|MSOP|DFN|QFN|LQFP|UFQFPN|TQFP)(\d)', r'\1-\2', clean)
    return clean


def parse_voltage_v(text):
    """Extract maximum rated voltage (V) from field or description."""
    s = str(text or '')
    # Prefer explicit rated voltage tag in Chinese/English descriptions
    m = re.search(r'(?:额定电压|工作电压|耐压|Voltage[- ]?Rated)[^0-9]{0,8}(\d+(?:\.\d+)?)\s*([kK]?)[Vv]\b', s)
    if m:
        val = float(m.group(1))
        return val * 1000.0 if m.group(2) else val
    vals = [float(x) * (1000.0 if k else 1.0)
            for x, k in re.findall(r'(?<![\d.])(\d+(?:\.\d+)?)\s*([kK]?)[Vv]\b', s)]
    return max(vals) if vals else 0.0


def parse_tolerance_pct(text):
    """Extract tolerance percentage (e.g. ±1% -> 1.0)."""
    m = re.search(r'(\d+(?:\.\d+)?)\s*%', str(text or ''))
    return float(m.group(1)) if m else None


def infer_led_color(text):
    """Infer canonical single LED color key (red/green/blue/yellow/white) or None."""
    up = str(text or '').upper()
    if re.search(r'RGB|双色|三色|多色|BI-?COLOR|FULL[- ]?COLOR', up):
        return None
    # Check yellow-green before pure yellow/green
    if '黄绿' in up or 'YELLOW-GREEN' in up or 'YG' in re.findall(r'[A-Z]+', up):
        return 'green'
    for color, tokens in _LED_COLOR_MAP.items():
        if any(tok in up for tok in tokens):
            return color
    return None


def _format_ohms(ohms):
    if ohms == 0:
        return '0Ω'
    if ohms >= 1e6:
        v = ohms / 1e6
        return f'{v:g}MΩ'
    if ohms >= 1e3:
        v = ohms / 1e3
        return f'{v:g}kΩ'
    return f'{ohms:g}Ω'


def _format_cap(uf):
    if uf >= 1.0:
        return f'{uf:g}uF'
    nf = uf * 1000.0
    if nf >= 1.0 - 1e-9:
        return f'{round(nf, 6):g}nF'
    pf = uf * 1e6
    return f'{round(pf, 6):g}pF'


def infer_item_kind(item):
    ref = str(item.get('ref') or '').upper()
    if ref.startswith('LED'):
        return 'LED'
    if ref.startswith('R') and not ref.startswith('RN'):
        return 'R'
    if ref.startswith('C') and not ref.startswith(('CN', 'CON')):
        return 'C'
    if ref.startswith('D'):
        return 'D'
    return 'IC'


def build_queries(item):
    """Build ordered LCSC search queries for a shrink-parts item."""
    kind = infer_item_kind(item)
    pkg = str(item.get('targetPackage') or '').strip()
    val = str(item.get('value') or '').strip()
    text = ' '.join(str(item.get(k) or '') for k in ('value', 'mpn', 'package'))
    if kind == 'R':
        ohms = resistance(val)
        if ohms is None:
            return []
        f = _format_ohms(ohms)
        qs = [f'0402WGF {f}'] if norm_package(pkg) == '0402' else []
        qs.extend([f'厚膜电阻 {f} {pkg}', f'{f} {pkg}'])
        return qs
    if kind == 'C':
        uf = capacitance(val)
        if uf is None or uf <= 0:
            return []
        f = _format_cap(uf)
        return [f'贴片电容 {f} {pkg}', f'{f} {pkg}']
    if kind == 'LED':
        color = infer_led_color(text)
        cn = {'red': '红', 'green': '绿', 'blue': '蓝', 'yellow': '黄', 'white': '白'}.get(color, '')
        xl = {'red': '16-213/R6C', 'green': 'XL-1005UGC', 'blue': 'XL-1005UBC',
              'yellow': 'XL-1005UYC', 'white': 'XL-1005UWC'}.get(color)
        qs = []
        if norm_package(pkg) == '0402':
            qs.append(xl or 'XL-1005UGC')
        if cn:
            qs.extend([f'贴片LED {pkg} {cn}', f'发光二极管 {pkg} {cn}'])
        else:
            qs.extend([f'贴片LED {pkg}', f'发光二极管 {pkg}'])
        return qs
    mpn = str(item.get('mpn') or '').strip()
    if mpn and pkg:
        return [f'{mpn} {pkg}', mpn]
    return [mpn] if mpn else []


def _jlc_class_rank(jlc_class):
    s = str(jlc_class or '').lower()
    if 'basic' in s or '基础' in s:
        return 0
    if 'prefer' in s or '优选' in s:
        return 1
    return 2


def _code_num(code):
    try:
        return int(str(code)[1:])
    except (ValueError, IndexError):
        return 10**12


def _mfg_rank(mfg, preferred):
    up = str(mfg or '').upper()
    for i, name in enumerate(preferred):
        if name in up:
            return i
    return len(preferred)


def _dielectric_rank(text, uf):
    up = str(text or '').upper()
    if any(bad in up for bad in ('Y5V', 'Z5U')):
        return None
    if uf is not None and uf <= 0.001 + 1e-12:
        if 'C0G' in up or 'NP0' in up:
            return 0
        if 'X7R' in up:
            return 1
        if 'X5R' in up:
            return 2
        return 3
    if 'X7R' in up:
        return 0
    if 'C0G' in up or 'NP0' in up:
        return 0
    if 'X5R' in up:
        return 1
    return 2


def is_official_hit(hit):
    """Reject community/user-uploaded junk records without LCSC catalog metadata."""
    code = str(hit.get('code') or '').strip().upper()
    if not _C_CODE_RE.fullmatch(code) or code.startswith(_USER_CUSTOM_PREFIX):
        return False
    if not hit.get('symbol') or not hit.get('footprint'):
        return False
    if not str(hit.get('mfg') or '').strip() or not hit.get('cls'):
        return False
    return True


def filter_and_rank(hits, *, kind='any', target_package=None, value=None,
                    min_voltage=0.0, color=None, require_3d=False):
    """Filter official LCSC hits by electrical/package gates and rank best candidates first."""
    want_pkg = norm_package(target_package) if target_package else ''
    want_ohms = resistance(str(value)) if (kind == 'R' and value is not None) else None
    want_uf = capacitance(str(value)) if (kind == 'C' and value is not None) else None
    want_color = color.lower() if isinstance(color, str) and color else None

    seen_codes = set()
    ranked = []
    for hit in hits or ():
        if not is_official_hit(hit):
            continue
        code = str(hit['code']).strip().upper()
        if code in seen_codes:
            continue
        seen_codes.add(code)

        has3d = bool(hit.get('has3d') or hit.get('model'))
        if require_3d and not has3d:
            continue

        hit_pkg = norm_package(hit.get('package') or hit.get('footprintName'))
        if want_pkg and hit_pkg != want_pkg:
            continue

        cls_text = ' '.join(str(x) for x in (hit.get('cls') or ()))
        desc = str(hit.get('description') or '')
        full_text = f"{cls_text} {hit.get('partType','')} {hit.get('mpn','')} {desc}"
        jlc_rank = _jlc_class_rank(hit.get('jlcClass'))
        code_n = _code_num(code)

        if kind == 'R':
            if '电阻' not in cls_text or re.search(r'排阻|阵列|NETWORK|ARRAY', full_text, re.I):
                continue
            cand_ohms = resistance(str(hit.get('value') or ''))
            if cand_ohms is None:
                m = re.search(r'阻值[:：]\s*([^;；\s]+)', desc)
                cand_ohms = resistance(m.group(1)) if m else None
            if want_ohms is not None:
                if cand_ohms is None:
                    continue
                if want_ohms == 0:
                    if cand_ohms != 0:
                        continue
                elif abs(cand_ohms - want_ohms) / max(want_ohms, 1e-12) > 0.005:
                    continue
            tol = parse_tolerance_pct(hit.get('tolerance') or desc)
            # Prefer thick-film 1% mainstream resistors over expensive 0.1% thin-film or loose 5%
            is_thick = 0 if ('厚膜' in full_text or '薄膜' not in full_text) else 1
            tol_rank = 0 if (tol is not None and 0.5 <= tol <= 1.05) else (1 if tol is not None and tol <= 5.05 else 2)
            if want_ohms == 0:
                tol_rank = 0
            mfg_r = _mfg_rank(hit.get('mfg'), _PREFERRED_R_MFG)
            score = (0 if has3d else 1, jlc_rank, is_thick, tol_rank, mfg_r, code_n)

        elif kind == 'C':
            if '电容' not in cls_text or re.search(r'排容|阵列|电解|钽|TANT|ELECTROLY', full_text, re.I):
                continue
            cand_uf = capacitance(str(hit.get('value') or ''))
            if cand_uf is None:
                m = re.search(r'容值[:：]\s*([^;；\s]+)', desc)
                cand_uf = capacitance(m.group(1)) if m else None
            if want_uf is not None:
                if cand_uf is None or abs(cand_uf - want_uf) / max(want_uf, 1e-12) > 0.01:
                    continue
            diel = _dielectric_rank(f"{hit.get('tempCoeff','')} {desc}", want_uf or cand_uf)
            if diel is None:
                continue
            volt = parse_voltage_v(hit.get('voltage')) or parse_voltage_v(desc)
            if min_voltage > 0 and volt > 0 and volt < min_voltage - 1e-6:
                continue
            # Prefer >= 16V / 25V / 50V rated voltage
            volt_rank = 0 if volt >= max(25.0, min_voltage) else (1 if volt >= max(16.0, min_voltage) else 2)
            mfg_r = _mfg_rank(hit.get('mfg'), _PREFERRED_C_MFG)
            score = (0 if has3d else 1, jlc_rank, diel, volt_rank, mfg_r, code_n)

        elif kind == 'LED':
            if not re.search(r'LED|发光二极管', cls_text, re.I):
                continue
            if re.search(r'RGB|双色|三色|多色|BI-?COLOR|红外|IR\b|UV\b|紫外', full_text, re.I):
                continue
            cand_color = infer_led_color(full_text)
            if want_color and cand_color and cand_color != want_color:
                continue
            color_match = 0 if (not want_color or cand_color == want_color) else 1
            mfg_r = _mfg_rank(hit.get('mfg'), _PREFERRED_LED_MFG)
            score = (0 if has3d else 1, jlc_rank, color_match, mfg_r, code_n)

        else:
            score = (0 if has3d else 1, jlc_rank, code_n)

        ranked.append((score, dict(
            code=code,
            mpn=str(hit.get('mpn') or '').strip(),
            mfg=str(hit.get('mfg') or '').strip(),
            package=hit_pkg or str(hit.get('package') or ''),
            jlcClass=str(hit.get('jlcClass') or ''),
            value=str(hit.get('value') or ''),
            tolerance=str(hit.get('tolerance') or ''),
            tempCoeff=str(hit.get('tempCoeff') or ''),
            voltageV=parse_voltage_v(hit.get('voltage')) or parse_voltage_v(desc) or None,
            has3d=has3d,
            classification=list(hit.get('cls') or ()),
            description=desc,
        )))

    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked]


def online_resolve_missing(missing_items, eda, *, require_3d=True, limit=25, client=None):
    """Search LCSC live for unresolved passive/LED shrink items in one EDA session.

    Multi-pin ICs and review-protected active chips are never blindly auto-matched here.
    """
    specs = {}
    ref_to_spec = {}
    skipped = {}
    for ref, item in missing_items.items():
        kind = infer_item_kind(item)
        if kind not in ('R', 'C', 'LED'):
            skipped[ref] = '非标准 2 脚阻容/单色 LED，请用 search-parts 搜索后人工确认 pinMap'
            continue
        queries = build_queries(item)
        if not queries:
            skipped[ref] = '无法构造有效数值检索词'
            continue
        text = ' '.join(str(item.get(k) or '') for k in ('value', 'mpn', 'package'))
        min_v = parse_voltage_v(text) if kind == 'C' else 0.0
        color = infer_led_color(text) if kind == 'LED' else None
        key = (kind, norm_package(item.get('targetPackage')), str(item.get('value') or '').strip(), min_v, color)
        specs.setdefault(key, dict(kind=kind, targetPackage=item.get('targetPackage'),
                                   value=item.get('value'), minVoltage=min_v, color=color, queries=queries))
        ref_to_spec[ref] = key

    all_queries = [q for s in specs.values() for q in s['queries']]
    raw_by_query = search_devices(all_queries, eda, limit=limit, client=client) if all_queries else {}

    best_by_spec = {}
    audit_by_spec = {}
    for key, s in specs.items():
        combined = []
        for q in s['queries']:
            combined.extend(raw_by_query.get(q) or ())
        candidates = filter_and_rank(
            combined, kind=s['kind'], target_package=s['targetPackage'],
            value=s['value'], min_voltage=s['minVoltage'], color=s['color'],
            require_3d=require_3d,
        )
        if not candidates and require_3d:
            # Record whether a non-3D candidate existed
            fallback = filter_and_rank(
                combined, kind=s['kind'], target_package=s['targetPackage'],
                value=s['value'], min_voltage=s['minVoltage'], color=s['color'],
                require_3d=False,
            )
            audit_by_spec[key] = dict(queries=s['queries'], rawHits=len(combined), matched=0,
                                      rejectedNo3d=len(fallback))
            continue
        if candidates:
            chosen = candidates[0]
            best_by_spec[key] = dict(lcsc=chosen['code'], mpn=chosen['mpn'],
                                     targetPackage=s['targetPackage'], value=s['value'],
                                     source='online')
            audit_by_spec[key] = dict(queries=s['queries'], rawHits=len(combined), matched=len(candidates),
                                      chosen=chosen)
        else:
            audit_by_spec[key] = dict(queries=s['queries'], rawHits=len(combined), matched=0)

    resolved = {}
    audit = {}
    for ref, key in ref_to_spec.items():
        if key in best_by_spec:
            resolved[ref] = dict(best_by_spec[key])
        audit[ref] = audit_by_spec[key]
    for ref, reason in skipped.items():
        audit[ref] = dict(skipped=reason)
    return resolved, audit


def search_parts(query, eda, *, package=None, kind='any', value=None,
                 min_voltage=0.0, color=None, limit=15, require_3d=False, client=None):
    """Search official LCSC devices via JLCEDA Pro and return filtered ranked candidates."""
    fetch_limit = max(int(limit) * 2, 20)
    raw = search_devices([query], eda, limit=fetch_limit, client=client).get(query, [])
    ranked = filter_and_rank(
        raw, kind=kind, target_package=package, value=value,
        min_voltage=min_voltage, color=color, require_3d=require_3d,
    )
    return dict(
        query=query,
        package=norm_package(package) if package else None,
        kind=kind,
        rawHits=len(raw),
        matchedCount=len(ranked),
        candidates=ranked[:int(limit)],
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='pcb_mini.py search-parts',
        description='调用本地嘉立创专业版在线检索立创官方器件库（阻容/LED/分立/IC），按封装、参数与 3D 过滤排序',
    )
    parser.add_argument('query', help='检索关键词，例如 "31.6kΩ 0402"、"33nF 0402"、"CH340E"、"ME6211C33M5G"')
    parser.add_argument('--eda', default='lceda-pro', help='嘉立创专业版可执行文件路径')
    parser.add_argument('--package', help='限定目标封装，例如 0402、SOT-23-5、MSOP-10、UFQFPN-48')
    parser.add_argument('--kind', default='any', choices=['any', 'R', 'C', 'LED', 'IC'], help='器件类型过滤')
    parser.add_argument('--value', help='精确校验阻值或容值，例如 31.6kΩ、33nF')
    parser.add_argument('--min-voltage', type=float, default=0.0, help='电容最低额定耐压 (V)')
    parser.add_argument('--color', choices=['red', 'green', 'blue', 'yellow', 'white'], help='单色 LED 颜色过滤')
    parser.add_argument('--require-3d', action='store_true', help='仅返回自带 3D 模型的器件')
    parser.add_argument('--limit', type=int, default=10, help='最多返回候选数量，默认 10')
    parser.add_argument('--out', type=Path, help='可选：将搜索结果保存为 JSON 文件')
    args = parser.parse_args(argv)
    try:
        result = search_parts(
            args.query, args.eda, package=args.package, kind=args.kind,
            value=args.value, min_voltage=args.min_voltage, color=args.color,
            limit=args.limit, require_3d=args.require_3d,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps(dict(out=str(args.out), query=result['query'],
                                  matchedCount=result['matchedCount'],
                                  top=result['candidates'][:3]), ensure_ascii=False))
            return 0
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))
