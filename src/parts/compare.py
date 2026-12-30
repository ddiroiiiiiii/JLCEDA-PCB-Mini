"""Offline review of user-supplied alternatives. Never edits the BOM."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

SIZE = ('Width_mm','Length_mm','MaxHeight_mm')


def rows(path, required):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        reader = csv.DictReader(f,strict=True)
        columns = reader.fieldnames or []
        if not required.issubset(columns) or len(set(columns))!=len(columns) or any(
                not k or k!=k.strip() for k in columns):
            raise ValueError(f'{path} 表头无效，必需列 {sorted(required)}，列名不可重复或带首尾空格')
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f'{path} 第 {reader.line_num} 行列数不符')
            yield reader.line_num,{k:v.strip() for k,v in row.items()}


def number(value,label):
    try:
        val = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f'{label} 应为数字') from exc
    if not val.is_finite() or abs(val)>Decimal('1e18') or (val and abs(val)<Decimal('1e-18')):
        raise ValueError(f'{label} 数值无效或越界')
    return val


def load_bom(path):
    parts = {}
    for line,part in rows(path,{'Ref'}):
        if part.get('Qty','1')=='0':
            continue
        ref = part['Ref']
        if part.get('Qty','1')!='1' or not ref or ref in parts:
            raise ValueError(f'BOM 第 {line} 行需要唯一位号和 Qty=1')
        parts[ref]=part
    if not parts:
        raise ValueError('没有可比较的 BOM 器件')
    return parts


def conditions(raw,refs):
    if not isinstance(raw,dict) or raw.keys()-{'all','refs'}:
        raise ValueError('约束只接受 all 和 refs')
    specific = raw.get('refs',{})
    if not isinstance(specific,dict) or specific.keys()-refs.keys():
        raise ValueError('refs 中存在未知位号或格式错误')
    for scope in [raw.get('all',{}),*specific.values()]:
        if not isinstance(scope,dict) or scope.keys()-{'min','max','equal','match'}:
            raise ValueError('每层约束只接受 min、max、equal、match')
        match = scope.get('match',[])
        if not isinstance(match,list) or not all(isinstance(k,str) and k.strip() for k in match):
            raise ValueError('match 需要非空字段名数组')
        for op in ('min','max','equal'):
            values = scope.get(op,{})
            if not isinstance(values,dict):
                raise ValueError(f'{op} 需要字段到阈值的映射')
            for key,v in values.items():
                if not key.strip() or type(v) not in (str,float,int) or not str(v).strip():
                    raise ValueError(f'{op} 约束无效 {key}')
                if op!='equal':
                    limit = number(v,key)
                    if key in SIZE and limit<=0:
                        raise ValueError(f'{key} 应为正')
    return raw.get('all',{}),specific


def assess(candidate,original,scopes):
    failed,missing = [],[]
    sizes = {}
    for key in SIZE:
        if not candidate[key]:
            missing.append(key)
        else:
            sizes[key] = number(candidate[key],key)
            if sizes[key]<=0:
                raise ValueError(f'{key} 必须为正')
    if not candidate['MPN']:
        missing.append('MPN')
    if not candidate['LCSC']:
        missing.append('LCSC')
    elif not re.fullmatch(r'C[1-9][0-9]*',candidate['LCSC']):
        failed.append('LCSC 编号无效')

    for scope in scopes:
        for key in scope.get('match',[]):
            if not original.get(key):
                missing.append('BOM.'+key)
            if not candidate.get(key):
                missing.append(key)
            elif original.get(key) and original[key]!=candidate[key]:
                failed.append(f'{key} 与 BOM 不同')
        for op in ('min','max','equal'):
            for key,limit in scope.get(op,{}).items():
                value = candidate.get(key)
                if not value:
                    missing.append(key)
                elif op=='equal':
                    if value!=str(limit):
                        failed.append(f'{key} 需等于 {limit}')
                elif op=='min' and number(value,key)<number(limit,key):
                    failed.append(f'{key} 低于 {limit}')
                elif op=='max' and number(value,key)>number(limit,key):
                    failed.append(f'{key} 超过 {limit}')
    area = None
    if all(k in sizes for k in SIZE[:2]):
        area = sizes['Width_mm']*sizes['Length_mm']
    status = 'rejected' if failed else 'unknown' if missing else 'matched'
    return dict(candidate=candidate,status=status,failed=sorted(set(failed)),missing=sorted(set(missing)),
                areaMm2=float(area) if area is not None else None)


def compare_parts(bom,catalog,config=None):
    originals = load_bom(bom)
    common,specific = conditions({} if config is None else config,originals)
    groups = {r:[] for r in originals}
    seen = set()
    for line,row in rows(catalog,{'Ref','MPN','LCSC','Value',*SIZE}):
        ref = row['Ref']
        if ref not in originals:
            raise ValueError(f'候选第 {line} 行未知位号 {ref}')
        row['LCSC'] = row['LCSC'].upper()
        ident = (ref,row['LCSC'] or row['MPN'])
        if ident in seen:
            raise ValueError(f'候选第 {line} 行重复 {ident}')
        seen.add(ident)
        try:
            identity = 'Value' if originals[ref].get('Value') else 'MPN'
            result = assess(row,originals[ref],[dict(match=[identity]),common,specific.get(ref,{})])
        except ValueError as exc:
            raise ValueError(f'候选第 {line} 行 {ref}：{exc}') from exc
        groups[ref].append(result)
    results = {}
    for ref,items in groups.items():
        matches = [x for x in items if x['status']=='matched']
        matches.sort(key=lambda x:(x['areaMm2'],number(x['candidate']['MaxHeight_mm'],ref),
                                   x['candidate']['LCSC']))
        best = matches[0] if matches else None
        original = originals[ref]
        delta = None
        if best and all(original.get(k) for k in SIZE[:2]):
            w,l = [number(original[k],k) for k in SIZE[:2]]
            if min(w,l)<=0:
                raise ValueError(f'{ref} 原始尺寸应为正')
            delta = round(100*(1-best['areaMm2']/float(w*l)),5)
        results[ref] = dict(original=original,matchField='Value' if original.get('Value') else 'MPN',
                            matched=[x['candidate']['LCSC'] for x in matches],
                            areaReductionPercent=delta,alternatives=items)
    unresolved = sorted(r for r,d in results.items() if not d['matched'])
    return dict(parts=results,unresolved=unresolved,matchedCount=len(results)-len(unresolved),
                scope='仅筛选所列约束。未验证引脚、电气等效、焊盘兼容性或实际供货；不自动替换。')


def template(bom,target):
    originals = load_bom(bom)
    keys = list(dict.fromkeys(['Ref','MPN','LCSC','Value',*SIZE,*next(iter(originals.values()))]))
    with Path(target).open('x',encoding='utf-8-sig',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=keys)
        writer.writeheader()
        writer.writerows(originals.values())
    return len(originals)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py compare-parts',description='用本地候选表逐位号比较尺寸和规格')
    parser.add_argument('--bom',required=True,type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--catalog',type=Path)
    mode.add_argument('--template',type=Path,help='从 BOM 生成候选 CSV 模板')
    parser.add_argument('--constraints',type=Path)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args(argv)
    try:
        if args.template:
            if args.out or args.constraints:
                parser.error('生成模板不能同时指定 --out 或 --constraints')
            print(json.dumps(dict(rows=template(args.bom,args.template),out=str(args.template)),ensure_ascii=False))
            return 0
        config = json.loads(args.constraints.read_text('utf-8-sig')) if args.constraints else {}
        report = compare_parts(args.bom,args.catalog,config)
        if args.out:
            with args.out.open('x',encoding='utf8') as f:
                json.dump(report,f,indent=2,ensure_ascii=False,allow_nan=False)
            report = {k:v for k,v in report.items() if k!='parts'}
            report['out'] = str(args.out)
        print(json.dumps(report,ensure_ascii=False,separators=(',',':'),allow_nan=False))
        return int(bool(report['unresolved']))
    except (OSError,ValueError,csv.Error) as exc:
        parser.error(str(exc))
