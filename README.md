# JLCEDA PCB-Mini

面向 **嘉立创 EDA 专业版（EasyEDA Pro）** 的 **AI + CLI 自动化 PCB 缩板引擎**（仓库内置标准 Agent Skill）。

把任意现有的 `.epro2` / `.eprj3` 工程交给你常用的 AI 编程助手（Antigravity / Codex / Claude Code）或直接运行 CLI，即可按**可控的四步流程**完成：**读板体检 → 功能裁剪 → 真实立创 0402 缩封装 → 原板保拓扑布局（单面 / 功能优先双面）→ 实机自动布线、DRC 自动修复与几何安全泪滴 → 2/4/6 层生产包导出与离线中文验收总报告**。

---

## 它能解决什么问题？

| 环节 | 传统手工缩板痛点 | PCB-Mini 自动化能力 |
| :--- | :--- | :--- |
| **功能裁剪** | 手工删器件易漏删孤立件或误断 USB 通路 | `prune` 自动识别功能模块、清理孤立件并保护 USB 通道 |
| **封装缩小** | 逐颗查立创库换 0402 耗时且易换错功率/射频件 | `shrink-parts` 安全门禁保护敏感件 + **内置 44 颗实机验真 0402 阻容库**一键解析并回写 `.eprj3` |
| **布局与机械** | 缩板后位号丢失、侧插接插件被挡、双面乱翻面破坏功能 | **原板保拓扑缩板（`sourceCompact`）**、默认 `R2.0 + 4×M2`、间距 ≥ 1.0 mm、侧插贴边与插拔走廊禁布、**功能优先双面贴片**（关键器件同面锁死）、100% 丝印可见 |
| **升层与布线** | 缩小后 2/4 层布不通、细间距扇出失败、残留 DRC 报错 | 一键 `+2` 层升层（`2L→4L / 4L→6L`）、细间距自适应线宽、自动修复 `L2↔最末内层` 换层错位、**原生 DRC 自动修复**（过孔微调/槽孔绕让/差分等长）与**走线对齐安全泪滴** |
| **原理图与 3D** | 裁剪重绘排版凌乱、海外开源工程 3D 显示为灰块 | 套用**嘉立创官方标准图框**（A4–A1/多页、红框大标题、顶底齐平网格、自适应网络标签字号）、`sync-3d` 一键同步国内立创 3D 模型 |
| **交付与验收** | 投板前核对 Gerber/BOM/CPL/STEP 繁琐易漏 | `export` 一键导出并审计 2/4/6 层制板包；`report` 生成零外链可打印 PDF 的**中文离线工程验收总报告** |

---

## 快速开始（3 分钟上手）

### 1. 安装依赖（Python 3.10+）

```bash
git clone https://github.com/ddiroiiiiiii/JLCEDA-PCB-Mini.git
cd JLCEDA-PCB-Mini
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS:      source .venv/bin/activate
python -m pip install -r requirements.txt
```

> 仅使用离线读板、裁剪、布局、离线试布与预览功能无需安装客户端；实机建板、真实立创库解析、自动布线、原生 DRC、3D 同步与生产包导出需要本地安装**嘉立创 EDA 专业版**（支持命令行模式）。详细配置见 [环境安装指南](docs/setup.md)。

### 2. 环境自检

```bash
python .agents/skills/pcb-mini/scripts/check_env.py
```

### 3. 两种使用方式

#### 方式 A：直接交给 AI 助手使用（最推荐）

仓库已在 [`.agents/skills/pcb-mini/`](.agents/skills/pcb-mini/SKILL.md) 内置标准 **Agent Skill**（兼容 Antigravity、Codex、Claude Code）。用支持 Skill 的 AI 工具直接打开本仓库根目录，发一句自然语言即可：

> 「使用 `pcb-mini` 帮我分析并缩小 `你的板子.epro2`，输出到 `private/MyBoard/`，按标准四步流程带我选模块和尺寸。」

AI 会严格按四步与你交互（**① 读板体检 → ② 你选必选/可选模块 → ③ 你选不升层或 +2 层推荐尺寸 → ④ 全自动建板、0 DRC、导出制板包与 HTML 报告**）。

#### 方式 B：直接运行命令行 CLI

```bash
# 查看全部子命令
python pcb_mini.py --help

# 1. 读板体检（多板工程可加 --list-boards / --board）
python pcb_mini.py inspect board.epro2 --out run/inspect.json

# 2. 按模块或位号裁剪
python pcb_mini.py prune board.epro2 --drop-modules led_rgb --out run/pruned

# 3. 缩封装分析 & 使用内置 44 颗 0402 库实机解析
python pcb_mini.py shrink-parts analyze board.epro2 --plan run/pruned/shrink_plan.json --target 0402 --out run/shrink.json
python pcb_mini.py shrink-parts resolve board.epro2 --plan run/pruned/shrink_plan.json --target 0402 --catalog builtin --partial --eda lceda-pro --out run/resolved

# 4. 推导机械/邻近约束并生成带 R2.0 + 4xM2 的缩板布局与预览
python pcb_mini.py infer board.epro2 --clusters --plan run/pruned/shrink_plan.json --replacements run/resolved/resolved-replacements.json --out run/inferred.json
python pcb_mini.py fit board.epro2 --plan run/pruned/shrink_plan.json --replacements run/resolved/resolved-replacements.json --constraints run/constraints.json --default-mechanical --out run/layout.json
python pcb_mini.py preview --layout run/layout.json --out run/preview.svg

# 5. 一体化建板（官方图框重绘 + 升层 + 自适应线宽 + 3D 同步 + 自动布线 + DRC 修复 + 泪滴 + 铺铜）
python pcb_mini.py build board.epro2 --layout run/layout.json --plan run/pruned/shrink_plan.json --replacements run/resolved/resolved-replacements.json --redraw --paper auto --add-layers --adaptive-width --sync-3d --pour auto --autoroute --eda lceda-pro --out run/project --report run/build.json

# 6. 导出并审计生产包 + 生成单文件离线中文验收报告
python pcb_mini.py export --source run/project --generic --prefix MyBoard --with-obj --allow-missing-step --eda lceda-pro --out run/mfg
python pcb_mini.py report --dir run --out run/Signoff.html --overwrite
```

完整命令参数、进阶用法（尺寸扫描 `sweep`、一键流水线 `pipeline`、原生 USB 改接 `native-usb`、3D 同步 `sync-3d`）与实机排错指南见：
- [CLI 完整命令速查](.agents/skills/pcb-mini/references/cli-commands.md)
- [实机避坑与排错指南](.agents/skills/pcb-mini/references/troubleshooting.md)

---

## 5 块真实开源板实测验证

以下均为真实开源嘉立创工程经本 CLI 端到端实机验证的结果（本地验证工程存放于未入库的 `private/`）：

| 开源板卡 | 层数与贴片形态 | 原尺寸 → 缩板尺寸（面积变化） | 器件变化与关键亮点 | 原生实测结果 |
| :--- | :--- | :--- | :--- | :--- |
| **DF-Pill**（STM32 最小系统） | 2 层单面 | `25×40 → 23×37 mm`（`-14.9%`） | 14 颗，自动推导锚点与去耦邻近约束 | **双端 0 DRC**，2/2 铺铜，生产包与 3D 完备 |
| **ESP32-C5**（最小系统） | 4 层单面 | `28×50 → 28×42.8 mm`（`-14.4%`） | 40 → 30 颗，去 CH340 改原生 USB + 22Ω 串阻 | **双端 0 DRC**，4/4 铺铜，4 层生产包审计通过 |
| **HydroNodeStation**（LoRaWAN 节点） | 4 → **6 层**单面 | `70×50 → 50×40 mm`（`-42.9%`） | 117 → 101 颗，17 颗真实 0402 替换 + 30 料号 3D 同步 | 0 飞线、0 断线、`wireAudit` 全通过、6 层生产包通过 |
| **S3-PX4-FC**（ESP32-S3 飞控） | 4 → **6 层**单面 | `55×55 → 40×36 mm`（`-52.3%`） | 81 → 56 颗，4 颗侧插贴边无遮挡 + USB 差分 `0.0 mil` 等长 | **双端 0 DRC**，441 安全泪滴，6 层生产包通过 |
| **STM32G431-Tactile**（触觉阵列） | 6 层**双面贴片** | `34.5×45.8 → 34×36 mm`（`-22.7%`） | 95 → 91 颗（`Top 37 / Bottom 54`），52 颗真实 0402、59 条功能约束全满足 | **PCB 原生 0 DRC**，484 几何零缺陷泪滴，91/91 100% 3D 与 6 层双面生产包通过 |

> **验证边界说明**：上述结果均经嘉立创 EDA 专业版原生 DRC、`wireAudit` 与生产包审计验证，但不替代实物打样、焊接、上电、射频阻抗与可靠性实测。

---

## 仓库结构

```text
JLCEDA-PCB-Mini/
├── pcb_mini.py                 # CLI 统一主入口
├── .agents/skills/pcb-mini/    # 内置标准 Agent Skill（说明书、命令速查、排错 SOP、自检脚本）
├── src/                        # 核心源码（见 src/README.md）
│   ├── project/                # 读板、裁剪、推导、布局、布线、建板、原理图重绘、DRC 修复、泪滴
│   ├── parts/                  # 立创选料、0402 缩封装引擎、内置 44 颗基础库、国内 3D 同步
│   ├── pcb/                    # 2/4/6 层生产包导出与投板前审计
│   ├── schematic/              # 原理图自动接线与原生网表校验
│   └── views/                  # 分层 SVG 预览、单文件离线中文 HTML 验收总报告
├── tests/                      # 自动化回归测试（359 项离线单元测试）
├── docs/                       # 项目地图、环境安装指南与公开验收记录
└── hardware/DF-Pill/           # 随仓公开基准样例与展示图
```

- 查看模块架构：[源码分工](src/README.md) · [项目地图](docs/项目地图.md)
- 运行全量回归测试：`python -m unittest discover -s tests`（当前 **359/359** 通过）

---

## 致谢

- 公开基准案例参考自开源项目 [DF-Pill](https://github.com/epchain/df-pill/tree/81b969e65d4da92e09bfd792473f16e52884fbc2)。
- 早期原型曾受 [easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent) 启发；当前版本已全面基于嘉立创 EDA 专业版原生 CLI 与工程格式独立实现。

第三方独立开源项目 · #嘉立创EDA AI生态热身赛
