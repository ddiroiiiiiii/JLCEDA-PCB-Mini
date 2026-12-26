"""Read-only overlay of one desktop run, in board coordinates."""
import tkinter as tk
from tkinter import ttk
from src.views.space_report import flagged


def overlay(board, sections):
    data = {name: (note, rows) for name, note, _, rows in sections}
    if "自动布局对比" not in data:
        return None, {}
    plan = data["自动布局对比"][0].split(" · ")[0]
    edges = next(((a,b) for name,a,b,*_ in data["缩板对照"][1] if name == plan), None)
    if edges is None:
        raise ValueError("找不到对应的目标板框")
    parts = {(p["ref"],p["side"]): p for p in board["parts"]}
    moves = {}
    for ref,side,dx,dy,x,y in data["平移清单"][1]:
        key = ref,side
        p = parts.get(key)
        if not p or key in moves or max(abs(p["x"]+dx-x),abs(p["y"]+dy-y)) > .0002:
            raise ValueError("平移清单与板图不符")
        if dx or dy:
            moves[key] = dx,dy
    return edges, moves


class BoardView(tk.Toplevel):
    def __init__(self, parent, board, sections):
        edges, moves = overlay(board, sections)
        super().__init__(parent)
        self.board, self.edges, self.moves = board, edges, moves
        self.parts = sorted(board["parts"],key=lambda p:-p["area"])
        self.title("嘉立创EDA PCB Mini   /   只读板图")
        self.geometry("920x680")
        self.minsize(760,480)
        self.side = tk.StringVar(self,"T")
        self.after_move = tk.BooleanVar(self, bool(moves))
        self.ref = tk.StringVar(self)
        self.info = tk.StringVar(self)
        self.selected = None
        self.zoom, self.dx, self.dy = 1,0,0
        bar = ttk.Frame(self,padding=10)
        bar.pack(fill="x")
        for name,val in (("顶面","T"),("底面","B")):
            ttk.Radiobutton(bar,text=name,value=val,variable=self.side,command=self.fit).pack(side="left")
        ttk.Checkbutton(bar,text="显示候选位置",variable=self.after_move,command=self.draw,
                        state="normal" if moves else "disabled").pack(side="left",padx=12)
        search = ttk.Combobox(bar,textvariable=self.ref,width=13,
                              values=sorted(p["ref"] for p in self.parts))
        search.pack(side="left")
        for event in ("<Return>","<<ComboboxSelected>>"):
            search.bind(event,self.locate)
        ttk.Button(bar,text="位号定位",command=self.locate).pack(side="left",padx=5)
        ttk.Button(bar,text="全板",command=self.fit).pack(side="right")
        note = "同向俯视 · 滚轮缩放 · 拖动平移"
        if edges:
            note += f"    橙线为目标板边 {edges[1]-edges[0]:g} mm"
            note += "    青色为移动件，虚框为原位" if moves else "    无移动可显示，详见复核表"
        ttk.Label(self,text=note,padding=6).pack()
        ttk.Label(self,textvariable=self.info,padding=10,wraplength=730).pack(side="bottom")
        c = self.canvas = tk.Canvas(self,bg="#081d2a",highlightthickness=0)
        c.pack(fill="both",expand=True)
        c.bind("<Configure>",lambda e:self.draw())
        c.bind("<MouseWheel>",self.wheel)
        c.bind("<ButtonPress-1>",self.press)
        c.bind("<B1-Motion>",self.drag)
        self.draw()

    def fit(self):
        self.zoom,self.dx,self.dy = 1,0,0
        self.selected = None
        self.draw()

    def locate(self,event=None):
        ref = self.ref.get().strip().casefold()
        for p in self.parts:
            if p["ref"].casefold()==ref:
                self.side.set(p["side"])
                self.selected = p
                self.zoom,self.dx,self.dy = 1,0,0
                self.draw()
                return
        self.info.set("未找到该位号，请从下拉列表选择。")

    def press(self,e):
        self.origin = e.x-self.dx,e.y-self.dy
        for item in reversed(self.canvas.find_overlapping(e.x,e.y,e.x,e.y)):
            if item in self.hits:
                self.selected = self.hits[item]
                self.ref.set(self.selected["ref"])
                self.draw()
                break

    def drag(self,e):
        self.dx,self.dy = e.x-self.origin[0],e.y-self.origin[1]
        self.draw()

    def wheel(self,e):
        zoom = min(32,max(.5,self.zoom*(1.25 if e.delta>0 else .8)))
        self.dx += (e.x-self.canvas.winfo_width()/2-self.dx)*(1-zoom/self.zoom)
        self.dy += (e.y-self.canvas.winfo_height()/2-self.dy)*(1-zoom/self.zoom)
        self.zoom = zoom
        self.draw()

    def draw(self):
        c = self.canvas
        c.delete("all")
        self.hits = {}
        w,h = max(c.winfo_width(),100),max(c.winfo_height(),100)
        l,b,r,t = self.board["bounds"]
        for p in self.parts:
            x,y,u,v = p["bounds"]
            l,b,r,t = min(l,x),min(b,y),max(r,u),max(t,v)
        scale = self.zoom*min((w-60)/(r-l),(h-60)/(t-b))
        def xy(x,y):
            return w/2+self.dx+(x-(l+r)/2)*scale,h/2+self.dy-(y-(b+t)/2)*scale
        c.create_polygon([xy(*pt) for pt in self.board["outline"]],fill="#114643",outline="#65b3a2",width=2)
        candidate = self.after_move.get()
        self.info.set("仅示意器件包围盒，未重布线。点击器件查看坐标。" if candidate
                      else "原始位置 · 红色表示原板越界或同面包围盒重叠。点击器件查看详情。")
        for p in self.parts:
            if p["side"]!=self.side.get():
                continue
            ref = p["ref"]
            dx,dy = self.moves.get((ref,p["side"]),(0,0)) if candidate else (0,0)
            x,y,u,v = p["bounds"]
            color = "#305c74"
            if dx or dy:
                c.create_rectangle(*xy(x,y),*xy(u,v),outline="#a8c9d8",dash=(3,3))
                color = "#08786f"
            elif not candidate and flagged(p):
                color = "#a33943"
            active = p is self.selected
            a,f = xy(x+dx,y+dy)
            g,j = xy(u+dx,v+dy)
            rect = c.create_rectangle(a,f,g,j,fill=color,outline="#ffe264" if active else "#96c0cf",
                                      width=3 if active else 1)
            self.hits[rect] = p
            if active or (g-a>8*len(ref) and f-j>16):
                c.create_text((a+g)/2,(f+j)/2,text=ref,fill="white")
            if active:
                detail = f"{ref}   {p['footprint']}   X {p['x']+dx:.3f}   Y {p['y']+dy:.3f} mm"
                if candidate:
                    detail += f"   ΔX {dx:+g}   ΔY {dy:+g} mm · 未重布线"
                else:
                    detail += f"   原板外伸 {p['outside']:.3f} mm²   重叠 {len(p['overlaps'])} 件"
                self.info.set(detail)
        for edge in self.edges or ():
            c.create_line(*xy(edge,b),*xy(edge,t),fill="#ffa849",width=2,dash=(6,4))
