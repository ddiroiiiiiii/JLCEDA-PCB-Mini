# 嘉立创EDA PCB Mini

把通用开发板改成能装进外壳的专用小板。先用开源 [DF-Pill](https://github.com/epchain/df-pill/tree/81b969e65d4da92e09bfd792473f16e52884fbc2) 做一个 STM32F103 通信板，保留串口、I²C、SPI、6 个 GPIO 和 SWD 调试口。

**第一次打开项目？** 先看[项目地图](docs/项目地图.md)，再看[案例文件说明](hardware/DF-Pill/README.md)。

[Ubuntu 安装与迁移](docs/ubuntu.md)

## 设计顺序

原理图 → PCB 布局 → 布线 → 查看 3D 装配 → 核对外壳空间。先确定接口和尺寸要求，最后用装配模型和实物判断能否装入。

## 用商城器件生成原理图

在仓库根目录使用 Python 3.10+，打开嘉立创 EDA 专业版并联网。以下命令使用 Windows 专业版 4.1.128。若客户端不在 PATH，给后两条命令分别追加 `--eda "客户端完整路径/lceda-pro.exe"`。

```sh
python -m pip install -r requirements.txt
python pcb_mini.py parts --bom hardware/DF-Pill/bom-headers.csv --out private/STM32-Headers
python pcb_mini.py schematic --catalog private/STM32-Headers --df-pill --layout hardware/DF-Pill/layout.json --out private/STM32-Modular --preview private/预览
```

1. `parts` 从立创商城库放置 14 颗器件，包括 J1–J4 四组 2.0 mm 弯插排针。选料页未接线。
2. `schematic` 读取随附案例的引脚连接，自动创建图框、按六个功能区排版接线，保存重开后核对网表并运行原理图 DRC。两次 `--out` 都要指定尚不存在的目录。
3. 打开 `private/STM32-Modular/STM32-Modular.eprj3` 或查看预览目录的 PNG 和 SVG。案例预期为 A4、91 个引脚，其中 20 个标记未连接，DRC 通过且无报告项。排针版的 5 mm 限高仍待实物验证。

自备 BOM 每行一个位号，必填 Ref、LCSC，建议填 MPN 精确匹配。Qty 为 0 的行跳过。每次 1–50 颗，匹配不唯一时停止。自定义接线时，把 `--df-pill` 换成 `--nets 文件路径`，JSON 按引脚写全连接，例如 `{"U2.1":"+3V3","U2.2":"NC"}`，并按案例格式提供对应布局。

## 生成排针版 PCB 布局

保存并关闭上一步生成的工程，在仓库根目录运行以下命令。

```sh
python pcb_mini.py place --source private/STM32-Modular --out private/STM32-Layout
```

命令仅支持本案例的单页商城工程。它复制工程，创建 25 × 40 mm PCB，按固定坐标放置器件，再重开检查 14 个料号、方向、模型引用和 91 个焊盘。输出目录内打开原名的 `.eprj3`。若失败，请检查报错，重试时使用新目录。

预期只剩 71 项未布线连接提示。左右排针朝外，按封装丝印估算含针尖宽约 33.01 mm，未计对配插头。若外壳内宽只有 25 mm，当前方案需要修改。暂不可直接投板。

## 排针版双层布线

```sh
python pcb_mini.py route --source private/STM32-Layout --out private/STM32-Routed --preview private/STM32-Routed/STM32-Routed.svg
```

仅适用上一步的固定布局。输出目录必须尚不存在。默认离线写入走线与通孔，不覆铜。程序回读检查 21 网、71 个连接脚、20 个悬空脚和铜间距。SVG 两层均按顶视方向绘制。

追加 `--eda "客户端完整路径/lceda-pro.exe"` 可在副本中保存、重开并检查严格板级 DRC。成功需同时返回 `drc: true` 和 `findings: []`。离线结果中的 `null` 表示未执行客户端检查。

## 离线核对旧版焊线 PCB

在仓库根目录用 Python 3.10 或更高版本运行。先安装依赖。第二条命令单独核对原理图，第三条查看原板接口与缩板目标。后两条用于复查已有 PCB 草案和高度预算。

```sh
python -m pip install -r requirements.txt
python -m src.schematic.circuit_check
python pcb_mini.py --size 25 40 --pins PB6 PB7 PA9 PA10
python -m src.pcb.verify_board
python -m src.space.assembly
```

## 改小了多少

原板 **30 × 68.5 mm**，草案 **25 × 40 mm**，面积减少 **51.3%**。采用外供 3.3 V 和焊线焊盘，取消 USB、板载稳压和高排针。仅焊线版的平出线装配预算 **4.30 mm**，含板厚，待实测。

![原板轮廓和双层板等比例对照](hardware/DF-Pill/compare.svg)

[原理图](hardware/DF-Pill/mini.kicad_sch) · [PCB](hardware/DF-Pill/mini.kicad_pcb) · [物料表](hardware/DF-Pill/bom.csv) · [接口表与验收进度](docs/acceptance.md)

首版开发中。命令用于核对固定案例，改参数不会自动重画板。原理图与 PCB 的 91 个引脚已逐一核对，PCB 严格 DRC 通过。原理图仍有属性警告，3D 装配和实测待完成。

## 致谢

感谢 [zhoushoujianwork 和贡献者的 easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent)。开发时参考了它的 Agent Skill，现场读取嘉立创 EDA 工程使用它的 CLI 和连接器。商城选料使用嘉立创自带 CLI，离线核对和商城选料均无需安装 easyeda-agent。[依赖与许可](docs/acceptance.md#上游工具)

第三方独立项目 · #嘉立创EDA AI生态热身赛
