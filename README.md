# 嘉立创EDA PCB Mini

面向嘉立创 EDA 专业版的通用小型 PCB 设计 CLI。用自己的工程离线提取器件与网表、裁剪功能、评估板框和布局。运行 `python pcb_mini.py --help` 查看入口。

完整工程案例使用开源 [DF-Pill](https://github.com/epchain/df-pill/tree/81b969e65d4da92e09bfd792473f16e52884fbc2) 做一个 STM32F103 通信板，保留串口、I²C、SPI、6 个 GPIO 和 SWD 调试口。

**第一次打开项目？** 先看[项目地图](docs/项目地图.md)，再看[案例文件说明](hardware/DF-Pill/README.md)。

[Ubuntu 安装与迁移](docs/ubuntu.md)

## 一条命令运行离线流程

在仓库根目录安装依赖后，用自己的工程替换 `board.epro2`。每次指定新的输出目录。

```sh
python -m pip install -r requirements.txt
python pcb_mini.py pipeline board.epro2 --out run-01
python pcb_mini.py pipeline board.epro2 --config job.json --out run-02
```

第一条 pipeline 命令读板、生成矩形布局候选并预览，不删除器件或尝试布线。第二条读取自定义配置。以下 `job.json` 示例假定原板有指示灯组及两个指定信号，运行前用 `inspect` 核对实际模块与网名。

```json
{
  "prune": {"dropModules": ["led_rgb"], "keepNets": ["SDA", "SCL"]},
  "constraints": {"size": [30, 40], "gap": 0.25, "edge": 0.3},
  "routing": {
    "nets": ["SDA", "SCL"],
    "rules": {"layers": 2, "clearance": 0.15},
    "compare": true,
    "attempts": 2,
    "repairs": 3
  }
}
```

- 省略 `prune` 保留源板全部器件。要裁剪时还可指定 `dropRefs`、`keepRefs`、`autoClean`。保留信号的检查要求能识别主控。
- `constraints` 使用下文 fit 的配置。顶层字段 `checkOnly: true` 限制只检查原坐标。若要固定接口，务必显式配置 `fixed` 或 `anchors`。
- 省略 `routing` 跳过试布，设置为空对象则按默认规则尝试所有多焊盘网络。可用 `candidate` 代替 `compare` 指定候选。只试布部分信号时请查看 `omitted`。
- 先看 `summary.json` 的阶段状态、警告和文件列表，再打开 `preview.svg`。裁剪文件在 `reduced/`。保存的 `layout.json` 和 `traces.json` 可独立传给 `traces --audit`。输出包含源工程的器件和网络信息，请妥善保存。
- 退出码 0 表示配置的检查通过，1 表示检查未通过，2 表示输入或执行错误。无可行布局时停止试布，布线复验失败时仍生成诊断图。目录创建前的错误直接在终端报告。所有输出仅供离线评估，未写入原工程。

## 扫描板框尺寸

`sweep` 复用 pipeline 的任务配置，移除其中的 `constraints.size`。尺寸单位为 mm。可列举候选，或为宽、长分别指定最小值、最大值和步长。

```sh
python pcb_mini.py sweep board.epro2 --size 20 32 --size 24 36 --size 25 40 --out scan-01
python pcb_mini.py sweep board.epro2 --width 24 25 0.5 --height 38 40 0.5 --config scan-job.json --first --out scan-02
```

按面积从小到大运行，每组结果放在单独的 `case-0001/` 等目录。扫描默认最多 100 组，可用 `--max-cases` 调整预算。范围按步长递增，不额外补入无法整步到达的上限。`--first` 在首次通过已配置检查后停止。执行错误或检测到工程变化时停止，已有结果保留。

- `sweep.json` 的 `bestFit` 表示最小的已通过布局检查的候选。只有启用试布时才可能有 `bestRouted`，通过范围由 `routing.nets` 决定。若两者都为空，说明当前搜索未找到候选。
- `cases.csv` 逐项列出面积、相对原板的面积变化、可行布局数、缺失连接数、过孔数和走线长度。查看相应目录的 `summary.json` 和预览了解原因。
- 扫描保留 fixed 中的绝对坐标，按每组尺寸重新计算 anchors 中的相对坐标。改变尺寸会切换到新矩形，不自动保留原板开槽和圆角。未测试尺寸、其他放置策略和未参与布线的信号都可能改变结果，因此不将候选解释为理论极限。

## 设计顺序

原理图 → PCB 布局 → 布线 → 查看 3D 装配 → 核对外壳空间。先确定接口和尺寸要求，最后用装配模型和实物判断能否装入。

## 多板工程

先列出工程中每块 PCB 的名称、UUID、板框和器件记录数，再用实际名称或 UUID 替换下方示例。名称按完整文本匹配，同名时必须使用 UUID。

```sh
python pcb_mini.py inspect project.epro2 --list-boards
python pcb_mini.py inspect project.epro2 --board "Main PCB" --out main.json
python pcb_mini.py pipeline project.epro2 --board "Main PCB" --config job.json --out main-run
```

工程有多块 PCB 时不会默认选择第一块。`inspect`、`prune`、`fit`、`traces`、`preview` 和 `pipeline` 都接受 `--board`。也可在流程配置的顶层写 `"board": "Main PCB"`，与命令行参数二选一。裁剪计划和布局会记录目标 UUID，后续命令可自动接续。若明确指定另一块板，复验会拒绝。一次只处理一块 PCB，工程共用器件库与原理图变化可能要求重新生成结果。

## 2.0 M1 · 离线读板与裁剪

在仓库根目录运行，输入可为工程目录、`.eprj3`、`.epro2` 或 `.epru`。先在报告中核实器件、模块和引脚网络，再选择要移除的模块。示例路径、模块 ID 和保留网络按实际工程替换。

```sh
python pcb_mini.py inspect board.epro2 --out board.json
python pcb_mini.py prune board.epro2 --out reduced --size 20 30 --max-height 5 --drop-modules led_rgb --keep-nets IO2,IO3
```

- `inspect` 读取器件库属性和 PCB 焊盘网络。仅含原理图时可列出器件，无法按焊盘网络裁剪。尺寸单位为 mm，坐标原点在板框左上角，向右、向下为正。外接矩形按记录顶点计算。闭合多段线、直线和可解析的角度圆弧另提供轮廓与开槽面积估算，无法验证时在 outlineError 说明原因。
- 分类依赖料号、位号和网络特征，需人工复核。可用 `--drop-refs` 追加位号，`--keep-refs` 优先保护位号，`--no-auto-clean` 关闭孤立配套器件清理。各列表用逗号分隔。保留网络须同时连接主控和至少一个其他器件。请确认移除下载电路或供电模块后仍有可用的烧录和供电方案。
- 保留 USB 接口时，若识别到同一对 D+/D− 或 DP/DM 网络的全部主控和桥接端点都会被删除，裁剪会停止。`usbLinks` 记录裁剪前后的端点。仅在明确接受数据断开时使用 `prune --allow-usb-disconnect` 或计划参数 `prune.allowUsbDisconnect`。此检查依赖网络名和模块识别，支持同网或每条线上串接一颗两脚电阻，不能验证信号极性及阻抗。桥接串口可再用 `--keep-nets` 保护原有 TX、RX 网络。
- 查看 `reduced/shrink_plan.json` 中的删除原因、改名映射和缺料警告。面积缩减率按目标计算，尚未验证布局、限高或电气可用性。单端信号转为 NC。原工程保持不变，输出路径必须是新路径。
- 补齐有效 LCSC 编号后，将 `pruned_bom.csv` 传给 `parts --bom`（单批最多 50 颗）。选料成功后，将 `pruned_nets.json` 和 `pruned_layout.json` 分别传给 `schematic --nets` 和 `--layout`。A4 分区只验证锚点与图签边界，仍需核对符号、引脚和布线。下文的 `place`、`route` 仅适用于 DF-Pill 固定案例。

## 原生 USB 优先的小型化

当手册确认 MCU 支持原生 USB 下载、串口或调试时，先评估释放排针上的对应 GPIO。保留手动启动和复位路径。不要自动把数据对分支到排针。需要独立 UART、原生接口不可用或没有可释放引脚时再保留桥接方案。

```sh
python pcb_mini.py native-usb board.epro2 --config native.json --out new-variant
```

配置包含三个对象。以下键的位号、型号、管脚和网络均须以目标板为准。

- `usb` 指定 `model`（模组完整料号）、`mcu`、`connector`、`bridge` 和 `positive`、`negative` 两条映射。每条形如 `{"pin":"14","gpioNet":"IO14","usbNet":"USB_D+","release":["H3","1"],"series":"R10","expectedPins":{"1":"DTR","2":"BASE1"}}`。管脚是模组焊盘编号。程序不会自动推断芯片能力。要求原 GPIO 只接指定的主控和排针触点。排针实体保留，该触点变为 NC。
- `job` 沿用 pipeline 的裁剪和布局参数，应移除桥及其外围并保留两个 GPIO 网络、串联电阻、ESD、CC 和手动下载通路。当前转换仅支持复用同模板的两颗 0603 电阻，改用 22 Ω C23345。请先核实器件手册和封装。原理图随网表重绘。
- `wirePolicy` 沿用 build 规则，在 `pairs` 中明确添加串联电阻主控侧的正、负网络及依据。接口侧由 USB 数据网名识别。

输出包含新布局工程、裁剪 BOM、布局和 usb-check.json。源文件不变。试布为单独诊断，导出的布局不带走线。网络复验不代替 EDA DRC、信号完整性或实机下载测试。

## 离线比较候选器件

```sh
python pcb_mini.py compare-parts --bom reduced/pruned_bom.csv --template options.csv
python pcb_mini.py compare-parts --bom reduced/pruned_bom.csv --catalog options.csv --constraints requirements.json --out comparison.json
```

第一条命令从 BOM 复制原始行并增加尺寸列。补充或复制行来提供候选，每行对应一个 Ref 和 LCSC 组合。请同时更新料号、封装、尺寸和规格。必需列为 Ref、Value、MPN、LCSC、Width_mm、Length_mm、MaxHeight_mm。每个位号单独比较，原 BOM 的 Qty=0 行跳过。目录不查询在线库存。

可选的 requirements.json 示例（字段名对应 CSV 列名，替换为自己的位号与规格）：

```json
{
  "all": {"max": {"MaxHeight_mm": 2}},
  "refs": {"C8": {"min": {"Voltage_V": 16}, "equal": {"Dielectric": "X7R"}, "match": ["Pinout"]}}
}
```

全局和逐位号限制同时生效。min/max 数字含边界，equal 对比指定文本，match 对比原 BOM 同名字段。默认严格比较 Value 文本，原表缺值时要求 MPN 相同。请自行统一单位。明确不符标 rejected，缺数据标 unknown，仅 matched 进入按面积、限高、编号排序的列表。未提供原始宽长时不计算面积变化。若有位号没有匹配项则退出码为 1。结果只描述已录入的条件，不保证替代兼容，也不会修改源工程。

## 2.0 M2 · 约束布局与离线验证

原尺寸下使用原板轮廓（`outlineMode=source`），自动考虑同一外框内的闭合开槽和缺口。圆弧用弦段逼近，额外预留 0.005 mm。无法闭合、相交、含多个独立外框或未支持的曲线时，原尺寸布局会拒绝执行。改变尺寸将创建新矩形（`outlineMode=newRectangle`），不会缩放缺口和开槽。此时需将机械限制重新配置为禁布区。

```sh
python pcb_mini.py fit board.epro2 --check-only
python pcb_mini.py fit board.epro2 --plan reduced/shrink_plan.json --constraints rules.json --out candidates.json
```

可选的 `rules.json` 如下。替换示例位号和数字，删除不适用的字段。位号沿用源板，所有距离以 mm 为单位，角度为逆时针度数。

```json
{
  "size": [32, 42],
  "fixed": {"J7": [3, 10, 90]},
  "overhang": ["J7"],
  "keepouts": [[10, 6, 14, 12]],
  "gap": 0.2,
  "edge": 0.2,
  "grid": 0.1,
  "rotations": [0, 90, 180, 270]
}
```

- `size` 优先于裁剪目标，缺省沿用原板轮廓。`fixed` 为封装锚点 x、y、角度。仅让本体可越界的接口列入 `overhang`，焊盘仍受板边净距约束。禁布区格式为左、上、右、下坐标。请显式锁定接口、敏感器件和机械位置。
- `grid` 约束新搜索的锚点，原布局和固定位置不吸附。填入 `maxHeight` 后需通过 `heights` 提供所有器件的高度，如 `{"J7": 3.2}`，缺失数据按未通过处理。
- 优先排列无冲突候选，再按信号网各焊盘中心外接矩形半周长总和（HPWL）排序。此估计忽略电源地、障碍与过孔。退出码 0 表示存在通过当前检查的候选，1 表示本次未找到，2 表示输入或执行错误。
- 支持原始闭合板框或新矩形、顶面器件、可解析的 48 层轮廓和标准焊盘。使用轴对齐外接矩形估算占用，非板框图元中的安装孔和机械限制需另列禁布区。不会写回源板或迁移旧走线；结果仍需布线、DRC 与装配验证。

### 让接口跟随板边

在布局约束中加入 `anchors`，将示例位号换成原工程中的位号。同一个位号不能同时出现在 `fixed` 和 `anchors` 中。

```json
{
  "anchors": {
    "J7": {"right": 2.5, "centerY": -1, "angle": 90},
    "J8": {"left": "source", "bottom": "source"},
    "FPC1": {"pin": "1", "centerX": 0, "top": 3, "angle": 180}
  }
}
```

- 横向从 `left`、`right`、`centerX` 选一个，纵向从 `top`、`bottom`、`centerY` 选一个。边距正值向板内，中心偏移正值向右、向下。尺寸均为 mm，基准为板框外接矩形。
- J7 的封装原点距右边 2.5 mm，在水平中线上方 1 mm。J8 沿用源板到左边和底边的距离。FPC1 将 1 号焊盘中心放在宽度中线、距顶边 3 mm 的位置。指定的焊盘编号必须唯一。
- 角度省略时保留原角度。相对锚点会在每组目标尺寸下重算，保留原始约束供试布时复核。定位不会跳过缺口、板边、焊盘或器件相互间距检查。封装锚点未必是连接器的插合面，请用实际机械尺寸确定偏移。

## 2.0 M3 · 通用单层和双层试布

```sh
python pcb_mini.py traces board.epro2 --layout candidates.json --compare --nets SDA SCL --out trial.json
python pcb_mini.py traces board.epro2 --layout candidates.json --audit trial.json
```

使用自己板上的网络名替换 SDA 和 SCL。省略 `--nets` 时尝试所有至少有两个焊盘的命名网络，包括电源地。可传 `--rules rules-route.json`，例如 `{"clearance":0.15,"edge":0.2,"grid":0.1}`，单位 mm。默认值仅供算法试算，请按项目要求设置。每层搜索限 50 万网格点。

可以在布线规则中指定关键网络和每网限制。例如下面的网络名应替换为工程中的真实名称。

```json
{"layers":2,"priority":["RESET","CLK"],"limits":{"CLK":{"maxLengthMm":30,"maxVias":0}}}
```

`priority` 中的网络按给定顺序先布，重排时保持顺序，局部重布不会拆除其已有走线。优先确保这些网络可能使其他网络更难布通。若指定 `--nets`，必须包含所有关键网络与受限网络。每网 `maxLengthMm` 约束全部路径的长度之和（重叠段可能重复计入），`maxVias` 为可新增的过孔数。检查 `netMetrics`、`priorityFailures`、`limitFailures` 和 `violationNets`。超限会导致复验失败。这些指标无法替代时序和信号完整性分析。

双层模式示例（写入独立的 `rules-route.json`）：

```json
{"layers":2,"clearance":0.15,"edge":0.2,"grid":0.1,"viaDiameter":0.6,"viaDrill":0.3,"viaPenalty":3}
```

```sh
python pcb_mini.py traces board.epro2 --layout candidates.json --rules rules-route.json --attempts 3 --out dual.json
python pcb_mini.py traces board.epro2 --layout candidates.json --audit dual.json
```

双层模式下可增加 `--repairs 8`（每个布局候选允许 0–50 次，默认 0）。程序保留其他网络，尝试移开断点附近的一条网络，补线后重新布回并复验。只接受无几何违规且整体评分改善的结果。断网可能转移，请核对最终的 `unrouted` 和 `disconnected`。

双层搜索可从同网已布路径的同层中心线引出分支，复验时需保留路径生成顺序。双层输出的 `runs` 为顶层 T、底层 B 交替的正交路径。相邻段组在同一点换层并生成过孔。已识别的金属化通孔焊盘可作为底层端点。钻径需小于过孔外径；`viaPenalty` 为换层代价（等效走线长度 mm）。复验检查过孔到板边、禁布区、焊盘、其他过孔及异网走线的距离。所有器件仍须放在顶面。

`--attempts` 限定每个候选的尝试次数（1–10，默认 1）。首次按指定或默认顺序，失败后优先处理部分未通网络。通过或顺序重复时提前结束。报告保留每次的指标。若网络断开，`disconnected` 列出按连通组划分的位号、脚号和坐标，`missingLinks` 为连接这些组至少需要新增的连接数。

- 默认使用候选 0。`--candidate N` 选择指定候选，序号从 0 开始。`--compare` 对所有通过几何检查的候选试布，按几何违规数、关键网络失败数、缺失连接数、超限项数、未连通网络数、过孔数、已布长度排序。未全部通过时请逐项看 `trials`，较短的部分路线可能少连了焊盘。
- 生成时会比对工程指纹、重算封装位置与间距。旧版无来源标识的计划请从 prune 和 fit 重新生成。`--audit` 使用记录里的规则和网络，重新检查起止焊盘、连通性、走线间距、其他网络焊盘、禁布区和板边。仅复验当前规划，不读取原板已有走线。
- 退出码 0 只代表所选网络通过上述检查。务必核对 `omitted`（未尝试）、`unrouted`（未连通）、`violations`（违规）。退出码 1 仍可保存部分结果，2 表示参数或工程错误。
- 当前为正交 A* 草案，使用焊盘矩形外包络，不含铜皮、旧走线、差分阻抗和电流承载验证。安装孔和机械避让请在 fit 中显式配置禁布区。只输出 JSON，不写入 EDA 工程，不能直接投产。

## 圆角板框、安装孔和布线依据

在 fit 的约束文件或计划的 `constraints` 下加入 `"mechanical":{"cornerRadiusMm":2,"screw":"M1.6"}`。半径单位为 mm，可只指定圆角或只指定四孔。选择该项会重建矩形外框，不保留源板异形缺口和其他开槽。build 在 11 层只写外框，四个安装孔采用 12 层独立圆形金属化通孔焊盘，锁定且不分配电气网络。生成后分别回读外框和焊盘。旧版切孔布局须重新 fit。制板前复核成品孔径、公差、阻焊、垫片和实际螺钉头部。

| screw | 孔径 holeDiameterMm | 焊盘直径 padDiameterMm | 头部预留直径 headDiameterMm | 孔心距相邻板边 insetMm |
| --- | --- | --- | --- | --- |
| M1.6 | 1.8 | 2.5 | 3.4 | 1.9 |
| M2 | 2.2 | 2.9 | 4.2 | 2.3 |

四个尺寸均可按装配件覆盖。头部外接正方形参与布局、位号、离线布线避让。原生自动布线、铺铜和垫片范围需在 EDA 另查。PCB 位号按打开时的顶视图固定为 0°，优先统一字号。

普通信号优先继承源工程默认 TRACK。电源若已有更宽的同网中位线宽则继承。缺少默认时参考同网和同类信号，缺乏依据的试算值需确认。先用 `--compare`、`--attempts`、双层 `--repairs` 或调整布局寻找空间，程序不自动缩线。设置不同线宽时用带依据的策略文件，网络名和数值仅为格式示例。

```json
{
  "widths": {"VDD": {"widthMil": 15, "reason": "本例基准 10 mil，同铜厚单位长度电阻目标为基准的 2/3，待核载流和温升"}},
  "pairs": [{"positive":"DATA_P","negative":"DATA_N","gapMil":6,"maxSkewMil":10,"reason":"示例工程差分约束，须按实际叠层核定"}]
}
```

将该对象放在 `traces --rules` 文件的 `wirePolicy` 中，或交给 `build --wire-policy policy.json`。采用走线报告时默认沿用记录的策略。策略单位为 mil，其余离线几何规则为 mm。检查 `widthBasis`、`wireAudit` 及 build 的 `routingProfile.pairs[].endpoints`。常见 USB 和 _P/_N 名称可自动配对。优先采用工程差分规则，允许策略明确设置边间距、间距容差 toleranceMil 和总线长差上限。

两端对齐的点对点差分对会尝试成对直连。其他情形用保守检查标出未确认平行、间距不足、层不匹配和总长差超限。仅统计直线段，分支总长差不能代表端到端时延。阻抗、参考平面、过孔、器件扇出、电源电流与温升仍需专项复核。缺少差分规则或未通过检查时不可依据零飞线判定可制板。

## 离线 SVG 预览

```sh
python pcb_mini.py preview board.epro2 --layout candidates.json --candidate 0 --out placement.svg
python pcb_mini.py preview board.epro2 --layout candidates.json --traces dual.json --out routing.svg
python pcb_mini.py preview board.epro2 --layout candidates.json --traces dual.json --layer B --net CLK --out clock-bottom.svg
```

用浏览器打开 SVG，悬停查看焊盘与网络名。默认叠加双层，`--layer T` 和 `--layer B` 单独查看顶层或底层，始终沿用顶视坐标。将 CLK 换成要高亮的真实网络名。图层和高亮只影响显示，侧栏统计仍覆盖全部试布网络。粉色虚线连接尚未接通的组，只提示缺口位置，不代表建议路径。几何外形显示轴对齐包络。

预览读取候选时重新核对工程指纹与布局约束，拒绝不合格布局。带 `--traces` 时使用走线记录内的候选序号并重做复验，布线失败也能生成诊断图。预览命令成功只代表图已生成，自动验收应使用 `traces --audit` 的退出码。

## 通用工程的装配间距、位号与图纸

```sh
python pcb_mini.py pipeline board.epro2 --config job.json --out run
python pcb_mini.py build board.epro2 --layout run/layout.json --out draft --paper auto --report draft.json
```

在 job.json 中开启 `"infer": true` 可根据原板位置和共用信号网络推导晶振与芯片、USB 接口与保护器件或配套阻容的引脚距离。请核对 inferred.json。器件识别依赖位号、型号和网络，不能代替数据手册要求。显式 `constraints.proximity` 会替换整组推导规则，`gap` 指封装和焊盘包络间的最小间距，单位 mm。

布局先通过机械与引脚距离约束，再在信号半周长估算最优值的 106% 加 1 mm 以内优先选择两侧或板内横向排针，按相邻器件较小的短边调整留白。没有合适候选时保留功能可行的布局。核对实际插拔方向后，可用 `fixed` 或 `anchors` 锁定接口。局部移动还会尝试给位号留出位置。

build 会在顶层重新安排位号，包括源工程中隐藏的位号。程序按器件父 ID 绑定，按上、下、中、左、右的顺序寻找空位，中间必须避开本体、焊盘和丝印笔画。优先让全板都能安全标注并保持归属清晰，再在 32、28、24 mil 中统一字号和方向。相邻位号可以局部让位。报告中的 fontsMil 与 sides 按位号记录结果。图形使用封装顶层丝印笔画、48 层外形与焊盘的联合矩形包络，文字使用估算框。报告中 `silkscreen.envelopeConflicts` 是疑似冲突器件对，`unsupportedGraphics` 表示解析不完整，`checkAssociation` 是需要复核归属的位号。无安全位置的位号保留在属性中，关闭板面显示，并列在 `unresolved`。工程内 assembly.svg 左侧为装配图，橙色标出这些器件，右侧为位号和焊盘示意。请在 EDA 中复查实际字体、其它可见属性和封装图案。

裁剪重绘时 `--paper auto` 先按 A4 排版，避开图签并尝试多种分区排列，放不下才选 A3。可以显式指定 A4 或 A3，超出指定图纸会报错。优先复用源工程图框，找不到时画尺寸框。完整复制和外部合并默认保留原图。需要重新紧凑分区时给 build 增加 `--redraw`，按符号大小独立叠放各列，在每个分区写入编号、标题和外框。仅连接单个已知模块的未分类器件随该模块布置。离线重绘按源符号引脚号写入网络短引线和未连接标记，无法唯一匹配时会停止。它不会复制原页面的自定义注释、总线和手工连线。请保留源文件并用客户端回读网表与运行 DRC，offlineNetLabels 只是生成的网络标签数量。

## 用商城器件生成原理图

在仓库根目录使用 Python 3.10+，打开嘉立创 EDA 专业版并联网。以下命令使用 Windows 专业版 4.1.128。若客户端不在 PATH，给后两条命令分别追加 `--eda "客户端完整路径/lceda-pro.exe"`。

```sh
python -m pip install -r requirements.txt
python pcb_mini.py parts --bom hardware/DF-Pill/bom-headers.csv --out private/STM32-Headers
python pcb_mini.py schematic --catalog private/STM32-Headers --df-pill --layout hardware/DF-Pill/layout.json --out private/STM32-Modular --preview private/预览
```

1. `parts` 从立创商城库放置 14 颗器件，包括 J1–J4 四组 2.0 mm 弯插排针。选料页未接线。
2. `schematic` 读取随附案例的引脚连接，自动创建图框、按六个功能区排版接线，保存重开后核对网表并运行原理图 DRC。两次 `--out` 都要指定尚不存在的目录。
3. 打开 `private/STM32-Modular/STM32-Modular.eprj3` 或查看预览目录的 PNG 和 SVG。案例预期为 A4、91 个引脚，其中 20 个标记未连接，DRC 通过且无报告项。排针版的 5 mm 限高仍待实物验证。

自备 BOM 每行一个位号，必填 Ref、LCSC，建议填 MPN 精确匹配。Qty 为 0 的行跳过。每次 1–50 颗，匹配不唯一时停止。自定义接线时，把 `--df-pill` 换成 `--nets 文件路径`，JSON 按引脚写全连接，例如 `{"U2.1":"+3V3","U2.2":"NC"}`，并按案例格式提供对应布局。

## 生成排针版 PCB 布局

保存并关闭上一步生成的工程，在仓库根目录运行以下命令。

```sh
python pcb_mini.py place --source private/STM32-Modular --out private/STM32-Layout
```

命令仅支持本案例的单页商城工程。它复制工程，创建 25 × 40 mm PCB，按固定坐标放置器件，再重开检查 14 个料号、方向、模型引用和 91 个焊盘。输出目录内打开原名的 `.eprj3`。若失败，请检查报错，重试时使用新目录。

预期只剩 71 项未布线连接提示。左右排针朝外，按封装丝印估算含针尖宽约 33.01 mm，未计对配插头。若外壳内宽只有 25 mm，当前方案需要修改。暂不可直接投板。

## 排针版双层布线

```sh
python pcb_mini.py route --source private/STM32-Layout --out private/STM32-Routed --preview private/STM32-Routed/STM32-Routed.svg
```

仅适用上一步的固定布局。输出目录必须尚不存在。默认离线写入走线与通孔，不覆铜。程序回读检查 21 网、71 个连接脚、20 个悬空脚和铜间距。SVG 两层均按顶视方向绘制。

追加 `--eda lceda-pro`（或客户端完整路径）可在副本中保存、重开并检查严格板级 DRC。成功需同时返回 `drc: true` 和 `findings: []`。离线结果中的 `null` 表示未执行客户端检查。Windows `4.1.128` 与 Ubuntu `4.1.140` 均已实测通过。

![排针版双层布线顶/底视图](hardware/DF-Pill/routed-headers.svg)

## 3D 实体核查、外壳 STL 生成与空间验收（`check3d`）

按目标超薄双侧开窗外壳 [enclosure.json](hardware/DF-Pill/enclosure.json)（内腔 `27 × 42 × 5 mm`，外尺寸 `30 × 45 × 8 mm`，左右共 4 组排针避让窗，底支撑柱 `0.70 mm`，焊后剪脚 ≤ `0.50 mm`）核对 3D 实体包络、塑体距内壁净空、开窗对齐、外壳实体零干涉与垂向高度，并可直接生成可打印/CAD 装配的外壳 STL：

```sh
# 在线导出 3D OBJ（禁用占位方块）、核对外壳干涉并生成闭壳 STL
python pcb_mini.py check3d --source private/STM32-Routed --out private/STM32-Routed-3D --eda lceda-pro --preview private/STM32-Routed-3D/enclosure_fit.svg --shell-stl private/STM32-Routed-3D/shell_full.stl

# 已有 OBJ / OBJ ZIP 时可纯离线复核（追加 --open-top 生成开顶底壳 STL；追加 --untrimmed 复现未剪脚底部干涉）
python pcb_mini.py check3d --obj private/STM32-Routed-3D/STM32-Routed-obj.zip --preview private/enclosure_fit.svg --shell-stl private/shell_tray.stl --open-top
```

实测 14/14 实体模型完整、含针尖宽 `33.90 mm`、`J1/J3/J4` 塑体距内壁 ≥ `0.55 mm`、4 组开窗两端余量 ≥ `0.99 mm`、外壳三维实体零干涉（`shellSolidClearance: true`）、剪脚后裸板总高 `3.60 mm`（顶部净空 `1.20 mm`，底脚距内底净空 `0.20 mm`）；若不剪脚则底部干涉 `-1.00 mm`。

![排针版装入 30×45×8 mm 四窗超薄外壳 3D 装配图](hardware/DF-Pill/preview-3d-assembled.png)
![排针版 3D 轴测实体图](hardware/DF-Pill/preview-3d-iso.png)
![排针版 3D 端面高度剖面](hardware/DF-Pill/preview-3d-side.png)
![目标外壳 27×42×5 mm 装配与剪脚剖面核查](hardware/DF-Pill/enclosure-fit.svg)

## 生产资料导出与投板前审计（`export`）

```sh
# 一键从已布线工程只读导出 Gerber+钻孔、BOM、CPL、iBOM、PCB 信息表与 STEP，并自动审计
python pcb_mini.py export --source private/STM32-Routed --out private/STM32-Routed-Mfg --eda lceda-pro

# 已有生产包目录时纯离线审计
python pcb_mini.py export --audit private/STM32-Routed-Mfg
```

自动校验 Gerber 必备 9 层、`.GKO` 精确 `25.00 × 40.00 mm`、主钻孔 46 孔 4 档孔径（`0.30 / 0.80 / 0.914 / 1.00 mm`）、BOM/CPL 与 [bom-headers.csv](hardware/DF-Pill/bom-headers.csv) 逐项一致（10 颗顶面 SMD + 4 组 THT 排针）以及 STEP 装配体包含全部 14 颗器件。

## 一键离线工程验收报告（`report`）

```sh
# 纯公开仓库离线生成单文件 HTML 总报告（无需 private/ 目录）
python pcb_mini.py report --out private/DF-Pill-Report.html

# 挂载真实 3D OBJ 与生产资料包目录，自动嵌入实时核查表与审计结果
python pcb_mini.py report --out private/DF-Pill-Signoff.html --obj private/STM32-Routed-3D/STM32-Routed.obj --mfg private/STM32-Routed-Mfg
```

生成零外链、支持直接打印 PDF 的单文件中文工程验收看板，汇总缩板指标、91 脚原理图网表、双层布线与 3D/外壳图、9 料号 BOM（含 `C7` 3.3 V 直流偏压实测）、7 项外壳干涉核查、生产包审计与投板工艺清单。

## 离线核对旧版焊线 PCB

在仓库根目录用 Python 3.10 或更高版本运行。先安装依赖。第二条命令单独核对原理图，第三条查看原板接口与缩板目标。后两条用于复查已有 PCB 草案和高度预算。

```sh
python -m pip install -r requirements.txt
python -m src.schematic.circuit_check
python pcb_mini.py --size 25 40 --pins PB6 PB7 PA9 PA10
python -m src.pcb.verify_board
python -m src.space.assembly
```

## 改小了多少

原板 **30 × 68.5 mm**，新板 **25 × 40 mm**，PCB 面积减少 **51.3%**（取消 USB、板载稳压，改外供 3.3 V）。当前**排针版**实测含针尖宽 `33.90 mm`、焊后剪脚总高 `3.60 mm`，已配对超薄双侧开窗外壳 `30 × 45 × 8 mm`（内腔 `27 × 42 × 5 mm`）通过数字干涉核验；旧**焊线版**平出线装配预算 `4.30 mm` 仍保留对照。

![原板轮廓和双层板等比例对照](hardware/DF-Pill/compare.svg)

[原理图](hardware/DF-Pill/mini.kicad_sch) · [旧版 PCB](hardware/DF-Pill/mini.kicad_pcb) · [排针物料表](hardware/DF-Pill/bom-headers.csv) · [目标外壳规格](hardware/DF-Pill/enclosure.json) · [接口表与验收进度](docs/acceptance.md)

当前已完成 **选料 → 原理图 → PCB 布局 → 双层布线 → 3D 实体与外壳干涉核查/STL 生成 → 生产资料包审计 → 离线 HTML 验收总报告** 全流程数字验证（Windows `4.1.128` 与 Ubuntu `4.1.140` 严格原理图/板级 DRC 均为 `true / []`，`C7` 3.3 V 直流偏压实测已核对，1.0 核心回归测试 62 项全部通过）。命令面向固定案例，改参数不会自动重画板；实物打样与上电实测暂未实施。

## 致谢

感谢 [zhoushoujianwork 和贡献者的 easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent)。早期原型曾参考其 Agent Skill 思路；当前 1.0 精简版已全面采用嘉立创专业版自带 CLI 与原生工程格式，不再依赖 `easyeda-agent`。[依赖与许可](docs/acceptance.md#上游工具)

第三方独立项目 · #嘉立创EDA AI生态热身赛

### 保留已布关键网络

`traces --layout layout.json --retain critical.json --out trial.json` 按原候选、规则和网表复核双层记录。选中网络必须布通且无净距、线宽或限值违规。续布只处理剩余网络，`--nets` 可指定所有剩余网络的顺序。已有差分警告会保留在最终验收中。可在记录顶层增加 `"returnVias":[{"net":"GND","xy":[4,5]}]`。坐标单位为 mm，孔径沿用双层规则。地过孔参与避让，不计作铺铜或可靠接地的证明。

原生 USB 改接工程使用 `native-usb source.epro2 --config variant.json --traces trial.json --out new-folder` 在相同改接网表上导入试布。程序检查源指纹、布局、策略和实际铜段。部分布线或差分检查未通过会保留诊断并返回 1。wireAudit 的总长差包含所有分支，不能替代 Type-C 两组触点各自的路径长度、参考面和阻抗检查。

双层寻路在焊盘中心网格受阻时会尝试同一焊盘内的其他接入点，保持网络指定线宽并复核引出段净距。直角统计中，`freeRightAngles` 表示独立拐角，`rightAngleJunctions` 单列焊盘或分支连接处的直角。严格禁止直角时仍检查总数。

在有布线净距配置时，`wireAudit.pairChecks[].parallelAtClearance` 按网络和图层给出总铜线长度及边间距恰好为净距下限的平行投影长度（mil，几何比较容差 0.001 mil）。同一段的重叠投影合并。此指标含分支，只用于比较布线方案，不参与差分目标间距验收，也不能推导阻抗。

默认开启切角时，试布和续布完成后还会减少多余折点。对同层走线优先尝试直连，再尝试一段水平或垂直线配一段 45° 斜线。已声明的差分对和续布保留网络跳过此步骤。过孔、分支、禁布区、线宽和净距约束继续生效。局部搜索每次最多跨 48 段，不保证全局最少折点。

已有记录可用 `python pcb_mini.py traces board.epro2 --layout layout.json --straighten traces.json --out shorter.json` 单独处理。源工程必须与布局匹配。输出中 `bendReduction` 记录优化前后方向变化次数和节省的毫米数，只在接受优化时出现。

`native-usb` 可加 `--pour-ground` 生成 GND 铺铜轮廓。需在编辑器中重建铺铜并核对参考面。`usb-check.json` 中的 `offlineConnected` 只说明离线连通性，仍需查看 `wireAudit.pairChecks` 和原生 DRC 结果。

### 默认沿用原工程铺铜

普通 build 和 native-usb 默认继承原 PCB 的铺铜网络、所在层、优先级、填充方式、孤岛设置及对应网络规则。按原板框坐标换算至新尺寸，裁剪至板边内缩范围并避开布局禁区。同层多块铜区分别处理。原板无铺铜时普通导出不补铜。原生自动布线默认使用 auto，无源铺铜时可以生成地网轮廓。

不复制旧的 POURED 铜面。换板后需要在编辑器重建、检查局部铜区与移动后焊盘的关系并运行 DRC。复杂内孔或复合轮廓需人工复核。build 可显式指定 `--pour none` 跳过，或用 `--pour inherit` 强制按源工程处理。天线等禁区需要在布局约束中明示。

### 局部电源铺铜（可选）

对已导入完整走线的工程可使用 build 的 `--pour power` 或 native-usb 的 `--pour-power`。按网络名识别单一地网与常用电源网。顶层沿已有供电走线生成局部实心轮廓，初始单侧扩展距离为两倍线宽。避开布局禁区与已声明的顶层差分线，关闭孤岛保留，其余信号层布置地网轮廓。分地、底层承载差分的双层板及含复杂内孔的参考区域需单独规划。

`powerAnalysis` 记录焊盘数、线长、线宽及候选轮廓面积。轮廓面积不等于实际铜面积。规划不推断负载电流，不自动识别天线区域，也不新增地过孔。需复核天线禁区、原生铺铜结果、回流路径、阻抗和载流能力。

Windows 环境搭建与原生验收见 [Windows 接续](docs/windows.md)。
