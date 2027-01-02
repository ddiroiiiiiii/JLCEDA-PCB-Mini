# 源码架构分工

统一入口为仓库根目录的 [pcb_mini.py](../pcb_mini.py)。使用说明请先看 [README](../README.md) 或 [CLI 完整命令速查](../.agents/skills/pcb-mini/references/cli-commands.md)。

## `src/project/` — 通用缩板、布线与实机建板核心

| 模块 | 职责 |
| :--- | :--- |
| [inspect.py](project/inspect.py) | 解析 `.epro2` / `.eprj3` / `.epru` 工程，支持多板枚举（`--list-boards` / `--board`），提取器件库、板框轮廓与引脚网络 |
| [prune.py](project/prune.py) | 按模块或位号裁剪电路，自动清理孤立配套件并保护 USB 数据链路，输出裁剪 BOM、网表与 `shrink_plan.json` |
| [outline.py](project/outline.py) · [mechanical.py](project/mechanical.py) | 解析闭合板框、开槽与圆弧；生成 `R2.0` 圆角与四角 `M2` / `M1.6` 金属化安装焊盘 |
| [geometry.py](project/geometry.py) | 解析器件封装外形、多边形/圆/矩形焊盘、非金属槽孔与顶/底双面坐标变换（底面先局部 Y 镜像再旋转） |
| [infer.py](project/infer.py) | 自动推导板边悬出件、接口锚点及晶振/电源/运放/去耦焊盘级 `proximity` 与 `sameSide` 同面锁死约束 |
| [fit.py](project/fit.py) · [optimize.py](project/optimize.py) | 原板保拓扑缩板（`sourceCompact`）、功能优先双面布局、侧插连接器贴边与插拔走廊禁布（`matingClearance`）、HPWL 局部优化 |
| [silkscreen.py](project/silkscreen.py) | 顶/底双面丝印位号居中避让排版（支持 90° 竖排兜底与 `assembly.svg` 装配图输出） |
| [wiring.py](project/wiring.py) · [layers.py](project/layers.py) · [traces.py](project/traces.py) | 1/2/4/6 层正交试布与 45° 切角减弯；细间距自适应线宽、扇出颈缩与差分对规则审计 |
| [sch_emit.py](project/sch_emit.py) | 裁剪/换件原理图重绘：套用嘉立创官方标准图框（A4–A1/自动多页）、红框大标题、顶底齐平网格排版、自适应网络标签字号及 PCB 属性对齐 |
| [diffpair.py](project/diffpair.py) · [drc_repair.py](project/drc_repair.py) | 差分对预布线；自动布线后原生 DRC 闭环修复（过孔微调、槽孔/焊盘 45° A* 跨层绕让、欠宽加宽、差分蛇形等长） |
| [teardrop.py](project/teardrop.py) | 分层空间索引加速的走线对齐 C1 二次贝塞尔原生泪滴生成（防内桩凸角、拐弯越界、偏心台阶与同向重复） |
| [inherit_pour.py](project/inherit_pour.py) · [ground_fill.py](project/ground_fill.py) · [power_pour.py](project/power_pour.py) | 源工程铺铜继承、参考地平面铺铜与局部电源铺铜规划 |
| [build.py](project/build.py) | 生成一体化 `.eprj3` 工程，驱动嘉立创专业版完成 `+2` 层升层、原生自动布线（含多层双面板 `L2↔最末内层` 错层自愈）、DRC 修复、泪滴、铺铜与原生校验 |
| [pipeline.py](project/pipeline.py) · [sweep.py](project/sweep.py) · [native_usb.py](project/native_usb.py) | 一键全流程编排、多尺寸批量扫描与原生 USB 去桥接改接 |
| [enclosure.py](project/enclosure.py) · [advisor.py](project/advisor.py) | 通用 3D 外壳开窗干涉核查与离线缩板可行性评估 |

## `src/parts/` — 器件选型、真实 0402 缩封装与 3D 同步

- [shrink.py](parts/shrink.py)：安全门禁筛选可缩阻容，实机批量拉取真实立创库替换封装与符号并校验引脚映射（`pinMap`）。
- [builtin_catalog.py](parts/builtin_catalog.py)：内置 44 颗实机验真立创 0402 阻容基础库（全含国内 3D 模型）。
- [sync3d.py](parts/sync3d.py)：按 LCSC 编号同步海外/旧版工程失效 3D 模型至国内立创库（同步刷新 `DEVICE`、`COMPONENT` 与原理图 `ATTR` 行）。
- [lcsc.py](parts/lcsc.py) · [compare.py](parts/compare.py)：嘉立创无头客户端封装（`Editor`）、按 BOM 选料与离线器件比选。

## `src/pcb/` · `src/schematic/` · `src/views/`

- [src/pcb/manufacture.py](pcb/manufacture.py)：只读导出并审计 2/4/6 层 Gerber、钻孔、BOM、顶/底双面 CPL、iBOM、STEP 与 OBJ。
- [src/schematic/schematic_cli.py](schematic/schematic_cli.py)：原理图自动接线、未接脚修复、原生网表回读与原理图 DRC 校验。
- [src/views/preview.py](views/preview.py)：顶/底双面与内层彩色 SVG 预览渲染。
- [src/views/report.py](views/report.py)：单文件零外链、可打印 PDF 的中文离线 HTML 工程验收总报告生成器。
- [src/views/ui_server.py](views/ui_server.py) · [src/views/ui_app.html](views/ui_app.html)：早期本地离线预览工作台原型。
