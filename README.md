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

追加 `--eda lceda-pro`（或客户端完整路径）可在副本中保存、重开并检查严格板级 DRC。成功需同时返回 `drc: true` 和 `findings: []`。离线结果中的 `null` 表示未执行客户端检查。Windows `4.1.128` 与 Ubuntu `4.1.140` 均已实测通过。

![排针版双层布线顶/底视图](hardware/DF-Pill/routed-headers.svg)

## 3D 实体核查、外壳 STL 生成与空间验收（`check3d`）

按目标超薄双侧开窗外壳 [enclosure.json](hardware/DF-Pill/enclosure.json)（内腔 `27 × 42 × 5 mm`，外尺寸 `30 × 45 × 8 mm`，左右共 4 组排针避让窗，底支撑柱 `0.70 mm`，焊后剪脚 ≤ `0.50 mm`）核对 3D 实体包络、塑体距内壁净空、开窗对齐、外壳实体零干涉与垂向高度，并可直接生成可打印/CAD 装配的外壳 STL：

```sh
# 在线导出 3D OBJ（禁用占位方块）、核对外壳干涉并生成闭壳 STL
python pcb_mini.py check3d --source private/STM32-Routed --out private/STM32-Routed-3D --eda lceda-pro --preview private/STM32-Routed-3D/enclosure_fit.svg --shell-stl private/STM32-Routed-3D/shell_full.stl

# 已有 OBJ / OBJ ZIP 时可纯离线复核（追加 --open-top 生成开顶底壳 STL；追加 --untrimmed 复现未剪脚底部干涉）
python pcb_mini.py check3d --obj private/STM32-Routed-3D/STM32-Routed-obj.zip --preview private/enclosure_fit.svg --shell-stl private/shell_tray.stl --open-top
```

实测 14/14 实体模型完整、含针尖宽 `33.90 mm`、`J1/J3/J4` 塑体距内壁 ≥ `0.55 mm`、4 组开窗两端余量 ≥ `0.99 mm`、外壳三维实体零干涉（`shellSolidClearance: true`）、剪脚后裸板总高 `3.60 mm`（顶部净空 `1.20 mm`，底脚距内底净空 `0.20 mm`）；若不剪脚则底部干涉 `-1.00 mm`。

![排针版装入 30×45×8 mm 四窗超薄外壳 3D 装配图](hardware/DF-Pill/preview-3d-assembled.png)
![排针版 3D 轴测实体图](hardware/DF-Pill/preview-3d-iso.png)
![排针版 3D 端面高度剖面](hardware/DF-Pill/preview-3d-side.png)
![目标外壳 27×42×5 mm 装配与剪脚剖面核查](hardware/DF-Pill/enclosure-fit.svg)

## 生产资料导出与投板前审计（`export`）

```sh
# 一键从已布线工程只读导出 Gerber+钻孔、BOM、CPL、iBOM、PCB 信息表与 STEP，并自动审计
python pcb_mini.py export --source private/STM32-Routed --out private/STM32-Routed-Mfg --eda lceda-pro

# 已有生产包目录时纯离线审计
python pcb_mini.py export --audit private/STM32-Routed-Mfg
```

自动校验 Gerber 必备 9 层、`.GKO` 精确 `25.00 × 40.00 mm`、主钻孔 46 孔 4 档孔径（`0.30 / 0.80 / 0.914 / 1.00 mm`）、BOM/CPL 与 [bom-headers.csv](hardware/DF-Pill/bom-headers.csv) 逐项一致（10 颗顶面 SMD + 4 组 THT 排针）以及 STEP 装配体包含全部 14 颗器件。

## 一键离线工程验收报告（`report`）

```sh
# 纯公开仓库离线生成单文件 HTML 总报告（无需 private/ 目录）
python pcb_mini.py report --out private/DF-Pill-Report.html

# 挂载真实 3D OBJ 与生产资料包目录，自动嵌入实时核查表与审计结果
python pcb_mini.py report --out private/DF-Pill-Signoff.html --obj private/STM32-Routed-3D/STM32-Routed.obj --mfg private/STM32-Routed-Mfg
```

生成零外链、支持直接打印 PDF 的单文件中文工程验收看板，汇总缩板指标、91 脚原理图网表、双层布线与 3D/外壳图、9 料号 BOM（含 `C7` 3.3 V 直流偏压实测）、7 项外壳干涉核查、生产包审计与投板工艺清单。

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

原板 **30 × 68.5 mm**，新板 **25 × 40 mm**，PCB 面积减少 **51.3%**（取消 USB、板载稳压，改外供 3.3 V）。当前**排针版**实测含针尖宽 `33.90 mm`、焊后剪脚总高 `3.60 mm`，已配对超薄双侧开窗外壳 `30 × 45 × 8 mm`（内腔 `27 × 42 × 5 mm`）通过数字干涉核验；旧**焊线版**平出线装配预算 `4.30 mm` 仍保留对照。

![原板轮廓和双层板等比例对照](hardware/DF-Pill/compare.svg)

[原理图](hardware/DF-Pill/mini.kicad_sch) · [旧版 PCB](hardware/DF-Pill/mini.kicad_pcb) · [排针物料表](hardware/DF-Pill/bom-headers.csv) · [目标外壳规格](hardware/DF-Pill/enclosure.json) · [接口表与验收进度](docs/acceptance.md)

当前已完成 **选料 → 原理图 → PCB 布局 → 双层布线 → 3D 实体与外壳干涉核查/STL 生成 → 生产资料包审计 → 离线 HTML 验收总报告** 全流程数字验证（Windows `4.1.128` 与 Ubuntu `4.1.140` 严格原理图/板级 DRC 均为 `true / []`，`C7` 3.3 V 直流偏压实测已核对，自动化回归测试 126 项通过）。命令面向固定案例，改参数不会自动重画板；实物打样与上电实测暂未实施。

## 致谢

感谢 [zhoushoujianwork 和贡献者的 easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent)。开发时参考了它的 Agent Skill，现场读取嘉立创 EDA 工程使用它的 CLI 和连接器。商城选料使用嘉立创自带 CLI，离线核对和商城选料均无需安装 easyeda-agent。[依赖与许可](docs/acceptance.md#上游工具)

第三方独立项目 · #嘉立创EDA AI生态热身赛
