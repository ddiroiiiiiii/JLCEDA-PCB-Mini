"""Run the offline CLI stages with one source and a fresh results directory."""
import argparse
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile

from src.project.fit import fit_project
from src.project.infer import infer_constraints, infer_options, merge_constraints
from src.project.inspect import board_source, inspect_project
from src.project.prune import prune_project
from src.project.traces import audit_traces, compare_candidates, plan_traces
from src.views.preview import render

ERRORS = (OSError,ValueError,KeyError,TypeError,BadZipFile,ElementTree.ParseError)
STAGES = ('inspect','prune','infer','fit','traces','audit','preview')


def options(data, allowed, name):
    if not isinstance(data,dict):
        raise ValueError(f'{name} 需要 JSON 对象')
    if data.keys()-allowed:
        raise ValueError(f'{name} 未知字段 {sorted(data.keys()-allowed)}')
    return data


def config_check(config):
    options(config,{'prune','infer','constraints','routing','checkOnly','board','replacements'},'config')
    if 'replacements' in config:
        value = config['replacements']
        if not isinstance(value,str) or not Path(value).is_file():
            raise ValueError('replacements 必须为存在的文件路径')
    inference = infer_options(config.get('infer',False))
    if 'board' in config and (not isinstance(config['board'],str) or not config['board'].strip()):
        raise ValueError('board 必须是非空 PCB 名称或 UUID')
    if not isinstance(config.get('constraints',{}),dict):
        raise ValueError('constraints 需要 JSON 对象')
    if type(config.get('checkOnly',False))!=bool:
        raise ValueError('checkOnly 需要布尔值')
    if 'prune' in config:
        prune = options(config['prune'],{'dropModules','dropRefs','keepRefs','keepNets','autoClean','allowUsbDisconnect'},'prune')
        for name,val in prune.items():
            if name in ('autoClean','allowUsbDisconnect'):
                if type(val)!=bool:
                    raise ValueError(f'{name} 需要布尔值')
            elif not isinstance(val,list) or any(not isinstance(x,str) or not x.strip() for x in val):
                raise ValueError(f'{name} 需要字符串数组')
    routing = options(config.get('routing',{}),{'rules','nets','compare','candidate','attempts','repairs'},'routing')
    if type(routing.get('compare',False))!=bool or 'candidate' in routing and routing.get('compare'):
        raise ValueError('compare 需要布尔值，开启后不可指定 candidate')
    if not isinstance(routing.get('rules',{}),dict):
        raise ValueError('rules 需要 JSON 对象')
    if 'nets' in routing:
        nets = routing['nets']
        if not isinstance(nets,list) or not nets or any(not isinstance(n,str) or not n.strip() for n in nets):
                raise ValueError('nets 需要非空网络名数组')
    return inference


def pipeline(path,out,config):
    inference = config_check(config)
    path,out = board_source(path,config.get('board')),Path(out)
    out.mkdir(parents=True,exist_ok=False)
    stages = {stage:'skipped' for stage in STAGES}
    summary = dict(status='passed',exitCode=0,stages=stages,artifacts=[],warnings=[],
                   scope='离线几何与布线试算，未运行嘉立创原生 DRC，未验证生产条件。')

    def write(name,data):
        payload = data if isinstance(data,str) else json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)
        with (out/name).open('x',encoding='utf8') as f:
            f.write(payload)
        summary['artifacts'].append(name)

    def check_source(data):
        if data['sourceId']!=summary['sourceId']:
            raise ValueError('执行过程中源工程发生变化，请重新运行')

    def fail(phase):
        stages[phase] = 'failed'
        summary.update(status='failed',exitCode=1,failedStage=phase)

    phase = 'config'
    try:
        write('config.json',config)
        phase = 'inspect'
        report = inspect_project(path)
        write('inspect.json',report)
        summary.update(sourceId=report['sourceId'],originalCount=report['componentCount'],
                       boardUuid=report['boardUuid'],boardName=report['boardName'])
        path = board_source(path.path,report['boardUuid'])
        stages[phase] = 'passed'
        from src.project.geometry import inference_replacements
        replacements = None
        if 'replacements' in config:
            from src.parts.shrink import load_replacements
            replacements = load_replacements(config['replacements'], expected_source_id=report['sourceId'],
                                             expected_board_uuid=report['boardUuid'])
        shrink = None
        c = config.get('constraints',{})
        if 'prune' in config:
            phase = 'prune'
            opts = config['prune']
            shrink = prune_project(path,out/'reduced',target_size=c.get('size'),max_height=c.get('maxHeight'),
                                   drop_modules=opts.get('dropModules',[]),drop_refs=opts.get('dropRefs',[]),
                                   keep_refs=opts.get('keepRefs',[]),keep_nets=opts.get('keepNets',[]),
                                   auto_clean=opts.get('autoClean',True),
                                   allow_usb_disconnect=opts.get('allowUsbDisconnect',False))
            check_source(shrink)
            summary['warnings'].extend(shrink['warnings'])
            summary['artifacts'].extend('reduced/'+n for n in
                ('pruned_bom.csv','pruned_nets.json','pruned_layout.json','shrink_plan.json'))
            stages[phase] = 'passed'
        if inference is not None:
            phase = 'infer'
            token = inference_replacements.set(replacements)
            try:
                inferred = infer_constraints(path,shrink=shrink,edge=c.get('edge',0.2),**inference)
            finally:
                inference_replacements.reset(token)
            check_source(inferred)
            write('inferred.json',inferred)
            summary['warnings'].extend(inferred['warnings'])
            c = merge_constraints(inferred['constraints'],c)
            stages[phase] = 'passed'
        phase = 'fit'
        layout = fit_project(path,c,shrink,config.get('checkOnly',False),replacements)
        check_source(layout)
        write('layout.json',layout)
        summary['warnings'].extend(layout['warnings'])
        summary.update(outlineMode=layout['outlineMode'],componentCount=layout['componentCount'],sizeMm=layout['sizeMm'],
                       feasibleCandidates=sum(not x['issues'] for x in layout['candidates']))
        if not layout['feasible']:
            fail(phase)
            summary['issues'] = layout['candidates'][0]['issues']
        else:
            stages[phase] = 'passed'
            traces = None
            if 'routing' in config:
                phase = 'traces'
                r = config['routing']
                args = dict(replacements=replacements,config=r.get('rules',{}),selected=r.get('nets'),
                            attempts=r.get('attempts',1),repairs=r.get('repairs',0))
                if r.get('compare',False):
                    traces = compare_candidates(path,layout,**args)
                else:
                    traces = plan_traces(path,layout,r.get('candidate',0),**args)
                write('traces.json',traces)
                summary['candidate'] = traces['candidate']
                stages[phase] = 'generated'
                phase = 'audit'
                audit = audit_traces(path,layout,traces,replacements=replacements)
                write('audit.json',audit)
                summary.update({k:audit[k] for k in ('missingLinks','unrouted','omitted','viaCount',
                                'lengthMm','priorityFailures','limitFailures','violationNets')})
                if audit['omitted']:
                    summary['warnings'].append('仅检查所选网络，请查看 omitted 中的未试布网络')
                if audit['passed']:
                    stages[phase] = 'passed'
                else:
                    fail(phase)
            else:
                summary['warnings'].append('未配置 routing，仅检查二维布局')
                summary['candidate'] = 0
            phase = 'preview'
            svg = render(path,layout,traces,replacements=replacements)
            ElementTree.fromstring(svg)
            write('preview.svg',svg)
            stages[phase] = 'passed'
    except ERRORS as exc:
        stages[phase] = 'error'
        summary.update(status='error',exitCode=2,failedStage=phase,error=str(exc))
    with (out/'summary.json').open('x',encoding='utf8') as f:
        json.dump(summary,f,indent=2,ensure_ascii=False,allow_nan=False)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py pipeline',
        description='离线执行工程读入、可选裁剪、布局、可选试布复验及 SVG 预览')
    parser.add_argument('path',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--config',type=Path,help='流程配置 JSON，省略时只执行读板、布局与预览')
    parser.add_argument('--out',type=Path,required=True,help='尚不存在的目录')
    parser.add_argument('--replacements')
    args = parser.parse_args(argv)
    try:
        config = json.loads(args.config.read_text('utf-8-sig')) if args.config else {}
        if args.replacements is not None:
            if not isinstance(config,dict) or 'replacements' in config:
                parser.error('请仅指定一次替换清单')
            config['replacements'] = args.replacements
        if args.board is not None:
            if not isinstance(config,dict) or 'board' in config:
                parser.error('请只在 --board 或配置 board 中指定一次目标板')
            config['board'] = args.board
        result = pipeline(args.path,args.out,config)
        print(json.dumps(dict(out=str(args.out),**result),ensure_ascii=False,separators=(',',':')))
        return result['exitCode']
    except ERRORS as exc:
        parser.error(str(exc))
