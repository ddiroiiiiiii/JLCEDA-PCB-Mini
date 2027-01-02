# 实机避坑与排错指南（5 块真实开源板实战沉淀）

## 1. 嘉立创无头后台会话卡死或文档未就绪

- **现象**：连续多次打开/关闭无头会话后出现 `重试 25/25 次后工程文档仍未就绪` 或 `open --headless` 超时。
- **处理**：仅终止无头隔离配置目录（`cache.x64.3`）下的残留进程，**不要误杀用户桌面的普通 GUI 窗口**：
  ```powershell
  Get-CimInstance Win32_Process -Filter "Name='lceda-pro.exe'" |
    Where-Object { $_.CommandLine -like "*cache.x64.3*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  ```
- 重新运行前确认 `lceda-pro.exe session list` 无残留会话。

## 2. 细间距 IC（≤ 0.5 mm 节距）电源引脚扇出导致自动布线留飞线或超时

- **原因**：部分源板默认将 `+3.3V` / `GND` 线宽锁死在 `10 mil`，而在 `0.5 mm`（`19.7 mil`）节距引脚 + `6 mil` 间距下，过宽电源线无法从相邻焊盘间扇出。
- **处理**：启用 `--adaptive-width`（自动将信号线调整至安全工艺下限如 `6 mil`），并为细间距电源网编写 `wire_policy.json`（参考 `resources/wire_policy.example.json`，例如 `+3.3V`/`-3.3V`/`GND` 设为 `7 mil`、`+5V` 保持 `12 mil`），同时保留内层完整 `GND` 铺铜承担大回流。

## 3. 多层双面贴片板的 `L2 ↔ 最末内层` 错层现象

- **说明**：嘉立创专业版 `4.1.128` 内置 `fe-auto` 引擎在多层双面板上偶尔会将底层（`layerId=2`）与最末内层（如 6 层 `layerId=18`）布线层序互换。
- **CLI 已内置自动修复**：`src/project/build.py` 中的 `_fix_autoroute_layer_swap()` 会在自动布线完成后自动比对底层焊盘命中率并自愈修复，结果记录在 `build.json` 的 `autoRouteLayerSwapFixed` 字段中。

## 4. 底面丝印在 2D 顶视图中呈水平镜像

- **说明**：嘉立创 2D 视图默认从顶面透视。绿色底面丝印（`layerId=4, mirror=False, reverse=False`）在顶视图下呈水平镜像是**完全正常的制板标准**，实物翻到背面（或在编辑器切换底面翻转视图 / 3D 背面视图）即为正向可读，切勿强行反转导致实物印成反字。

## 5. 海外开源工程在国内嘉立创中 3D 模型显示为灰色方块

- **原因**：海外版 EasyEDA Pro 工程里的 `3D Model` UUID 不带国内系统库后缀（`|0819f05c...`）。
- **处理**：建板时附加 `--sync-3d`，或对已有工程单独运行 `pcb_mini.py sync-3d <project> --eda $EDA`（只刷新 3D 绑定与变换，不改任何焊盘、走线和网表）。

## 6. 双面布局切忌关闭 `proximity` 或滥用 `autoFlip`

- **反例教训**：如果删掉 `proximity` 并放开 `autoFlip`，算法可能为了缩面积把晶振、LDO 电容或模拟前端阻容翻到背面。
- **正确做法**：始终使用 `infer --clusters` 生成的 `proximity`（含 `sameSide: true` 锁同面标记），在 `constraints.json` 中优先保持 `autoFlip: false` 或仅允许纯去耦电容在半径内背贴，并将 `gap` 保持在 `≥ 1.0 mm` 以兼顾贴片焊接与布线通道。

## 7. `export` 报错「请用 --out 指定源工程外尚不存在的输出目录」

- **原因**：`export` 内置防覆盖保护，不会直接覆盖已有 `mfg/` 目录。
- **处理**：先导出到 `temp/<日期>_export/mfg_new`，确认 JSON 返回 `"pass": true` 后，再替换正式 `mfg/` 并清理临时目录。
