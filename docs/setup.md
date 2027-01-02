# 环境安装与验证指南（Windows / Linux）

核心离线引擎仅依赖 Python 3.10+ 与 `shapely`；实机建板、真实立创 0402 库解析、自动布线、原生 DRC、3D 模型同步与生产包导出需要本地安装**嘉立创 EDA 专业版（EasyEDA Pro）**。

## 1. 创建虚拟环境并安装依赖

### Windows（PowerShell）

```powershell
git clone https://github.com/ddiroiiiiiii/JLCEDA-PCB-Mini.git
cd JLCEDA-PCB-Mini
$env:PYTHONUTF8 = "1"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Linux / Ubuntu

```bash
sudo apt update && sudo apt install -y git python3-venv
git clone https://github.com/ddiroiiiiiii/JLCEDA-PCB-Mini.git
cd JLCEDA-PCB-Mini
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## 2. 运行离线回归测试与环境自检

```powershell
# 运行全仓 359 项离线回归测试
.\.venv\Scripts\python.exe -m unittest discover -s tests

# 运行环境自检（自动探测 .venv、shapely 与本地嘉立创客户端路径）
.\.venv\Scripts\python.exe .agents/skills/pcb-mini/scripts/check_env.py
```

Linux 下将 `.\.venv\Scripts\python.exe` 替换为 `.venv/bin/python`。

## 3. 连接嘉立创 EDA 专业版（在线实机功能可选）

1. 按[嘉立创官方文档](https://prodocs.lceda.cn/cn/faq/client/index.html)安装最新版嘉立创 EDA 专业版（已实测通过 Windows `4.1.128` 与 Ubuntu `4.1.140`），确认命令行支持 `open` / `invoke` / `session` 子命令。
2. 如客户端不在系统 `PATH` 中，可在运行 `shrink-parts resolve`、`build`、`sync-3d`、`export` 时显式传入 `--eda "<实际路径>/lceda-pro.exe"`（或设置环境变量 `LCEDA_PRO_EXE`）。
3. **在 Codex 等带沙箱的 AI 助手中使用时**：离线步骤（读板、裁剪、布局、预览、报告）可在默认沙箱内完成；调用 `lceda-pro` 执行实机建板、自动布线与导出时需允许在沙箱外执行或切换为本地完全访问权限。

[返回首页](../README.md)
