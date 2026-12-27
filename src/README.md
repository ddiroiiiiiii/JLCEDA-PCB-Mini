# 源码分工

从 [主入口](../pcb_mini.py) 进入。只想运行案例时，请看[使用说明](../README.md)。

## [商城选料](parts/)

按立创编号查找器件、校验库来源，比较候选器件的尺寸和规格。

[lcsc.py](parts/lcsc.py) · [selection.py](parts/selection.py)

## [原理图](schematic/)

按布局放置器件、接线并检查网表。也负责核对案例原理图和工程中的器件信息。

[schematic_cli.py](schematic/schematic_cli.py) · [circuit_check.py](schematic/circuit_check.py) · [consistency.py](schematic/consistency.py)

## [布局与走线检查](pcb/)

[place.py](pcb/place.py) 生成 DF-Pill 排针版布局。[route.py](pcb/route.py) 将固定双层布线写入布局副本，可导出 SVG 并用 `--eda` 执行严格 DRC。`verify(Path(...))` 离线核对该版 `.epcb2` 的焊盘网络、走线、过孔和板边距。

[layout_review.py](pcb/layout_review.py) · [nets.py](pcb/nets.py) · [paths_review.py](pcb/paths_review.py) · [verify_board.py](pcb/verify_board.py)

## [缩板与装配](space/)

读取板框和占用空间，试算缩板方案，核算旧焊线版的装配高度。

[df_pill.py](space/df_pill.py) · [pcb_space.py](space/pcb_space.py) · [shrink.py](space/shrink.py) · [optimizer.py](space/optimizer.py) · [assembly.py](space/assembly.py)

## [桌面界面与报告](views/)

把检查结果画成布局图，生成本地 HTML 报告，提供桌面查看工具。

[desktop.py](views/desktop.py) · [review.py](views/review.py) · [board_view.py](views/board_view.py) · [layout_view.py](views/layout_view.py) · [space_report.py](views/space_report.py)
