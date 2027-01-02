# PCB-Mini CLI 完整子命令速查

所有命令均在 `PCB-Mini` 仓库根目录执行，Windows 下使用：

```powershell
$env:PYTHONUTF8="1"
$PY = ".\.venv\Scripts\python.exe"
$EDA = "D:\嘉立创\lceda-pro\lceda-pro.exe"   # 以 check_env.py 探测结果为准
```

## 1. 读板体检（`inspect`）

```powershell
& $PY pcb_mini.py inspect <source.epro2> --out <board>/config/inspect.json
# 多板工程先列出所有 PCB：
& $PY pcb_mini.py inspect <source.epro2> --list-boards
```

## 2. 功能裁剪（`prune`）

```powershell
& $PY pcb_mini.py prune <source.epro2> `
  --drop-refs "H1,R19,U18,U20" `
  --out <board>/config/pruned
# 也支持按模块名裁剪：--drop-modules "led_rgb,usb_uart_bridge"
# 输出：<board>/config/pruned/shrink_plan.json
```

## 3. 封装缩小分析与真实立创库解析（`shrink-parts`）

```powershell
# 3.1 仅分析裁剪后保留器件（受保护件如大功率电感/采样电阻/RF 0201 自动豁免）
& $PY pcb_mini.py shrink-parts analyze <source.epro2> `
  --plan <board>/config/pruned/shrink_plan.json `
  --target 0402 `
  --out <board>/config/shrink_parts.json

# 3.2 使用内置 44 颗实机验真 0402 基础库一键解析真实封装、符号与 3D 模型
& $PY pcb_mini.py shrink-parts resolve <source.epro2> `
  --plan <board>/config/pruned/shrink_plan.json `
  --target 0402 `
  --catalog builtin --partial `
  --eda $EDA `
  --out <board>/config/resolved
# 输出：<board>/config/resolved/resolved-replacements.json
```

## 4. 自动推导机械与功能邻近约束（`infer`）

```powershell
& $PY pcb_mini.py infer <source.epro2> `
  --clusters `
  --plan <board>/config/pruned/shrink_plan.json `
  --replacements <board>/config/resolved/resolved-replacements.json `
  --out <board>/config/inferred.json
```

说明：`infer --clusters` 自动识别探出器件（天线/边沿接插件）、靠边接口锚点、晶振/电源环路/运放反馈/去耦阻容的焊盘级 `proximity` 约束，并对非纯去耦关键件自动标记 `sameSide: true`。

## 5. 原板保拓扑布局与 SVG 预览（`fit` + `preview`）

```powershell
# 5.1 结合 inferred.json 与目标尺寸生成 constraints.json 后运行布局
& $PY pcb_mini.py fit <source.epro2> `
  --plan <board>/config/pruned/shrink_plan.json `
  --replacements <board>/config/resolved/resolved-replacements.json `
  --constraints <board>/config/constraints.json `
  --default-mechanical `
  --out <board>/config/layout.json

# 5.2 生成顶/底面叠加及分面 SVG 预览
& $PY pcb_mini.py preview --layout <board>/config/layout.json --out <board>/config/preview.svg
```

## 6. 实机一体化建板、自动布线、DRC 修复、泪滴与 3D 同步（`build`）

```powershell
& $PY pcb_mini.py build <source.epro2> `
  --layout <board>/config/layout.json `
  --plan <board>/config/pruned/shrink_plan.json `
  --replacements <board>/config/resolved/resolved-replacements.json `
  --redraw --paper auto `
  --adaptive-width `
  --sync-3d `
  --pour auto `
  --autoroute --route-timeout 300 `
  --eda $EDA `
  --out <board>/project `
  --report <board>/config/build.json
```

常用可选参数：
- `--add-layers`：在原板基础上 `+2` 铜层（如 `2L→4L`、`4L→6L`，自动注入嘉立创标准叠层并保护内层 GND 参考面）；或 `--target-layers {2,4,6}`。
- `--wire-policy <board>/config/wire_policy.json`：当 `0.5 mm` 细间距封装电源扇出无法通过默认 `10 mil` 线宽时，按工程依据下调指定电源网线宽。
- `--multi-sheet`：百器件大图纸自动按模块分页。
- `--no-teardrops` / `--no-drc-repair` / `--no-pre-route-diff`：默认全部开启，仅排错时关闭。
- 单独同步旧工程 3D 模型：`& $PY pcb_mini.py sync-3d <board>/project --eda $EDA`

## 7. 生产资料包导出与审计（`export`）

> 注意：`--out` 必须是尚不存在的新目录（防误覆盖），更新已有 `mfg/` 时先导出至临时目录验证 `pass: true` 后再替换。

```powershell
$expOut = & $PY pcb_mini.py export `
  --source <board>/project `
  --generic --prefix <BoardName> `
  --with-obj --allow-missing-step `
  --eda $EDA `
  --out <board>/mfg
# 保存无 BOM UTF-8 审计报告：
[System.IO.File]::WriteAllText((Resolve-Path "<board>\config").Path + "\export.json", $expOut, [System.Text.UTF8Encoding]::new($false))
```

## 8. 离线中文 HTML 工程验收总报告（`report`）

```powershell
& $PY pcb_mini.py report `
  --title "<BoardName> 工程验收总报告" `
  --inspect <board>/config/inspect.json `
  --plan <board>/config/pruned/shrink_plan.json `
  --replacements <board>/config/resolved/resolved-replacements.json `
  --layout <board>/config/layout.json `
  --build <board>/config/build.json `
  --export <board>/config/export.json `
  --preview-svg <board>/config/preview.svg `
  --assembly-svg <board>/project/assembly.svg `
  --out <board>/report/<BoardName>-Signoff.html `
  --overwrite
```

## 9. 一键全流程（`pipeline`）

配置就绪后也可用单命令串联全流程：

```powershell
& $PY pcb_mini.py pipeline <source.epro2> `
  --config <board>/config/pipeline.json `
  --default-mechanical `
  --eda $EDA `
  --out <board>/run
```
