"""Windows-friendly desktop runner. No web server or account required."""
from datetime import datetime
import json
from pathlib import Path
from queue import Queue, Empty
import sys
from threading import Thread
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import webbrowser

from demo import generate, BASE
from pcb_space import read_json, placements, analyze, capture
from review import review, render
from space_report import render as space_html
from selection import positive

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def compute(mode, options, out):
    if mode == "演示":
        generate(out)
        return "三个场景、六份报告已生成", [out/"index.html"]
    cfg = read_json(Path(options["config"])) if options.get("config") else {}
    if not isinstance(cfg, dict):
        raise ValueError("复核配置必须是 JSON 对象")
    if "selection" not in cfg and options.get("limit"):
        cfg["selection"] = dict(builtin=True,smaller_only=True,limit_mm=positive(float(options["limit"])))
    if mode == "现场":
        exe = Path(options["cli"])
        if not exe.is_file() or not options["project"].strip():
            raise ValueError("请选择可信的 easyeda 程序并填写已打开的工程名")
        source, sheet = capture(exe, options["project"].strip(), out, bool({"paths","routing"} & cfg.keys()))
    elif mode == "快照":
        source = Path(options["snapshot"])
        if not source.is_file():
            raise ValueError("请选择 easyeda-agent 导出的 PCB JSON 快照")
        sheet = Path(options["sheet"]) if options.get("sheet") else None
    else:
        raise ValueError("运行模式无效")
    raw = read_json(source)
    table = placements(sheet) if sheet else None
    board = analyze(raw,table)
    pages = {"report":(space_html(board),board)}
    if cfg:
        sections = review(raw,cfg,table)
        pages["review"] = (render(sections,raw,cfg),sections)
    if mode == "快照":
        out.mkdir(parents=True)
    for name,(html,records) in pages.items():
        (out/(name+".html")).write_text(html, encoding="utf8")
        (out/(name+".json")).write_text(json.dumps(records,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    return (f"{len(board['parts'])} 个器件   /   板边待复核 {board['outside']} 件   /   同面重叠 {board['pairs']} 对",
            [out/(n+".html") for n in pages])


class App:
    def __init__(self, root):
        self.root = root
        root.title("JLCEDA-PCB-Mini   ·   PCB 小型化复核")
        root.configure(bg="#eff4f6")
        root.minsize(740,560)
        root.option_add("*Font", ("Microsoft YaHei UI",10))
        bar = tk.Frame(root,bg="#103047",padx=26,pady=18)
        bar.pack(fill="x")
        tk.Label(bar,text="JLCEDA-PCB-Mini",fg="#75e5c6",bg="#103047",
                 font=("Segoe UI",19,"bold")).pack(anchor="w")
        tk.Label(bar,text="PCB 小型化复核    /    本地运行    ·    只读分析    ·    第三方独立工具",
                 bg="#103047",fg="white").pack(anchor="w")
        box = tk.Frame(root,bg="white",padx=20,pady=15)
        box.pack(fill="both",expand=True,padx=22,pady=14)
        self.tabs = ttk.Notebook(box)
        self.tabs.pack(fill="x",pady=6)
        self.fields = {}
        self.queue = Queue()
        self.files = []
        snap = ttk.Frame(self.tabs,padding=16)
        live = ttk.Frame(self.tabs,padding=16)
        self.tabs.add(snap,text="   离线快照   ")
        self.tabs.add(live,text="   现场采集   ")
        self.field(snap,0,"snapshot","PCB 快照","*.json")
        self.field(snap,1,"sheet","贴片表（可选）","*.csv")
        self.field(live,0,"cli","easyeda 程序","*.exe")
        self.field(live,1,"project","活动工程名")
        common = ttk.Frame(box,padding=16)
        common.pack(fill="x")
        self.field(common,0,"config","复核配置（可选）","*.json")
        self.field(common,1,"limit","默认限高 mm")
        self.fields["limit"].set("2")
        tk.Label(box,text="有选型配置时优先使用文件限高。清空默认限高可关闭内置选型。",fg="#435968",bg="white").pack(anchor="w")
        tools = tk.Frame(box,bg="white")
        tools.pack(fill="x",pady=12)
        self.start = tk.Button(tools,text="  运行复核  ",bg="#006c62",fg="white",relief="flat",
                               padx=10,pady=6,command=self.run)
        self.start.pack(side="left")
        self.sample = ttk.Button(tools,text="运行三个演示案例",command=lambda:self.run(True))
        self.sample.pack(side="left",padx=10)
        ttk.Button(tools,text="填入布局样例",command=self.fill).pack(side="left")
        self.status = tk.StringVar(value="首次使用可直接运行演示。结果保存在程序目录的 private 文件夹。")
        tk.Label(box,textvariable=self.status,bg="white",fg="#11465e",wraplength=660,
                 justify="left").pack(anchor="w",pady=4)
        self.links = tk.Frame(box,bg="white")
        self.links.pack(fill="x")

    def field(self, frame, row, key, name, mask=None):
        frame.columnconfigure(1,weight=1)
        v = self.fields[key] = tk.StringVar()
        ttk.Label(frame,text=name,width=17).grid(row=row,column=0,sticky="w",pady=6)
        ttk.Entry(frame,textvariable=v).grid(row=row,column=1,sticky="ew",padx=6)
        if mask:
            def browse():
                value = filedialog.askopenfilename(filetypes=[(name,mask)])
                if value:
                    v.set(value)
            ttk.Button(frame,text="选择文件",command=browse).grid(row=row,column=2)

    def fill(self):
        self.tabs.select(0)
        for k,f in (("snapshot","notch.json"),("sheet","notch.csv"),("config","layout.json")):
            self.fields[k].set(str(BASE/f))
        self.fields["limit"].set("")
        self.status.set("已填入凹口板和安装约束。点击运行复核查看平移前后对照。")

    def run(self, demo=False):
        mode = "演示" if demo else ("快照","现场")[self.tabs.index("current")]
        opts = {k:v.get().strip() for k,v in self.fields.items()}
        out = ROOT/"private"/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        for btn in (self.sample,self.start):
            btn.configure(state="disabled")
        for child in self.links.winfo_children():
            child.destroy()
        self.status.set("正在运行，请保持目标 PCB 打开…" if mode=="现场" else "正在生成本地报告…")

        def worker():
            try:
                self.queue.put(compute(mode,opts,out))
            except Exception as exc:
                self.queue.put((f"运行失败 · {exc}",[]))
        Thread(target=worker,daemon=True).start()
        self.root.after(100,self.poll)

    def poll(self):
        try:
            msg, self.files = self.queue.get_nowait()
        except Empty:
            self.root.after(100,self.poll)
            return
        self.status.set(msg)
        for btn in (self.sample,self.start):
            btn.configure(state="normal")
        for f in self.files:
            label={"index":"打开演示首页","report":"查看双面图","review":"查看复核表"}[f.stem]
            ttk.Button(self.links,text=label,command=lambda p=f:webbrowser.open(p.as_uri())).pack(side="left",padx=4)
        if self.files:
            ttk.Button(self.links,text="打开结果目录",command=lambda:webbrowser.open(
                self.files[0].parent.as_uri())).pack(side="left",padx=4)


if __name__ == "__main__":
    root = tk.Tk()
    if len(sys.argv)==3 and sys.argv[1]=="--self-test":
        root.withdraw()
        app = App(root)
        app.fill()
        target = Path(sys.argv[2]).resolve()
        opts = {k:v.get() for k,v in app.fields.items()}
        compute("快照",opts,target/"sample")
        compute("演示",{},target/"demo")
        root.destroy()
    else:
        App(root)
        root.mainloop()
