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
    else:
        from src.space.df_pill import main
        main()
