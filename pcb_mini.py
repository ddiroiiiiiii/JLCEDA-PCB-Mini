import math


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("尺寸必须是有限数字")
    return value

if __name__ == "__main__":
    from df_pill import main
    main()
