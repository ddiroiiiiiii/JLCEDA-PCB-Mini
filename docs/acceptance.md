# DF-Pill 通信小板

## 接线

顶面朝上，J1 在上。横排从左往右，竖排从上往下。间距 2 mm，预留焊线焊盘。3V3 是同一条外部稳压电源轨，不接 5 V。

| 位置 | 按顺序排列的网络 | 用法 |
| --- | --- | --- |
| J1 上 | 3V3、GND、NRST、BOOT0、PB7、PB6、PA14、PA13、GND、3V3 | 复位、启动、I²C 数据与时钟、SWD 时钟与数据 |
| J2 下 | GND、PA3、PA4、PA5、PA6、PA7、PB0、PB1、3V3 | GPIO、SPI 片选与时钟及 MISO、MOSI、GPIO |
| J3 左 | PA0、PA1、PA2 | GPIO |
| J4 右 | PA10、PA9、GND | 串口 RX、TX、共地 |

按内部时钟规划。外设端需核对 I²C 上拉。采用 1 mm 双层板、单面贴装，5 mm 总高给元件、焊锡、引线和公差共留 4 mm。未指定线材、焊接方向和所有器件的实际高度，需装配测量。

## 三项复核

| 命令 | 预期 |
| --- | --- |
| `python pcb_mini.py --size 25 40 --pins PB6 PB7` | 2055 → 1000 mm²，U2.42 和 U2.43 分别接原板 P2.11 和 P2.10 |
| `python pcb_mini.py --pins PA9 PA10` | PA10 原板还连 JP11.1。新板取消跳线，直连 J4.1 |
| `python verify_board.py` | 14 个位号匹配，20 个未用引脚，91 个焊盘、41 个命名网络，最小异网铜间距 0.20 mm，铜到板边至少 0.60 mm |

前两条离线读取原板测量记录。若要从源文件重新测量，下载[指定提交的 PCB](https://github.com/epchain/df-pill/blob/81b969e65d4da92e09bfd792473f16e52884fbc2/device/df-pill/df-pill.kicad_pcb)，执行 `python pcb_mini.py df-pill.kicad_pcb --size 25 40`。原项目采用 The Unlicense，随附 KiCad 库另有许可，见[上游说明](https://github.com/epchain/df-pill#license)。

## 首版验收

- [x] 核对原板与保留信号，绘制 25 × 40 mm 双层 PCB 草案。
- [x] 对本草案的矩形焊盘、直线铜段和圆形过孔做几何检查。同名铜连通包括单焊盘网络，不代表电路正确。
- [x] 新板原理图、PCB 与规格 BOM 的位号、值、封装和逐脚网络对照通过。20 个未接脚均按单焊盘网络核对。
- [ ] 确认无源器件订货号、耐压、偏压降容和最大高度。检查电源、复位、启动、内部时钟与调试。重点检查电源回路、去耦、回流路径和焊盘尺寸。
- [ ] 在嘉立创 EDA 导入并核对网络、丝印、层叠与 DRC。当前检查器只支持随附板文件的格式，不能检查任意编辑后的工程。
- [ ] 装配测量含板厚总高，完成供电、SWD 下载、三组通信和六路 GPIO 测试后录制演示。

设计参考 [ST 数据手册](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf) 和 [AN2586](https://www.st.com/resource/en/application_note/an2586-stm32-hardware-design-guidelines-stmicroelectronics.pdf)。旧标签仅记录原型开发历史。

## 上游工具

[PCB 现场采集](../pcb_space.py) 通过外部进程调用 [easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent) 的 `easyeda health`、`easyeda pcb dump` 和 `easyeda pcb export-placement`，分别核对活动窗口、读取板图和导出贴片坐标。开发环境使用 v1.26.2。板图快照格式来自上游，DF-Pill 原板测量、尺寸预算和草案几何检查在本项目内完成。

Copyright (c) 2026 zhoushoujianwork and contributors。上游主体使用 [MIT 许可证](https://github.com/zhoushoujianwork/easyeda-agent/blob/main/LICENSE)，连接器内的板图美化模块另按 Apache-2.0 授权，见[上游 NOTICE](https://github.com/zhoushoujianwork/easyeda-agent/blob/main/NOTICE)。本仓库不分发其技能包、可执行程序或连接器。
