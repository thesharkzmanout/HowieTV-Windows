"""HowieTV desktop remote for LG webOS televisions."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import time

from tv import Remote, Problem, discover

VERSION = "1.0"
DEMO_IP = "192.0.2.1"  # Reserved for documentation. Used only in the offline demo.
BG = "#101a28"
CARD = "#192638"
KEY = "#25364a"
HOVER = "#344b64"
MINT = "#9aebcb"
INK = "#eef6fc"
MUTED = "#9cafbf"
RED = "#ee9298"
FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"

def data_dir():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "HowieTV"
    return Path.home() / ".config" / "howietv"

def resource(name):
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / name

class DemoRemote:
    """No network traffic; useful for trying the desktop interface."""
    def __init__(self):
        self.view = dict(phase="ready", message="Demo mode · no real TV", ip=DEMO_IP,
            mode="secure", mac="", paired=True, volume=24, muted=False, current="HDMI 1",
            apps=[{"id":a.lower(), "title":a} for a in ["YouTube", "Netflix", "Prime Video", "Live TV"]],
            inputs=[{"id":f"HDMI_{i}", "title":f"HDMI {i}"} for i in range(1,4)])
    def status(self):
        return dict(self.view)
    def action(self, data):
        a, v = data["action"], data.get("value")
        if a == "volUp": self.view["volume"] = min(100, self.view["volume"] + 1)
        elif a == "volDown": self.view["volume"] = max(0, self.view["volume"] - 1)
        elif a == "mute": self.view["muted"] = not self.view["muted"]
        elif a in ("app","input"):
            self.view["current"] = next(i["title"] for i in self.view["apps" if a=="app" else "inputs"] if i["id"]==v)
        elif a == "HOME": self.view["current"] = "Home"
        elif a == "off": self.view.update(phase="standby", message="Demo standby", current="")
    def begin(self, data):
        self.view.update(phase="ready", ip=data["ip"], mode=data["mode"], mac=data.get("mac",""), message="Demo only")
    def wake(self): self.view.update(phase="ready", message="Demo only", current="Home")
    def close(self): pass

class App:
    def __init__(self, root, demo=False):
        self.root, self.demo = root, demo
        self.remote = DemoRemote() if demo else Remote(data_dir())
        self.results = queue.Queue()
        self.jobs = queue.Queue(maxsize=2)
        self.closed = threading.Event()
        self.worker = threading.Thread(target=self.work, daemon=True)
        self.worker.start()
        self.state = {}
        self.actions = []
        self.cached_inventory = None
        self.select_window = None
        self.pointer_active = False
        self.pointer_origin = None
        self.pointer_previous = None
        self.pointer_distance = 0
        self.repeat_after = None
        self.root.title("HowieTV" + (" — Demo" if demo else ""))
        self.root.configure(bg=BG)
        self.root.geometry("820x760")
        self.root.minsize(690, 650)
        try:
            self.root.iconphoto(True, tk.PhotoImage(file=resource("howietv.png")))
        except (tk.TclError, OSError): pass
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.make_ui()
        self.root.bind("<KeyPress>", self.keyboard)
        self.render()
        self.root.after(180, self.poll)
        if not demo and not self.remote.status()["paired"]:
            self.root.after(240, self.connection)

    def label(self, parent, text="", size=10, color=INK, bg=CARD, weight="normal", **kw):
        return tk.Label(parent, text=text, bg=bg, fg=color, font=(FONT,size,weight), **kw)
    def button(self, parent, text, fn, *, accent=False, repeat=False, control=True, size=10, **kw):
        base = MINT if accent else KEY
        foreground = BG if accent else INK
        b = tk.Button(parent, text=text, command=fn, bg=base, fg=foreground,
            activebackground="#b5f6da" if accent else HOVER, activeforeground=foreground,
            disabledforeground="#6e8496", relief="flat", bd=0, highlightthickness=0,
            font=(FONT,size,"bold"), padx=12, pady=10, cursor="hand2", **kw)
        b.bind("<Enter>",lambda e: b.configure(bg="#b5f6da" if accent else HOVER) if b["state"]=="normal" else None)
        b.bind("<Leave>",lambda e: b.configure(bg=base))
        if repeat:
            def press(event):
                if b["state"] == "normal":
                    self.stop_repeat()
                    fn()
                    def tick():
                        if b["state"]=="normal":
                            fn()
                            self.repeat_after=self.root.after(180,tick)
                    self.repeat_after=self.root.after(400,tick)
                return "break"
            b.bind("<ButtonPress-1>",press)
            b.bind("<ButtonRelease-1>",lambda e: (self.stop_repeat(),"break")[1])
            b.bind("<Leave>",lambda e: (self.stop_repeat(),b.configure(bg=base)))
        if control: self.actions.append(b)
        return b

    def make_ui(self):
        outer = tk.Frame(self.root,bg=BG,padx=24,pady=18)
        outer.pack(fill="both",expand=True)
        top = tk.Frame(outer,bg=BG)
        top.pack(fill="x")
        self.label(top,"HowieTV",26,bg=BG,weight="bold").pack(side="left")
        self.label(top,"WINDOWS",10,MINT,BG,"bold").pack(side="left",padx=14,pady=(10,0))
        self.button(top,"Connection",self.connection,control=False).pack(side="right")
        if self.demo: self.label(top,"DEMO",10,RED,BG,"bold").pack(side="right",padx=10)
        status = tk.Frame(outer,bg=CARD,padx=16,pady=15)
        status.pack(fill="x",pady=(14,12))
        msg = tk.Frame(status,bg=CARD)
        msg.pack(side="left",fill="x",expand=True)
        self.device = self.label(msg,"LG webOS TV",14,weight="bold",anchor="w")
        self.device.pack(fill="x")
        self.status_label = self.label(msg,"Not connected",10,color=MUTED,anchor="w",wraplength=480,justify="left")
        self.status_label.pack(fill="x",pady=(3,0))
        self.power_btn = self.button(status,"Power",self.power,control=False)
        self.power_btn.pack(side="right",padx=(12,0))
        columns = tk.Frame(outer,bg=BG)
        columns.pack(fill="both",expand=True)
        columns.grid_columnconfigure(0,weight=5,uniform="column")
        columns.grid_columnconfigure(1,weight=4,uniform="column")
        columns.grid_rowconfigure(0,weight=1)
        left = tk.Frame(columns,bg=CARD,padx=15,pady=15)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,6))
        right = tk.Frame(columns,bg=CARD,padx=14,pady=15)
        right.grid(row=0,column=1,sticky="nsew",padx=(6,0))
        self.label(left,"Remote",14,weight="bold").pack(anchor="w")
        row=tk.Frame(left,bg=CARD); row.pack(fill="x",pady=(10,13))
        for text,a in [("Back","BACK"),("Home","HOME"),("Menu","MENU")]:
            self.button(row,text,lambda a=a:self.send(a)).pack(side="left",fill="x",expand=True,padx=3)
        nav=tk.Frame(left,bg=CARD); nav.pack(fill="x")
        nav.grid_columnconfigure(1,weight=1)
        vol=tk.Frame(nav,bg=CARD); vol.grid(row=0,column=0,sticky="ns",padx=(0,5))
        self.button(vol,"+",lambda:self.send("volUp"),repeat=True,size=16).pack(fill="x")
        self.volume=self.label(vol,"VOL\n—",11,weight="bold")
        self.volume.pack(fill="x",expand=True,pady=8)
        self.button(vol,"−",lambda:self.send("volDown"),repeat=True,size=16).pack(fill="x")
        self.navframe=tk.Frame(nav,bg=KEY,padx=7,pady=7)
        self.navframe.grid(row=0,column=1,sticky="nsew")
        for i in range(3):
            self.navframe.grid_columnconfigure(i,weight=1,uniform="nav")
            self.navframe.grid_rowconfigure(i,weight=1,uniform="nav")
        for r,c,text,a in [(0,1,"▲","UP"),(1,0,"◀","LEFT"),(1,1,"OK","ENTER"),(1,2,"▶","RIGHT"),(2,1,"▼","DOWN")]:
            self.button(self.navframe,text,lambda a=a:self.send(a),accent=a=="ENTER",repeat=a!="ENTER",size=12).grid(row=r,column=c,sticky="nsew",padx=2,pady=2)
        self.pad=tk.Canvas(nav,bg=KEY,highlightthickness=1,highlightbackground=HOVER,width=160,height=140,cursor="crosshair")
        self.pad.bind("<Configure>",self.paint_pad)
        self.pad.bind("<ButtonPress-1>",self.pad_press)
        self.pad.bind("<B1-Motion>",self.pad_move)
        self.pad.bind("<ButtonRelease-1>",self.pad_release)
        chan=tk.Frame(nav,bg=CARD); chan.grid(row=0,column=2,sticky="ns",padx=(5,0))
        self.button(chan,"▲",lambda:self.send("channelUp"),repeat=True).pack(fill="x")
        self.label(chan,"CH",11,weight="bold").pack(fill="both",expand=True,pady=8)
        self.button(chan,"▼",lambda:self.send("channelDown"),repeat=True).pack(fill="x")
        self.mode_btn=self.button(left,"Switch to trackpad",self.toggle_pad,control=False)
        self.mode_btn.pack(fill="x",pady=10)
        media=tk.Frame(left,bg=CARD);media.pack(fill="x",pady=(4,8))
        self.mute=self.button(media,"Mute",lambda:self.send("mute"))
        self.mute.pack(side="left",expand=True,fill="x",padx=2)
        for text,a in [("⏮","rewind"),("▶","play"),("Ⅱ","pause"),("⏭","fastForward")]:
            self.button(media,text,lambda a=a:self.send(a)).pack(side="left",expand=True,fill="x",padx=2)
        self.label(left,"TV keyboard",13,weight="bold").pack(anchor="w",pady=(9,6))
        self.text=tk.Entry(left,bg=KEY,fg=INK,insertbackground=MINT,relief="flat",font=(FONT,11))
        self.text.pack(fill="x",ipady=10)
        self.text.bind("<Return>",lambda e:(self.type_text(),"break")[1])
        tx=tk.Frame(left,bg=CARD);tx.pack(fill="x",pady=7)
        self.button(tx,"Send text",self.type_text,accent=True).pack(side="left",fill="x",expand=True,padx=2)
        self.button(tx,"Delete",lambda:self.send("backspace")).pack(side="left",padx=2)
        self.button(tx,"Enter",lambda:self.send("submit")).pack(side="left",padx=2)
        self.label(right,"Inputs",14,weight="bold").pack(anchor="w")
        self.input_box=tk.Frame(right,bg=CARD);self.input_box.pack(fill="x",pady=(7,15))
        self.label(right,"Apps",14,weight="bold").pack(anchor="w")
        apps_frame=tk.Frame(right,bg=CARD);apps_frame.pack(fill="both",expand=True,pady=(7,3))
        self.apps_list=tk.Listbox(apps_frame,bg=KEY,fg=INK,selectbackground=MINT,selectforeground=BG,
            font=(FONT,11),relief="flat",highlightthickness=0,activestyle="none",height=6,
            exportselection=False)
        sc=tk.Scrollbar(apps_frame,command=self.apps_list.yview);self.apps_list.configure(yscrollcommand=sc.set)
        sc.pack(side="right",fill="y");self.apps_list.pack(side="left",fill="both",expand=True)
        self.apps_list.bind("<Double-Button-1>",lambda e:self.launch_app())
        self.apps_list.bind("<Return>",lambda e:(self.launch_app(),"break")[1])
        self.button(right,"Launch selected app",self.launch_app,accent=True).pack(fill="x",pady=(6,2))
        self.note=self.label(outer,"↑ ↓ ← →  Navigation   ·   Enter  OK   ·   Esc  Back   ·   H  Home   ·   M  Mute",9,MUTED,BG,anchor="w",justify="left",wraplength=650)
        self.note.pack(fill="x",pady=(9,0))
        self.feedback=self.label(outer,"",10,MINT,BG,anchor="w",wraplength=650,justify="left")
        self.feedback.pack(fill="x",pady=(4,0))

    def stop_repeat(self):
        if self.repeat_after is not None:
            self.root.after_cancel(self.repeat_after); self.repeat_after=None

    def say(self,msg,error=False):
        self.feedback.configure(text=msg,fg=RED if error else MINT)

    def work(self):
        while not self.closed.is_set():
            try: fn, success, quiet = self.jobs.get(timeout=.2)
            except queue.Empty: continue
            try:
                value=fn()
                self.results.put((success,value,None,quiet))
            except Exception as exc:
                self.results.put((success,None,str(exc) if isinstance(exc,Problem) else "Network request failed. Check TV connection.",quiet))
            finally: self.jobs.task_done()

    def enqueue(self, fn, success=None, *, quiet=False):
        if self.closed.is_set(): return False
        try:
            self.jobs.put_nowait((fn,success,quiet))
            return True
        except queue.Full:
            if not quiet: self.say("TV is busy. Try again.",True)
            return False

    def send(self, action, value=None, confirm=False):
        if self.remote.status()["phase"]!="ready": return False
        session = getattr(self.remote, "session", None)
        queued_at = time.monotonic()
        def dispatch():
            if (not self.demo and (getattr(self.remote,"session",None) is not session
                    or time.monotonic() - queued_at > 2.5)):
                raise Problem("Control expired. Press it again.")
            self.remote.action({"action":action,"value":value,"confirm":confirm})
        return self.enqueue(dispatch,quiet=action=="move")

    def poll(self):
        if self.closed.is_set(): return
        while True:
            try: cb,value,error,quiet=self.results.get_nowait()
            except queue.Empty: break
            if error:
                if not quiet: self.say(error,True)
                if cb and self.select_window and self.select_window.winfo_exists():
                    if getattr(self,"discover_button",None):
                        try:self.discover_button.configure(state="normal")
                        except tk.TclError:pass
            elif cb: cb(value)
        self.render()
        self.root.after(220,self.poll)

    def render(self):
        s = self.remote.status()
        ready=s["phase"]=="ready"
        phase=dict(ready="Connected",setup="Not paired",connecting="Connecting",pairing="Approve on TV",offline="Reconnecting",standby="Standby",error="Check connection").get(s["phase"],s["phase"])
        label=("Demo · " if self.demo else "")+phase
        self.device.configure(text="LG webOS TV"+("  ·  "+s["ip"] if s["ip"] else ""))
        self.status_label.configure(text=label+(("  ·  "+s["current"]) if ready and s.get("current") else "")+"\n"+s["message"],fg=MINT if ready else MUTED)
        self.volume.configure(text="VOL\n"+("MUTED" if s.get("muted") else str(s["volume"]) if s.get("volume") is not None else "—"))
        self.power_btn.configure(text="Power off" if ready else "Wake TV",state="disabled" if s["phase"] in ("connecting","pairing","setup") else "normal")
        self.mute.configure(text="Unmute" if s.get("muted") else "Mute")
        key=(s["phase"], tuple((i["id"],i["title"]) for i in s["inputs"]),tuple((i["id"],i["title"]) for i in s["apps"]))
        if key!=self.cached_inventory:
            self.cached_inventory=key
            for child in self.input_box.winfo_children(): child.destroy()
            self.actions=[b for b in self.actions if b.winfo_exists()]
            for n,item in enumerate(s["inputs"]):
                self.input_box.grid_columnconfigure(n%2,weight=1)
                self.button(self.input_box,item["title"][:22],lambda ident=item["id"]:self.send("input",ident)).grid(row=n//2,column=n%2,sticky="ew",padx=2,pady=2)
                if n>=7: break
            if not s["inputs"]:self.label(self.input_box,"Connect your TV first.",10,MUTED).grid(row=0,column=0,sticky="w")
            self.apps_list.delete(0,"end")
            for item in s["apps"]:self.apps_list.insert("end",item["title"])
        for b in self.actions:
            desired="normal" if ready else "disabled"
            if b["state"] != desired: b.configure(state=desired)
        self.state=s

    def launch_app(self):
        sel=self.apps_list.curselection()
        if sel and sel[0]<len(self.state.get("apps",[])):
            self.send("app",self.state["apps"][sel[0]]["id"])

    def type_text(self):
        value=self.text.get()
        if not value: return
        if len(value)>256:
            self.say("Enter up to 256 characters.",True);return
        if self.send("text",value):
            self.text.delete(0,"end")
            self.say("Text queued for the TV.")

    def power(self):
        if self.state.get("phase")=="ready":
            if messagebox.askyesno("Power off TV?","Make sure you have a working wake setup or the television's power button.",parent=self.root):
                self.send("off",confirm=True)
        else:
            self.enqueue(self.remote.wake,lambda _:self.say("Wake packet sent. Waiting for the TV."))

    def toggle_pad(self):
        self.pointer_active=not self.pointer_active
        if self.pointer_active:
            self.navframe.grid_remove();self.pad.grid(row=0,column=1,sticky="nsew")
            self.mode_btn.configure(text="Switch to buttons")
        else:
            self.pad.grid_remove();self.navframe.grid()
            self.mode_btn.configure(text="Switch to trackpad")

    def paint_pad(self,event):
        w,h=event.width,event.height;self.pad.delete("all")
        for x in range(12,w,16):
            for y in range(12,h,16):self.pad.create_oval(x,y,x+1,y+1,outline=HOVER)
        self.pad.create_text(w/2,h/2-8,text="TRACKPAD",fill=MINT,font=(FONT,11,"bold"))
        self.pad.create_text(w/2,h/2+15,text="Drag to move • tap to click",fill=INK,font=(FONT,8))

    def pad_press(self,e):
        self.pointer_origin=self.pointer_previous=(e.x,e.y);self.pointer_distance=0
    def pad_move(self,e):
        if not self.pointer_previous:return
        dx,dy=e.x-self.pointer_previous[0],e.y-self.pointer_previous[1]
        self.pointer_distance+=abs(dx)+abs(dy)
        if self.pointer_distance>=3 and (dx or dy):
            if self.send("move",[max(-150,min(150,dx*2)),max(-150,min(150,dy*2))]):
                self.pointer_previous=(e.x,e.y)
    def pad_release(self,e):
        if self.pointer_origin is not None and self.pointer_distance<5:self.send("click")
        self.pointer_origin=self.pointer_previous=None
    def keyboard(self,e):
        if self.select_window is not None and self.select_window.winfo_exists():return
        if isinstance(e.widget,(tk.Entry,ttk.Entry,tk.Listbox,tk.Text,ttk.Combobox)):return
        mapping={"Up":"UP","Down":"DOWN","Left":"LEFT","Right":"RIGHT","Return":"ENTER","Escape":"BACK",
            "h":"HOME","m":"mute","plus":"volUp","equal":"volUp","minus":"volDown","KP_Add":"volUp","KP_Subtract":"volDown"}
        a=mapping.get(e.keysym,mapping.get(e.keysym.lower()))
        if a:self.send(a);return "break"

    def connection(self):
        if self.select_window and self.select_window.winfo_exists():
            self.select_window.lift();return
        s=self.remote.status()
        w=self.select_window=tk.Toplevel(self.root,bg=BG)
        w.title("HowieTV • TV connection");w.resizable(False,False)
        w.transient(self.root);w.grab_set()
        frame=tk.Frame(w,bg=CARD,padx=22,pady=20);frame.pack(fill="both",expand=True,padx=12,pady=12)
        self.label(frame,"Connect your LG",18,weight="bold").pack(anchor="w")
        self.label(frame,"Turn on your TV first and approve the on-screen prompt.",10,MUTED,wraplength=410,justify="left").pack(anchor="w",pady=(5,12))
        ip=tk.StringVar(value=s.get("ip", ""));mode=tk.StringVar(value=s["mode"]);mac=tk.StringVar(value=s["mac"]);fresh=tk.BooleanVar(value=False)
        def entry(label,var):
            self.label(frame,label,10,weight="bold").pack(anchor="w",pady=(9,4))
            field=tk.Entry(frame,textvariable=var,bg=KEY,fg=INK,insertbackground=MINT,relief="flat",font=(FONT,12),width=40)
            field.pack(fill="x",ipady=8);return field
        ip_entry=entry("TV IPv4 address",ip)
        result=self.label(frame,"",9,MINT,wraplength=400,justify="left");result.pack(anchor="w")
        def found(ips):
            if not w.winfo_exists():return
            self.discover_button.configure(state="normal")
            if not ips:result.configure(text="No LG found. Enter the address manually.",fg=RED);return
            if len(ips)==1:ip.set(ips[0]);result.configure(text="Found "+ips[0],fg=MINT);return
            result.configure(text="Found: "+", ".join(ips),fg=MINT)
            choices=tk.Toplevel(w,bg=CARD);choices.title("Choose TV");choices.transient(w)
            choices.grab_set()
            def close_choices():
                choices.destroy()
                if w.winfo_exists(): w.grab_set()
            choices.protocol("WM_DELETE_WINDOW", close_choices)
            for address in ips:
                self.button(choices,address,lambda address=address:(ip.set(address),close_choices()),control=False).pack(fill="x",padx=10,pady=3)
        def find():
            self.discover_button.configure(state="disabled");result.configure(text="Looking for LG TVs…",fg=MUTED)
            if not self.enqueue(lambda:[DEMO_IP] if self.demo else discover(),found):
                self.discover_button.configure(state="normal")
        self.discover_button=self.button(frame,"Find TVs on Wi-Fi",find,control=False)
        self.discover_button.pack(fill="x",pady=(4,2))
        self.label(frame,"Connection protocol",10,weight="bold").pack(anchor="w",pady=(9,4))
        ttk.Combobox(frame,textvariable=mode,values=["secure","legacy"],state="readonly").pack(fill="x")
        self.label(frame,"Secure 3001 recommended. Legacy 3000 is unencrypted.",9,MUTED).pack(anchor="w")
        entry("TV MAC address for network wake (optional)",mac)
        tk.Checkbutton(frame,text="Pair again / trust this TV anew",variable=fresh,bg=CARD,fg=INK,selectcolor=KEY,activebackground=CARD,activeforeground=INK,font=(FONT,10)).pack(anchor="w",pady=9)
        error=self.label(frame,"",10,RED,wraplength=405,justify="left");error.pack(anchor="w")
        def connect_now():
            if mode.get()=="legacy" and not messagebox.askyesno("Unencrypted connection","Legacy mode sends the pairing key without encryption. Continue only on your trusted home network?",parent=w):return
            try:
                self.remote.begin(dict(ip=ip.get().strip(),mode=mode.get(),mac=mac.get(),fresh=fresh.get()))
                w.destroy();self.say("Connecting. Approve HowieTV on the television.")
            except Problem as e:error.configure(text=str(e))
            except Exception:error.configure(text="Unable to start a connection. Try again.")
        self.button(frame,"Connect to TV",connect_now,accent=True,control=False).pack(fill="x",pady=(5,0))
        ip_entry.focus_set()
        w.update_idletasks()
        w.geometry("+%d+%d"%(self.root.winfo_rootx()+55,self.root.winfo_rooty()+55))

    def close(self):
        self.closed.set();self.stop_repeat()
        self.remote.close();self.root.destroy()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo",action="store_true",help="Offline simulation; never communicates with TV")
    args=parser.parse_args()
    root=tk.Tk()
    try:
        App(root,args.demo)
    except Exception:
        # The Windows pythonw launcher has no console. Show a visible
        # startup message rather than failing silently.
        messagebox.showerror("HowieTV could not start","Check your Python/Tcl-Tk installation and local HowieTV settings.",parent=root)
        root.destroy()
        raise
    root.mainloop()

if __name__=="__main__":
    main()
