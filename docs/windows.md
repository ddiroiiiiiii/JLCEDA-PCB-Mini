# Windows 接续

建议使用 64 位 Python 3.12、Git for Windows 和支持命令行的嘉立创 EDA 专业版。在仓库根目录打开 PowerShell。

```powershell
$env:PYTHONUTF8 = "1"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\python.exe -B pcb_mini.py native-usb --help
```

原生验收需提供与当前工程匹配的输入文件。运行 native-usb 时同时指定 --traces 和 --eda，后者传入已安装的专业版可执行文件路径。输出目录须为新目录。程序会生成副本，调用编辑器重建、保存和重开，并运行原理图和 PCB 检查。检查 build.json、audit.json 和 usb-check.json，退出码 1 表示仍有验收项未通过。原生 DRC 不代替差分阻抗、天线和实物验证。离线生成的铜面仅供分析，不能替代编辑器重建。
