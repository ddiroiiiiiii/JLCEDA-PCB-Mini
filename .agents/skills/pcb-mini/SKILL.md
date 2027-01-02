---
name: pcb-mini
description: >-
  End-to-end PCB miniaturization, functional pruning, LCSC 0402 package shrinking,
  2/4/6-layer stackup upgrade, functional-first double-sided SMT placement,
  JLCEDA Pro native autorouting/DRC auto-repair/teardrops, 6L manufacturing
  export, and offline HTML engineering signoff report generation using the
  PCB-Mini CLI. Use whenever the user asks to shrink, prune, re-layout, upgrade
  layers, add teardrops, sync 3D models, export Gerber/BOM/CPL/STEP, or audit
  a JLCEDA Pro (.epro2 / .eprj3 / .epru) PCB project.
---

# PCB-Mini 通用缩板与嘉立创实机建板技能

本技能驱动当前仓库根目录下的 `pcb_mini.py` 引擎，完成从源工程读取、功能裁剪、真实立创 0402 封装缩小、原板保拓扑缩板（单面 / 功能优先双面）、嘉立创专业版原生布线/DRC 自动修复/几何安全泪滴/3D 模型同步，到生产包导出与离线中文验收总报告的完整闭环。

## 0. 环境预检

首次执行前，先运行环境自检脚本定位 `.venv`、`shapely` 与本地嘉立创专业版可执行文件：

```powershell
python .agents/skills/pcb-mini/scripts/check_env.py
```

- 必须使用仓库 `.venv` 内的 Python（Windows 为 `.\.venv\Scripts\python.exe`，并设置 `PYTHONUTF8=1`）。
- 实机建板（`shrink-parts resolve` / `build --eda` / `sync-3d` / `export --source`）需要本地已安装嘉立创专业版（`lceda-pro.exe`）。

## 1. 强制四步交互流程（严禁跳过第 ②、③ 步）

处理任意新板卡时，必须严格按以下四步与用户协同，**禁止擅自跳过模块选择或尺寸确认直接建板**：

1. **① 读板体检（`inspect`）**
   - 运行 `pcb_mini.py inspect <source> --out <dir>/config/inspect.json`。
   - 核查原板尺寸、铜层数、器件数、顶/底面分布、LCSC 编号与 3D 覆盖率，以及原板特殊机械特征（天线悬出、侧插接插件、槽孔）。
2. **② 必选 / 可选功能模块分析（待用户确认）**
   - 结合电路拓扑与器件 BOM，用通俗中文向用户拆解**核心必选模块**（主控、电源、关键传感/驱动、核心通信接口）与**可选裁剪模块**（调试排针、辅助 LED、备用通道、外设扩展接口等），给出 2–3 套裁剪方案及预估删件/缩面积收益。
   - **暂停等待用户选定裁剪方案**，再运行 `prune` 与 `shrink-parts analyze --plan` / `resolve --catalog builtin --online --partial --eda`（若需评估大封装芯片/LDO/串口桥缩小，可用 `search-parts` 在线检索立创官方库并人工核对 `pinMap`）。
3. **③ 实测可排的推荐尺寸评估（`recommend`，待用户确认）**
   - 直接运行 `pcb_mini.py recommend <source> --plan ... --replacements ... --out <dir>/config/recommend.json --markdown`（内部自动调用 `infer --clusters`、启用 `R2.0 + 4×M2`、`sourceCompact`、`gap >= 1.0 mm` 与 100% 丝印可见校验）。
   - 按**「不升层（维持原层数）」与「+2 层升层（如 2L→4L / 4L→6L，含功能优先双面选项）」**分档向用户展示实测通过的推荐方案表（方案代号、尺寸、面积缩减率、顶/底分布、HPWL 线长估算与布线裕量）。
   - **暂停等待用户选定方案代号（如 `4L-2`）**，再用 `recommend --from-report ... --select <代号> --constraints-out <dir>/config/constraints.json` 一键导出该方案的精确约束进入 `fit` + `build`。
4. **④ 全流程建板、原生 DRC 验收、制板包与报告交付**
   - 执行 `build --eda --autoroute --adaptive-width --sync-3d`（默认已开启官方图框重绘、DRC 自动修复、安全原生泪滴与自动铺铜）；
   - 执行 `export --source ... --generic --with-obj --allow-missing-step` 导出并审计 2/4/6 层 Gerber、钻孔、BOM、CPL、STEP、OBJ；
   - 执行 `report ... --overwrite` 生成单文件离线中文 HTML 验收总报告；
   - 清理 `temp/` 临时目录，向用户汇报实测指标、遗留告警（如实说明边界）及可点击交付文件路径。

## 2. 不可违背的工程硬红线

- **目录组织**：每个板卡在工作目录单独建文件夹并以**板子原名**命名（禁止 `v15` 等过程代号），内部统一按 `source/`、`config/`、`project/`、`mfg/`、`3d/`、`report/` 归档，临时脚本放 `temp/<日期>_<任务名>/` 且完成后清理。
- **机械与布局默认规范**：
  - 默认启用 **R2.0 mm 板框圆角 + 四角 M2 固定孔**（边长不足时降级 `M1.6`），通过 `fit --default-mechanical` 或 `constraints.json` 开启；
  - 优先采用 **原板保拓扑缩板（`sourceCompact`）**，器件实体/焊盘间距默认 **≥ 1.0 mm**，丝印位号必须 **100% 可见（0 丢失）**；
  - 侧插/卧贴连接器（Type-C、JST/GH1.25/SH1.0、FPC、拨动开关等）必须**开口朝向板边并尽量贴边摆放**，开口正前方至板边的插拔通道严禁任何器件或螺帽遮挡（`matingClearance` 自动校验）。
- **功能优先双面贴片原则（严禁为缩面积乱翻面）**：
  - 必须保留 `infer` 推导的全部功能邻近约束（`proximity`）；
  - 晶振及负载电容、DC-DC/LDO/电荷泵环路电容、运放高阻反馈阻容、信号电阻、ESD 阵列等强制锁定同面（`sameSide: true`）；
  - `autoFlip` 仅允许纯电源-GND 2 脚去耦电容在满足 `proximity` 半径内背贴；如无必要，优先保持原板面分布（`flip = 0`）。
- **原理图与布线质量标准**：
  - 重绘原理图必须使用嘉立创官方标准图框（`Sheet-Symbol_A4/A3/A2/A1`）、加粗红色模块框（`strokeWidth=3`, `#CC0000`）、大号红色标题（`24pt`）、从左往右/从上往下顶底齐平网格排版、长网络标签自适应字号，以及**仿 PCB 丝印式的原理图位号/数值二维防碰撞避让**（零文字重叠、不压符号本体与引脚引线）；
  - PCB 自动布线后默认执行原生 **DRC 自动修复**与**走线对齐几何安全泪滴**（无内桩凸角、无拐弯越界、无偏心折线台阶），并校验 `ratlineCount == 0`、`connectionErrors == 0`、`Clearance Error == 0`、`rightAngleCount == 0` 与 `wireAudit.passed == true`。

## 3. 按需查阅参考手册与模板

- 完整子命令与参数速查：[references/cli-commands.md](./references/cli-commands.md)
- 实机避坑与排错指南（细间距线宽策略、双面换层修复、无头会话卡死恢复、3D 灰块修复等）：[references/troubleshooting.md](./references/troubleshooting.md)
- 配置模板：[resources/constraints.example.json](./resources/constraints.example.json) 、[resources/wire_policy.example.json](./resources/wire_policy.example.json)

## 4. 交付验收清单

结束任务前逐项核对：
- [ ] 四步流程中第 ②、③ 步均经用户明确确认；
- [ ] `layout.json`：器件间距 ≥ 1.0 mm、连接器插拔通道无遮挡、功能 `proximity`/`sameSide` 100% 满足、丝印位号 0 丢失；
- [ ] `build.json`：`routed: true`、`ratlineCount: 0`、`connectionErrors: 0`、`Clearance Error: 0`、`rightAngleCount: 0`、`wireAudit.passed: true`、铺铜已重建、泪滴已生成；
- [ ] `export.json`：`pass: true`（Gerber 层数正确、BOM/CPL 完整无越界、STEP/OBJ 覆盖率已如实报告）；
- [ ] `Signoff.html` 已生成且无外链，临时文件已清理；若改动了公共 CLI 代码，已跑通 `python -m unittest discover -s tests` 且未擅自 `git commit`/`push`。
