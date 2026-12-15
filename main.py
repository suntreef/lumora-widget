#!/usr/bin/env python3
"""Lumora 实时播放状态 - Windows 桌面悬浮窗 + 系统托盘"""
import json
import os
import threading
import tkinter as tk
from tkinter import messagebox

import requests

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

APP_NAME = "LumoraWidget"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
POLL_SECONDS = 5


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def fetch_sessions(server, api_key):
    """轮询 Emby Sessions 接口，兼容 /emby/Sessions 与 /Sessions。"""
    server = server.rstrip("/")
    last_err = None
    for path in ("/emby/Sessions", "/Sessions"):
        try:
            r = requests.get(
                server + path,
                params={"api_key": api_key},
                headers={"X-Emby-Token": api_key},
                timeout=8,
            )
            if r.status_code == 200:
                return r.json()
            last_err = f"HTTP {r.status_code}"
        except Exception as e:
            last_err = str(e)
    raise RuntimeError(last_err or "连接失败")


def fmt_time(ticks):
    if not ticks:
        return "0:00"
    sec = int(ticks // 10_000_000)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_playing(sessions):
    """只保留正在播放的会话，整理成展示行。"""
    rows = []
    for s in sessions or []:
        item = s.get("NowPlayingItem")
        if not item:
            continue
        state = s.get("PlayState") or {}
        name = item.get("Name") or "未知"
        series = item.get("SeriesName")
        season = item.get("ParentIndexNumber")
        ep = item.get("IndexNumber")
        if series:
            title = series
            if season is not None and ep is not None:
                title += f" S{int(season):02d}E{int(ep):02d}"
            title += f" · {name}"
        else:
            title = name
        runtime = item.get("RunTimeTicks") or 0
        pos = state.get("PositionTicks") or 0
        pct = (pos / runtime * 100) if runtime else 0
        marks = []
        if state.get("IsPaused"):
            marks.append("已暂停")
        method = state.get("PlayMethod") or ""
        if s.get("TranscodingInfo") or method == "Transcode":
            marks.append("转码中")
        rows.append({
            "user": s.get("UserName") or "?",
            "device": s.get("DeviceName") or s.get("Client") or "",
            "title": title,
            "pct": min(pct, 100),
            "pos": fmt_time(pos),
            "total": fmt_time(runtime),
            "marks": " ".join(marks),
        })
    return rows


class SettingsDialog(tk.Toplevel):
    def __init__(self, master, cfg, on_save):
        super().__init__(master)
        self.title("Lumora 设置")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.on_save = on_save
        tk.Label(self, text="服务器地址（如 http://192.168.1.10:18096）").grid(
            row=0, column=0, padx=12, pady=(12, 2), sticky="w")
        self.server = tk.Entry(self, width=44)
        self.server.insert(0, cfg.get("server", ""))
        self.server.grid(row=1, column=0, padx=12, pady=2)
        tk.Label(self, text="API 密钥（管理控制台 → 系统 → API 密钥）").grid(
            row=2, column=0, padx=12, pady=(10, 2), sticky="w")
        self.key = tk.Entry(self, width=44, show="*")
        self.key.insert(0, cfg.get("api_key", ""))
        self.key.grid(row=3, column=0, padx=12, pady=2)
        tk.Button(self, text="保存", width=14, command=self._save).grid(
            row=4, column=0, padx=12, pady=14)
        self.grab_set()
        self.focus_force()

    def _save(self):
        server = self.server.get().strip()
        key = self.key.get().strip()
        if not server or not key:
            messagebox.showwarning("Lumora", "服务器地址和 API 密钥都要填", parent=self)
            return
        if not server.startswith(("http://", "https://")):
            server = "http://" + server
        cfg = {"server": server, "api_key": key}
        save_config(cfg)
        self.on_save(cfg)
        self.destroy()


class Widget:
    BG = "#1e1e24"
    FG = "#f0f0f0"
    SUB = "#9a9aa5"
    ACCENT = "#f9d94c"

    def __init__(self):
        self.cfg = load_config()
        self.root = tk.Tk()
        self.root.title("Lumora")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", 0.92)
        except tk.TclError:
            pass
        self.root.configure(bg=self.BG)
        self.frame = tk.Frame(self.root, bg=self.BG, padx=12, pady=8)
        self.frame.pack(fill="both", expand=True)
        self._drag = (0, 0)
        for w in (self.root, self.frame):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<Button-3>", self._context_menu)
        self.tray = None
        self.visible = True
        self._place_default()
        self._render_message("加载中…")
        if not self.cfg.get("server") or not self.cfg.get("api_key"):
            self.root.after(300, self.open_settings)
        self._start_tray()
        self._poll()

    def _place_default(self):
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"+{sw - 380}+40")

    def _start_drag(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _on_drag(self, e):
        x = e.x_root - self._drag[0]
        y = e.y_root - self._drag[1]
        self.root.geometry(f"+{x}+{y}")

    def _context_menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="设置", command=self.open_settings)
        m.add_command(label="隐藏", command=self.hide)
        m.add_separator()
        m.add_command(label="退出", command=self.quit)
        m.tk_popup(e.x_root, e.y_root)

    # ---------- 渲染 ----------
    def _clear(self):
        for w in self.frame.winfo_children():
            w.destroy()

    def _bind_drag(self, widget):
        widget.bind("<ButtonPress-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._on_drag)
        widget.bind("<Button-3>", self._context_menu)

    def _render_message(self, text):
        self._clear()
        lbl = tk.Label(self.frame, text=f"🎬 Lumora · {text}", bg=self.BG,
                       fg=self.SUB, font=("Microsoft YaHei UI", 10))
        lbl.pack(anchor="w")
        self._bind_drag(lbl)
        self.root.update_idletasks()

    def _render_rows(self, rows):
        self._clear()
        head = tk.Label(self.frame, text=f"🎬 Lumora · {len(rows)} 人在看",
                        bg=self.BG, fg=self.ACCENT,
                        font=("Microsoft YaHei UI", 10, "bold"))
        head.pack(anchor="w", pady=(0, 4))
        self._bind_drag(head)
        for r in rows:
            line1 = tk.Label(
                self.frame,
                text=f"{r['user']} · {r['title']}" + (f"  [{r['marks']}]" if r["marks"] else ""),
                bg=self.BG, fg=self.FG, font=("Microsoft YaHei UI", 10),
                wraplength=340, justify="left")
            line1.pack(anchor="w")
            self._bind_drag(line1)
            bar_bg = tk.Canvas(self.frame, width=340, height=5, bg="#3a3a44",
                               highlightthickness=0)
            bar_bg.create_rectangle(0, 0, 340 * r["pct"] / 100, 5,
                                    fill=self.ACCENT, outline="")
            bar_bg.pack(anchor="w", pady=(2, 1))
            self._bind_drag(bar_bg)
            line2 = tk.Label(
                self.frame,
                text=f"{r['pos']} / {r['total']} · {r['pct']:.0f}%"
                     + (f" · {r['device']}" if r["device"] else ""),
                bg=self.BG, fg=self.SUB, font=("Microsoft YaHei UI", 8))
            line2.pack(anchor="w", pady=(0, 6))
            self._bind_drag(line2)
        self.root.update_idletasks()

    # ---------- 轮询 ----------
    def _poll(self):
        def work():
            cfg = self.cfg
            if not cfg.get("server") or not cfg.get("api_key"):
                self.root.after(0, lambda: self._render_message("未设置服务器"))
                return
            try:
                sessions = fetch_sessions(cfg["server"], cfg["api_key"])
                rows = parse_playing(sessions)
                if rows:
                    self.root.after(0, lambda: self._render_rows(rows))
                else:
                    self.root.after(0, lambda: self._render_message("无人播放"))
                self._update_tray_tip(len(rows))
            except Exception:
                self.root.after(0, lambda: self._render_message("连接失败，重试中"))
                self._update_tray_tip(None)
        threading.Thread(target=work, daemon=True).start()
        self.root.after(POLL_SECONDS * 1000, self._poll)

    # ---------- 托盘 ----------
    def _tray_image(self):
        img = Image.new("RGB", (64, 64), (30, 30, 36))
        d = ImageDraw.Draw(img)
        d.ellipse((6, 6, 58, 58), fill=(249, 217, 76))
        d.polygon([(26, 20), (26, 44), (46, 32)], fill=(30, 30, 36))
        return img

    def _start_tray(self):
        if not HAS_TRAY:
            return
        menu = pystray.Menu(
            pystray.MenuItem("显示/隐藏", lambda: self.root.after(0, self.toggle),
                             default=True),
            pystray.MenuItem("设置", lambda: self.root.after(0, self.open_settings)),
            pystray.MenuItem("退出", lambda: self.root.after(0, self.quit)),
        )
        self.tray = pystray.Icon(APP_NAME, self._tray_image(), "Lumora", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _update_tray_tip(self, count):
        if self.tray:
            self.tray.title = ("Lumora · 连接失败" if count is None
                               else f"Lumora · {count} 人在看")

    def toggle(self):
        self.hide() if self.visible else self.show()

    def show(self):
        self.visible = True
        self.root.deiconify()
        self.root.attributes("-topmost", True)

    def hide(self):
        self.visible = False
        self.root.withdraw()

    def open_settings(self):
        self.show()
        SettingsDialog(self.root, self.cfg, self._on_settings_saved)

    def _on_settings_saved(self, cfg):
        self.cfg = cfg
        self._render_message("连接中…")

    def quit(self):
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Widget().run()
