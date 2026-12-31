"""Enumerate actual candidate sizes, preserving a reproducible pipeline run for each."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from itertools import product
import json
from pathlib import Path

from src.project.inspect import board_source, inspect_project
from src.project.pipeline import ERRORS, config_check, pipeline


def dimension(value):
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('尺寸和步长须为有效数字') from exc
    if not n.is_finite() or n<=0 or n.adjusted() not in range(-6,7):
        raise ValueError('尺寸和步长超出有效范围')
    return n


def axis(spec,budget):
    if len(spec)!=3:
        raise ValueError('范围需提供最小值、最大值、步长')
    lo,hi,step = map(dimension,spec)
    if lo>hi:
        raise ValueError('尺寸下限不能超过上限')
    count = int((hi-lo)//step)+1
    if count>budget:
        raise ValueError('尺寸数量超过 --max-cases')
    return [lo+i*step for i in range(count)]


def sizes(explicit=None,width=None,height=None,budget=100):
    if type(budget)!=int or budget<=0:
        raise ValueError('--max-cases 必须为正整数')
    if explicit:
        if width is not None or height is not None:
            raise ValueError('--size 与范围参数不能混用')
        values = set()
        for pair in explicit:
            if len(pair)!=2:
                raise ValueError('每组尺寸需要宽和长')
            values.add(tuple(map(dimension,pair)))
    else:
        if not width or not height:
            raise ValueError('请指定 --size 或同时指定 --width 和 --height')
        xs,ys = axis(width,budget),axis(height,budget)
        if len(xs)*len(ys)>budget:
            raise ValueError('组合数量超过 --max-cases')
        values = list(product(xs,ys))
    if len(values)>budget:
        raise ValueError('尺寸数量超过 --max-cases')
    return sorted({(float(x),float(y)) for x,y in values})


def save(path,data):
    with path.open('x',encoding='utf8') as f:
        json.dump(data,f,indent=2,ensure_ascii=False,allow_nan=False)


def sweep(path,out,config,dimensions,first=False):
    config_check(config)
    if 'size' in config.get('constraints',{}):
        raise ValueError('扫描时请移除 constraints.size，改由扫描参数提供尺寸')
    if not dimensions:
        raise ValueError('候选尺寸为空')
    source = inspect_project(board_source(path,config.get('board')))
    board = source['boardMm']
    if not board:
        raise ValueError('需要可读取的源板框')
    original = board['width'],board['height']
    source_area = board.get('profile',{}).get('areaMm2',round(original[0]*original[1],8))
    if board.get('outlineError'):
        source_area = None

    def area(pair):
        if tuple(pair)==original and source_area is not None:
            return source_area
        return float(Decimal(str(pair[0]))*Decimal(str(pair[1])))

    choices = sorted(set(tuple(x) for x in dimensions),key=lambda d:(area(d),max(d),d))
    out = Path(out)
    out.mkdir(parents=True,exist_ok=False)
    save(out/'request.json',dict(config=config,sizesMm=choices,first=first,sourceId=source['sourceId']))
    records = []
    routed = 'routing' in config
    result = dict(sourceId=source['sourceId'],boardUuid=source['boardUuid'],originalAreaMm2=source_area,
                  requested=len(choices),routingRequested=routed,bestFit=None,bestRouted=None,warnings=[],
                  scope='仅比较本次指定尺寸和约束，未证明全局最小。通过范围取决于所选网络。')
    for i,dims in enumerate(choices,1):
        job = {**config,'constraints':{**config.get('constraints',{}),'size':list(dims)}}
        folder = f'case-{i:04d}'
        run = pipeline(path,out/folder,job)
        changed = run.get('sourceId')!=source['sourceId']
        if changed and run.get('sourceId'):
            run.update(exitCode=2,failedStage='inspect',error='扫描过程中工程变化，停止比较')
        same = tuple(dims)==original
        row = dict(folder=folder,widthMm=dims[0],heightMm=dims[1],areaMm2=area(dims),
                   reductionPercent=round(100*(1-area(dims)/source_area),4) if source_area else None,
                   outlineMode='source' if same else 'newRectangle',exitCode=run['exitCode'],
                   fit=run['stages']['fit'],audit=run['stages']['audit'],candidate=run.get('candidate'),
                   feasibleCandidates=run.get('feasibleCandidates'),missingLinks=run.get('missingLinks'),
                   viaCount=run.get('viaCount'),lengthMm=run.get('lengthMm'),
                   failedStage=run.get('failedStage'),error=run.get('error'))
        records.append(row)
        for warning in run['warnings']:
            if warning not in result['warnings']:
                result['warnings'].append(warning)
        if changed or run['exitCode']==2:
            break
        if row['fit']=='passed' and result['bestFit'] is None:
            result['bestFit']=row
        if row['audit']=='passed' and result['bestRouted'] is None:
            result['bestRouted']=row
            result['omitted']=run['omitted']
        if first and run['exitCode']==0:
            break
    best = result['bestRouted'] if routed else result['bestFit']
    code = 2 if records[-1]['exitCode']==2 else (0 if best else 1)
    result.update(exitCode=code,evaluated=len(records),remaining=len(choices)-len(records),
                  status=('passed','failed','error')[code],cases=records)
    with (out/'cases.csv').open('x',encoding='utf-8-sig',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    save(out/'sweep.json',result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py sweep',description='比较用户指定尺寸的布局及可选试布结果')
    parser.add_argument('path',type=Path)
    parser.add_argument('--config',type=Path,help='复用 pipeline 配置，不含 constraints.size')
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--size',nargs=2,action='append',metavar=('W','H'),help='目标宽和长，可重复')
    for flag in ['--width','--height']:
        parser.add_argument(flag,nargs=3,metavar=('MIN','MAX','STEP'))
    parser.add_argument('--first',action='store_true',help='按面积递增，首次满足所选检查后停止')
    parser.add_argument('--max-cases',type=int,default=100,help='本次扫描预算，默认最多 100 组')
    parser.add_argument('--replacements')
    args = parser.parse_args(argv)
    try:
        dims = sizes(args.size,args.width,args.height,args.max_cases)
        config = json.loads(args.config.read_text('utf-8-sig')) if args.config else {}
        if args.replacements is not None:
            if not isinstance(config,dict) or 'replacements' in config:
                parser.error('请仅指定一次替换清单')
            config['replacements'] = args.replacements
        if args.board is not None:
            if not isinstance(config,dict) or 'board' in config:
                parser.error('请仅指定一次目标板')
            config['board']=args.board
        result = sweep(args.path,args.out,config,dims,args.first)
        result['out'] = str(args.out)
        cases = result.pop('cases')
        if result['exitCode']==2:
            result['failedCase'] = cases[-1]
        print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
        return result['exitCode']
    except ERRORS as exc:
        parser.error(str(exc))
