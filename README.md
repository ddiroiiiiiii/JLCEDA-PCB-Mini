# JLCEDA-PCB-Mini · 嘉立创EDA PCB 小型化辅助设计工具

第三方独立开发，非嘉立创官方产品。当前版本使用 JSON 样例离线运行，嘉立创 EDA 工程读取功能正在规划中。

面向硬件小型化的 PCB 辅助设计工具。当前离线原型回答一个问题：保持器件位置不变，缩小板框或降低外壳净高后，哪些器件需要复核？

## 一分钟试用

安装 Python 3.13 并确保终端可执行 `python --version`。下载仓库 ZIP 并解压，在包含 `pcb_mini.py` 的目录打开终端，无需安装第三方包。以下命令使用同一份虚构数据，分别检查原尺寸和缩板方案。

```powershell
python -X utf8 pcb_mini.py examples/demo.json
python -X utf8 pcb_mini.py examples/demo.json --board 18 18 --limit 2.5
```

原板为 20 × 20 mm，限高 3 mm，样例通过。缩板后预期输出如下。

```text
J1 超出右板边 1 mm
J1 超高 0.3 mm
```

J1 右边缘位于 19 mm，高度为 2.8 mm。将板宽改为 19 mm、限高改为 2.8 mm 再运行，两条提示均消失，预期输出为「未发现矩形板边或高度问题」。

```powershell
python -X utf8 pcb_mini.py examples/demo.json --board 19 18 --limit 2.8
```

## 如何准备输入

复制 [示例](examples/demo.json) 到本机 private/ 目录后修改。单位均为毫米，板左下角固定为原点，向右和向上为正。覆盖尺寸只移动右边和上边。

- board_mm 为板宽、板高，height_limit_mm 为单面统一限高。
- parts 中每个器件用唯一位号 ref 标识。box_mm 依次填写旋转后的外包矩形左、下、右、上坐标。height_mm 为器件相对板面的高度，缺失时提示复核。
- 退出码 0 表示上述检查未发现问题，1 表示需复核，2 表示输入错误。

当前允许边界相切。部分连接器需要主动伸出板边，须按装配要求判断。暂不检查异形板、器件间干涉、焊接间距或电气规则。尚未读取真实 EDA 工程。

## 开发与验证

运行 `python -B -m unittest discover -s tests -v`。参见[目标验收表与接入计划](docs/acceptance.md)。

#嘉立创EDA AI生态热身赛
