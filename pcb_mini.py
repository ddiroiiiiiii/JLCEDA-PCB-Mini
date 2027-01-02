if __name__ == "__main__":
    import sys
    if sys.argv[1:] in ([], ["-h"], ["--help"]):
        print("""PCB Mini · 小型 PCB 设计命令行工具
用法  python pcb_mini.py <命令> [选项]

通用工程工具（离线）
  enclosure   四面开窗外壳与干涉检查（离线 OBJ、估高或实机导出）
  pipeline    一键裁剪、缩件、布局、试布、建板及生产包导出
  sweep       扫描候选板框尺寸，比较布局和试布可行性
  recommend   一键实测评估“不升层 vs +2 层升层”推荐缩板尺寸对比表，并按方案代号导出约束
  inspect     读取器件、板框、模块与引脚网络
  shrink-parts   分析封装缩小候选并解析真实立创器件库（analyze / resolve）
  compare-parts  根据本地候选表比较封装尺寸与规格
  native-usb  按明确的引脚映射移除桥接芯片并复核 USB 通道
  prune       按功能裁剪，输出 BOM、网络、原理图分区和计划
  infer       从源板推导探出器件、接口锚点和关键阻容邻近约束，--clusters 扩展接口及芯片外围识别，支持 --replacements
  fit         检查矩形布局约束，生成与比较候选布局
  traces      规划或复验1/2/4/6 层正交布线草案
  report      生成单文件中文 HTML 工程验收总报告
  preview     将布局、分层布线和连接缺口绘制为 SVG
  ui          启动本地可视化缩板选型工作台（浏览器交互界面）

嘉立创专业版
  build       生成原理图与 PCB 工程，支持 --replacements 真实替换器件、--add-layers 升层、--adaptive-width 自适应线宽、--sync-3d 同步 3D 模型及实机布线/铺铜/DRC
  search-parts 在线检索立创官方器件库（阻容/LED/分立/IC），按封装、参数与 3D 过滤排序
  sync-3d     按 LCSC 编号向国内嘉立创库同步海外/旧版工程缺失或失效的 3D 模型绑定
  parts       按 LCSC 编号或 BOM 选料
  schematic   按网络和分区生成原理图
  export      导出或审计生产包

运行 python pcb_mini.py <命令> --help 查看参数。""")
    elif sys.argv[1:2]==["enclosure"]:
        from src.project.enclosure import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["native-usb"]:
        from src.project.native_usb import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["build"]:
        from src.project.build import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["sync-3d"]:
        from src.parts.sync3d import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["sweep"]:
        from src.project.sweep import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["recommend"]:
        from src.project.recommend import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["pipeline"]:
        from src.project.pipeline import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["shrink-parts"]:
        from src.parts.shrink import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["search-parts"]:
        from src.parts.online import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["compare-parts"]:
        from src.parts.compare import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["report"]:
        from src.views.report import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["preview"]:
        from src.views.preview import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["ui"]:
        from src.views.ui_server import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["traces"]:
        from src.project.traces import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["infer"]:
        from src.project.infer import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["fit"]:
        from src.project.fit import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["inspect"]:
        from src.project.inspect import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["prune"]:
        from src.project.prune import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["parts"]:
        from src.parts.lcsc import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["schematic"]:
        from src.schematic.schematic_cli import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["export"]:
        from src.pcb.manufacture import audit, export_package
        import argparse, json
        parser = argparse.ArgumentParser(prog="pcb_mini.py export")
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--audit", type=__import__("pathlib").Path)
        group.add_argument("--source", type=__import__("pathlib").Path)
        parser.add_argument("--out", type=__import__("pathlib").Path)
        parser.add_argument("--bom", type=__import__("pathlib").Path)
        parser.add_argument("--project", type=__import__("pathlib").Path, help="通用审计的 .eprj3 文件或目录")
        parser.add_argument("--generic", action="store_true", help="使用 --source 工程进行通用审计")
        parser.add_argument("--board", help="PCB 名称或 UUID")
        parser.add_argument("--prefix", help="导出文件名前缀")
        parser.add_argument("--with-obj", action="store_true", help="额外导出 OBJ 和覆盖报告")
        parser.add_argument("--allow-missing-step", action="store_true", help="允许缺少部分 3D STEP 器件模型并记录告警")
        parser.add_argument("--eda", default="lceda-pro")
        args = parser.parse_args(sys.argv[2:])
        project = args.project or (args.source if args.generic else None)
        if (args.board or args.generic) and not project:
            parser.error("请选择 --project 或 --source 配合 --generic")
        try:
            if args.audit:
                result = audit(args.audit, args.bom, project=project, board=args.board,
                               allow_missing_step=args.allow_missing_step)
            else:
                if not args.out:
                    parser.error("在线导出必须指定 --out")
                result = export_package(args.source, args.out, args.eda, args.bom,
                                        project=project, board=args.board, prefix=args.prefix,
                                        include_obj=args.with_obj,
                                        allow_missing_step=args.allow_missing_step)
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        except (OSError, KeyError, ValueError) as exc:
            parser.error(str(exc))
    else:
        sys.stderr.write(f"未知命令：{sys.argv[1]}，请运行 python pcb_mini.py --help 查看可用命令。\n")
        sys.exit(2)
