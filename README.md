# JLCEDA PCB-Mini

> **面向嘉立创 EDA 专业版的自动化 PCB 小型化工具（支持 AI 助手协同与命令行调用）**

## 项目简介

### 官方说明
**JLCEDA PCB-Mini** 是一套针对嘉立创 EDA 专业版（`.epro2` / `.eprj3`）的开源 PCB 缩板自动化工具。它围绕“保留核心功能、压缩板卡面积、保证可制造性”这一目标，提供从工程解析、功能模块裁剪、器件封装小型化、单/双面保拓扑布局、叠层升级、自动布线与 DRC 修复，到生产资料导出及离线工程验收报告生成的完整数字闭环。

### 通俗来说，它能干嘛？
假设你手头有一块现成的开源电路板（或旧项目板子），但觉得它**太大了、塞不进外壳，或者上面有一堆用不上的功能**。以前你得手动删原理图、一个个把大电阻电容换成小封装、重新摆器件、重新布线、一点点修 DRC 报错，折腾好几天。

用 **PCB-Mini**，你只需要把原板工程交给它，然后像和硬件工程师对话一样做**两次选择**：
1. **选要保留哪些功能**（比如：主控、供电和核心接口留下，用不上的灯、蜂鸣器或多余排针裁掉）；
2. **选想缩到多大、用几层板**（它会先帮你实测出几个摆得下、布得通的尺寸，包括“维持原层数”和“加两层换更小面积”两种方案）。

选完之后，它会**自动把剩下的活全干完**：
- 把合适的大阻容自动换成真实立创小封装（如 `0603 → 0402`）；
- 尽量沿用原板布局逻辑重新排版，默认加上圆角和四角固定孔、保证接插件贴边不挡插拔、关键器件贴近芯片不乱翻面、所有位号清晰可见；
- 重绘带嘉立创标准图框的整洁原理图，调用嘉立创专业版自动布线、修通 DRC、补上安全泪滴、铺铜并修复缺失的 3D 模型；
- 最后直接交给你三样东西：**可直接在嘉立创打开的新工程（`.eprj3`）**、**可直接下单打板的生产包（Gerber / BOM / 坐标 / 3D）**，以及一份**浏览器打开就能看懂的中文验收报告（HTML）**。

---

## 怎么用？

### 第一步：准备环境（仅需 2 分钟）

你需要电脑上有 **Python 3.10+**，以及用于实机布线/导出的 **嘉立创 EDA 专业版**（仅做离线分析与布局评估时可不装客户端）。

```bash
git clone https://github.com/ddiroiiiiiii/JLCEDA-PCB-Mini.git
cd JLCEDA-PCB-Mini
python -m venv .venv
# Windows PowerShell 激活环境：.\.venv\Scripts\Activate.ps1
# Linux / macOS 激活环境：     source .venv/bin/activate
python -m pip install -r requirements.txt
```

运行环境检查，确认 Python 依赖和本地嘉立创客户端路径正常：

```bash
python .agents/skills/pcb-mini/scripts/check_env.py
```

详细配置（含 Windows / Linux 及沙箱权限说明）见 [环境安装指南](docs/setup.md)。

---

### 第二步：开始缩板（任选一种用法）

#### 用法一：直接交给 AI 帮你做（最推荐，零命令记忆）

用支持 Agent Skill 的 AI 编程助手（如 **Antigravity、Codex、Claude Code**）直接打开本仓库目录，把你的嘉立创工程路径发给它就行：

> **你可以直接这样说：**
> 「帮我把 `D:\我的板子\board.epro2` 做缩板设计，输出到 `private/MyBoard/`，按标准流程带我选功能模块和尺寸。」

接下来你只需要按 AI 的提示交互两次：
1. **读板与选功能**：AI 会用中文列出板子上的必选模块和可裁模块，你直接回复选哪套方案；
2. **选目标尺寸**：AI 会实测给出几个推荐尺寸（含面积缩减比例和层数建议），你回复选哪一档；
3. **坐等验收**：AI 自动跑完建板、布线、DRC 校验、制板包导出，最后把新工程路径和中文验收报告发给你核对。

#### 用法二：自己在终端敲命令

如果你想直接通过命令行分步操作，最核心的流程只有下面几步（运行 `python pcb_mini.py --help` 可查看全部命令）：

```bash
# 1. 查看原板信息（尺寸、器件数、模块分布）
python pcb_mini.py inspect board.epro2 --out run/inspect.json

# 2. 按需裁掉不需要的模块或位号
python pcb_mini.py prune board.epro2 --drop-modules led_rgb --out run/pruned

# 3. 自动将可缩阻容替换为真实立创 0402 封装
python pcb_mini.py shrink-parts resolve board.epro2 --plan run/pruned/shrink_plan.json --target 0402 --catalog builtin --partial --eda lceda-pro --out run/resolved

# 4. 生成缩板布局与预览图（默认带 R2.0 圆角和四角 M2 固定孔）
python pcb_mini.py infer board.epro2 --clusters --plan run/pruned/shrink_plan.json --replacements run/resolved/resolved-replacements.json --out run/inferred.json
python pcb_mini.py fit board.epro2 --plan run/pruned/shrink_plan.json --replacements run/resolved/resolved-replacements.json --constraints run/constraints.json --default-mechanical --out run/layout.json
python pcb_mini.py preview --layout run/layout.json --out run/preview.svg

# 5. 生成完整嘉立创工程并自动布线、修 DRC、加泪滴、同步 3D 模型
python pcb_mini.py build board.epro2 --layout run/layout.json --plan run/pruned/shrink_plan.json --replacements run/resolved/resolved-replacements.json --redraw --paper auto --adaptive-width --sync-3d --pour auto --autoroute --eda lceda-pro --out run/project --report run/build.json

# 6. 导出制板生产包 + 生成单文件中文验收报告
python pcb_mini.py export --source run/project --generic --prefix MyBoard --with-obj --allow-missing-step --eda lceda-pro --out run/mfg
python pcb_mini.py report --dir run --out run/Signoff.html --overwrite
```

> 更多进阶命令（批量扫尺寸、升层、原生 USB 改接、排错方法）见 [完整命令速查](.agents/skills/pcb-mini/references/cli-commands.md) 和 [常见问题排错](.agents/skills/pcb-mini/references/troubleshooting.md)。

---

## 实际缩板案例参考

已在 5 块不同形态的真实开源板上跑通从读板到制板包导出的完整流程：

| 开源板卡类型 | 原板 → 缩板尺寸 | 面积变化 | 贴片与层数 | 最终验证状态 |
| :--- | :--- | :--- | :--- | :--- |
| STM32 最小系统（DF-Pill） | `25×40 → 23×37 mm` | **-14.9%** | 2 层单面 | 双端 0 DRC，生产包通过 |
| ESP32-C5 最小系统 | `28×50 → 28×42.8 mm` | **-14.4%** | 4 层单面（去串口芯片改原生 USB） | 双端 0 DRC，生产包通过 |
| LoRaWAN 太阳能节点（HydroNodeStation） | `70×50 → 50×40 mm` | **-42.9%** | 4 → 6 层单面（含 17 颗 0402 换件） | 0 飞线 0 断线，6 层生产包通过 |
| ESP32-S3 飞控（S3-PX4-FC） | `55×55 → 40×36 mm` | **-52.3%** | 4 → 6 层单面（4 颗侧插全贴边） | 双端 0 DRC，6 层生产包通过 |
| STM32G431 触觉采集板 | `34.5×45.8 → 34×36 mm` | **-22.7%** | 6 层双面贴片（52 颗 0402 换件） | PCB 原生 0 DRC，6 层双面生产包与 100% 3D 通过 |

> **使用边界提示**：工具通过嘉立创专业版原生 DRC 与生产文件审计验证，但**不能替代投板前的实物打样、焊接装配、上电测试及射频/高速信号实测**。

---

## 进阶导航

- [项目地图](docs/项目地图.md) · [环境安装指南](docs/setup.md) · [完整命令速查](.agents/skills/pcb-mini/references/cli-commands.md) · [开发者源码架构](src/README.md) · [DF-Pill 公开示例](hardware/DF-Pill/README.md)
- 开发者回归测试：`python -m unittest discover -s tests`

## 致谢

- 随仓公开示例参考自开源项目 [DF-Pill](https://github.com/epchain/df-pill/tree/81b969e65d4da92e09bfd792473f16e52884fbc2)。
- 早期原型曾受 [easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent) 启发，当前版本基于嘉立创 EDA 专业版原生 CLI 与工程格式独立实现。

第三方独立开源项目 · #嘉立创EDA AI生态热身赛
