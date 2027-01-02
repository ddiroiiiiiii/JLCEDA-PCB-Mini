"""Run the CLI stages with one source and a fresh results directory."""
import argparse
import json
import re
from subprocess import SubprocessError
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile

from src.views.report import generate_report
from src.parts.shrink import analyze_shrink, load_replacements, resolve_shrink
from src.pcb.manufacture import export_package
from src.project import silkscreen
from src.project.build import build_project
from src.project.fit import constraints, fit_project
from src.project.geometry import project_geometry
from src.project.mechanical import DEFAULT_MECHANICAL
from src.project.infer import infer_constraints, infer_options, merge_constraints
from src.project.inspect import board_source, inspect_project
from src.project.prune import prune_project
from src.project.traces import audit_traces, compare_candidates, plan_traces
from src.views.preview import render

ERRORS = (RuntimeError,SubprocessError,OSError,ValueError,KeyError,TypeError,BadZipFile,ElementTree.ParseError)
STAGES = ('inspect','prune','infer','fit','traces','audit','preview')


def options(data, allowed, name):
    if not isinstance(data,dict):
        raise ValueError(f'{name} 需要 JSON 对象')
    if data.keys()-allowed:
        raise ValueError(f'{name} 未知字段 {sorted(data.keys()-allowed)}')
    return data


SCHEMAS = {
    'shrink': dict(target=str, includeReview=bool, catalog=(str,dict), builtinCatalog=bool, partial=bool,
                   eda=str, libraryProject=str),
    'build': dict(eda=str, addLayers=bool, targetLayers=int, adaptiveWidth=bool,
                  paper=str, multiSheet=bool, pour=str, pourLayers=str, pourInset=(int,float),
                  autoroute=bool, routeTimeout=int, name=str, noSchematic=bool,
                  redraw=bool, wirePolicy=(dict,str), sync3d=bool,
                  teardrops=bool, drcRepair=bool, preRouteDiff=bool),
    'export': dict(eda=str, generic=bool, prefix=str, withObj=bool, allowMissingStep=bool),
}


def config_check(config):
    options(config,{'prune','infer','constraints','routing','checkOnly','board','replacements',
                    'defaultMechanical','requireAllDesignators','report',*SCHEMAS},'config')
    for key in ('defaultMechanical','requireAllDesignators','report'):
        if type(config.get(key,False)) is not bool:
            raise ValueError(f'{key} 需要布尔值')
    for section,schema in SCHEMAS.items():
        for key,value in options(config.get(section,{}),schema.keys(),section).items():
            types = schema[key]
            if type(value) not in (types if isinstance(types,tuple) else (types,)) or (
                    isinstance(value,str) and not value.strip()):
                raise ValueError(f'{section}.{key} 类型错误或为空')
    if 'shrink' in config and 'replacements' in config:
        raise ValueError('shrink 与 replacements 互斥')
    if 'export' in config and 'build' not in config:
        raise ValueError('export 需要 build')
    if 'replacements' in config:
        value = config['replacements']
        if not isinstance(value,str) or not Path(value).is_file():
            raise ValueError('replacements 必须为存在的文件路径')
    raw = config.get('infer',False)
    if isinstance(raw,dict) and 'clusters' in raw:
        raw = raw.copy()
        clusters = raw.pop('clusters')
        if type(clusters) is not bool:
            raise ValueError('infer.clusters 需要布尔值')
        inference = dict(infer_options(raw),clusters=clusters)
    else:
        inference = infer_options(raw)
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


def select_silkscreen(path,layout,replacements,require_all,summary):
    board,parts,_,_ = project_geometry(path,layout['keptRefs'],replacements)
    rules = constraints(layout['constraints'],parts,[board['width'],board['height']],board)
    candidates = layout['candidates']
    scores = {}
    for i,candidate in enumerate(candidates):
        if candidate['issues']:
            continue
        # label mutates attributes. Give each trial its own minimal component rows.
        rows = [(dict(type='COMPONENT',id=r),dict(attrs=dict(Designator=r))) for r in parts]
        report = silkscreen.label(rows,parts,candidate['poses'],rules,sides=candidate.get('sides'))
        scores[i] = (len(report['unresolved']),report['placed'])
        if not require_all:
            break
    best = next((i for i,(missing,_) in scores.items() if not missing),0)
    if best:
        candidates.insert(0,candidates.pop(best))
    missing,placed = scores[best]
    summary.update(silkscreenPlaced=placed,silkscreenUnresolved=missing)
    if require_all and missing:
        summary['warnings'].append(f'所有可行候选均有未放置位号，首选布局缺少 {missing} 个位号')


def pipeline(path,out,config):
    inference = config_check(config)
    path,out = board_source(path,config.get('board')),Path(out)
    out.mkdir(parents=True,exist_ok=False)
    stages = {stage:'skipped' for stage in STAGES}
    stages.update({k:'skipped' for k in SCHEMAS if k in config})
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
        manifest = config.get("replacements")
        replacements = None
        if 'replacements' in config:
            replacements = load_replacements(config['replacements'], expected_source_id=report['sourceId'],
                                             expected_board_uuid=report['boardUuid'])
        shrink = None
        c = config.get('constraints',{}).copy()
        if config.get('defaultMechanical'):
            c.setdefault('mechanical',DEFAULT_MECHANICAL.copy())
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
        if 'shrink' in config:
            phase = 'shrink'
            opts = config[phase]
            plan = analyze_shrink(path,shrink=shrink,target_passive=opts.get('target','0402'),
                                  include_review=opts.get('includeReview',False))
            check_source(plan)
            write('shrink-parts.json',plan)
            manifest = out/'shrink-parts.json'
            summary.update(shrinkApprovedCount=plan['summary']['approvedCount'],shrinkResolved=False)
            if 'catalog' in opts or opts.get('builtinCatalog'):
                library = opts.get('libraryProject')
                resolved = resolve_shrink(plan,opts.get('catalog'),out=out/'resolved',
                                          builtin_catalog=opts.get('builtinCatalog',False),
                                          library_project=library,eda=None if library else opts.get('eda'),
                                          partial=opts.get('partial',False))
                manifest = out/'resolved/resolved-replacements.json'
                summary['artifacts'].append('resolved/resolved-replacements.json')
                summary.update(shrinkResolved=True,shrinkApprovedCount=resolved['summary']['approvedCount'])
            replacements = load_replacements(manifest,expected_source_id=report['sourceId'],
                                             expected_board_uuid=report['boardUuid'])
            stages[phase] = 'passed'
        if inference is not None:
            phase = 'infer'
            inferred = infer_constraints(path,shrink=shrink,edge=c.get('edge',0.2),
                                         replacements=replacements,**inference)
            check_source(inferred)
            write('inferred.json',inferred)
            summary['warnings'].extend(inferred['warnings'])
            c = merge_constraints(inferred['constraints'],c)
            stages[phase] = 'passed'
        phase = 'fit'
        layout = fit_project(path,c,shrink,config.get('checkOnly',False),replacements)
        check_source(layout)
        if layout['feasible']:
            select_silkscreen(path,layout,replacements,config.get('requireAllDesignators'),summary)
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
                if 'build' not in config:
                    summary['warnings'].append('未配置 routing，仅检查二维布局')
                summary['candidate'] = 0
            phase = 'preview'
            svg = render(path,layout,traces,replacements=replacements)
            ElementTree.fromstring(svg)
            write('preview.svg',svg)
            stages[phase] = 'passed'
            if 'build' in config and not summary['exitCode']:
                phase = 'build'
                opts = config[phase]
                kwargs = {('sync_3d' if k=='sync3d' else re.sub('[A-Z]',lambda m:'_'+m[0].lower(),k)):v for k,v in opts.items()}
                built = build_project(path,layout,out/'project',candidate=summary['candidate'],
                                      traces_report=traces,replacements=manifest,**kwargs)
                write('project/build.json',built)
                project = Path(built['project'])
                summary.update(buildProject=str(project),buildReport=str(out/'project/build.json'),
                               scope='工程已生成，验证范围见建板及导出报告。')
                for key in ('routed','schDrcPassed','otherDrcErrors'):
                    if key in built:
                        summary[key] = built[key]
                if opts.get('eda') and (built.get('schDrcPassed') is False or built.get('otherDrcErrors')
                                        or (opts.get('autoroute') and not built.get('routed'))):
                    fail(phase)
                else:
                    stages[phase] = 'passed'
            if 'export' in config and not summary['exitCode']:
                phase = 'export'
                opts = config[phase]
                folder = out/'mfg'
                summary.update(exportDir=str(folder),exportPassed=False)
                if project not in (out/'project').glob('*.eprj3') or not project.is_file():
                    raise ValueError('未找到本次 build 生成的 .eprj3 工程')
                if 'eda' not in opts:
                    raise ValueError('export 需要 eda')
                # pcb_session discovers the project in a directory. Audit accepts the file.
                exported = export_package(project.parent,folder,opts['eda'],prefix=opts.get('prefix'),
                                          project=project if opts.get('generic',True) else None,
                                          include_obj=opts.get('withObj',False),
                                          allow_missing_step=opts.get('allowMissingStep',False))
                folder.mkdir(exist_ok=True)
                write('mfg/export.json',exported)
                summary['exportPassed'] = exported.get('pass',exported.get('passed')) is True
                if summary['exportPassed']:
                    stages[phase] = 'passed'
                else:
                    fail(phase)
    except ERRORS as exc:
        stages[phase] = 'error'
        summary.update(status='error',exitCode=2,failedStage=phase,error=str(exc))
    if config.get('report') is True:
        try:
            generated = generate_report(out/'report.html', pipeline_dir=out, pipeline_summary=summary)
            summary['reportHtml'] = generated['out']
            summary['artifacts'].append('report.html')
            stages['report'] = 'passed'
        except ERRORS as exc:
            stages['report'] = 'error'
            if summary['exitCode']:
                summary['warnings'].append(f'报告生成失败 {exc}')
            else:
                summary.update(status='error',exitCode=2,failedStage='report',error=str(exc))
    with (out/'summary.json').open('x',encoding='utf8') as f:
        json.dump(summary,f,indent=2,ensure_ascii=False,allow_nan=False)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py pipeline',
        description='读板、裁剪、缩件、布局、试布复验、预览、建板及导出')
    parser.add_argument('path',type=Path)
    parser.add_argument('--board',help='目标 PCB 名称或 UUID')
    parser.add_argument('--config',type=Path,help='流程配置 JSON，省略时只执行读板、布局与预览')
    parser.add_argument('--out',type=Path,required=True,help='尚不存在的目录')
    parser.add_argument('--replacements')
    parser.add_argument('--default-mechanical',action='store_true',help='默认使用 R2 圆角和四角 M2 孔')
    parser.add_argument('--eda',help='为未指定 eda 的缩件、建板及导出阶段提供编辑器路径')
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
        if isinstance(config,dict):
            if args.default_mechanical:
                config['defaultMechanical'] = True
            if args.eda is not None:
                for section in SCHEMAS:
                    if isinstance(config.get(section),dict):
                        config[section].setdefault('eda',args.eda)
        result = pipeline(args.path,args.out,config)
        print(json.dumps(dict(out=str(args.out),**result),ensure_ascii=False,separators=(',',':')))
        return result['exitCode']
    except ERRORS as exc:
        parser.error(str(exc))
