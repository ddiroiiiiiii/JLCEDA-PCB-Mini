# 在 Ubuntu 上继续开发

建议使用 Ubuntu 24.04 的系统 Python 3.12。核心代码需要 Python 3.10 或更高版本。先验证离线流程，再配置嘉立创客户端。

## 1. 获取源码和运行环境

```bash
sudo apt update
sudo apt install -y git python3-venv python3-tk
git clone https://github.com/ddiroiiiiiii/JLCEDA-PCB-Mini.git
cd JLCEDA-PCB-Mini
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests
python -m src.schematic.circuit_check
```

当前版本预期通过 108 项测试，案例原理图有 14 个位号、91 个引脚、21 个网络、20 个未接脚。测试会导入 Tk 模块，无需打开桌面窗口。以后在仓库根目录执行 `source .venv/bin/activate` 即可。请在目标机器重新安装依赖，Windows 虚拟环境无法直接复用。

## 2. 恢复本机工程（可选）

公开仓库不包含个人的 `private/`。如有单独备份的 `PCB-Mini-Ubuntu.zip`，将它放在仓库上一级，在新克隆的仓库根目录运行以下命令。若已有 private 目录，请先核对内容，避免覆盖。

```bash
test ! -e private && python -m zipfile -e ../PCB-Mini-Ubuntu.zip .
python pcb_mini.py route --source private/STM32-Layout --out private/Ubuntu-Replay --preview private/Ubuntu-Replay/board.svg
```

布局版是输入，已布线版 `private/STM32-Routed/` 用于对照。重跑时要换新的输出目录。预期 21 个网络、185 段走线、21 个过孔。离线模式的 `drc: null` 表示没有运行嘉立创 DRC。

## 3. 连接嘉立创 EDA

按[官方说明](https://prodocs.lceda.cn/cn/faq/client/index.html)安装 Linux 专业版并确认能访问商城库。先运行实际可执行文件的 `--help`，核对该版本提供 `open`、`invoke` 和 `session` 命令。按[首页](../README.md)运行时，给各条需要客户端的命令加上 `--eda "/实际路径/客户端可执行文件"`（若已安装至 `/usr/local/bin/lceda-pro`，直接用默认或 `--eda lceda-pro` 即可）。已有同名工程时换一个输出目录。

2026-12-27 已在 Ubuntu 22.04（Python 3.10.12）+ Linux 专业版 `4.1.140.8cc86230` 上实测通过：`pcb_mini.py route --eda /usr/local/bin/lceda-pro` 在线保存重开严格板级 DRC 返回 `drc: true`、`findings: []`；`pcb_mini.py parts C8734` 在 `HALF_OFFLINE` 模式下可正常查询立创商城库；`pcb_ManufactureData` 可无头导出 OBJ/STEP 3D 模型、Gerber+钻孔、BOM、CPL、iBOM 及 PCB 信息表。仅开发 Python 算法、运行测试或用已有布局离线布线时无需启动客户端。
