# 嘉立创EDA PCB Mini

把通用开发板改成能装进外壳的专用小板。先用开源 [DF-Pill](https://github.com/epchain/df-pill/tree/81b969e65d4da92e09bfd792473f16e52884fbc2) 做一个 STM32F103 通信板，保留串口、I²C、SPI、6 个 GPIO 和 SWD 调试口。

## 设计顺序

原理图 → PCB 布局 → 布线 → 查看 3D 装配 → 核对外壳空间。先确定接口和尺寸要求，最后用装配模型和实物判断能否装入。

## 怎么用

在仓库根目录用 Python 3.10 或更高版本运行。先安装依赖。第二条命令单独核对原理图，第三条查看原板接口与缩板目标。后两条用于复查已有 PCB 草案和高度预算。

```sh
python -m pip install -r requirements.txt
python circuit_check.py
python pcb_mini.py --size 25 40 --pins PB6 PB7 PA9 PA10
python verify_board.py
python assembly.py
```

## 改小了多少

原板 **30 × 68.5 mm**，草案 **25 × 40 mm**，面积减少 **51.3%**。采用外供 3.3 V 和焊线焊盘，取消 USB、板载稳压和高排针。平出线装配预算 **4.30 mm**，含板厚，待实测。

![原板轮廓和双层板等比例对照](hardware/DF-Pill/compare.svg)

[原理图](hardware/DF-Pill/mini.kicad_sch) · [PCB](hardware/DF-Pill/mini.kicad_pcb) · [物料表](hardware/DF-Pill/bom.csv) · [接口表与验收进度](docs/acceptance.md)

首版开发中。命令用于核对固定案例，改参数不会自动重画板。原理图与 PCB 的 91 个引脚已逐一核对，PCB 严格 DRC 通过。原理图仍有属性警告，3D 装配和实测待完成。

## 致谢

感谢 [zhoushoujianwork 和贡献者的 easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent)。开发时参考了它的 Agent Skill，现场读取嘉立创 EDA 工程使用它的 CLI 和连接器。上面的离线案例无需安装它。[依赖与许可](docs/acceptance.md#上游工具)

第三方独立项目 · #嘉立创EDA AI生态热身赛
