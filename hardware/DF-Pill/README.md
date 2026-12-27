# STM32 通信板案例

目标是将 DF-Pill 从 30 × 68.5 mm 缩到 25 × 40 mm，含板厚尽量控制在 5 mm 以内。

## 当前设计 · 四组弯插排针

- [bom-headers.csv](bom-headers.csv) 决定选什么器件。9 种料号共 14 颗器件，其中 J1 至 J4 是 2.0 mm 弯插排针。
- [layout.json](layout.json) 决定原理图的标题、分区和器件位置。它不控制 PCB 上的实际位置。
- [mini.kicad_sch](mini.kicad_sch) 提供共用的电气连接。CLI 读取并检查它，再用商城器件生成嘉立创原理图。
- [enclosure.json](enclosure.json) 定义面向该排针板的超薄双侧开窗目标外壳（内腔 `27 × 42 × 5 mm`，外尺寸 `30 × 45 × 8 mm`，底支撑柱 `0.70 mm`，焊后剪脚 ≤ `0.50 mm`）。
- 展示图：[preview-3d-assembled.png](preview-3d-assembled.png)（板入壳 3D 装配）、[routed-headers.svg](routed-headers.svg)（双层布线）、[preview-3d-iso.png](preview-3d-iso.png)（3D 轴测）、[preview-3d-side.png](preview-3d-side.png)（X-Z 端面剖面）、[enclosure-fit.svg](enclosure-fit.svg)（外壳装配与剪脚干涉图）。

按[首页步骤](../../README.md)可完整复现：`parts → schematic → place → route → check3d → export → report`。当前排针版已完成原理图与双层 PCB 严格 DRC（Windows 4.1.128 & Ubuntu 4.1.140 双端 0 错 0 警）、14/14 实体 3D 模型与参数化四窗外壳 STL 零干涉验收、`C7` 3.3 V 直流偏压核对、Gerber/BOM/CPL/iBOM/STEP 生产资料包审计与离线 HTML 工程验收报告。实物打样与上电实测暂未实施。

## 旧设计 · 焊线焊盘

| 文件 | 用途 |
|---|---|
| [baseline.json](baseline.json) | 记录原板数据，供缩板对比使用 |
| [bom.csv](bom.csv) | 旧版物料表，接口采用焊线焊盘 |
| [mini.kicad_pcb](mini.kicad_pcb) | 旧版 PCB，供布线和间距核对使用 |
| [compare.svg](compare.svg) | 原板和旧版小板的尺寸对比图 |

旧版的 4.30 mm 高度预算只适用于平出线方案。本地若有 headers.csv，它只列出排针，生成整张原理图请使用完整的 bom-headers.csv。

[返回项目地图](../../docs/项目地图.md)
