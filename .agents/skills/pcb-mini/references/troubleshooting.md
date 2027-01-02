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

## 2. 细间距 IC（≤ 0.8 mm 节距）电源引脚扇出导致自动布线留飞线或 `wireAudit` 欠宽

- **原因**：部分源板默认将 `+5V` / `+3.3V` / `GND` 线宽锁死在 `10~12 mil`，而在 `0.5~0.8 mm` 节距引脚 + `6 mil` 间距下，过宽电源线无法从相邻焊盘间扇出。
- **CLI 自动闭环**：开启 `--adaptive-width` 后，`drc_repair` 会对短距离细间距焊盘扇出段自动执行**阶梯最大安全加宽**（在不撞邻脚净距的前提下自动加宽到物理上限）；`wiring.audit` 结合实测焊盘几何，对已达净距极限且连接焊盘的 `≤ 90 mil` 扇出段自动记为 `fine_pitch_pad_fanout_clearance_limit` 放行，无需人工拆段；而空旷区的未加宽长干线仍会严格拦截并自动加宽。
- **补充策略**：若细间距 IC 密集导致 `fe-auto` 布线阶段就留飞线，仍可配合 `wire_policy.json`（参考 `resources/wire_policy.example.json`，例如 `+3.3V`/`GND` 设为 `7 mil`、`+5V` 保持 `12 mil`）并用内层完整 `GND` 铺铜承担大回流。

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

## 8. 开源 `.epro2` 常见不规范库与脏数据（已内置容错并告警）

CLI 已对野生开源工程中高频出现的无害瑕疵内置安全降级，并将详情统一写入 `warnings`（绝不静默放行真实电气短路）：

- **纯机械孔 / 丝印 Logo 封装缺少 48 层外形或电气焊盘**：`load_project` 自动保留原生 `HOLE` 钻孔，封装解析优先按 48 层外形 → 丝印+焊盘包络 → 机械孔/丝印外包络降级兼容；支持 `CIRCLE` / `ARC` / `LINE` / 无旋转圆角矩形 48 层外形与 `ROUND`/`CIRCLE`/`specialPad` 焊盘；纯机械零引脚器件在 `prune`、`fit`、`traces`、`build` 中自动保留钻孔槽避让而不再报错中断。
- **同引脚号多焊盘一空一有网**：多焊盘屏蔽壳/散热焊盘若一个有网、一个为空，自动兼容有效网络并输出 `warnings`（且 `build` 时同步补齐）；若同一引脚号连了两个**不同的非空网络**（真实短路），仍严格抛出 `焊盘网络冲突`。
- **板框微小杂线或换算缝隙**：自动跳过零长度退化线段与重复边、支持圆角矩形与圆形板框，并对 `≤ 0.02 mm` 的公英制端点微缝自动桥接闭合（真实缺口仍严格报 `outlineError`）。
