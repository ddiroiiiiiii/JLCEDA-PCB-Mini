"""Reproduce the original DF-Pill measurements from one pinned KiCad file."""
import argparse
import hashlib
from pathlib import Path
import re
import json

REV = "81b969e65d4da92e09bfd792473f16e52884fbc2"
URL = f"https://raw.githubusercontent.com/epchain/df-pill/{REV}/device/df-pill/df-pill.kicad_pcb"
DIGEST = "1edd38d2780b300cb8facee6fe802e1f9ce3ff61376475b8bcc0ebd8876a6360"


def measure(raw):
    raw = raw.replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("原板文件与指定提交不一致，停止测量")
    text = raw.decode()
    edges = re.findall(r"\(gr_line \(start ([\d.]+) ([\d.]+)\) \(end [^)]+\) \(layer Edge.Cuts\)", text)
    xs, ys = zip(*[(float(x), float(y)) for x, y in edges])
    pins = {}
    for block in text.split("\n  (module ")[1:]:
        ref = re.search(r"fp_text reference (\S+)", block)[1]
        if ref == "U2":
            chip = re.search(r"fp_text value (\S+)", block)[1]
        for pad, net in re.findall(r"\(pad (\d+) [^\n]+\n +\(net \d+ /(P[AB]\d+)\)", block):
            pins.setdefault(net, []).append(f"{ref}.{pad}")
    return round(max(xs)-min(xs), 4), round(max(ys)-min(ys), 4), chip, pins


def main():
    parser = argparse.ArgumentParser(description="核对 DF-Pill 原板和指定信号的焊盘网络")
    parser.add_argument("file", nargs="?", type=Path, help="本地源文件，省略则读取仓库内的原板测量记录")
    parser.add_argument("--size", type=float, nargs=2, metavar=("W", "L"))
    parser.add_argument("--pins", nargs="+", default=["PB6","PB7","PA9","PA10"])
    args = parser.parse_args()
    try:
        if args.file:
            w, l, chip, pins = measure(args.file.read_bytes())
        else:
            baseline = Path(__file__).resolve().parents[2]/"hardware/DF-Pill/baseline.json"
            w, l, chip, pins = json.loads(baseline.read_text("utf8"))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{chip}  {w:g} × {l:g} mm  {w*l:g} mm²")
    for net in args.pins:
        if net.upper() not in pins:
            parser.error(f"未找到直接命名的网络 {net}")
        print(net.upper(), "  ".join(sorted(pins[net.upper()])))
    if args.size:
        a, b = args.size
        if not (0 < a <= w and 0 < b <= l):
            parser.error("目标宽、长需为正且分别不超过原板")
        print(f"目标 {a*b:g} mm²，需减少 {1-a*b/(w*l):.1%}。面积预算不代表实物验收。")


if __name__ == "__main__":
    main()
