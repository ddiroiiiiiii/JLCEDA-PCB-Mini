"""Read-only rectangular board and component height checks."""
import argparse
import json
import math
from pathlib import Path


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("尺寸必须是有限数字")
    return value


def check(data, board=None, limit=None):
    w, h = map(number, data["board_mm"] if board is None else board)
    z = number(data["height_limit_mm"] if limit is None else limit)
    if min(w, h, z) <= 0 or not isinstance(data["parts"], list) or not data["parts"]:
        raise ValueError("板尺寸和限高必须为正，器件列表不能为空")
    issues = []
    seen = set()
    for part in data["parts"]:
        ref = part["ref"]
        if not isinstance(ref, str) or not ref.strip() or ref in seen:
            raise ValueError("位号必须非空且唯一")
        seen.add(ref)
        left, bottom, right, top = map(number, part["box_mm"])
        if left >= right or bottom >= top:
            raise ValueError(f"{ref} 包围盒无效")
        for edge, excess in zip("左右下上", (-left, right-w, -bottom, top-h)):
            if excess > 0:
                issues.append(f"{ref} 超出{edge}板边 {excess:.6g} mm")
        height = part.get("height_mm")
        if height is None:
            issues.append(f"{ref} 高度未知，需补充")
        elif number(height) <= 0:
            raise ValueError(f"{ref} 高度必须为正")
        elif height > z:
            issues.append(f"{ref} 超高 {height-z:.6g} mm")
    return issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--board", type=float, nargs=2, metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--limit", type=float)
    args = parser.parse_args()
    try:
        issues = check(json.loads(args.file.read_text(encoding="utf-8-sig")),
                       args.board, args.limit)
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        parser.error(f"输入无效 {exc}")
    print("\n".join(issues) or "未发现矩形板边或高度问题")
    raise SystemExit(int(bool(issues)))
