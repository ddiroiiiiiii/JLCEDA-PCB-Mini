if __name__ == "__main__":
    import sys
    if sys.argv[1:] in ([], ["-h"], ["--help"]):
        print("""PCB Mini · 小型 PCB 设计命令行工具
用法  python pcb_mini.py <命令> [选项]

通用工程工具（离线）
  enclosure   四面开窗外壳与干涉检查（离线 OBJ、估高或实机导出）
  pipeline    一次运行离线流程并生成结果目录
  sweep       扫描候选板框尺寸，比较布局和试布可行性
  inspect     读取器件、板框、模块与引脚网络
  shrink-parts   可用 --plan 仅分析保留器件的封装缩小候选与保护条件
  compare-parts  根据本地候选表比较封装尺寸与规格
  native-usb  按明确的引脚映射移除桥接芯片并复核 USB 通道
  prune       按功能裁剪，输出 BOM、网络、原理图分区和计划
  infer       从源板推导探出器件、接口锚点和关键阻容邻近约束
  fit         检查矩形布局约束，生成与比较候选布局
  traces      规划或复验1/2/4/6 层正交布线草案
  preview     将布局、分层布线和连接缺口绘制为 SVG
  ui          启动本地可视化缩板选型工作台（浏览器交互界面）

嘉立创专业版
  build       生成原理图与 PCB 工程，可用 --add-layers 或 --target-layers 升层，可选实机布线、铺铜与 DRC
  parts       按 LCSC 编号或 BOM 选料
  schematic   按网络和分区生成原理图
  export      导出或审计生产包

DF-Pill 示例与兼容入口
  place / route / check3d / report    固定案例工具
  baseline    查看原板测量记录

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
    elif sys.argv[1:2]==["sweep"]:
        from src.project.sweep import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["pipeline"]:
        from src.project.pipeline import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["shrink-parts"]:
        from src.parts.shrink import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["compare-parts"]:
        from src.parts.compare import main
        sys.exit(main(sys.argv[2:]))
    elif sys.argv[1:2]==["baseline"]:
        from src.space.df_pill import main
        del sys.argv[1]
        main()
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
    elif sys.argv[1:2]==["route"]:
        from src.pcb.route import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["place"]:
        from src.pcb.place import main
        main(sys.argv[2:])
    elif sys.argv[1:2]==["report"]:
        from src.views.signoff import main
        try:
            main(sys.argv[2:])
        except (OSError, KeyError, ValueError) as exc:
            import argparse
            argparse.ArgumentParser(prog="pcb_mini.py report").error(str(exc))
    elif sys.argv[1:2]==["check3d"]:
        from src.space.enclosure import main
        try:
            main(sys.argv[2:])
        except (OSError, KeyError, ValueError) as exc:
            import argparse
            argparse.ArgumentParser(prog="pcb_mini.py check3d").error(str(exc))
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
        from src.space.df_pill import main
        main()
