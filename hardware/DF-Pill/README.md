# STM32 通信板案例

目标是将 DF-Pill 从 30 × 68.5 mm 缩到 25 × 40 mm，含板厚尽量控制在 5 mm 以内。

## 当前设计 · 四组弯插排针

- [bom-headers.csv](bom-headers.csv) 决定选什么器件。14 颗器件中，J1 至 J4 是排针。
- [layout.json](layout.json) 决定原理图的标题、分区和器件位置。它不控制 PCB 上的实际位置。
- [mini.kicad_sch](mini.kicad_sch) 提供共用的电气连接。CLI 读取并检查它，再用商城器件生成嘉立创原理图。

按[首页步骤](../../README.md)生成 A4 原理图。当前排针版完成了原理图检查，已生成双侧排针 PCB 布局草案。布线、3D 装配和整板高度仍待验证。

## 旧设计 · 焊线焊盘

| 文件 | 用途 |
|---|---|
| [baseline.json](baseline.json) | 记录原板数据，供缩板对比使用 |
| [bom.csv](bom.csv) | 旧版物料表，接口采用焊线焊盘 |
| [mini.kicad_pcb](mini.kicad_pcb) | 旧版 PCB，供布线和间距核对使用 |
| [compare.svg](compare.svg) | 原板和旧版小板的尺寸对比图 |

旧版的 4.30 mm 高度预算只适用于平出线方案。本地若有 headers.csv，它只列出排针，生成整张原理图请使用完整的 bom-headers.csv。

[返回项目地图](../../docs/项目地图.md)
