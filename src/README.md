# 源码分工

从 [主入口](../pcb_mini.py) 进入。只想运行案例时，请看[使用说明](../README.md)。

## [商城选料](parts/)

按立创编号查找器件、校验库来源，比较候选器件的尺寸和规格。

[lcsc.py](parts/lcsc.py) · [selection.py](parts/selection.py)

## [原理图](schematic/)

按布局放置器件、接线并检查网表。也负责核对案例原理图和工程中的器件信息。

[schematic_cli.py](schematic/schematic_cli.py) · [circuit_check.py](schematic/circuit_check.py) · [consistency.py](schematic/consistency.py)

## [布局与走线检查](pcb/)

[place.py](pcb/place.py) 生成 DF-Pill 排针版布局。[route.py](pcb/route.py) 将固定双层布线写入布局副本，可导出 SVG 并用 `--eda` 执行严格 DRC。[manufacture.py](pcb/manufacture.py) 负责只读导出生产资料包（Gerber/钻孔/BOM/CPL/iBOM/PCB 信息/STEP）并对生产包做离线审计。`verify(Path(...))` 离线核对该版 `.epcb2` 的焊盘网络、走线、过孔和板边距。

[layout_review.py](pcb/layout_review.py) · [nets.py](pcb/nets.py) · [paths_review.py](pcb/paths_review.py) · [verify_board.py](pcb/verify_board.py) · [manufacture.py](pcb/manufacture.py)

## [缩板与装配](space/)

读取板框和占用空间，试算缩板方案，核算旧焊线版的装配高度，并用 [enclosure.py](space/enclosure.py) 解析 3D OBJ 模型、核对排针版目标外壳净空/开窗/剪脚高度与三维实体干涉，生成外壳 STL 与工程 SVG。

[df_pill.py](space/df_pill.py) · [pcb_space.py](space/pcb_space.py) · [shrink.py](space/shrink.py) · [optimizer.py](space/optimizer.py) · [assembly.py](space/assembly.py) · [enclosure.py](space/enclosure.py)

## [桌面界面与报告](views/)

把检查结果画成布局图，生成本地 HTML 复核报告与单文件离线工程验收总报告（[signoff.py](views/signoff.py)），提供桌面查看工具。

[desktop.py](views/desktop.py) · [review.py](views/review.py) · [board_view.py](views/board_view.py) · [layout_view.py](views/layout_view.py) · [space_report.py](views/space_report.py) · [signoff.py](views/signoff.py)
