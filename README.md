# JLCEDA-PCB-Mini · 嘉立创EDA PCB 小型化辅助设计工具

**v1.4.0 · 只读设计复核**　第三方独立项目，非嘉立创官方产品。

想缩小 PCB，先找出哪些器件靠近板边、哪些包围盒存在冲突。工具可读取嘉立创 EDA 专业版当前打开的 PCB，也能离线分析 easyeda-agent 的 JSON 快照。报告按正反面分图展示，点击器件定位明细，可筛选待复核项。

## 桌面交互板图

运行 python desktop.py，选择「自动布局」→「填入样例」→「运行复核」→「交互板图」。输入 J1 回车，取消再勾选「显示候选位置」，X 应从 19.685 变为 18.685 mm。橙线表示目标板边，虚框表示原位。把移动半径改成 0.5 mm 重跑，预期无可行组合，候选切换禁用。

支持滚轮缩放、拖动平移、位号定位和切换顶底面。底面保持同向俯视。红色仅标注原板包围盒风险，候选视图不重算布线或装配风险。双面 HTML 始终保留原板。此功能需要带 Tk 的 Python 或 Windows 便携版。

## 原理图与 PCB 器件一致性

桌面版进入「原理图与 PCB 一致性」，选择单板工程导出文件或填入模拟数据，点击运行复核。

```powershell
python -B consistency.py examples/audit.epru --out temp/audit01
```

模拟 C1 两端均显示 100 nF，但 PCB 的库记录是 10 nF。C2 的 1 µF 和 1000 nF 等价。请打开 consistency.html 核查不同字段；同位号的多条差异只计一个位号。

限一个 PCB 和一个原理图绑定的归档，支持多页。只读解析 .epro2 中唯一的 .epru 或直接读取 .epru，未压缩源码上限 64 MiB。按位号配对，检查唯一 ID、器件标识、型号、属性值、封装标识和供应商料号。无位号图框不参与。重复位号或只出现在一侧的器件需核实多单元和不转板设置。不会自动改料或导入变更，不验证逐脚连接，不能代替 EDA 原生 DRC。真实输入和报告请保存在 private/ 下。

## 自动布局 · 比较移动前后

桌面版选择「自动布局 → 填入样例 → 运行复核 → 查看复核表」。或者安装下方依赖后运行：

```powershell
python -B review.py examples/movable.json examples/optimize.json --out temp/opt01
```

在 18 mm 目标板框内，模拟接口 J1 左移 1 mm，R1 右移 0.5 mm，新增外伸从 2 件降为 0，新增切入焊盘从 1 个降为 0。原位有直段和过孔受裁切影响，移动器件不会自动修复旧走线。将移动半径改为 0.5 mm，J1 无法到达目标位置。报告应显示未找到组合。

### 如何准备自己的配置

- 复制 [约束样例](examples/optimize.json) 到 private/。shrink.width_mm 为目标宽度。optimize.plan 对应缩板表里的「居中」「固定左边」「固定右边」等方案。未配置 optimize 时只比较裁切。
- movable 是允许独立平移的位号列表（最多 12 件），其他器件固定。锁定件不可加入。follow 显式指定随左边 left 或右边 right 平移的接口，保持水平外伸量。未确认接口可动时不要添加。其余白名单包络须在新轮廓内。
- gap_mm 是同面包络净距，step_mm 和 radius_mm 控制平移网格与欧氏半径。随动接口按实际板边位移，不受网格步长取整。移动件焊盘外包框按 shrink.edge_mm 或采集规则复核；缺少规则时仅检查越界。固定禁区请在 optimize.zones 填写，无自动推断。与 layout 独立，支持该节中的固定矩形、圆孔及面别，不支持 owner 随动区域。
- 按单件位移从小到大，每件最多保留 48 个局部可行位置，再组合搜索最小累计位移，最多访问 20000 个状态。搜索不改变面别和角度，未找到组合不证明无解。
- 覆盖按器件与焊盘合并包络在目标轮廓内的同面并集统计。间距不足也计作包络冲突。网络用已知焊盘中心的外接矩形半周长估计跨度，不等于实际走线长度。移动件、固定件及接口仍需复核。未检查跨面结构、孔槽、机械开盖、重布线、覆铜和阻抗，不写回 PCB。

## 从 20 mm 缩到 18 mm 会切到什么？

安装依赖后，打开桌面版选择「缩板对照 → 填入样例 → 运行复核 → 查看复核表」。也可在终端运行以下命令。

```powershell
python -B review.py examples/compact.json examples/shrink.json --out temp/trim01
```

模拟板宽 20 mm，保持器件原位，目标宽 18 mm。固定左边时 J1 原有外伸增加，2 个焊盘框被切入，直段和过孔均未切入。居中裁切会影响 2 个器件、1 个焊盘框、1 条直段和 1 个过孔。将目标改为 19.5 mm 后固定右边，示例不再新增切入。打开 review.html 查看同尺度顶底面示意，review.json 可复核逐项数值。

- shrink.width_mm 为目标宽度。沿 X 方向裁切，不缩放、不移动元件。3 种标准裁法之外，若存在能放下现有投影的其他区间，会补充偏移方案。轮廓断开会标为无效。
- 只统计原板内被切掉的部分，保留对既有外伸的提示。使用器件和焊盘在板坐标中的外包框、带宽度直段和近似圆形过孔。未采集的类别显示未知。报告未涵盖所有铜皮、圆弧、器件实际形状或结构支撑。
- 两侧距为已采集焊盘框、直段和过孔到两条竖直裁切界线的最小水平余量。shrink.edge_mm 可指定双侧预留，否则读取快照中标明实测的 copperToEdgeMil；没有实测值时按 0 检查切入。不是全轮廓最短距离。未知数据、原始预留不足和新冲突应分开复核。
- 实板离线分析请使用含铜层的快照。桌面现场填入目标宽度后会自动请求铜层。原工程不会被修改。

## 图形界面

安装依赖后运行 `python -B desktop.py`（需要 Tkinter）。点击「运行三个演示案例」或选择「布局 → 填入样例 → 运行复核」。离线模式读取 JSON 快照，现场采集需另装 easyeda-agent，选择可信程序与已打开的 PCB 所在工程名。

快照与报告仅写入本地 private 下的新目录。界面限高和半径默认留空，沿用配置。填写数值仅覆盖本次运行，不改源文件；无选型配置时填写限高可启用内置 MLCC 目录。需要比对布局、脚位或指定走线路径时，选择相应的复核配置 JSON。真实项目的位号、约束与网络必须按实际设计填入。

Windows 本地构建可在已装依赖的独立环境执行下方命令，保留整个生成目录。发布前请确认没有带入本地数据。

```powershell
python -m pip install pyinstaller==6.22.3
python -m PyInstaller --windowed --onedir --name JLCEDA-PCB-Mini --add-data "examples:examples" --add-data "catalog:catalog" desktop.py
```

### 在界面里改变条件

1. 选「器件」，点击「填入样例」，运行后打开复核表。把覆盖限高从 1 改为 0.75 再运行，比较 M1、M2、M3。
2. 选「布局」并填入，先用 3 mm 搜索，再输入 0.25 mm，打开两份复核表对比方案数。
3. 「引脚与走线」检查 J1 物理脚、参考地投影、禁区和段长；「分支路径」演示如何排除支路。

## 一次运行三个参赛案例

装好下方依赖后，用 `python -B demo.py --out temp/demo01` 生成六份 HTML 报告和对应 JSON。双击打开 `temp/demo01/index.html` 对比全部结果。再次运行请选择新的目录。脚本仅在内存中更改条件，不改原文件。

| 场景 | 初始结果 | 改变条件后 |
| --- | --- | --- |
| 01 → 02 · 器件 | 1 mm 内有三种需复核的候选 | 限高 0.75 mm，仅 M3 满足已列要求，仍需调整接线 |
| 03 → 04 · 布局 | C1 两项冲突，找到三组平移 | 搜索半径减至 0.25 mm，网格内无解 |
| 05 → 06 · 走线 | FPC 两处错配，差分段长差 0.508 mm | 更新对端脚表后错配消失，段长差仍在 |

[目标验收表](docs/acceptance.md) · [器件](examples/select.json) · [布局](examples/layout.json) · [FPC 和网络](examples/nets.json)

## 安装与试用

下载并解压仓库，在项目根目录打开终端。以下命令以 Windows、Python 3.13 为例。仅运行下方矩形板限高检查时，无需安装第三方包。

```powershell
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -v
```

预期 79 项测试通过。公开案例均使用模拟数据，无需登录或安装 EDA。pcb_mini.py 和 pcb_space.py 的退出码 0 表示本次几何检查未发现问题，1 表示需要人工复核，2 表示输入或采集失败。

### 案例一 · 原板与缩板

```powershell
python -X utf8 pcb_mini.py examples/demo.json
python -X utf8 pcb_mini.py examples/demo.json --board 18 18 --limit 2.5
```

原板为 20 × 20 mm，限高 3 mm，样例通过。缩板后预期输出如下。

```text
J1 超出右板边 1 mm
J1 超高 0.3 mm
```

J1 右边缘位于 19 mm，高度为 2.8 mm。

### 案例二 · 验证边界相切

将板宽改为 19 mm、限高改为 2.8 mm 再运行，两条提示均消失，预期输出为「未发现矩形板边或高度问题」。

```powershell
python -X utf8 pcb_mini.py examples/demo.json --board 19 18 --limit 2.8
```

### 案例三 · 凹口板框与双面布局

```powershell
python -B pcb_space.py --snapshot examples/notch.json --placement examples/notch.csv --out temp/notch
```

预期 4 件、越界 1 件、同面重叠 1 对。打开 `temp/notch/report.html`，底面 J1 跨过板框凹口，板外约 6.452 mm²。顶面 U1 和 C1 重叠约 0.516 mm²。底面 R1 与 U1 投影相交，分属两面，不报同面冲突。再次运行请使用新目录，避免覆盖报告。

## 读取实际工程

已实测嘉立创 EDA 专业版 4.1.128 与 [easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent) 1.26.2。按该项目说明安装 CLI 与连接器，在专业版打开工程的 PCB 页。以下示例假定 easyeda 已加入 PATH，按实际工程名修改最后一条命令。若 health 提示没有 daemon，先在另一个终端启动 `easyeda daemon start`。

```powershell
easyeda health
python -B pcb_space.py --live (Get-Command easyeda).Source --project "你的工程名" --out private/run01
```

程序匹配唯一活动 PCB，依次调用 pcb dump 和 pcb export-placement。采集期间保持该文档打开且不编辑。不会修改、保存或重新加载 PCB。原始快照、贴片表、analysis.json 和 report.html 均留在本机。服务还可能缓存贴片表，请勿公开 private、temp 或 .easyeda 目录。

- 快照按 mil 读取，坐标原点不变。板框使用 outline.points 单一轮廓，圆弧为采样折线。板框线宽不算在内。器件 bbox 已含旋转，不再二次旋转。
- 可省略离线模式的 --placement，此时封装标为未知。提供贴片表时按位号、面别、旋转和 Ref X/Y 锚点核对，锚点容差 0.001 mm。支持 UTF-16 或 UTF-8 的制表符或逗号分隔表，需使用 mm。
- 覆盖率为同面器件包围盒并集与板内区域的交集面积除以轮廓面积。相切不算重叠。包围盒可能包含非实体图形，接口也可能有意外伸。
- 仅支持单外轮廓。不检查内孔、跨层通孔干涉、铜层、三维净空或真实器件高度。报告不能替代 DRC 和装配验证。

## 矩形板与限高样例的输入

复制 [示例](examples/demo.json) 到本机 private/ 目录后修改。单位均为毫米，板左下角固定为原点，向右和向上为正。覆盖尺寸只移动右边和上边。

- board_mm 为板宽、板高，height_limit_mm 为单面统一限高。
- parts 中每个器件用唯一位号 ref 标识。box_mm 依次填写旋转后的外包矩形左、下、右、上坐标。height_mm 为器件相对板面的高度，缺失时提示复核。
- 退出码 0 表示上述检查未发现问题，1 表示需复核，2 表示输入错误。

详见[目标验收表与接入计划](docs/acceptance.md)。

#嘉立创EDA AI生态热身赛

## v0.2.0 · 器件筛选

安装依赖后执行 `python -B review.py examples/notch.json examples/select.json --out temp/selection`。打开生成的 review.html，另有相同内容的 review.json。每次选择新目录。分析命令退出码 0 表示报告已生成，具体问题见报告，2 表示输入失败。

模拟 U1 限高 1 mm。M1 同封装、M2 改焊盘可减少 16 mm² 标称本体面积、M3 要调整接线、M4 电压不足、M5 资料缺失。将 limit_mm 改为 0.75 后仅 M3 通过已列参数。

按 device 精确匹配 catalog，使用相同 function 分组。exact 要求相等，min 表示候选值不得低于原件，max 表示不得高于原件。参数名需含相同单位。pins 为脚号到功能的映射，footprint 为封装标识，length、width 是标称本体尺寸，height_max 是最大本体厚度，均用毫米。source 填写厂商规格链接或出处。仅供预筛，未列参数、封装图、有效电容量和板级性能须另行核实。示例型号与引脚均为虚构。

## v0.3.0 · 布局方案比较

`python -B review.py examples/notch.json examples/layout.json --out temp/layout`

模拟 C1 与 U1、H1 冲突。保留 0.1 mm 包围盒间距，最近候选为向右 0.75 mm、向下 1.25 mm。将 radius_mm 改为 0.25 再换目录运行，预期无解。

move 指定同移位号，其他器件保持固定。fixed 可显式保护接口；锁定件不允许移动。step_mm 给定平移网格，radius_mm 限制欧氏位移。zones 中 box 为左、下、右、上，hole 为圆心 X、Y、半径。均使用 PCB 原点、毫米、向上为正。side 可为 T、B 或 *。owner 指定随动器件，预留区允许与其所属器件相交。以用户提供的包络近似插拔、开盖和弯折空间。不检查固定件之间的既有冲突，不改变 PCB。

## v0.4.0 · FPC 与关键走线

`python -B review.py examples/traces.json examples/nets.json --out temp/nets`

J1 的 2、3 脚错配，5 脚待核实；DP 投影穿越参考地缺口，DM 命中 H1。两网总长差 0.508 mm，超过样例自定义阈值 0.25 mm。将 expected 的 2、3 脚对调可消除两项错配。

- fpc.expected 以本板物理脚号为键，值为对应的期望网络。需先按实际排线方向映射对端。省略此表仅清点脚位。
- routing.priority 给出网络顺序，advice 提供每条网的复核建议。pairs 不给 limit_mm 只报告数值。按直段中心线求和，不还原端到端路径、分支或过孔长度。不能用于判定阻抗或电气连通性。
- forbidden 的 box 使用 mm，layer 为走线层编号或 *。按带宽度的直段检查，过孔只核对全层禁区。ground 以走线层号为键，填写已确认参考地在该层上的投影轮廓及矩形缺口。未提供时均显示未知。覆盖并不证明回流连续。
- 实板可在同一 JSON 中合并 selection、layout、fpc、routing。给上文 pcb_space.py 命令追加 `--review 复核配置.json` 即可同时生成空间图与复核表。现场包含 routing 时自动采集铜层，离线使用的快照需提前采集铜层。请勿提交现场配置、快照与真实分析结果。

## v0.6.0 · 本地 MLCC 目录

`python -B review.py private/board.json examples/mlcc.json --out private/selection01`

[三星电机 MLCC 规格表](catalog/mlcc.csv) 收录 9 个订货号。报告在原件和候选行均链接至厂商产品页。数据核对日期 2026-12-20，长宽为标称值，最大厚度含正公差。builtin 启用该表，同名自定义 catalog 条目会覆盖内置项。smaller_only 过滤已知本体面积没有减少的候选。未录入型号保留未知；不核算有效容量、库存、焊接余量或低噪声结构兼容性。

## v0.7.0 · 布局可视化

运行 demo.py，打开输出中的 03-layout.html 对比原位置与三组平移。04-radius.html 给出无解时的原位和冲突清单。平移量以板坐标为准，虚线为原位置。现场使用 --review 加入 layout 时也会绘制对照图。

## v0.8.0 · 跨串阻的指定引脚分析

`python -B review.py examples/branches.json examples/paths.json --out temp/branches`

按路径逐段填写 [连接器脚, 串阻输入脚, 串阻输出脚, 芯片脚]，也可仅填起终脚。必须由使用者确认串接关系。模拟正端有一条 60 mil 支路，结果应排除该支路，正端 12.192 mm、负端 13.208 mm，差 1.016 mm。

实现按同层同网直线中心线构图，相交处分段。脚中心与唯一线节点的匹配半径为 0.002 mm；不跨越断口或自行补线。回路、缺采、脚位歧义、所查网络包含弧线或过孔时显示未知。仅累计指定铜线，不含器件本体与封装内部，不能独立判断信号完整性。现场配置 paths 时自动采集铜层。
