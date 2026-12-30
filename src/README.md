# 源码分工

从 [主入口](../pcb_mini.py) 进入。只想运行案例时，请看[使用说明](../README.md)。

[sweep.py](project/sweep.py) 扫描用户指定尺寸并分别比较布局和试布可行性。[pipeline.py](project/pipeline.py) 编排离线流程，输出分阶段状态、诊断图及可独立复验的中间产物。

## [读板与裁剪](project/)

[inspect.py](project/inspect.py) 读取工程与归档、关联器件库并按网络分组。[prune.py](project/prune.py) 在内存中裁剪模块，生成 BOM、引脚网表、A4 分区与裁剪计划。

[outline.py](project/outline.py) 解析闭合轮廓、内槽和弧线，生成布局与布线约束。[geometry.py](project/geometry.py) 读取封装本体与焊盘。[fit.py](project/fit.py) 解析约束、检查和生成矩形布局。[optimize.py](project/optimize.py) 按实际焊盘坐标计算信号网 HPWL 并局部改善布局。

[traces.py](project/traces.py) 读取布局候选、重新校验几何约束，与 [layers.py](project/layers.py) 用正交 A* 规划单层及双层走线，并以连续线段检查净距和连通性。

## [商城选料](parts/)

驱动嘉立创专业版 CLI（`Editor`），按立创编号查找真实商城器件、放置选料页并校验库与 3D 模型来源。

[lcsc.py](parts/lcsc.py) · [compare.py](parts/compare.py) 按用户提供的 BOM、候选目录和规格约束进行离线比选。

## [原理图](schematic/)

按分区布局放置器件、接线并核对网表与原理图 DRC；支持核对案例原理图及 `.epro2`/`.epru` 单板工程的原理图与 PCB 一致性。

[schematic_cli.py](schematic/schematic_cli.py) · [circuit_check.py](schematic/circuit_check.py) · [consistency.py](schematic/consistency.py)

## [PCB 布局、布线与制造](pcb/)

[place.py](pcb/place.py) 生成 DF-Pill 排针版布局。[route.py](pcb/route.py) 将固定双层布线写入布局副本，导出 SVG 并用 `--eda` 执行严格板级 DRC。[manufacture.py](pcb/manufacture.py) 只读导出生产资料包（Gerber/钻孔/BOM/CPL/iBOM/PCB 信息/STEP）并做离线审计。[verify_board.py](pcb/verify_board.py) 核对旧焊线版 KiCad PCB 草案。

[place.py](pcb/place.py) · [route.py](pcb/route.py) · [manufacture.py](pcb/manufacture.py) · [verify_board.py](pcb/verify_board.py)

## [3D 外壳与空间](space/)

[enclosure.py](space/enclosure.py) 解析 3D OBJ 模型、核对排针版目标外壳净空/开窗/剪脚高度与三维实体干涉，生成参数化外壳 STL 与工程 SVG。[df_pill.py](space/df_pill.py) 与 [assembly.py](space/assembly.py) 保留用于核对原板尺寸基准与旧焊线版装配高度。

[enclosure.py](space/enclosure.py) · [df_pill.py](space/df_pill.py) · [assembly.py](space/assembly.py)

## [验收报告](views/)

[signoff.py](views/signoff.py) 汇总选料、原理图、布线、3D 外壳与生产包审计结果，生成单文件离线 HTML 工程验收总报告。

[signoff.py](views/signoff.py)

[preview.py](views/preview.py) 重新检查候选与可选的布线记录，绘制通用分层 SVG 预览。
