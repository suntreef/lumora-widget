#!/usr/bin/env python3
"""Lumora 实时播放状态 - Windows 桌面悬浮窗 + 系统托盘

v1.1.0：圆角悬浮窗、贴边隐藏、设置界面美化、GitHub Releases 在线更新。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox

import requests

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

VERSION = "1.1.0"
GITHUB_REPO = "suntreef/lumora-widget"
APP_NAME = "LumoraWidget"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
POLL_SECONDS = 5
UPDATE_CHECK_SECONDS = 6 * 3600

# 圆角抠图用的透明色（选一个界面里不会出现的颜色）
TRANS = "#ff00fe"
BG = "#1e1e24"
FG = "#f0f0f0"
SUB = "#9a9aa5"
ACCENT = "#f9d94c"
FIELD_BG = "#2a2a33"
BORDER = "#3a3a44"
FONT = "Microsoft YaHei UI"

EDGE_SNAP = 24      # 距屏幕边缘多少 px 内吸附
EDGE_STRIP = 6      # 收起后露出的边条宽度
EDGE_HIDE_DELAY = 1.0   # 鼠标移开后多少秒收回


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


def parse_version(text):
    """'v1.2.3' / '1.2.3' -> (1, 2, 3)，解析不了返回空元组。"""
    text = (text or "").strip().lstrip("vV").split("-")[0].split("+")[0]
    parts = []
    for p in text.split("."):
        if not p.isdigit():
            return ()
        parts.append(int(p))
    return tuple(parts)


def rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    """在 Canvas 上画圆角矩形（多边形 + smooth）。"""
    points = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kw)


class RoundedWindow:
    """无边框圆角窗口：透明色抠角 + Canvas 圆角背景 + 内嵌 frame 放控件。"""

    RADIUS = 14
    PAD_X = 14
    PAD_Y = 10

    def __init__(self, win):
        self.win = win
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=TRANS)
        try:
            win.attributes("-transparentcolor", TRANS)
        except tk.TclError:
            pass  # 非 Windows 时退化为方角，不影响功能
        try:
            win.attributes("-alpha", 0.96)
        except tk.TclError:
            pass
        self.canvas = tk.Canvas(win, bg=TRANS, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.frame = tk.Frame(win, bg=BG)
        self.frame.place(x=self.PAD_X, y=self.PAD_Y)
        self._bg_id = None

    def fit(self, keep_pos=True):
        """按 frame 内容尺寸调整窗口大小并重画圆角背景。返回 (w, h)。"""
        self.win.update_idletasks()
        w = self.frame.winfo_reqwidth() + self.PAD_X * 2
        h = self.frame.winfo_reqheight() + self.PAD_Y * 2
        x, y = self.win.winfo_x(), self.win.winfo_y()
        if keep_pos:
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self.win.geometry(f"{w}x{h}")
        self.canvas.configure(width=w, height=h)
        if self._bg_id is not None:
            self.canvas.delete(self._bg_id)
        self._bg_id = rounded_rect(
            self.canvas, 0, 0, w, h, self.RADIUS,
            fill=BG, outline=BORDER, width=1)
        self.canvas.tag_lower(self._bg_id)
        return w, h


def styled_entry(parent, value="", show=None, width=42):
    e = tk.Entry(parent, width=width, show=show or "", bg=FIELD_BG, fg=FG,
                 insertbackground=FG, relief="flat", font=(FONT, 10),
                 highlightthickness=1, highlightbackground=BORDER,
                 highlightcolor=ACCENT)
    e.insert(0, value)
    return e


def styled_button(parent, text, command, primary=False):
    return tk.Button(
        parent, text=text, command=command, relief="flat", bd=0,
        font=(FONT, 10, "bold" if primary else "normal"),
        bg=ACCENT if primary else FIELD_BG,
        fg="#1e1e24" if primary else FG,
        activebackground="#ffe27a" if primary else "#34343f",
        activeforeground="#1e1e24" if primary else FG,
        padx=18, pady=6, cursor="hand2")


class SettingsDialog(tk.Toplevel):
    def __init__(self, master, cfg, on_save):
        super().__init__(master)
        self.title("Lumora 设置")
        self.resizable(False, False)
        self.on_save = on_save
        self.cfg = dict(cfg)
        self.ui = RoundedWindow(self)
        f = self.ui.frame
        f.configure(padx=6, pady=4)

        title = tk.Label(f, text="🎬 Lumora 设置", bg=BG, fg=ACCENT,
                         font=(FONT, 13, "bold"))
        title.grid(row=0, column=0, sticky="w", pady=(2, 10))
        close = tk.Label(f, text="✕", bg=BG, fg=SUB, font=(FONT, 11),
                         cursor="hand2")
        close.grid(row=0, column=1, sticky="e", pady=(2, 10))
        close.bind("<Button-1>", lambda e: self.destroy())
        # 标题栏可拖动
        for w in (title, f):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)

        def label(row, text):
            tk.Label(f, text=text, bg=BG, fg=SUB, font=(FONT, 9)).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(8, 3))

        label(1, "服务器地址（如 http://192.168.1.10:18096）")
        self.server = styled_entry(f, cfg.get("server", ""))
        self.server.grid(row=2, column=0, columnspan=2, sticky="ew", ipady=5)

        label(3, "API 密钥（管理控制台 → 系统 → API 密钥）")
        self.key = styled_entry(f, cfg.get("api_key", ""), show="•")
        self.key.grid(row=4, column=0, columnspan=2, sticky="ew", ipady=5)

        label(5, "GitHub Token（可选，在线更新用，私有仓库需要）")
        self.token = styled_entry(f, cfg.get("github_token", ""), show="•")
        self.token.grid(row=6, column=0, columnspan=2, sticky="ew", ipady=5)

        self.edge_var = tk.BooleanVar(value=cfg.get("edge_hide", True))
        tk.Checkbutton(
            f, text="贴边隐藏（拖到屏幕边缘自动收起，悬停滑出）",
            variable=self.edge_var, bg=BG, fg=FG, selectcolor=FIELD_BG,
            activebackground=BG, activeforeground=FG, font=(FONT, 10),
            highlightthickness=0, bd=0, cursor="hand2").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(12, 2))

        self.status = tk.Label(f, text="", bg=BG, fg=SUB, font=(FONT, 9),
                               wraplength=360, justify="left")
        self.status.grid(row=8, column=0, columnspan=2, sticky="w",
                         pady=(6, 2))

        btns = tk.Frame(f, bg=BG)
        btns.grid(row=9, column=0, columnspan=2, sticky="e", pady=(8, 4))
        styled_button(btns, "测试连接", self._test).pack(side="left", padx=(0, 8))
        styled_button(btns, "保存", self._save, primary=True).pack(side="left")

        self.ui.fit(keep_pos=False)
        # 居中到主屏
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"+{(sw - self.winfo_width()) // 2}"
                      f"+{(sh - self.winfo_height()) // 2}")
        self.grab_set()
        self.focus_force()
        self.server.focus_set()

    def _drag_start(self, e):
        self._drag = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag_move(self, e):
        self.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _values(self):
        server = self.server.get().strip()
        if server and not server.startswith(("http://", "https://")):
            server = "http://" + server
        return server, self.key.get().strip(), self.token.get().strip()

    def _set_status(self, text, color=SUB):
        self.status.configure(text=text, fg=color)
        self.ui.fit()

    def _test(self):
        server, key, _ = self._values()
        if not server or not key:
            self._set_status("先填服务器地址和 API 密钥", "#ff8a80")
            return
        self._set_status("连接中…")

        def work():
            try:
                sessions = fetch_sessions(server, key)
                rows = parse_playing(sessions)
                msg = f"✓ 连接成功，当前 {len(rows)} 人在看"
                self.after(0, lambda: self._set_status(msg, "#8be08b"))
            except Exception as e:
                msg = f"✗ 连接失败：{e}"
                self.after(0, lambda: self._set_status(msg, "#ff8a80"))

        threading.Thread(target=work, daemon=True).start()

    def _save(self):
        server, key, token = self._values()
        if not server or not key:
            self._set_status("服务器地址和 API 密钥都要填", "#ff8a80")
            return
        cfg = dict(self.cfg)
        cfg.update(server=server, api_key=key, github_token=token,
                   edge_hide=bool(self.edge_var.get()))
        save_config(cfg)
        self.on_save(cfg)
        self.destroy()


class Widget:
    def __init__(self):
        self.cfg = load_config()
        self.root = tk.Tk()
        self.root.title("Lumora")
        self.ui = RoundedWindow(self.root)
        self.frame = self.ui.frame
        self._drag = (0, 0)
        self._dragging = False
        self.tray = None
        self.visible = True
        # 贴边隐藏状态
        self.docked = None          # None / 'left' / 'right' / 'top'
        self.expanded = True
        self._outside_since = None
        self._anim_token = 0
        self.win_w, self.win_h = 360, 60
        self._bind_drag(self.root)
        self._bind_drag(self.ui.canvas)
        self._bind_drag(self.frame)
        self._place_default()
        self._render_message("加载中…")
        if not self.cfg.get("server") or not self.cfg.get("api_key"):
            self.root.after(300, self.open_settings)
        self._start_tray()
        self._poll()
        self.root.after(200, self._edge_watch)
        # 在线更新：启动 5 秒后查一次，之后每 6 小时
        self.root.after(5000, lambda: self.check_update(manual=False))
        self.root.after(UPDATE_CHECK_SECONDS * 1000, self._update_loop)

    # ---------- 位置 / 拖动 / 贴边隐藏 ----------
    def _place_default(self):
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"+{sw - 400}+40")

    def _bind_drag(self, widget):
        widget.bind("<ButtonPress-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._on_drag)
        widget.bind("<ButtonRelease-1>", self._end_drag)
        widget.bind("<Button-3>", self._context_menu)

    def _start_drag(self, e):
        self._dragging = True
        self._anim_token += 1  # 取消进行中的滑入/滑出动画
        self._drag = (e.x_root - self.root.winfo_x(),
                      e.y_root - self.root.winfo_y())

    def _on_drag(self, e):
        x = e.x_root - self._drag[0]
        y = e.y_root - self._drag[1]
        self.root.geometry(f"+{x}+{y}")

    def _end_drag(self, e):
        self._dragging = False
        if not self.cfg.get("edge_hide", True):
            self.docked = None
            return
        x, y = self.root.winfo_x(), self.root.winfo_y()
        sw = self.root.winfo_screenwidth()
        w = self.win_w
        if x <= EDGE_SNAP:
            self.docked = "left"
            self.root.geometry(f"+0+{max(y, 0)}")
        elif x + w >= sw - EDGE_SNAP:
            self.docked = "right"
            self.root.geometry(f"+{sw - w}+{max(y, 0)}")
        elif y <= EDGE_SNAP:
            self.docked = "top"
            self.root.geometry(f"+{x}+0")
        else:
            self.docked = None
            self.expanded = True
            return
        self.expanded = True
        self._outside_since = time.time()  # 松手后按移开计时收起

    def _dock_positions(self):
        """返回 (展开位置, 收起位置)，按当前尺寸与贴边方向计算。"""
        x, y = self.root.winfo_x(), self.root.winfo_y()
        sw = self.root.winfo_screenwidth()
        w, h = self.win_w, self.win_h
        if self.docked == "left":
            return (0, y), (-(w - EDGE_STRIP), y)
        if self.docked == "right":
            return (sw - w, y), (sw - EDGE_STRIP, y)
        if self.docked == "top":
            return (x, 0), (x, -(h - EDGE_STRIP))
        return (x, y), (x, y)

    def _animate_to(self, tx, ty):
        self._anim_token += 1
        token = self._anim_token
        sx, sy = self.root.winfo_x(), self.root.winfo_y()
        steps = 12

        def step(i):
            if token != self._anim_token:
                return
            t = i / steps
            ease = 1 - (1 - t) ** 3
            x = round(sx + (tx - sx) * ease)
            y = round(sy + (ty - sy) * ease)
            self.root.geometry(f"+{x}+{y}")
            if i < steps:
                self.root.after(15, lambda: step(i + 1))

        step(1)

    def _edge_watch(self):
        """轮询鼠标位置：贴边时悬停滑出、移开 1 秒收回。"""
        try:
            if (self.docked and self.visible and not self._dragging
                    and self.cfg.get("edge_hide", True)):
                px = self.root.winfo_pointerx()
                py = self.root.winfo_pointery()
                x, y = self.root.winfo_x(), self.root.winfo_y()
                inside = (x <= px < x + self.win_w
                          and y <= py < y + self.win_h)
                if inside:
                    self._outside_since = None
                    if not self.expanded:
                        self.expanded = True
                        self._animate_to(*self._dock_positions()[0])
                else:
                    if self.expanded:
                        if self._outside_since is None:
                            self._outside_since = time.time()
                        elif time.time() - self._outside_since >= EDGE_HIDE_DELAY:
                            self.expanded = False
                            self._outside_since = None
                            self._animate_to(*self._dock_positions()[1])
        except tk.TclError:
            pass
        self.root.after(200, self._edge_watch)

    def _context_menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="设置", command=self.open_settings)
        m.add_command(label="检查更新", command=lambda: self.check_update(manual=True))
        m.add_command(label="隐藏", command=self.hide)
        m.add_separator()
        m.add_command(label="退出", command=self.quit)
        m.tk_popup(e.x_root, e.y_root)

    # ---------- 渲染 ----------
    def _clear(self):
        for w in self.frame.winfo_children():
            w.destroy()

    def _fit(self):
        """内容变化后调整窗口尺寸；贴边收起/展开时保持贴边位置。"""
        old_w, old_h = self.win_w, self.win_h
        self.win_w, self.win_h = self.ui.fit()
        if (self.docked and not self._dragging
                and (self.win_w, self.win_h) != (old_w, old_h)):
            pos = self._dock_positions()[0 if self.expanded else 1]
            self.root.geometry(f"+{pos[0]}+{pos[1]}")

    def _render_message(self, text):
        self._clear()
        lbl = tk.Label(self.frame, text=f"🎬 Lumora · {text}", bg=BG,
                       fg=SUB, font=(FONT, 10))
        lbl.pack(anchor="w")
        self._bind_drag(lbl)
        self._fit()

    def _render_rows(self, rows):
        self._clear()
        head = tk.Label(self.frame, text=f"🎬 Lumora · {len(rows)} 人在看",
                        bg=BG, fg=ACCENT, font=(FONT, 10, "bold"))
        head.pack(anchor="w", pady=(0, 4))
        self._bind_drag(head)
        for r in rows:
            line1 = tk.Label(
                self.frame,
                text=f"{r['user']} · {r['title']}"
                     + (f"  [{r['marks']}]" if r["marks"] else ""),
                bg=BG, fg=FG, font=(FONT, 10),
                wraplength=340, justify="left")
            line1.pack(anchor="w")
            self._bind_drag(line1)
            bar = tk.Canvas(self.frame, width=340, height=5, bg=BORDER,
                            highlightthickness=0)
            bar.create_rectangle(0, 0, 340 * r["pct"] / 100, 5,
                                 fill=ACCENT, outline="")
            bar.pack(anchor="w", pady=(2, 1))
            self._bind_drag(bar)
            line2 = tk.Label(
                self.frame,
                text=f"{r['pos']} / {r['total']} · {r['pct']:.0f}%"
                     + (f" · {r['device']}" if r["device"] else ""),
                bg=BG, fg=SUB, font=(FONT, 8))
            line2.pack(anchor="w", pady=(0, 6))
            self._bind_drag(line2)
        self._fit()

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

    # ---------- 在线更新 ----------
    def _update_loop(self):
        self.check_update(manual=False)
        self.root.after(UPDATE_CHECK_SECONDS * 1000, self._update_loop)

    def check_update(self, manual=False):
        token = (self.cfg.get("github_token") or "").strip()
        if not token:
            # 私有仓库无 token 查不到 Release，自动检查静默跳过
            if manual:
                messagebox.showinfo(
                    "Lumora 更新",
                    "仓库是私有的，在线更新需要在「设置」里填 GitHub Token"
                    "（只需 repo 只读权限）。", parent=self.root)
            return
        threading.Thread(target=self._check_update_work,
                         args=(token, manual), daemon=True).start()

    def _check_update_work(self, token, manual):
        headers = {"Authorization": f"Bearer {token}",
                   "Accept": "application/vnd.github+json"}
        try:
            r = requests.get(
                f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                headers=headers, timeout=15)
            if r.status_code == 404:
                raise RuntimeError("还没有发布 Release（或 Token 无权访问仓库）")
            r.raise_for_status()
            rel = r.json()
        except Exception as e:
            if manual:
                self.root.after(0, lambda: messagebox.showwarning(
                    "Lumora 更新", f"检查更新失败：{e}", parent=self.root))
            return
        tag = rel.get("tag_name", "")
        if parse_version(tag) <= parse_version(VERSION):
            if manual:
                self.root.after(0, lambda: messagebox.showinfo(
                    "Lumora 更新", f"已是最新版（v{VERSION}）", parent=self.root))
            return
        asset = next((a for a in rel.get("assets", [])
                      if a.get("name") == "LumoraWidget.exe"), None)
        if not asset:
            if manual:
                self.root.after(0, lambda: messagebox.showwarning(
                    "Lumora 更新", f"发现 {tag}，但 Release 里没有 LumoraWidget.exe",
                    parent=self.root))
            return
        notes = (rel.get("body") or "").strip()
        msg = f"发现新版 {tag}（当前 v{VERSION}），现在更新吗？"
        if notes:
            msg += "\n\n" + notes[:300]
        self.root.after(0, lambda: self._confirm_update(tag, asset, token, msg))

    def _confirm_update(self, tag, asset, token, msg):
        if not getattr(sys, "frozen", False):
            messagebox.showinfo(
                "Lumora 更新",
                f"发现新版 {tag}。当前是源码运行模式，不能自替换，"
                "请用打包的 exe 运行后再更新。", parent=self.root)
            return
        if messagebox.askyesno("Lumora 更新", msg, parent=self.root):
            self._render_message(f"正在下载 {tag}…")
            threading.Thread(target=self._download_update,
                             args=(asset, token), daemon=True).start()

    def _download_update(self, asset, token):
        try:
            # 私有仓库资产必须走 API 地址 + octet-stream，不能用浏览器下载链接
            r = requests.get(
                asset["url"],
                headers={"Authorization": f"Bearer {token}",
                         "Accept": "application/octet-stream"},
                timeout=120, stream=True)
            r.raise_for_status()
            tmp = os.path.join(tempfile.gettempdir(), "LumoraWidget_new.exe")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(65536):
                    f.write(chunk)
            if os.path.getsize(tmp) < 1_000_000:
                raise RuntimeError("下载文件异常（太小），已取消更新")
        except Exception as e:
            self.root.after(0, lambda: messagebox.showwarning(
                "Lumora 更新", f"下载更新失败：{e}", parent=self.root))
            return
        self.root.after(0, lambda: self._apply_update(tmp))

    def _apply_update(self, new_exe):
        """写批处理：等本进程退出 → 替换 exe → 重启新版。"""
        target = sys.executable
        bat = os.path.join(tempfile.gettempdir(), "lumora_update.bat")
        script = (
            "@echo off\r\n"
            ":wait\r\n"
            f'tasklist /FI "PID eq {os.getpid()}" | find "{os.getpid()}" >nul '
            "&& (timeout /t 1 /nobreak >nul & goto wait)\r\n"
            f'copy /y "{new_exe}" "{target}" >nul\r\n'
            f'start "" "{target}"\r\n'
            'del "%~f0"\r\n'
        )
        with open(bat, "w", encoding="gbk", errors="ignore") as f:
            f.write(script)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(["cmd", "/c", bat], creationflags=flags,
                         close_fds=True)
        self.quit()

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
            pystray.MenuItem("检查更新",
                             lambda: self.root.after(
                                 0, lambda: self.check_update(manual=True))),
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
        if self.docked and not self.expanded:
            self.expanded = True
            self._animate_to(*self._dock_positions()[0])
        SettingsDialog(self.root, self.cfg, self._on_settings_saved)

    def _on_settings_saved(self, cfg):
        self.cfg = cfg
        if not cfg.get("edge_hide", True) and self.docked:
            # 关掉贴边隐藏时把收起的窗拉回来
            self.root.geometry(f"+{max(self.root.winfo_x(), 0)}"
                               f"+{max(self.root.winfo_y(), 0)}")
            self.docked = None
            self.expanded = True
        self._render_message("连接中…")

    def quit(self):
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Widget().run()
