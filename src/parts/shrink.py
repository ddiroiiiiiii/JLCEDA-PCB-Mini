"""Suggest nominal footprints and resolve approved parts against an LCSC project."""
import argparse
import csv
from copy import deepcopy
import subprocess
import json
import re
from pathlib import Path
from zipfile import BadZipFile

from src.project.geometry import bounds, project_geometry, transform
from src.project.inspect import board_source, inspect_project, power


# Body width, height, land width, height and centre spacing.
CHIPS = {
    '0201': (.6, .3, .3, .35, .55),
    '0402': (1., .5, .55, .6, .95),
    '0603': (1.6, .8, .8, .9, 1.5),
    '0805': (2., 1.25, 1., 1.4, 1.9),
    '1206': (3.2, 1.6, 1.15, 1.8, 3.),
}
NUMBER = r'(?:\d+(?:\.\d+)?|\.\d+)'


def resistance(value):
    m = re.search(r'(?<![\w.])('+NUMBER+r')\s*(m[ΩRr]|[RrΩkKM])(\d*)(?:[ΩRr]|[Oo]hms?)?(?![a-zA-Z0-9])', value)
    if not m:
        return float(value) if re.fullmatch(NUMBER, value) else None
    n, unit, fraction = m.groups()
    if fraction and '.' in n:
        return None
    return float(n + ('.'+fraction if fraction else '')) * {
        'mΩ': .001, 'mR': .001, 'mr': .001, 'k': 1000, 'K': 1000, 'M': 1e6
    }.get(unit, 1)


def capacitance(value):
    m = re.search(r'(?<![\w.])('+NUMBER+r')\s*([pnuµμ])F\b', value, re.I)
    if m:
        return float(m[1]) / {'n': 1000, 'p': 1000000}.get(m[2].lower(), 1)


def area(rect):
    l, t, r, b = rect
    return round((r-l)*(b-t), 10)


def land_pattern(pads, package):
    # Retain local orientation and polarity, even if PAD records are unordered.
    pins = [p['pin'] for p in pads]
    drill = 0
    if package in CHIPS or package == 'SOD-323':
        w, h, pw, ph, pitch = CHIPS.get(package, (1.7, 1.25, .65, .9, 2.1))
        a, b = [p['center'] for p in pads]
        vertical = abs(a[1]-b[1]) > abs(a[0]-b[0])
        if vertical:
            w, h, pw, ph = h, w, ph, pw
        if a[int(vertical)] > b[int(vertical)]:
            pins.reverse()
        points = [(0, x) if vertical else (x, 0) for x in (-pitch/2, pitch/2)]
    elif package == 'SOT-23-5':
        w, h, pw, ph = 2.9, 1.6, .6, 1.
        pins = list(dict.fromkeys(pins))
        for n in '12345':
            if len(pins) < 5 and n not in pins:
                pins.append(n)
        points = [(-.95, 1.2), (0, 1.2), (.95, 1.2), (.95, -1.2), (-.95, -1.2)]
    elif package.startswith('SW'):
        w, h, pw, ph = 3., 2., .85, .65
        order = sorted(pads, key=lambda p: p['center'])
        pins = [p['pin'] for p in order]
        points = [(-1.65, 0), (1.65, 0)] if len(pins)==2 else [
            (x, y) for x in (-1.65, 1.65) for y in (-.65, .65)]
    else:
        terminal = package.startswith('Terminal')
        pitch, drill, pw = (3.5, 1.2, 2.2) if terminal else (2., .8, 1.4)
        ph = pw
        xs, ys = [sorted(set(axis)) for axis in zip(*(p['center'] for p in pads))]
        if len(xs)*len(ys) != len(pads):
            xs, ys = list(range(len(pads))), [0]
            coords = [(i, 0) for i in xs]
        else:
            coords = [p['center'] for p in pads]
        points = [((xs.index(x)-(len(xs)-1)/2)*pitch, (ys.index(y)-(len(ys)-1)/2)*pitch)
                  for x, y in coords]
        w, h = len(xs)*pitch, len(ys)*pitch
        if terminal:
            if w >= h:
                h += 3.5
            else:
                w += 3.5
    body = (-w/2, -h/2, w/2, h/2)
    lands = [dict(pin=pin, center=[x,y], layer=12 if drill else 1, width=pw, height=ph,
                  angle=0, shape='ELLIPSE' if drill else 'RECT', plated=bool(drill), drill=drill,
                  box=transform((-pw/2,-ph/2,pw/2,ph/2), x,y,0))
             for pin, (x,y) in zip(pins, points, strict=True)]
    padbox = bounds(pt for p in lands for pt in (p['box'][:2],p['box'][2:]))
    return dict(body=body, padBox=padbox, pads=lands, slots=[],
                box=bounds([body[:2],body[2:],padbox[:2],padbox[2:]]))


def rf_device(part):
    text = ' '.join((part['package'], part['mpn'], part['value'])).upper()
    return bool(re.search(r'U[. -]?FL|IPEX|BALUN|RF[-_ ]*(?:SW|开关)|巴伦', text)
                or ('SMA' in text and not part['ref'].upper().startswith('D')
                    and re.search(r'SMA(?![A-Z])', text)))


def classify(p, rf_nets, target):
    ref = p['ref'].upper()
    pkg = p['package'].upper()
    value = p['value'].strip()
    text = ' '.join((value, p['mpn'], pkg)).upper()
    pads = p['geometry']['pads']
    n = len(pads)
    l,t,r,b = p['geometry']['body']
    chip = re.search(r'(?<!\d)(0201|0402|0603|0805|1206)(?!\d)', pkg)
    size = chip[1] if chip else None
    keep = ('keep', '已紧凑或无标准缩小映射', None)
    if p.get('isMcu'):
        return 'protected', '主控或 SoC', None
    if size == '0201' or rf_device(p):
        return 'protected', '射频器件或 0201 封装', None
    if re.search(r'1117|ME6211|RT9013|XC6206|\bLDO\b|线性稳压', text) and re.search(r'SOT[-_ ]?(223|89)', pkg) and len({a['pin'] for a in pads}) <= 5:
        return 'review', '线性稳压器需核对压差、散热与引脚映射', 'SOT-23-5'
    if (ref.startswith(('L','FB')) and not ref.startswith('LED')
            or re.search(r'\d\s*[UNMµΜ]H\b', text) or re.search('SRN|MLZ|EBMS|BLM|IND', p['mpn'], re.I)):
        return 'protected', '电感或磁珠需保持磁性与载流特性', None
    ohms = resistance(value)
    high_power = re.search(r'(?<![\d.])(?:1\s*/\s*[24]|0?\.(?:5|25)|[12])\s*W\b', text)
    if high_power or (ohms is not None and 0 < ohms <= 1 and (
            ref.startswith('R') or size or re.search(r'[ΩR]', value, re.I))):
        return 'protected', '采样、低阻或高功率电阻', None

    terminal = re.search('JL301|WJ126|KF301', p['mpn'], re.I)
    header = 'PZ254' in p['mpn'].upper()
    if n >= 2 and (p['module'] == 'headers_connectors' or terminal or header
                   or re.search(r'HDR|HEADER|TERM|排针|端子|KF30|CONN|插件\s*[,，]\s*P\s*=', text)):
        package = None
        if re.search(r'(?<![\d.])5(?:\.0*8?(?!\d)|\s*MM)', text):
            reason, package = '紧凑端子需核对插配、线径及载流', f'Terminal-3.5mm-{n}P'
        elif re.search(r'(?<![\d.])2\.54(?!\d)', text):
            reason, package = '同针数排针需核对插配与机械间距', f'Header-2.0mm-{n}P'
        if package and area(land_pattern(pads, package)['body']) < area(p['geometry']['body']):
            return 'review', reason, package

    if re.match(r'^(U|IC|Q|SEN|PMIC)', ref) or re.search(r'SENSOR|传感器|BUCK|BOOST|DC-DC|WS2812|SK6812', text):
        return 'protected', '有源器件、传感器或电源管理芯片', None
    if ref.startswith(('R','C','D','LED')) and any(
            net in rf_nets or re.search('RF|ANT|BALUN|LNA',net,re.I) for net in p['nets']):
        return 'protected', '射频信号链路，保持匹配', None

    smaller = size in ('0603','0805','1206') and CHIPS[size][0] > CHIPS[target][0] and n == 2
    if ref.startswith('R'):
        if ohms is None:
            return 'protected', '阻值不明确', None
        if smaller:
            if ohms == 0 and any(map(power, p['nets'])):
                return 'review', '电源跳线需核对载流能力', target
            return 'safe', '普通信号电阻或信号跳线', target
    elif ref.startswith('C') and not ref.startswith(('CN','CON')):
        uf = capacitance(value)
        volts = max((float(v) for v in re.findall(r'('+NUMBER+r')\s*V\b',text)), default=0)
        if re.search(r'CASE[-_ ]?[AE]|TANT|ELECTROLY|电解|钽|CAP[-_ ]?SMD[-_ ]?D|CAP-TH', text):
            return 'protected', '钽或电解电容', None
        if uf is None or uf <= 0:
            return 'protected', '容值不明确', None
        if uf >= 10 or (volts >= 50 and uf >= 1):
            return 'protected', '大容量或高压电容，防止偏压下容量不足', None
        if smaller:
            if uf >= 4.7:
                return 'review', '需核对直流偏压下的有效容值', target
            if volts >= 50:
                return 'review', '需核对耐压及降额', target
            return 'safe', '小容量信号电容', target
    elif ref.startswith('LED') and smaller and size != '1206' and not re.search('RGB|双色|多色|BI-?COLOR',text):
        return 'safe', '单色贴片指示灯', target
    elif ref.startswith('D') and n == 2 and re.search(r'SOD[-_ ]?123|LL[-_ ]?34|SMA',pkg):
        return 'review', '二极管需核对电流与耐压', 'SOD-323'
    elif (ref.startswith('SW') or p['module']=='buttons') and max(r-l,b-t)>=4.5 and n in (2,4):
        return 'review', '核对轻触按键行程、位置及触点', 'SW-3.0x2.0'
    return keep


def analyze_shrink(source, *, board=None, target_passive="0402", include_review=False, shrink=None):
    if target_passive not in CHIPS:
        raise ValueError('未知目标封装')
    path = board_source(source, board)
    report = inspect_project(path)
    selection = {}
    if shrink is not None:
        plan = shrink if isinstance(shrink,dict) else json.loads(Path(shrink).read_text('utf-8-sig'))
        for key in ('sourceId','boardUuid'):
            if not isinstance(plan,dict) or plan.get(key)!=report[key]:
                raise ValueError(f'裁剪清单 {key} 与源板不匹配')
        refs = plan.get('keptRefs')
        if (not isinstance(refs,list) or not refs or not all(isinstance(r,str) for r in refs)
                or len(set(refs))!=len(refs)):
            raise ValueError('裁剪清单 keptRefs 无效')
        selection = dict(keptRefs=refs,prunedCount=report['componentCount']-len(refs))
    dimensions, parts, source_id, uid = project_geometry(path,selection.get('keptRefs'))
    if (source_id,uid) != (report['sourceId'],report['boardUuid']):
        raise ValueError('分析过程中源板发生变化')
    rf_nets = {net for p in parts.values() if rf_device(p) for net in p['nets'] if not power(net)}
    items = []
    for p in parts.values():
        status, reason, package = classify(p, rf_nets, target_passive)
        geometry = p['geometry']
        before = area(geometry['body'])
        candidate = land_pattern(geometry['pads'], package) if package else None
        after = area(candidate['body']) if candidate else before
        items.append(dict(p, isMcu=bool(p.get('isMcu')), status=status, reason=reason,
                          approved=status=='safe' or (include_review and status=='review'),
                          targetPackage=package, targetGeometry=candidate,
                          areaBeforeMm2=before, areaAfterMm2=after, savedAreaMm2=round(before-after,10)))
    items.sort(key=lambda x: -x['savedAreaMm2'])
    total = round(sum(x['areaBeforeMm2'] for x in items),10)
    saved = round(sum(x['savedAreaMm2'] for x in items if x['approved']),10)
    summary = dict(componentCount=len(items), totalBodyAreaMm2=total,
                   afterApprovedAreaMm2=round(total-saved,10), savedApprovedMm2=saved,
                   savedApprovedPct=round(100*saved/total,6) if total else 0,
                   approvedCount=sum(x['approved'] for x in items))
    for status in ('safe','review','protected','keep'):
        summary[status+'Count'] = sum(x['status']==status for x in items)
    return dict(schemaVersion=1, sourceId=source_id, boardUuid=uid, boardName=report['boardName'],
                boardMm=dimensions, targetPassive=target_passive, summary=summary, items=items, **selection)


class _Approved(dict):
    """Keep board identity even when pruning leaves no approved references."""


def load_replacements(path_or_data, *, expected_source_id=None, expected_board_uuid=None):
    data = path_or_data
    if isinstance(data, _Approved):
        data = dict(sourceId=data.source_id, boardUuid=data.board_uuid, items=list(data.values()))
    elif not isinstance(data, dict):
        data = json.loads(Path(data).read_text('utf-8-sig'))
    if not isinstance(data,dict) or not isinstance(data.get('items'),list) or data.get('schemaVersion',1)!=1:
        raise ValueError('封装替换清单格式无效')
    for key, expected in [('sourceId',expected_source_id), ('boardUuid',expected_board_uuid)]:
        if not isinstance(data.get(key),str) or not data[key].strip() or (expected is not None and data[key]!=expected):
            raise ValueError(f'{key} 缺失或与源板不匹配')
    result = _Approved()
    result.source_id, result.board_uuid = data['sourceId'], data['boardUuid']
    seen = set()
    for item in data['items']:
        if not isinstance(item,dict) or not isinstance(item.get('ref'),str) or item['ref'] in seen:
            raise ValueError('器件位号无效或重复')
        ref = item['ref']
        seen.add(ref)
        if item.get('approved') is not True:
            continue
        if item.get('status') == 'protected':
            reason = item.get('overrideReason')
            if item.get('overrideProtection') is not True or not isinstance(reason,str) or not reason.strip():
                raise ValueError(f'{ref} protected 受保护，需 overrideProtection 和非空 overrideReason')
        elif item.get('status') not in ('safe','review'):
            raise ValueError(f'{ref} 不是可替换候选')
        result[ref] = item
    return result


def _rule_key(package, value):
    value = str(value).strip()
    for parse in (capacitance, resistance):
        number = parse(value)
        if number is not None:
            return package.upper(), parse.__name__, number
    return package.upper(), 'text', value.casefold()


def _catalog(source, *, use_builtin=False):
    from src.parts.builtin_catalog import builtin_catalog

    if source == 'builtin' or (source == Path('builtin') and not source.is_file()):
        source = builtin_catalog()
    elif use_builtin:
        refs, rules = _catalog(builtin_catalog())
        if source is not None:
            custom_refs, custom_rules = _catalog(source)
            refs.update(custom_refs)
            rules.update(custom_rules)
        return refs, rules
    elif source is None:
        raise ValueError('请指定 catalog 或启用 builtin_catalog')
    refs, rules = {}, {}
    if not isinstance(source, dict) and Path(source).suffix.lower() == '.csv':
        with Path(source).open(encoding='utf-8-sig', newline='') as stream:
            entries = []
            for row in csv.DictReader(stream):
                if None in row:
                    raise ValueError('CSV 含多余列，请用双引号包围 PinMap')
                entry = dict(lcsc=row['LCSC'], mpn=row.get('MPN'))
                if row.get('PinMap'):
                    pairs = [pair.split(':') for pair in row['PinMap'].split(',')]
                    entry['pinMap'] = dict(pairs)
                    if len(pairs) != len(entry['pinMap']):
                        raise ValueError('pinMap 重复引脚')
                ref = (row.get('Ref') or '').strip()
                if not ref:
                    entry.update(targetPackage=row['TargetPackage'],value=row['Value'])
                entries.append((ref,entry))
    else:
        data = source if isinstance(source,dict) else json.loads(Path(source).read_text('utf-8-sig'))
        entries = list(data.get('refs', {} if 'rules' in data else data).items())
        entries.extend((None, rule) for rule in data.get('rules', []))
    for ref, entry in entries:
        table = refs if ref else rules
        key = ref or _rule_key(entry['targetPackage'], entry['value'])
        if key in table:
            raise ValueError(f'catalog 重复规则 {key}')
        table[key] = entry
    return refs, rules


def _fetch(folder, codes, eda):
    from src.parts import lcsc
    client = lcsc.Editor(eda)
    keys = ('ref','code','mpn','uuid','libraryUuid','symbol','footprint')
    try:
        items = lcsc.requests(list(codes))
        for item in items:
            item['mpn'] = codes[item['code']]
        client.open()
        lcsc.select(items, client.run(lcsc.LOOKUP, codes=list(codes)))
        client.close()
        project,page = lcsc.empty_project(folder)
        client.open(project,page)
        if client.run(lcsc.PLACE,page=page,items=[{k:i[k] for k in keys} for i in items]) is not True:
            raise ValueError('编辑器未确认保存成功')
        client.close()
        client.open(project,page)
        lcsc.verify(items,client.run(lcsc.READ))
        lcsc.check_sources(folder,items)
    finally:
        client.close()


def library_docs(folder):
    from src.project.build import documents
    docs = {}
    for root in [folder, *sorted(folder.glob('batch-*/'))]:
        for key,rows in documents(root).items():
            if key[0] not in ('DEVICE','SYMBOL','FOOTPRINT','BLOB'):
                continue
            if key in docs and docs[key] != rows:
                raise ValueError(f'库 UUID 冲突 {key}')
            docs[key] = rows
    return docs


def _resolve_item(item, entry, docs):
    from src.project.geometry import footprint
    from src.project.sch_emit import meta, pin_numbers
    ref = item['ref']
    code,mpn = entry['lcsc'],entry['mpn']
    matches = []
    for (kind,key),rows in docs.items():
        if kind == 'DEVICE':
            attrs = meta(rows).get('attributes') or {}
            if attrs.get('Supplier Part') == code and (not mpn or attrs.get('Manufacturer Part') == mpn):
                matches.append((key, attrs))
    if len(matches) != 1:
        raise ValueError(f'{ref} {code} {mpn} 精确匹配 {len(matches)} 个 DEVICE')
    device,attrs = matches[0]
    symbol,fp = attrs.get('Symbol'),attrs.get('Footprint')
    try:
        geometry = footprint((h['type'],h.get('id'),v) for h,v in docs['FOOTPRINT',fp])
        numbers = pin_numbers(docs['SYMBOL',symbol])
    except KeyError as exc:
        raise ValueError(f'{ref} 库文档不完整 {exc}') from exc
    old = {p['pin'] for p in item['geometry']['pads']}
    new = {p['pin'] for p in geometry['pads']}
    mapping = entry.get('pinMap')
    if mapping is None:
        if old != new or (len(old)>2 and (item['status']=='review' or
                ref.upper().startswith(('U','IC','Q','PMIC')) or item['targetPackage']=='SOT-23-5')):
            raise ValueError(f'{ref} 必须显式提供 pinMap')
        mapping = {n:n for n in sorted(old)}
    if not isinstance(mapping,dict):
        raise ValueError(f'{ref} pinMap 必须是对象')
    pins = {str(k).strip():str(v).strip() for k,v in mapping.items()}
    targets = set(pins.values())
    if (not old or set(pins)!=old or len(targets)!=len(mapping) or
            not targets <= new or not targets <= set(numbers.values())):
        raise ValueError(f'{ref} pinMap 与源引脚、新封装或符号不匹配')
    after = area(geometry['body'])
    item.update(resolved=True, resolvedLcsc=code, resolvedMpn=attrs.get('Manufacturer Part',''),
                resolvedDeviceUuid=device, resolvedSymbolUuid=symbol, resolvedFootprintUuid=fp,
                resolvedAttrs=attrs, pinMap=pins, targetGeometry=geometry, areaAfterMm2=after,
                savedAreaMm2=round(item['areaBeforeMm2']-after,10))


def resolve_shrink(source, catalog=None, out=None, *, eda=None, library_project=None,
                   partial=False, builtin_catalog=False, online=False, require_3d=True):
    if out is None:
        raise ValueError('请指定输出目录')
    if bool(eda) == bool(library_project):
        raise ValueError('请指定 --eda 或 --library-project 其中之一')
    if online and not eda:
        raise ValueError('--online 需要配合 --eda 使用')
    out = Path(out)
    if out.exists() or out.is_symlink():
        raise ValueError('输出目录已存在')
    data = deepcopy(source) if isinstance(source,dict) else json.loads(Path(source).read_text('utf-8-sig'))
    approved = load_replacements(data)
    use_builtin = builtin_catalog or catalog == 'builtin' or (catalog == Path('builtin') and not Path('builtin').is_file())
    refs,rules = _catalog(catalog, use_builtin=builtin_catalog) if (catalog is not None or builtin_catalog) else ({}, {})
    leds = None
    if use_builtin:
        from src.parts.builtin_catalog import builtin_leds
        leds = builtin_leds()
    missing_items,matched,codes = {},{},{}
    for ref,item in approved.items():
        entry = refs.get(ref)
        if entry is None:
            entry = rules.get(_rule_key(item.get('targetPackage') or '',item['value']),{})
        if not entry and leds and ref.upper().startswith('LED') and (item.get('targetPackage') or '').upper() == '0402':
            from src.parts.online import infer_led_color
            color = infer_led_color(' '.join(str(item.get(k) or '') for k in ('value', 'mpn', 'package')))
            if color and color in leds:
                entry = leds[color]
        code = (entry.get('lcsc') or '').strip().upper()
        if not code:
            missing_items[ref] = item
            continue
        mpn = (entry.get('mpn') or '').strip()
        if codes.get(code) and mpn and codes[code]!=mpn:
            raise ValueError(f'{code} 型号冲突')
        codes[code] = mpn or codes.get(code,'')
        matched[ref] = dict(entry,lcsc=code,mpn=mpn)
    online_audit = {}
    if online and missing_items:
        from src.parts.online import online_resolve_missing
        online_found, online_audit = online_resolve_missing(missing_items, eda, require_3d=require_3d)
        for ref, entry in online_found.items():
            code = entry['lcsc'].strip().upper()
            mpn = (entry.get('mpn') or '').strip()
            if codes.get(code) and mpn and codes[code] != mpn:
                continue
            codes[code] = mpn or codes.get(code, '')
            matched[ref] = dict(entry, lcsc=code, mpn=mpn)
            missing_items.pop(ref, None)
    missing = list(missing_items)
    for ref in missing:
        approved[ref].update(approved=False, resolved=False)
    if missing and not partial:
        raise ValueError('catalog 缺少 LCSC 位号 '+', '.join(missing))
    folder = (out/'library' if eda else Path(library_project)).resolve()
    if eda:
        out.mkdir(parents=True)
        pairs = list(codes.items())
        if not pairs:
            folder.mkdir()
        for i in range(0,len(pairs),50):
            _fetch(folder if not i else folder/f'batch-{i//50+1}',dict(pairs[i:i+50]),eda)
    elif not folder.is_dir():
        raise ValueError('库工程目录不存在')
    docs = library_docs(folder)
    for ref,entry in matched.items():
        _resolve_item(approved[ref],entry,docs)
    data.update(resolved=True,libraryProject=str(folder),unresolvedRefs=missing)
    if online_audit:
        data['onlineResolve'] = online_audit
    summary = data['summary']
    total = summary['totalBodyAreaMm2']
    saved = round(sum(approved[r]['savedAreaMm2'] for r in matched),10)
    summary.update(approvedCount=len(matched),savedApprovedMm2=saved,afterApprovedAreaMm2=round(total-saved,10),
                   savedApprovedPct=round(100*saved/total,6) if total else 0)
    if not eda:
        out.mkdir(parents=True)
    with (out/'resolved-replacements.json').open('x',encoding='utf8') as stream:
        json.dump(data,stream,ensure_ascii=False,indent=2,allow_nan=False)
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py shrink-parts')
    parser.add_argument('action', choices=['analyze','resolve'])
    parser.add_argument('source',type=Path)
    parser.add_argument('--board')
    parser.add_argument('--target',default='0402',choices=CHIPS)
    parser.add_argument('--plan',type=Path,help='仅分析裁剪清单中的保留器件')
    parser.add_argument('--include-review',action='store_true')
    parser.add_argument('--out',type=Path)
    parser.add_argument('--catalog',help='CSV / JSON 路径或 builtin')
    parser.add_argument('--builtin-catalog',action='store_true',help='启用内置 0402 阻容库，自定义规则优先')
    parser.add_argument('--online',action='store_true',help='对未命中内置库的阻容/LED 自动调用嘉立创在线检索立创官方库')
    parser.add_argument('--allow-no-3d',action='store_true',help='配合 --online 使用，允许命中无 3D 模型候选')
    parser.add_argument('--partial',action='store_true')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--eda')
    group.add_argument('--library-project',type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action=='resolve':
            if not (args.catalog or args.builtin_catalog or args.online) or not args.out:
                parser.error('resolve 需要 --catalog、--builtin-catalog 或 --online，并指定 --out')
            report = resolve_shrink(args.source,args.catalog,args.out,eda=args.eda,
                                    builtin_catalog=args.builtin_catalog,library_project=args.library_project,
                                    partial=args.partial,online=args.online,require_3d=not args.allow_no_3d)
            print(json.dumps(dict(out=str(args.out/'resolved-replacements.json'),summary=report['summary'],
                                  unresolvedRefs=report['unresolvedRefs'],
                                  onlineResolved=len([v for v in report.get('onlineResolve',{}).values() if 'chosen' in v])),ensure_ascii=False))
            return 0
        report = analyze_shrink(args.source, board=args.board, target_passive=args.target,
                                include_review=args.include_review, shrink=args.plan)
        if args.out:
            with args.out.open('x',encoding='utf8') as stream:
                json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False)
            report = dict(out=str(args.out),summary=report['summary'])
        print(json.dumps(report,ensure_ascii=False,allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired, BadZipFile) as exc:
        parser.error(str(exc))
