import math


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("尺寸必须是有限数字")
    return value

if __name__ == "__main__":
    import sys
    if sys.argv[1:2]==["parts"]:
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
        parser.add_argument("--eda", default="lceda-pro")
        args = parser.parse_args(sys.argv[2:])
        try:
            if args.audit:
                result = audit(args.audit, args.bom)
            else:
                if not args.out:
                    parser.error("在线导出必须指定 --out")
                result = export_package(args.source, args.out, args.eda, args.bom)
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        except (OSError, KeyError, ValueError) as exc:
            parser.error(str(exc))
    else:
        from src.space.df_pill import main
        main()
