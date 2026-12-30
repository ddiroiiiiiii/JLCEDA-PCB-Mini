# DF-Pill 通信小板

## 按设计顺序验收

1. **原理图**。先运行 `python -m src.schematic.circuit_check`。只读本案例的原理图文件，按固定引脚定义核对供电、复位、启动、SWD、通信、GPIO、去耦值和未接脚。当前支持单页、无旋转、网络标签直接接引脚的符号。另需通过嘉立创原理图检查。
2. **PCB 布局**。先核对原理图与 PCB 的器件、封装和网络，再复查器件朝向、去耦距离、板边焊线区及操作空间。
3. **布线**。对照网表检查连通、回流路径、过孔和铜间距，再跑 PCB DRC。原理图变更后重新同步网表。
4. **查看 3D 板**。逐项核对模型与实物料号，检查顶面、底面、侧面、引线和焊点。缺模型的部位需标明。
5. **空间验收**。使用外壳内腔、装配公差和线束弯折范围检查干涉，再测首件。高度预算不能单独证明装得下。

## 接线

顶面朝上，J1 在上。横排从左往右，竖排从上往下。间距 2 mm。**2026-12-26 决策：接口方案改为弯插 2.0 mm 排针**（见 [bom-headers.csv](../hardware/DF-Pill/bom-headers.csv)）；随附 KiCad 草案（`mini.kicad_sch`、`mini.kicad_pcb`、`bom.csv`）保留为历史焊线焊盘基准，尚未按弯插排针更新 PCB。3V3 是同一条外部稳压电源轨，不接 5 V。

| 位置 | 按顺序排列的网络 | 用法 |
| --- | --- | --- |
| J1 上 | 3V3、GND、NRST、BOOT0、PB7、PB6、PA14、PA13、GND、3V3 | 复位、启动、I²C 数据与时钟、SWD 时钟与数据 |
| J2 下 | GND、PA3、PA4、PA5、PA6、PA7、PB0、PB1、3V3 | GPIO、SPI 片选与时钟及 MISO、MOSI、GPIO |
| J3 左 | PA0、PA1、PA2 | GPIO |
| J4 右 | PA10、PA9、GND | 串口 RX、TX、共地 |

按内部时钟规划。外设端需核对 I²C 上拉。采用 1 mm 双层板、单面贴装，5 mm 总高给元件、焊锡、引线和公差共留 4 mm。按下方平出线要求装配后实测。

## 三项复核

| 命令 | 预期 |
| --- | --- |
| `python pcb_mini.py --size 25 40 --pins PB6 PB7` | 2055 → 1000 mm²，U2.42 和 U2.43 分别接原板 P2.11 和 P2.10 |
| `python pcb_mini.py --pins PA9 PA10` | PA10 原板还连 JP11.1。新板取消跳线，直连 J4.1 |
| `python -m src.pcb.verify_board` | 14 个位号匹配，20 个未用引脚，91 个焊盘、41 个命名网络，最小异网铜间距 0.20 mm，铜到板边至少 0.60 mm |

前两条离线读取原板测量记录。若要从源文件重新测量，下载[指定提交的 PCB](https://github.com/epchain/df-pill/blob/81b969e65d4da92e09bfd792473f16e52884fbc2/device/df-pill/df-pill.kicad_pcb)，执行 `python pcb_mini.py df-pill.kicad_pcb --size 25 40`。原项目采用 The Unlicense，随附 KiCad 库另有许可，见[上游说明](https://github.com/epchain/df-pill#license)。

## 订货与高度

### 当前方案：弯插 2.0 mm 排针（嘉立创库器件）

每板 **9 种料号，共 14 颗**（完整清单见 [bom-headers.csv](../hardware/DF-Pill/bom-headers.csv)）。除下方原 6 种 10 颗主控与阻容外，J1–J4 选用华灿天禄（HCTL）2.0 mm 单排弯插排针：

| 位号 | 制造商料号 | 立创编号 | 数量 | 封装 | 塑高 mm | 3D 模型底面偏置 mm |
| --- | --- | --- | ---: | --- | ---: | ---: |
| J1 | [PZ200-1-10-W-2.0-G1](https://www.lcsc.com/product-detail/C19270580.html) | C19270580 | 1 | `HDR-TH_10P-P2.00-H-M-W6.8`（孔 1.00 mm） | 2.00 | -2.80 |
| J2 | [PZ200-1-09-W-2.0-G1](https://www.lcsc.com/product-detail/C19270579.html) | C19270579 | 1 | `HDR-TH_9P-P2.00-H-M-W7.2-N_1`（孔 0.80 mm） | 2.00 | -2.80 |
| J3、J4 | [PZ200-1-03-W-2.0-G1](https://www.lcsc.com/product-detail/C19270573.html) | C19270573 | 2 | `HDR-TH_3P-P2.00-H-M-W6.8`（孔 0.91 mm） | 2.00 | -3.00 |

- 塑高（2.00 mm）、配针长度（4.00 mm）与额定电流（1.5 A）取自嘉立创专业版商城库属性；`Length of End Connection Pin` 字段为空，底面伸出量按官方 3D 模型 Z 偏置（-110.236 / -118.110 mil）暂估，**待核对规格书与实物**。
- **5 mm 限高提示**：按 1.10 mm 板厚（1 mm + 10%）+ 2.00 mm 塑高 + 2.80–3.00 mm 未剪脚底伸估算，**未剪脚总高约 5.90–6.10 mm，超出 5.00 mm 限制 0.90–1.10 mm**；若焊后剪脚至板底留 0.50 mm，则约 3.60 mm（未计弯折公差与对插母头高度）。需在 PCB 迁移与装配阶段结合规格书确认剪脚工艺、改用卧贴 SMD 或放宽外壳高度。
- 三款封装钻孔直径不同（1.00 / 0.80 / 0.91 mm），迁入 PCB 时需按封装核对孔径与板边伸出量，重新布线并复跑 DRC。

### 历史基准：焊线焊盘方案（`bom.csv` 与 KiCad 草案）

以下 6 种料号共 10 颗与 `mini.kicad_*`、`bom.csv`、`assembly.py` 对应，仅作历史对照：

| 位号 | 制造商料号 | 数量 | 最高 mm |
| --- | --- | ---: | ---: |
| U2 | [STM32F103C8T6](https://www.lcsc.com/product-detail/C8734.html) | 1 | [1.60](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf#page=99) |
| C1–C3、C6 | [CL10B104KB8NNNC](https://www.lcsc.com/product-detail/C1591.html) | 4 | [0.90](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/609/CL10B104KB8NNNC_Spec.pdf) |
| C4 | [CL10B103KB8NNNC](https://www.lcsc.com/product-detail/C1589.html) | 1 | [0.90](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/609/CL10B103KB8NNNC_Spec.pdf) |
| C5 | [CL10A105KB8NNNC](https://www.lcsc.com/product-detail/C15849.html) | 1 | [0.90](https://media.digikey.com/pdf/Data%20Sheets/Samsung%20PDFs/CL10A105KB8NNNC_Spec.pdf) |
| C7 | [CL10A106KP8NNNC](https://www.lcsc.com/product-detail/C19702.html) | 1 | [0.90](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/43/CL10A106KP8NNNC_Spec.pdf) |
| R1、R2 | [RC0603FR-0710KL](https://www.lcsc.com/product-detail/C98220.html) | 2 | [0.55](https://yageogroup.com/component-documentation/download/specsheet/RC0603FR-0710KL) |

运行 `python -m src.space.assembly`。按 [1 mm 成品板正公差 10%](https://jlcpcb.com/resources/pcb-thickness)、U2 最大高度 1.60 mm、焊后余量 0.20 mm 计算，裸装配预算 2.90 mm。引线从顶面平出，焊点、绝缘和固定胶的最高点限制在板面以上 3.00 mm，背面留 0.20 mm。总高预算 1.10 + max(1.80, 3.00) + 0.20 = 4.30 mm。5 mm 内剩余 0.70 mm。引线若越过板边，外壳还要留出弯折空间。首件应测量完整线束与板底之间的最大高度。

## 嘉立创 EDA 板级检查

2026-12-25 在专业版 4.1.128 检查。KiCad 直接导入未生成工程，改按[官方文件夹工程格式](https://github.com/easyeda/easyeda-eprj3-format)转换 PCB，采用示例的双层 1 oz 默认规则。该次为单独 PCB 检查。

窗口回读 14 个器件、91 个焊盘、176 段铜线、39 个过孔及 25 个丝印文本。逐脚网络、采购料号与输入一致。严格模式板级 DRC 返回 true，错误明细为空。独立副本增加跨接 J1.1 与 J1.2 的铜线后触发 2 条间距错误。检查范围不包括原理图 ERC、实际装配、供电完整性和上电测试。

## 首版验收

- [x] 核对原板与保留信号，绘制 25 × 40 mm 双层 PCB 草案。
- [x] 对本草案的矩形焊盘、直线铜段和圆形过孔做几何检查。同名铜连通包括单焊盘网络，不代表电路正确。
- [x] 新板原理图、PCB 与规格 BOM 的位号、值、封装和逐脚网络对照通过。20 个未接脚均按单焊盘网络核对。
- [x] 确认 `C7` 实际 3.3 V 直流偏压下的有效电容量（三星官网实测 `3.30 V` 下 `-55.7%` 约 `4.43 µF`，最坏工况约 `2.8–3.8 µF`；短线 3.3 V 供电首件保持现料号实测验证）。电源、复位、启动、内部时钟、调试与回流路径已完成静检，待首件上电复核。
- [x] 嘉立创 EDA 打开转换后的 PCB 并完成板级 DRC；排针版 `STM32-Routed` 已在 Windows 4.1.128 与 Ubuntu 4.1.140 双端通过严格 DRC，并完成 3D 实体视图核查与生产资料包（Gerber/BOM/CPL/iBOM/STEP）导出校验。
- [ ] 装配测量含板厚总高（剪脚后目标 3.60 mm）与排针实物卡尺尺寸，完成外壳干涉复核、供电纹波、SWD 下载、三组通信和六路 GPIO 测试后录制演示。

设计参考 [ST 数据手册](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf) 和 [AN2586](https://www.st.com/resource/en/application_note/an2586-stm32-hardware-design-guidelines-stmicroelectronics.pdf)。旧标签仅记录原型开发历史。

## 2026-12-26 原理图与 PCB 联检

嘉立创专业版 4.1.128 本地工程已把 Control 原理图页和 Mini PCB 绑定到同一块板。导出原理图网表，与 PCB 回读和原始设计逐脚比较，14 个位号、21 个有效网络、71 个已连接引脚、20 个未接脚一致。原 PCB 统计的 41 个命名网络包括 20 个仅有单焊盘的名字。

原理图自动生成的通道编号已同步至 PCB。网表差异错误消失，PCB 严格 DRC 通过。原理图详细检查还报告一组 `ATTRMATCHCODE` 警告，涉及 U2、C1–C7、R1、R2，严格检查返回 false。具体触发条件待确认。保留此项，暂不判定原理图验收通过。

## 上游工具

早期探索阶段曾参考 [easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent)（v1.26.2）的 Agent Skill 与快照思路。随着全面切换至嘉立创 EDA 专业版 4.1 原生命令行与离线 `.eprj3`/`.epro2` 流程，旧版基于外部 `easyeda-agent` 快照的分析脚本与界面已于 2026-12-27 精简移除，当前代码库完全零依赖 `easyeda-agent`。

特此保留致谢：Copyright (c) 2026 zhoushoujianwork and contributors（上游主体 [MIT 许可证](https://github.com/zhoushoujianwork/easyeda-agent/blob/main/LICENSE)，连接器板图美化模块 Apache-2.0，见[上游 NOTICE](https://github.com/zhoushoujianwork/easyeda-agent/blob/main/NOTICE)）。本仓库不分发其技能包、可执行程序或连接器。

## 立创商城器件调用

2026-12-26 使用嘉立创专业版 4.1.128 的 `lib_Device.getByLcscIds` 和 `sch_PrimitiveComponent.create` 直接放置库器件。执行 README 的 BOM 示例并追加 C124378 可复现混合选料页。实际验证 11 个实例、7 种料号。主控 C8734 有 48 个引脚，9 个阻容实例各 2 脚，测试排针 C124378 有 4 脚。仅使用 BOM 时生成 10 个实例，不含排针。

重开后按位号、C 编号和型号核对器件，检查符号、封装、引脚存在，并按来源标识比对库文件和已有的 3D 模型引用。模型引用不代表已加载 3D 实体。仅验证过单单元器件，固定网格供选料预览。此命令不迁移旧图网络、不进行布线。已有草案的焊线焊盘不参与选料。公开仓库只提供代码与 BOM，运行时由用户的 EDA 客户端获取器件。

## 2026-12-26 模块化分区原理图（14 颗商城库器件）

使用 `schematic_cli.py` 基于 `STM32-Headers`（10 颗主控/阻容 + 4 颗弯插 2.0 mm 排针，共 9 种料号 14 颗）与 `hardware/DF-Pill/layout.json` 生成 `private/商城器件验证/STM32-Modular/STM32-Modular.eprj3`（A4，6 个功能分区）。

- 嘉立创专业版 4.1.128 在 `yAxisDirection: "up"` 下执行 `sch_PrimitivePin.modify(..., {noConnected: true})` 会将 `NO_CONNECT` 属性 Y 坐标写反；`schematic_cli.py` 已在修改前记录原始引脚 Y 坐标，关闭后修正 20 处并重开复核（磁盘与回读均无负坐标）。
- 保存重开后：91 脚网表与原设计完全一致，`check_sources` 校验全部 14 颗库来源（符号、封装、3D 模型引用）通过，严格 DRC 返回 `true`、`findings: []`（0 错误、0 警告，原 `STM32-Control` 中的 `ATTRMATCHCODE` 警告不再出现）。
- 尚未基于 `STM32-Modular` 同步创建/重布弯插排针版 PCB，也未做 3D 实体干涉与实测。

## 2026-12-26 排针 PCB 布局检查

`pcb_mini.py place` 在单独副本中调用嘉立创专业版 4.1.128，生成 25 × 40 mm 板框，按 1 mm 名义叠层设置。保存重开后 14 个器件的立创编号、位置、旋转、模型引用和 91 个焊盘网络通过校验。原理图和 PCB 网表不一致的提示已消除。DRC 仍有 21 个网络的 71 项 Connection Error，当前未布线。

顶视，左上为原点，横向向右、纵向向下。单位 mm。

| 接口 | 朝向 | 1 脚坐标 | 针号递增方向 | 估算板外伸出 |
|---|---|---|---|---|
| J1 | 左 | 3, 4 | 向下 | 4.00 |
| J3 | 左 | 3, 30 | 向下 | 4.00 |
| J2 | 右 | 21.8, 34 | 向上 | 4.01 |
| J4 | 右 | 22, 10 | 向上 | 4.00 |

针尖范围取商城封装顶层丝印线端，左右合计宽约 33.01 mm。该估算不含对配插头、插拔余量及制造公差。双侧开口、装入路径和 5 mm 高度仍须核实。J3 与 J4 可互插，丝印仅用于提示。

## 2026-12-26 排针版双层布线与严格 DRC

用户确认冻结双 40 mm 长边外插布局（含针尖约 33.01 mm）、保留通孔弯插排针并采用焊后手工剪脚（板底残留 ≤ 0.50 mm，裸板总高约 3.60 mm），`J3`/`J4` 维持分侧与丝印区分。

运行 `python pcb_mini.py route --source private/商城器件验证/STM32-Layout --out private/商城器件验证/STM32-Routed --eda D:\嘉立创\lceda-pro\lceda-pro.exe --preview private/商城器件验证/STM32-Routed.svg`，在嘉立创专业版 4.1.128 保存重开后校验通过：

- **连通与隔离**：21/21 有效网络单一连通，71 个连接脚全部到位，20 个未接脚无连铜。
- **走线与间距**：185 段 45° 走线（信号 0.22 mm、`+3V3` 0.40 mm、底层 `GND` 0.45 mm），21 个通孔过孔（0.30/0.60 mm，含 9 个地过孔，无盘中孔），未铺大面积铜皮（采用显式加粗地线网格）；离线精确几何核对异网最小铜间距 `0.203 mm`（≥ 0.20 mm），铜到板边最小 `0.89 mm`（≥ 0.50 mm）。
- **一致性与 DRC**：14 颗器件立创编号、冻结坐标、封装钻孔（1.00 / 0.80 / 0.91 mm）、3D 模型引用与 91 焊盘网络与布局版完全一致；**严格模式板级 DRC 返回 `true`、`findings: []`（0 错误、0 警告）**。全量 108 项自动化测试通过。
- **复核备注与待办**：`PA13`（SWDIO）顶层绕行较长，实测下载建议先用 1–2 MHz 速率；尚未完成 3D 实体视图核查、`C7` 直流偏压容值确认与首件实测。

## 2026-12-27 Ubuntu 联调、3D 实体核查、`C7` 偏压与生产包导出

- **Ubuntu 4.1.140 在线复测**：在 Ubuntu 22.04 + Linux 嘉立创专业版 `4.1.140.8cc86230` 下复跑 `pcb_mini.py route --eda /usr/local/bin/lceda-pro`，保存重开严格板级 DRC 同样返回 `drc: true`、`findings: []`，且 `parts C8734` 商城查询正常。
- **3D 实体视图核查（`autoGenerateModels=false`）**：确认全 14 颗实体模型完整到位（无缺失/无占位方块）、排针均朝板外、底面无任何贴片遮挡，便于焊后平口钳剪脚。
  - **真实 3D 宽度与塑体包络**：含针尖总宽为 **33.90 mm**（`X = -4.45 .. +29.45 mm`，比丝印估算宽 `0.89 mm`）。`J1`/`J3`/`J4` 塑体分别超出 `25 mm` 板边 `0.25 / 0.45 / 0.45 mm`，`J2` 塑体内缩 `0.325 mm`（右侧 `J4` 针尖比 `J2` 多伸出 `0.775 mm`）。外壳若贴近 25 mm 板边开槽需预留 ≥ `0.50 mm` 避让；双侧配插 2.0 mm 常规母头加线束弯折空间需按外壳方案单算（约 `46–52 mm`）。
  - **高度预算修正**：3D 实体剖面确认 `-2.80 mm` Z 偏置是以板顶（`Z = 0`）而非板底为基准（`J3`/`J4` 商城模型额外下移 `0.20 mm`，实际塑高仍 `2.00 mm`、尾针 `2.80 mm`）。因此未剪脚总高按模型约 `4.80 mm`（计尾针 `3.00 mm` 与公差约 `5.0–5.3 mm`，仍触及 5.0 mm 红线）；维持**焊后剪脚至板底 ≤ 0.50 mm** 工艺，裸板总高 **`3.60 mm`**（`2.00 + 1.10 + 0.50 mm`），留 `1.40 mm` 余量；插接 2.0 mm 单排母头后顶高约 `+2.1 mm`（总高 `~3.7 mm`）。
- **`C7`（`CL10A106KP8NNNC` / `C19702`）3.3 V 直流偏压核查**：查三星电机官方器件库实测曲线（`25°C, 1 kHz, 1 Vrms`），在 `3.30 Vdc` 下 `ΔC = -55.7%`（有效容值 **`4.43 µF`**；`3.34 Vdc` 实测 `-56.23%` / `4.38 µF`）；叠加 `-10%` 容差、小信号 AC 衰减与 X5R 温漂后最坏约 `2.8–3.8 µF`。已确认维持现 BOM 与布局进入首件打样，上电实测 3.3 V 轨瞬态跌落与纹波（若需更大裕量，后续可零改板直接换同 0603 封装 `22 µF / 10 V` X5R）。
- **生产资料包核验（`private/STM32-Routed-Mfg/`）**：已从 `STM32-Routed` 只读导出 Gerber+钻孔、BOM（CSV/XLSX）、SMT 坐标 CPL（CSV/XLSX）、交互式焊接图 iBOM、PCB 信息表与完整 STEP 装配体（14.9 MB，含全部 14 颗实体模型与板体）。核验确认：板框 `25.0000 × 40.0000 mm`、双层 2 铜层、共 `46` 个金属化孔（`0.30 mm` 过孔 × 21、`1.00 mm` J1 × 10、`0.80 mm` J2 × 9、`0.914 mm` J3/J4 × 6，0 个非金属化孔）、9 料号 14 位号 BOM/CPL 与 `bom-headers.csv` 完全一致。下单注意：板厚选 **`1.0 mm`**、推荐**沉金**（0.5 mm 间距 LQFP48）、SMT 仅贴顶面 10 颗表贴件（`J1–J4` 手工焊并剪脚），上传贴片时复核 `U2` 1 脚朝向。
- **目标外壳数字干涉验收、STL 生成与全链路验收报告（`check3d` / `export` / `report`）**：已定型超薄双侧开窗目标外壳 [enclosure.json](../hardware/DF-Pill/enclosure.json)（外尺寸 `30.0 × 45.0 × 8.0 mm`，内腔 `27.0 × 42.0 × 5.0 mm`，底支撑柱 `0.70 mm`，4 组侧壁避让窗），正式接入 `pcb_mini.py check3d`（含参数化闭壳/开顶 STL 生成与三维实体零干涉校验 `shellSolidClearance`）、`pcb_mini.py export`（实机 `lceda-pro 4.1.140` 导出 8 项生产资料与自动审计）及 `pcb_mini.py report`（单文件离线 HTML 工程验收总报告）。实测 14/14 模型绑定、塑体距内壁最小 `0.55 mm`（≥ 0.30）、4 窗余量 ≥ `0.99 mm`（≥ 0.80）、剪脚后 `topMax = 2.00 mm` / `裸板总高 = 3.60 mm` / `顶部净空 = 1.20 mm` / `底净空 = 0.20 mm`（未剪脚干涉 `-1.00 mm`）、外壳实体与板/排针零干涉、双侧插线参考总宽 `45.90 mm`；全量回归测试（精简移除旧 `easyeda-agent` 快照工具链后）共 **62 项核心测试全部通过**。
