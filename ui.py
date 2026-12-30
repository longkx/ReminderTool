# -*- coding: utf-8 -*-
"""tkinter 图形界面：卡片式布局，展示提醒列表、增删改对话框与到点弹窗。

框架照抄 jx3-horse-monitor 的 ui.py：App 是包装类（self.root = tk.Tk()），
后台线程把事件放进队列，主线程 _poll_queue 轮询处理；托盘动作同样走队列。
业务换成提醒：增删改、批量、稍后提醒、开机自启等。
"""
from __future__ import annotations

import calendar
import logging
import os
import queue
import sys
import tkinter as tk
import winreg
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import messagebox, ttk

from config import CONFIG_PATH, POPUP_POSITIONS, POPUP_STYLES, save_config
from design import C, Card, CheckBox, FlatButton, Pill, RoundedBadge, RoundedFrame, Theme
from holiday_cache import HolidayCache, HolidayInfo
from monitor import Monitor
from parser import (
    RTYPE_NAMES, WEEKDAY_LABELS,
    Reminder, fmt_plan, next_fire, normalize_time, parse_date, parse_time, validate,
)
from tray import TrayIcon, make_icon

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "MoBuddy提醒小工具"
FONT = ("Microsoft YaHei UI", 9)
SNOOZE_MINUTES = 5

POPUP_STYLE_LABELS = {
    "卡片式（信息完整）": "card",
    "简洁式（轻量紧凑）": "compact",
    "通知条（横向窄条）": "banner",
}
POPUP_STYLE_HINTS = {
    "card": "深色标题栏 + 完整提醒卡片，适合同时查看多条提醒。",
    "compact": "轻量白色卡片，突出标题和时间，占用空间更小。",
    "banner": "横向通知条，贴近屏幕边缘，操作按钮集中在右侧。",
}
POPUP_POSITION_LABELS = {
    "左上角": "top_left",
    "右上角": "top_right",
    "居中": "center",
    "左下角": "bottom_left",
    "底部居中": "bottom_center",
    "右下角": "bottom_right",
}
POPUP_STYLE_TO_LABEL = {value: key for key, value in POPUP_STYLE_LABELS.items()}
POPUP_POSITION_TO_LABEL = {value: key for key, value in POPUP_POSITION_LABELS.items()}
POPUP_STYLE_SHORT = {"card": "卡片式", "compact": "简洁式", "banner": "通知条"}
POPUP_TOPMOST_OPTIONS = {"保持置顶": True, "不置顶": False}
POPUP_TOPMOST_LABEL_BY_BOOL = {True: "保持置顶", False: "不置顶"}
POPUP_SOUND_OPTIONS = {"播放提示音": True, "不播放提示音": False}
POPUP_SOUND_LABEL_BY_BOOL = {True: "播放提示音", False: "不播放提示音"}
EDIT_POPUP_DEFAULT_LABEL = "跟随默认"
POPUP_MARGIN = 24
POPUP_BOTTOM_MARGIN = 96


def _normalize_popup_settings(source: dict | None) -> dict:
    """把配置/设置字典规范成完整的四项弹窗设置（非法值用默认值兜底）。"""
    src = source or {}
    style = src.get("popup_style", "card")
    if style not in POPUP_STYLES:
        style = "card"
    position = src.get("popup_position", "bottom_right")
    if position not in POPUP_POSITIONS:
        position = "bottom_right"
    topmost = src.get("popup_topmost", True)
    if not isinstance(topmost, bool):
        topmost = True
    sound = src.get("sound_enabled", True)
    if not isinstance(sound, bool):
        sound = True
    return {
        "popup_style": style,
        "popup_position": position,
        "popup_topmost": topmost,
        "sound_enabled": sound,
    }


def _reminder_popup_overrides(rem: Reminder | None) -> dict:
    """提取单条提醒的独立弹窗设置；空字符串/None 表示跟随默认。"""
    if rem is None:
        return {"popup_style": "", "popup_position": "",
                "popup_topmost": None, "sound_enabled": None}
    style = getattr(rem, "popup_style", "") or ""
    if style not in POPUP_STYLES:
        style = ""
    position = getattr(rem, "popup_position", "") or ""
    if position not in POPUP_POSITIONS:
        position = ""
    topmost = getattr(rem, "popup_topmost", None)
    if not isinstance(topmost, bool):
        topmost = None
    sound = getattr(rem, "sound_enabled", None)
    if not isinstance(sound, bool):
        sound = None
    return {
        "popup_style": style,
        "popup_position": position,
        "popup_topmost": topmost,
        "sound_enabled": sound,
    }


def _popup_summary(overrides: dict | None, defaults: dict) -> str:
    """生成单条提醒弹窗设置的摘要文案（有效值 + 是否自定义）。"""
    src = overrides or {}
    style_in = src.get("popup_style") in POPUP_STYLES
    pos_in = src.get("popup_position") in POPUP_POSITIONS
    top_in = isinstance(src.get("popup_topmost"), bool)
    snd_in = isinstance(src.get("sound_enabled"), bool)
    style = src.get("popup_style") if style_in else defaults["popup_style"]
    position = src.get("popup_position") if pos_in else defaults["popup_position"]
    topmost = src.get("popup_topmost") if top_in else defaults["popup_topmost"]
    sound = src.get("sound_enabled") if snd_in else defaults["sound_enabled"]
    kind = "自定义" if (style_in or pos_in or top_in or snd_in) else "跟随默认"
    style_short = POPUP_STYLE_SHORT.get(style, style)
    pos_label = POPUP_POSITION_TO_LABEL.get(position, position)
    top_label = "置顶" if topmost else "不置顶"
    snd_label = "提示音开" if sound else "提示音关"
    return f"{kind}：{style_short} · {pos_label} · {top_label} · {snd_label}"


def _apply_window_icon(root: tk.Tk) -> list:
    """把窗口/任务栏图标设为与托盘一致的图标，返回 PhotoImage 引用防止被回收。"""
    photos = []
    try:
        from PIL import ImageTk
        for size in (16, 24, 32, 48, 64, 128):
            photos.append(ImageTk.PhotoImage(make_icon(size), master=root))
        if photos:
            # default=True 同时作用于后续创建的所有 Toplevel 子窗口
            root.iconphoto(True, *photos)
    except Exception:
        log.debug("设置窗口图标失败", exc_info=True)
        return []
    return photos


class App:
    """主窗口，通过队列与后台调度线程安全交互。"""

    def __init__(self, config: dict, holidays: HolidayCache | None = None) -> None:
        self.config = config
        self.holidays = holidays or HolidayCache()
        self.queue: queue.Queue = queue.Queue()
        if config.get("notify_mode") not in ("popup", "off"):
            config["notify_mode"] = "popup"
        self.monitor = Monitor(config, self.queue)

        self.root = tk.Tk()
        self.root.title("提醒小工具")
        self._icon_photos = _apply_window_icon(self.root)
        self.root.minsize(960, 620)
        self.root.configure(bg=C.BG_APP)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(1100, sw - 60), min(720, sh - 120)
        x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2 - 20)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        try:
            self.root.call("tk", "scaling", 1.25)
        except Exception:
            pass

        self.theme = Theme()
        self._style = ttk.Style(self.root)
        try:
            self._style.theme_use("clam")
        except Exception:
            pass
        self._setup_style()

        self.records: list[Reminder] = []
        self._items: list[Reminder] = []
        self._selected_rid: str | None = None
        self._row_overlays: dict[str, dict] = {}
        self._tray_hinted = False
        self._tray_status = "提醒小工具"
        self._hiding = False
        self._quitting = False
        self.tray = TrayIcon(self.queue.put, title="提醒小工具")

        self._build_menu()
        self._build_widgets()
        self.refresh()
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.root.bind("<Unmap>", self._on_unmap)
        self.root.after(200, self._poll_queue)
        self.root.after(60000, self._tick_minute)
        self.monitor.start()
        self.tray.start()
        self._update_tray_title()

    # ---------- 样式 ----------

    def _setup_style(self) -> None:
        st = self._style
        st.configure(
            "Treeview", background=C.BG_CARD, fieldbackground=C.BG_CARD,
            foreground=C.TEXT, rowheight=46, borderwidth=0,
            font=(self.theme.family, 11),
        )
        st.configure(
            "Treeview.Heading", background=C.BG_CARD, foreground=C.TEXT_2,
            font=(self.theme.family, 11, "bold"), relief="flat",
            borderwidth=0, padding=(6, 9),
        )
        st.map("Treeview.Heading", background=[("active", C.BG_HOVER)])
        st.map("Treeview", background=[("selected", "#bfdbfe")],
               foreground=[("selected", C.TEXT)])
        st.configure("TCombobox", fieldbackground=C.BG_CARD, background=C.BG_CARD,
                     foreground=C.TEXT, padding=4)

    # ---------- 构造 ----------

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root, font=self.theme.body)
        m_file = tk.Menu(menubar, tearoff=0, font=self.theme.body)
        m_file.add_command(label="新建提醒…", accelerator="Ctrl+N", command=self.add_reminder)
        m_file.add_command(label="全选", accelerator="Ctrl+A",
                           command=lambda: self._select_all(True))
        m_file.add_command(label="取消全选", command=lambda: self._select_all(False))
        m_file.add_separator()
        m_file.add_command(label="最小化到状态栏", command=self.hide_to_tray)
        m_file.add_command(label="退出", command=self.quit_app)
        menubar.add_cascade(label="文件", menu=m_file)

        m_tool = tk.Menu(menubar, tearoff=0, font=self.theme.body)
        self._autostart_var = tk.BooleanVar(value=self._autostart_status())
        m_tool.add_checkbutton(label="开机自动启动", variable=self._autostart_var,
                               command=self._toggle_autostart)
        m_tool.add_command(label="弹窗设置…", command=self.open_popup_settings)
        m_tool.add_separator()
        m_tool.add_command(label="打开数据文件所在目录", command=self._open_data_dir)
        menubar.add_cascade(label="工具", menu=m_tool)

        m_help = tk.Menu(menubar, tearoff=0, font=self.theme.body)
        m_help.add_command(label="使用说明", command=self._show_help)
        m_help.add_command(label="关于", command=self._show_about)
        menubar.add_cascade(label="帮助", menu=m_help)
        self.root.config(menu=menubar)
        self.root.bind_all("<Control-n>", lambda _e: self.add_reminder())
        self.root.bind_all("<Control-a>", lambda _e: self._select_all(True))

    def _build_widgets(self) -> None:
        self._build_header()
        self._build_toolbar()
        self._build_list()
        self._build_statusbar()

    def _build_header(self) -> None:
        head = RoundedFrame(self.root, radius=18, fill=C.BG_SIDEBAR,
                            border="#334155", surface=C.BG_APP)
        head.pack(side=tk.TOP, fill=tk.X, padx=16, pady=(16, 0))
        inner = tk.Frame(head, bg=C.BG_SIDEBAR)
        inner.pack(fill=tk.X, padx=20, pady=14)
        inner.columnconfigure(0, weight=1)
        inner.columnconfigure(1, weight=0)
        left = tk.Frame(inner, bg=C.BG_SIDEBAR)
        left.grid(row=0, column=0, sticky="w")
        tk.Label(left, text="⏰  提醒小工具", bg=C.BG_SIDEBAR, fg=C.TEXT_ON_DARK,
                 font=(self.theme.family, 17, "bold")).pack(anchor=tk.W)
        self.lbl_head_sub = tk.Label(
            left, text="让每个待办都准时到达 · 最小化后仍在后台准时提醒",
            bg=C.BG_SIDEBAR, fg="#cbd5e1", font=(self.theme.family, 11),
        )
        self.lbl_head_sub.pack(anchor=tk.W, pady=(3, 0))

        self.status_var = tk.StringVar(value="运行中")
        self.badge = RoundedBadge(
            inner, text="● 运行中", font=(FONT[0], 12, "bold"),
            fill="#334155", fg="#CBD5E1", padx=16, pady=7,
            radius=18, surface=C.BG_SIDEBAR,
        )
        self.badge.grid(row=0, column=1, sticky="e")
        self.status_var.trace_add("write", lambda *_: self._update_badge())

        stats = tk.Frame(head, bg=C.BG_SIDEBAR)
        stats.pack(fill=tk.X, padx=20, pady=(0, 14))
        self._stat_labels = {}
        accents = {"total": C.BRAND, "enabled": C.SUCCESS, "today": C.WARN}
        for key, title in (("total", "全部"), ("enabled", "启用中"), ("today", "今日待办")):
            box = RoundedFrame(stats, radius=14, fill="#243145", border="#334155",
                               surface=C.BG_SIDEBAR, width=116, height=74)
            box.pack_propagate(False)
            box.pack(side=tk.LEFT, padx=(0, 10))
            accent = RoundedFrame(box, radius=2, fill=accents[key], border="",
                                  surface="#243145", height=4)
            accent.pack(side=tk.TOP, fill=tk.X, padx=12, pady=(9, 0))
            num = tk.Label(box, text="0", bg="#243145", fg=C.TEXT_ON_DARK,
                           font=(self.theme.family, 18, "bold"))
            num.pack(pady=(2, 0))
            tk.Label(box, text=title, bg="#243145", fg="#cbd5e1",
                     font=(self.theme.family, 11)).pack(pady=(0, 5))
            self._stat_labels[key] = num

    def _update_badge(self) -> None:
        text = self.status_var.get()
        if "静默" in text or "异常" in text:
            bg, fg = "#334155", "#CBD5E1"
        else:
            bg, fg = "#065F46", "#A7F3D0"
        if getattr(self, "badge", None) is not None:
            self.badge.set_content(text=f"● {text}", fill=bg, fg=fg)

    def _build_toolbar(self) -> None:
        bar = tk.Frame(self.root, bg=C.BG_APP)
        bar.pack(side=tk.TOP, fill=tk.X, padx=20, pady=(14, 8))

        self.btn_add = FlatButton(
            bar, "＋  新建提醒", self.add_reminder, kind="primary", theme=self.theme,
            padx=18, pady=8, font=(self.theme.family, 11, "bold"),
        )
        self.btn_add.pack(side=tk.LEFT)

        batch_box = RoundedFrame(bar, radius=8, fill=C.BG_CARD,
                                 border="#d5dde8", surface=C.BG_APP)
        batch_box.pack(side=tk.LEFT, padx=(14, 0))
        tk.Label(batch_box, text="批量（选中行）", bg=C.BG_CARD, fg=C.TEXT_2,
                 font=(self.theme.family, 10, "bold")).pack(
                     side=tk.LEFT, padx=(12, 6), pady=6)
        self.btn_batch_on = FlatButton(
            batch_box, "启用", lambda: self.batch_set_enabled(True),
            kind="secondary", theme=self.theme, padx=12, pady=4, font=self.theme.small,
        )
        self.btn_batch_off = FlatButton(
            batch_box, "停用", lambda: self.batch_set_enabled(False),
            kind="secondary", theme=self.theme, padx=12, pady=4, font=self.theme.small,
        )
        self.btn_batch_del = FlatButton(
            batch_box, "删除", self.batch_delete,
            kind="danger", theme=self.theme, padx=12, pady=4, font=self.theme.small,
        )
        for b in (self.btn_batch_on, self.btn_batch_off, self.btn_batch_del):
            b.pack(side=tk.LEFT, padx=(0, 6), pady=5)
            b.set_enabled(False)

        FlatButton(
            bar, "弹窗设置", self.open_popup_settings, kind="secondary", theme=self.theme,
            padx=14, pady=7, font=self.theme.body,
        ).pack(side=tk.RIGHT)
        FlatButton(
            bar, "静默模式", self.toggle_silent, kind="secondary", theme=self.theme,
            padx=14, pady=7, font=self.theme.body,
        ).pack(side=tk.RIGHT, padx=(0, 8))

    def _build_list(self) -> None:
        wrap = Card(self.root, radius=16)
        wrap.pack(fill=tk.BOTH, expand=True, padx=20, pady=(4, 12))
        wrap.pack_propagate(False)
        self._list_wrap = wrap
        cols = ("title", "plan", "status", "op")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings",
                                 selectmode="extended", style="Reminder.Treeview")
        self._op_col = "#4"
        self._op_actions = ("edit", "toggle", "delete")
        self.tree.heading("title", text="提醒事项", anchor=tk.W)
        self.tree.heading("plan", text="提醒计划", anchor=tk.W)
        self.tree.heading("status", text="状态", anchor=tk.W)
        self.tree.heading("op", text="操作", anchor=tk.W)
        self.tree.column("title", width=260, minwidth=150, stretch=True, anchor=tk.W)
        self.tree.column("plan", width=360, minwidth=220, stretch=True, anchor=tk.W)
        self.tree.column("status", width=104, minwidth=104, stretch=False, anchor=tk.CENTER)
        self.tree.column("op", width=228, minwidth=210, stretch=False, anchor=tk.CENTER)
        vsb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.tree.yview,
                            style="Reminder.Vertical.TScrollbar")

        def _scroll(*args):
            vsb.set(*args)
            self.root.after_idle(self._position_overlays)

        self.tree.configure(yscrollcommand=_scroll)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), pady=10)
        vsb.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 8), pady=10)
        self.tree.tag_configure("stripe", background=C.BG_STRIPE)
        self.tree.tag_configure("off", foreground=C.TEXT_3)
        self.tree.tag_configure("expired", foreground=C.TEXT_3)
        self.tree.tag_configure("on", foreground=C.TEXT)
        self.tree.bind("<Configure>", self._on_tree_resize)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-1>", self._on_left_click)
        self.tree.bind("<Motion>", self._on_tree_motion)
        self.tree.bind("<Delete>", lambda _e: self.batch_delete())
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_select())
        self._menu_ctx = tk.Menu(self.root, tearoff=0, font=self.theme.body)
        self._menu_ctx.add_command(label="编辑…", command=self.edit_selected)
        self._menu_toggle_index = 1
        self._menu_ctx.add_command(label="启用", command=self.toggle_selected)
        self._menu_ctx.add_command(label="删除", command=self.delete_selected)

    def _build_statusbar(self) -> None:
        sb = tk.Frame(self.root, bg=C.BG_APP)
        sb.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=(0, 14))
        bar = RoundedFrame(sb, radius=12, fill=C.BG_CARD, border=C.BORDER,
                           surface=C.BG_APP)
        bar.pack(fill=tk.X)
        inner = tk.Frame(bar, bg=C.BG_CARD)
        inner.pack(fill=tk.X)
        self.lbl_count = tk.Label(
            inner, text="", bg=C.BG_CARD, fg=C.TEXT_2, anchor=tk.W,
            padx=16, pady=7, font=(self.theme.family, 11),
        )
        self.lbl_next = tk.Label(
            inner, text="", bg=C.BG_CARD, fg=C.TEXT, anchor=tk.E,
            padx=16, pady=7, font=(self.theme.family, 11),
        )
        self.lbl_count.pack(side=tk.LEFT)
        self.lbl_next.pack(side=tk.RIGHT)

    # ---------- 行内控件覆盖层 ----------

    def _clear_overlays(self) -> None:
        for entry in self._row_overlays.values():
            for widget in entry["widgets"]:
                try:
                    widget.destroy()
                except tk.TclError:
                    pass
        self._row_overlays.clear()

    def _row_bg(self, iid: str, index: int) -> str:
        if iid in self.tree.selection():
            return "#bfdbfe"
        return C.BG_STRIPE if index % 2 else C.BG_CARD

    def _status_style(self, status: str) -> tuple[str, str]:
        return {
            "启用": (C.SUCCESS, "启用"),
            "已停用": (C.TEXT_3, "停用"),
            "已过期": (C.WARN, "过期"),
        }.get(status, (C.TEXT_2, status))

    def _chip(self, parent: tk.Widget, text: str, command, kind: str) -> FlatButton:
        try:
            surface = str(parent.cget("bg"))
        except Exception:
            surface = C.BG_CARD
        return FlatButton(parent, text, command, kind=kind, theme=self.theme,
                          padx=10, pady=3, font=self.theme.small, surface=surface)

    def _create_overlays(self, status_map: dict[str, str]) -> None:
        self._clear_overlays()
        for idx, rem in enumerate(self._items):
            iid = rem.id
            bg = self._row_bg(iid, idx)
            color, label = self._status_style(status_map.get(iid, "启用"))
            dot = tk.Label(self._list_wrap, text="●", fg=color, bg=bg,
                           font=(self.theme.family, 11, "bold"))
            text = tk.Label(self._list_wrap, text=label, fg=C.TEXT_2, bg=bg,
                            anchor=tk.W, font=self.theme.small)
            for widget in (dot, text):
                widget.bind("<Button-1>", lambda _e, _i=iid: self._select_row(_i))
            op = tk.Frame(self._list_wrap, bg=bg)
            toggle = "停用" if rem.enabled else "启用"
            buttons = (
                self._chip(op, "编辑", lambda _i=iid: self._row_action(_i, "edit"),
                           "secondary"),
                self._chip(op, toggle, lambda _i=iid: self._row_action(_i, "toggle"),
                           "secondary"),
                self._chip(op, "删除", lambda _i=iid: self._row_action(_i, "delete"),
                           "danger"),
            )
            for button in buttons:
                button.pack(side=tk.LEFT, padx=3)
            op.bind("<Button-1>", lambda _e, _i=iid: self._select_row(_i))
            self._row_overlays[iid] = {
                "dot": dot, "text": text, "op": op, "buttons": buttons,
                "widgets": [dot, text, op], "index": idx,
            }
        self._position_overlays()

    def _position_overlays(self) -> None:
        if not self._row_overlays:
            return
        tx, ty = self.tree.winfo_x(), self.tree.winfo_y()
        for iid, entry in self._row_overlays.items():
            if not self.tree.exists(iid):
                for widget in entry["widgets"]:
                    widget.place_forget()
                continue
            status_box = self.tree.bbox(iid, "status")
            op_box = self.tree.bbox(iid, "op")
            if not status_box or not op_box:
                for widget in entry["widgets"]:
                    widget.place_forget()
                continue
            sx, sy, sw, sh = status_box
            entry["dot"].place(x=tx + sx + 6, y=ty + sy, width=12, height=sh)
            entry["text"].place(x=tx + sx + 22, y=ty + sy,
                                width=max(1, sw - 26), height=sh)
            ox, oy, ow, oh = op_box
            entry["op"].place(x=tx + ox + 6, y=ty + oy + 2,
                              width=max(1, ow - 10), height=max(1, oh - 4))

    def _refresh_overlay_backgrounds(self) -> None:
        for iid, entry in self._row_overlays.items():
            bg = self._row_bg(iid, entry["index"])
            entry["dot"].configure(bg=bg)
            entry["text"].configure(bg=bg)
            entry["op"].configure(bg=bg)
            for button in entry["buttons"]:
                button.set_surface(bg)

    def _select_row(self, iid: str) -> None:
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self.tree.focus(iid)
        self._on_select()

    def _row_action(self, iid: str, action: str) -> None:
        self._select_row(iid)
        if action == "edit":
            self.edit_selected()
        elif action == "toggle":
            self.toggle_selected()
        else:
            self.delete_selected()

    # ---------- 列表刷新 ----------

    def refresh(self) -> None:
        prev_sel = list(self.tree.selection())
        prev_focus = self.tree.focus()
        self._clear_overlays()
        self._items = self.monitor.reminders
        status_map: dict[str, str] = {}
        self.tree.delete(*self.tree.get_children())
        now = datetime.now()
        today_count = 0
        for idx, r in enumerate(self._items):
            status, tags = "启用", []
            if not r.enabled:
                status, tags = "已停用", ["off"]
            elif r.rtype == "once":
                d = parse_date(r.date)
                mins = parse_time(r.time)
                if d is not None and (d < now.date() or (d == now.date() and
                        (mins is None or mins <= now.hour * 60 + now.minute))):
                    status, tags = "已过期", ["expired"]
            status_map[r.id] = status
            if r.enabled and status == "启用":
                nf = next_fire(r, now)
                if nf and nf.date() == now.date():
                    today_count += 1
            if idx % 2 == 1:
                tags = tags + ["stripe"]
            status_text = {"已停用": "停用", "已过期": "过期"}.get(status, status)
            toggle_text = "停用" if r.enabled else "启用"
            self.tree.insert(
                "", tk.END, iid=r.id,
                values=(r.title or "（无标题）", fmt_plan(r), status_text,
                        f"编辑  {toggle_text}  删除"),
                tags=tags,
            )

        old_hint = getattr(self, "_empty_hint", None)
        if old_hint is not None:
            try:
                old_hint.destroy()
            except Exception:
                pass
            self._empty_hint = None
        if not self._items:
            hint = tk.Frame(self.tree, bg=C.BG_CARD)
            hint.place(relx=0.5, rely=0.42, anchor="center")
            tk.Label(hint, text="🗓", bg=C.BG_CARD, fg="#cbd5e1",
                     font=(self.theme.family, 34)).pack()
            tk.Label(hint, text="还没有提醒事项", bg=C.BG_CARD, fg=C.TEXT_2,
                     font=(self.theme.family, 13, "bold")).pack(pady=(6, 2))
            tk.Label(hint, text="点左上角「新建提醒」创建第一个计划", bg=C.BG_CARD,
                     fg=C.TEXT_3, font=self.theme.small).pack()
            self._empty_hint = hint

        valid = set(self.tree.get_children())
        keep = [i for i in prev_sel if i in valid]
        if keep:
            self.tree.selection_set(keep)
        if prev_focus in valid:
            self.tree.focus(prev_focus)
            self.tree.see(prev_focus)
        self._create_overlays(status_map)

        enabled = sum(1 for r in self._items if r.enabled)
        self._stat_labels["total"].config(text=str(len(self._items)))
        self._stat_labels["enabled"].config(text=str(enabled))
        self._stat_labels["today"].config(text=str(today_count))
        self.lbl_count.config(
            text=f"共 {len(self._items)} 条 · 启用 {enabled} 条 · 今日待办 {today_count} · 数据：config.json"
        )
        self._refresh_statusbar()
        self._on_select()

    def _on_tree_resize(self, _event: tk.Event | None = None) -> None:
        try:
            fixed = 104 + 228 + 10
            total = self.tree.winfo_width() - fixed
            if total < 300:
                return
            title_w = int(total * 0.42)
            self.tree.column("title", width=title_w, minwidth=150, stretch=False)
            self.tree.column("plan", width=total - title_w, minwidth=220, stretch=False)
            self._position_overlays()
        except Exception:
            pass

    def _refresh_statusbar(self) -> None:
        if not hasattr(self, "_items"):
            return
        now = datetime.now()
        next_min, next_rem = None, None
        for r in self._items:
            if not r.enabled:
                continue
            nf = next_fire(r, now)
            if nf and (next_min is None or nf < next_min):
                next_min, next_rem = nf, r
        if next_min and next_rem:
            self.lbl_next.config(text=f"下次提醒：{next_min.strftime('%m-%d %H:%M')}「{next_rem.title}」")
            self._tray_status = f"提醒小工具 · {next_min.strftime('%m-%d %H:%M')}"
        else:
            self.lbl_next.config(text="无待触发的提醒")
            self._tray_status = "提醒小工具 · 无待办"
        self._update_tray_title()

    # ---------- 选择 / 批量 ----------

    def _select_all(self, on: bool) -> None:
        if on:
            ids = self.tree.get_children()
            if ids:
                self.tree.selection_set(ids)
                self.tree.focus(ids[0])
        else:
            self.tree.selection_remove(*self.tree.selection())
        self._on_select()

    def _on_left_click(self, _event: tk.Event) -> None:
        return None

    def _on_tree_motion(self, _event: tk.Event) -> None:
        return None

    def _on_double_click(self, event: tk.Event) -> None:
        if self.tree.identify_column(event.x) == self._op_col:
            return
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self._on_select()
            self.edit_selected()

    def _on_select(self) -> None:
        sel = self.tree.selection()
        self._selected_rid = sel[0] if sel else None
        self._refresh_overlay_backgrounds()
        self._update_batch_buttons()

    def _update_batch_buttons(self) -> None:
        on = bool(self.tree.selection())
        for b in (self.btn_batch_on, self.btn_batch_off, self.btn_batch_del):
            b.set_enabled(on)

    def _batch_targets(self) -> list[str]:
        return list(self.tree.selection())

    def _on_right_click(self, event: tk.Event) -> None:
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
            self._on_select()
            rem = self._get(row)
            label = "停用" if rem and rem.enabled else "启用"
            self._menu_ctx.entryconfigure(self._menu_toggle_index, label=label)
            self._menu_ctx.tk_popup(event.x_root, event.y_root)

    def _tick_minute(self) -> None:
        self.refresh()
        self.root.after(60000, self._tick_minute)

    def _get(self, rid: str | None) -> Reminder | None:
        return next((r for r in self._items if r.id == rid), None)

    # ---------- 增删改 ----------

    def _save(self) -> None:
        self.config["reminders"] = [r.to_dict() for r in self._items]
        save_config(self.config)
        self.monitor.update_config(self.config)

    def add_reminder(self) -> None:
        dlg = EditDialog(
            self.root, holidays=self.holidays,
            default_popup_style=self.config.get("popup_style", "card"),
            default_popup_settings=self._default_popup_settings(), app=self)
        self.root.wait_window(dlg)
        if dlg.result:
            self._items.append(dlg.result)
            self._save()
            self.refresh()

    def edit_selected(self) -> None:
        rem = self._get(self._selected_rid)
        if not rem:
            return
        dlg = EditDialog(
            self.root, reminder=rem, holidays=self.holidays,
            default_popup_style=self.config.get("popup_style", "card"),
            default_popup_settings=self._default_popup_settings(), app=self)
        self.root.wait_window(dlg)
        if dlg.result:
            dlg.result.id = rem.id
            self._items = [dlg.result if r.id == rem.id else r for r in self._items]
            self._save()
            self.refresh()

    def delete_selected(self) -> None:
        rem = self._get(self._selected_rid)
        if not rem:
            return
        if not messagebox.askyesno("删除提醒", f"确定删除「{rem.title}」吗？", parent=self.root):
            return
        self._items = [r for r in self._items if r.id != rem.id]
        self._save()
        self.refresh()

    def toggle_selected(self) -> None:
        rem = self._get(self._selected_rid)
        if not rem:
            return
        keep = list(self.tree.selection())
        rem.enabled = not rem.enabled
        self._save()
        self.refresh()
        self._restore_list_focus(keep)

    def batch_set_enabled(self, enabled: bool) -> None:
        targets = set(self._batch_targets())
        if not targets:
            return
        keep = list(self.tree.selection())
        count = 0
        for r in self._items:
            if r.id in targets and r.enabled != enabled:
                r.enabled = enabled
                count += 1
        if count:
            self._save()
            self.refresh()
            self._restore_list_focus(keep)
        self._status_flash(f"已{'启用' if enabled else '停用'} {count} 条提醒")

    def batch_delete(self) -> None:
        targets = set(self._batch_targets())
        selected = [r for r in self._items if r.id in targets]
        if not selected:
            return
        preview = "、".join(f"「{r.title}」" for r in selected[:3])
        if len(selected) > 3:
            preview += f" 等 {len(selected)} 条"
        if not messagebox.askyesno("批量删除", f"确定删除 {preview} 吗？", parent=self.root):
            return
        self._items = [r for r in self._items if r.id not in targets]
        self._save()
        self.refresh()
        self._status_flash(f"已删除 {len(selected)} 条提醒")

    def _restore_list_focus(self, wanted: list[str]) -> None:
        valid = set(self.tree.get_children())
        keep = [i for i in wanted if i in valid]
        if keep:
            self.tree.selection_set(keep)
            self.tree.focus(keep[0])
            self.tree.see(keep[0])
        self.tree.focus_set()
        self._focus_target_after_toggle = self.tree

    def _status_flash(self, msg: str) -> None:
        self.lbl_next.config(text=msg)
        self.root.after(2500, self._refresh_statusbar)

    # ---------- 队列事件 ----------

    def _poll_queue(self) -> None:
        due_batch: list[Reminder] = []
        try:
            while True:
                event = self.queue.get_nowait()
                if event[0] == "snapshot":
                    self._on_snapshot(event[1], event[2], event[3])
                elif event[0] == "due":
                    due_batch.append(event[1])
                elif event[0] == "error":
                    log.error("后台任务出错: %s", event[1])
                    messagebox.showerror("提醒小工具", f"后台任务出错：{event[1]}", parent=self.root)
                elif event[0] == "tray_action":
                    self._on_tray_action(event[1])
        except queue.Empty:
            pass
        if due_batch:
            self._show_due(due_batch)
            self.refresh()
        self.root.after(200, self._poll_queue)

    def _on_snapshot(self, reminders: list[Reminder], updated: datetime,
                     error: str | None) -> None:
        self.records = reminders
        if error:
            self.status_var.set("连接异常 · 将自动重试")
        else:
            self.status_var.set("静默运行中" if self.config.get("notify_mode") == "off" else "运行中")

    # ---------- 到点弹窗 ----------

    def _default_popup_settings(self) -> dict:
        return _normalize_popup_settings(self.config)

    def _default_popup_style(self) -> str:
        return self._default_popup_settings()["popup_style"]

    def _effective_popup_settings(self, rem: Reminder) -> dict:
        """单条提醒指定了哪项就用哪项，其余跟随弹窗设置里的全局默认。"""
        return self._popup_settings(_reminder_popup_overrides(rem))

    def _effective_popup_style(self, rem: Reminder) -> str:
        return self._effective_popup_settings(rem)["popup_style"]

    def _popup_settings(self, overrides: dict | None = None) -> dict:
        settings = self._default_popup_settings()
        src = overrides or {}
        if src.get("popup_style") in POPUP_STYLES:
            settings["popup_style"] = src["popup_style"]
        if src.get("popup_position") in POPUP_POSITIONS:
            settings["popup_position"] = src["popup_position"]
        if isinstance(src.get("popup_topmost"), bool):
            settings["popup_topmost"] = src["popup_topmost"]
        if isinstance(src.get("sound_enabled"), bool):
            settings["sound_enabled"] = src["sound_enabled"]
        return settings

    def _place_popup(self, win: tk.Toplevel, position: str, topmost: bool,
                     stack_offset: int = 0) -> int:
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        coords = {
            "top_left": (POPUP_MARGIN, POPUP_MARGIN),
            "top_right": (sw - w - POPUP_MARGIN, POPUP_MARGIN),
            "center": ((sw - w) // 2, (sh - h) // 2),
            "bottom_left": (POPUP_MARGIN, sh - h - POPUP_BOTTOM_MARGIN),
            "bottom_center": ((sw - w) // 2, sh - h - POPUP_BOTTOM_MARGIN),
            "bottom_right": (sw - w - POPUP_MARGIN, sh - h - POPUP_BOTTOM_MARGIN),
        }
        x, y = coords.get(position, coords["bottom_right"])
        if stack_offset:
            y += -stack_offset if position.startswith("bottom") else stack_offset
        x = max(0, min(x, max(0, sw - w)))
        y = max(0, min(y, max(0, sh - h)))
        # 必须先设置 topmost 再设置坐标：窗口尚未映射时切换 topmost 会让系统重置位置。
        try:
            win.attributes("-topmost", bool(topmost))
        except tk.TclError:
            pass
        win.geometry(f"+{x}+{y}")
        win.lift()
        if topmost:
            try:
                win.focus_force()
            except tk.TclError:
                pass
        return h

    def preview_sound(self, sound_enabled: bool) -> None:
        """预览弹窗时试听提示音；预览不受静默模式限制，只跟随提示音开关。"""
        if not sound_enabled:
            return
        try:
            self.monitor.notifier.notify(mode="popup", sound_enabled=True)
        except Exception:
            log.debug("预览提示音播放失败", exc_info=True)

    def _snooze_button(self, parent: tk.Widget, rem: Reminder, win: tk.Toplevel,
                       rest: list[Reminder], preview: bool, theme: Theme,
                       padx: int = 8, pady: int = 2, font=None) -> FlatButton:
        command = win.destroy if preview else (
            lambda rr=rem, w=win, r=rest: self._snooze(rr, w, r)
        )
        return FlatButton(
            parent, f"稍后 {SNOOZE_MINUTES} 分钟", command, kind="ghost",
            theme=theme, padx=padx, pady=pady, font=font or theme.tiny,
        )

    def _show_due(self, reminders: list[Reminder], settings: dict | None = None,
                  preview: bool = False) -> tk.Toplevel | None:
        if not reminders:
            return None
        if not preview and self.config.get("notify_mode") == "off":
            return None
        overrides = dict(settings or {})
        if "popup_style" in overrides:
            groups = [(self._popup_settings(overrides), list(reminders))]
        else:
            grouped: dict[tuple, list[Reminder]] = {}
            group_opts: dict[tuple, dict] = {}
            for rem in reminders:
                opts = self._effective_popup_settings(rem)
                key = (opts["popup_style"], opts["popup_position"], opts["popup_topmost"])
                if key not in grouped:
                    grouped[key] = []
                    group_opts[key] = opts
                grouped[key].append(rem)
            groups = [(group_opts[key], grouped[key]) for key in grouped]
        renderers = {
            "card": self._render_popup_card,
            "compact": self._render_popup_compact,
            "banner": self._render_popup_banner,
        }
        theme = self.theme
        last_win: tk.Toplevel | None = None
        stack_offsets: dict[str, int] = {}
        for opts, group in groups:
            win = tk.Toplevel(self.root)
            win.title("提醒时间到")
            win.configure(bg=C.BG_APP)
            win.resizable(False, False)
            remain = list(group)
            renderers[opts["popup_style"]](win, group, remain, preview, theme)
            win.bind("<Escape>", lambda _e, w=win: w.destroy())
            win.bind("<Return>", lambda _e, w=win: w.destroy())
            win._popup_style = opts["popup_style"]
            win._popup_settings = dict(opts)
            position = opts["popup_position"]
            offset = stack_offsets.get(position, 0)
            height = self._place_popup(
                win, position, opts["popup_topmost"], stack_offset=offset)
            stack_offsets[position] = offset + height + 10
            last_win = win
        return last_win

    def _render_popup_card(self, win: tk.Toplevel, reminders: list[Reminder],
                           remain: list[Reminder], preview: bool, theme: Theme) -> None:
        shell = RoundedFrame(win, radius=18, fill=C.BG_CARD,
                             border=C.BORDER, surface=C.BG_APP)
        shell.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        header = RoundedFrame(shell, radius=14, fill=C.BG_SIDEBAR,
                              border=C.BG_SIDEBAR, surface=C.BG_CARD)
        header.pack(fill=tk.X, padx=10, pady=(10, 8))
        hl = tk.Frame(header, bg=C.BG_SIDEBAR)
        hl.pack(fill=tk.X, padx=16, pady=12)
        tk.Label(hl, text="⏰", bg=C.BG_SIDEBAR, fg="#60a5fa",
                 font=(theme.family, 18)).pack(side=tk.LEFT, padx=(0, 10))
        htxt = tk.Frame(hl, bg=C.BG_SIDEBAR)
        htxt.pack(side=tk.LEFT)
        tk.Label(htxt, text="提醒时间到", bg=C.BG_SIDEBAR, fg=C.TEXT_ON_DARK,
                 font=(theme.family, 14, "bold")).pack(anchor=tk.W)
        sub = f"{len(reminders)} 项待处理" + (" · 预览" if preview else "")
        tk.Label(htxt, text=sub, bg=C.BG_SIDEBAR, fg="#94a3b8",
                 font=theme.tiny).pack(anchor=tk.W)
        tk.Label(hl, text=datetime.now().strftime("%H:%M"), font=(theme.family, 16, "bold"),
                 fg="#60a5fa", bg=C.BG_SIDEBAR).pack(side=tk.RIGHT)
        body = tk.Frame(shell, bg=C.BG_CARD)
        body.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 8))
        for r in reminders:
            card = RoundedFrame(body, radius=12, fill=C.BG_CARD,
                                border=C.BORDER, surface=C.BG_CARD)
            card.pack(fill=tk.X, pady=(0, 8))
            accent = RoundedFrame(card, radius=2, fill=C.BRAND, border="",
                                  surface=C.BG_CARD, width=4)
            accent.pack(side=tk.LEFT, fill=tk.Y, padx=(10, 0), pady=10)
            inner = tk.Frame(card, bg=C.BG_CARD)
            inner.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 12), pady=10)
            top = tk.Frame(inner, bg=C.BG_CARD)
            top.pack(fill=tk.X)
            tk.Label(top, text=r.title or "（无标题）", font=(theme.family, 13, "bold"),
                     bg=C.BG_CARD, fg=C.TEXT, anchor=tk.W).pack(side=tk.LEFT)
            Pill(top, text=fmt_plan(r).split(" ")[0], kind="brand",
                 fonts=(theme.family, 10), surface=C.BG_CARD).pack(side=tk.RIGHT)
            tk.Label(inner, text=fmt_plan(r), fg=C.TEXT_2, bg=C.BG_CARD,
                     font=theme.small, anchor=tk.W, justify=tk.LEFT).pack(fill=tk.X, pady=(3, 0))
            if r.note:
                tk.Label(inner, text=r.note, fg=C.TEXT_3, bg=C.BG_CARD,
                         font=theme.small, anchor=tk.W, justify=tk.LEFT,
                         wraplength=360).pack(fill=tk.X, pady=(2, 0))
            btnrow = tk.Frame(inner, bg=C.BG_CARD)
            btnrow.pack(fill=tk.X, pady=(8, 0))
            self._snooze_button(btnrow, r, win, remain, preview, theme,
                                padx=10, pady=4, font=(theme.family, 10)).pack(side=tk.RIGHT)
        foot = tk.Frame(shell, bg=C.BG_CARD)
        foot.pack(fill=tk.X, padx=16, pady=(0, 12))
        tk.Label(foot, text="按 Esc 快速关闭", fg=C.TEXT_3, bg=C.BG_CARD,
                 font=theme.tiny).pack(side=tk.LEFT)
        FlatButton(foot, "知道了", win.destroy, kind="primary", theme=theme,
                   padx=24, pady=7).pack(side=tk.RIGHT)

    def _render_popup_compact(self, win: tk.Toplevel, reminders: list[Reminder],
                              remain: list[Reminder], preview: bool, theme: Theme) -> None:
        shell = RoundedFrame(win, radius=16, fill=C.BG_CARD,
                             border=C.BORDER, surface=C.BG_APP)
        shell.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        inner = tk.Frame(shell, bg=C.BG_CARD)
        inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=14)
        top = tk.Frame(inner, bg=C.BG_CARD)
        top.pack(fill=tk.X)
        RoundedBadge(top, text="⏰", fill=C.BRAND_SOFT, fg=C.BRAND,
                     font=(theme.family, 12), padx=9, pady=5,
                     radius=14, surface=C.BG_CARD).pack(side=tk.LEFT)
        head = tk.Frame(top, bg=C.BG_CARD)
        head.pack(side=tk.LEFT, padx=(10, 0))
        title = "提醒时间到" + (" · 预览" if preview else "")
        tk.Label(head, text=title, bg=C.BG_CARD, fg=C.TEXT,
                 font=(theme.family, 12, "bold")).pack(anchor=tk.W)
        tk.Label(head, text=datetime.now().strftime("%H:%M"), bg=C.BG_CARD,
                 fg=C.TEXT_3, font=theme.tiny).pack(anchor=tk.W)
        for idx, r in enumerate(reminders):
            block = tk.Frame(inner, bg=C.BG_CARD)
            block.pack(fill=tk.X, pady=(12 if idx == 0 else 10, 0))
            row = tk.Frame(block, bg=C.BG_CARD)
            row.pack(fill=tk.X)
            tk.Label(row, text=r.title or "（无标题）", bg=C.BG_CARD, fg=C.TEXT,
                     font=(theme.family, 12, "bold"), anchor=tk.W, justify=tk.LEFT,
                     wraplength=250).pack(side=tk.LEFT, fill=tk.X, expand=True)
            self._snooze_button(row, r, win, remain, preview, theme,
                                padx=8, pady=2).pack(side=tk.RIGHT, anchor=tk.N)
            tk.Label(block, text=fmt_plan(r), bg=C.BG_CARD, fg=C.TEXT_2,
                     font=theme.small, anchor=tk.W, justify=tk.LEFT,
                     wraplength=330).pack(fill=tk.X, pady=(2, 0))
            if r.note:
                tk.Label(block, text=r.note, bg=C.BG_CARD, fg=C.TEXT_3,
                         font=theme.tiny, anchor=tk.W, justify=tk.LEFT,
                         wraplength=330).pack(fill=tk.X, pady=(2, 0))
        foot = tk.Frame(inner, bg=C.BG_CARD)
        foot.pack(fill=tk.X, pady=(14, 0))
        tk.Label(foot, text="按 Esc 快速关闭", fg=C.TEXT_3, bg=C.BG_CARD,
                 font=theme.tiny).pack(side=tk.LEFT)
        FlatButton(foot, "知道了", win.destroy, kind="primary", theme=theme,
                   padx=20, pady=6).pack(side=tk.RIGHT)

    def _render_popup_banner(self, win: tk.Toplevel, reminders: list[Reminder],
                             remain: list[Reminder], preview: bool, theme: Theme) -> None:
        shell = RoundedFrame(win, radius=16, fill=C.BG_CARD,
                             border=C.BORDER, surface=C.BG_APP)
        shell.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        content = tk.Frame(shell, bg=C.BG_CARD)
        content.pack(fill=tk.X, padx=12, pady=12)
        accent = RoundedFrame(content, radius=2, fill=C.BRAND, border="",
                              surface=C.BG_CARD, width=4)
        accent.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        RoundedBadge(content, text="⏰", fill=C.BRAND_SOFT, fg=C.BRAND,
                     font=(theme.family, 12), padx=9, pady=5, radius=14,
                     surface=C.BG_CARD).pack(side=tk.LEFT, anchor=tk.N, pady=(2, 0))
        middle = tk.Frame(content, bg=C.BG_CARD)
        middle.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 8))
        header = f"提醒时间到 · {datetime.now().strftime('%H:%M')}"
        if preview:
            header += " · 预览"
        tk.Label(middle, text=header, bg=C.BG_CARD, fg=C.TEXT_3,
                 font=theme.tiny).pack(anchor=tk.W, pady=(0, 4))
        for idx, r in enumerate(reminders):
            row = tk.Frame(middle, bg=C.BG_CARD)
            row.pack(fill=tk.X, pady=(0 if idx == 0 else 7, 0))
            text = tk.Frame(row, bg=C.BG_CARD)
            text.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(text, text=r.title or "（无标题）", bg=C.BG_CARD, fg=C.TEXT,
                     font=(theme.family, 12, "bold"), anchor=tk.W, justify=tk.LEFT,
                     wraplength=240).pack(anchor=tk.W)
            tk.Label(text, text=fmt_plan(r), bg=C.BG_CARD, fg=C.TEXT_2,
                     font=theme.small, anchor=tk.W, justify=tk.LEFT,
                     wraplength=240).pack(anchor=tk.W, pady=(1, 0))
            if r.note:
                tk.Label(text, text=r.note, bg=C.BG_CARD, fg=C.TEXT_3,
                         font=theme.tiny, anchor=tk.W, justify=tk.LEFT,
                         wraplength=240).pack(anchor=tk.W, pady=(1, 0))
            self._snooze_button(row, r, win, remain, preview, theme,
                                padx=7, pady=3).pack(side=tk.RIGHT, anchor=tk.N,
                                                     padx=(8, 0))
        actions = tk.Frame(content, bg=C.BG_CARD)
        actions.pack(side=tk.RIGHT, anchor=tk.N)
        FlatButton(actions, "知道了", win.destroy, kind="primary", theme=theme,
                   padx=18, pady=6).pack()

    def _snooze(self, rem: Reminder, win: tk.Toplevel, rest: list[Reminder]) -> None:
        minutes = int(self.config.get("snooze_minutes", 5))
        rem.snooze_until = (datetime.now() + timedelta(minutes=minutes)).isoformat(
            timespec="seconds"
        )
        for r in self._items:
            if r.id == rem.id:
                r.snooze_until = rem.snooze_until
        self._save()
        win.destroy()
        self.refresh()
        remaining = [r for r in rest if r.id != rem.id]
        if remaining:
            self.root.after(150, lambda: self._show_due(remaining))

    # ---------- 系统托盘 ----------

    @property
    def _tray_available(self) -> bool:
        return bool(self.tray is not None and self.tray.available)

    def _on_tray_action(self, name: str) -> None:
        if name == "show":
            self.show_window()
        elif name == "toggle_silent":
            self.toggle_silent()
        elif name == "quit":
            self.quit_app()

    def toggle_silent(self) -> None:
        if self.config.get("notify_mode") == "off":
            self.config["notify_mode"] = "popup"
        else:
            self.config["notify_mode"] = "off"
        save_config(self.config)
        self.monitor.update_config(self.config)
        self.tray.set_silent(self.config["notify_mode"] == "off")
        self.status_var.set("静默运行中" if self.config["notify_mode"] == "off" else "运行中")

    def open_popup_settings(self) -> None:
        dlg = PopupSettingsDialog(self.root, self)
        self.root.wait_window(dlg)

    def update_popup_settings(self, settings: dict) -> None:
        for key in ("popup_style", "popup_position", "popup_topmost", "sound_enabled"):
            if key in settings:
                self.config[key] = settings[key]
        save_config(self.config)
        self.monitor.update_config(self.config)
        self._status_flash("弹窗设置已保存")

    def _update_tray_title(self) -> None:
        if self.tray is None or not self.tray.available:
            return
        try:
            self.tray.set_status(self._tray_status)
        except Exception:
            pass

    def _on_unmap(self, _event: tk.Event) -> None:
        if self._hiding or self._quitting or not self._tray_available:
            return
        try:
            if self.root.state() == "iconic":
                self._hiding = True
                self.root.after(0, self.hide_to_tray)
        except tk.TclError:
            pass

    def hide_to_tray(self) -> None:
        if self._quitting:
            return
        if not self._tray_available:
            self.root.iconify()
            return
        self._hiding = True
        try:
            self.root.withdraw()
            if not self._tray_hinted:
                self._tray_hinted = True
                self.tray.notify(
                    "已最小化到系统托盘，单击图标或右键菜单可恢复窗口。", "提醒小工具"
                )
            self._update_tray_title()
        finally:
            self.root.after(200, lambda: setattr(self, "_hiding", False))

    def show_window(self) -> None:
        self._hiding = True
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
            self._update_tray_title()
        finally:
            self.root.after(200, lambda: setattr(self, "_hiding", False))

    def quit_app(self) -> None:
        self._quitting = True
        self.monitor.stop()
        self.tray.stop()
        self.root.destroy()

    # ---------- 工具 ----------

    def _open_data_dir(self) -> None:
        try:
            os.startfile(str(Path(CONFIG_PATH).parent))
        except Exception as exc:
            messagebox.showerror("打开目录失败", str(exc), parent=self.root)

    def _autostart_status(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, RUN_VALUE_NAME)
                return True
        except OSError:
            return False

    def _toggle_autostart(self) -> None:
        on = self._autostart_var.get()
        try:
            if getattr(sys, "frozen", False):
                cmd = f'"{os.path.abspath(sys.executable)}"'
            else:
                script = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py"))
                launcher = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                if not os.path.exists(launcher):
                    launcher = sys.executable
                cmd = f'"{launcher}" "{script}"'
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                if on:
                    winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(key, RUN_VALUE_NAME)
                    except FileNotFoundError:
                        pass
            messagebox.showinfo("开机自启", "已开启" if on else "已关闭", parent=self.root)
        except Exception as exc:
            self._autostart_var.set(self._autostart_status())
            messagebox.showerror("开机自启", f"设置失败：{exc}", parent=self.root)

    def _show_help(self) -> None:
        messagebox.showinfo(
            "使用说明",
            "添加提醒：点「＋ 新建提醒」，填标题、选类型，日期和时间点「选择」挑选，保存即可。\n\n"
            "单条操作：点该行「操作」列里的按钮，或右键该行；批量操作：按住 Ctrl 或 Shift 选中多行，再点顶部「批量」。\n\n"
            "支持的提醒类型：\n"
            "· 一次性：指定某天的某个时间\n"
            "· 每天：每天在固定时间提醒\n"
            "· 工作日 / 非工作日：按节假日与调休数据判断；离线时回退周一到周五\n"
            "· 每周：点选一个或多个星期按钮\n"
            "· 每月：固定几号，或每月最后一天\n\n"
            "到点会在应用内弹出提醒窗口，不再使用 Windows 系统通知；可点「稍后 5 分钟提醒」。\n"
            "弹窗设置：工具栏「弹窗设置」或菜单「工具 → 弹窗设置…」可设置默认弹窗样式（卡片式 / 简洁式 / 通知条）、"
            "显示位置、是否置顶以及是否播放提示音。新建或编辑提醒时可点击对话框里的「弹窗设置」按钮，"
            "为单条提醒单独设置弹窗样式、位置、置顶和提示音，各项选「跟随默认」时使用全局默认设置。\n"
            "点 ✕ 会直接收进系统托盘继续提醒；菜单「文件 → 退出」或右键托盘图标选「退出」可彻底退出。\n"
            "数据保存在 config.json，升级会保留已有提醒。",
            parent=self.root,
        )

    def _show_about(self) -> None:
        messagebox.showinfo("关于", "提醒小工具 v1.0\n\n照 jx3-horse-monitor 框架实现。",
                            parent=self.root)

    def run(self) -> None:
        self.root.mainloop()


def _center_toplevel(win: tk.Toplevel, parent: tk.Widget, y_offset: int = 0) -> None:
    """把弹出窗口居中到父窗口所在的屏幕。"""
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    x = (parent.winfo_screenwidth() - w) // 2
    y = (parent.winfo_screenheight() - h) // 2 + y_offset
    win.geometry(f"+{max(0, x)}+{max(0, y)}")


class DatePicker(tk.Toplevel):
    """日历式日期选择器：点击日期即回写 YYYY-MM-DD，并标注节假日/补班。"""

    WEEK_HEADERS = ("一", "二", "三", "四", "五", "六", "日")
    CELL_W = 84
    CELL_H = 50

    def __init__(self, parent: tk.Widget, initial: str = "", on_pick=None,
                 holidays: HolidayCache | None = None) -> None:
        super().__init__(parent)
        self.on_pick = on_pick
        self.holidays = holidays
        self.theme = Theme()
        self.title("选择日期")
        self.configure(bg=C.BG_APP)
        self.transient(parent)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())

        picked = parse_date(initial) or date.today()
        self._selected = picked
        self._year = tk.IntVar(value=picked.year)
        self._month = tk.IntVar(value=picked.month)
        self._cells: dict[date, tk.Frame] = {}
        self._hint_default = (
            "点击日期选择；红色为放假，橙色为补班"
            if self.holidays and self.holidays.days
            else "节假日数据暂不可用，点击日期选择"
        )
        self._build()
        self._render()
        _center_toplevel(self, parent, -40)
        self.grab_set()

    def _build(self) -> None:
        theme = self.theme
        body = RoundedFrame(self, radius=18, fill=C.BG_CARD, border=C.BORDER,
                            surface=C.BG_APP)
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        top = tk.Frame(body, bg=C.BG_CARD)
        top.pack(fill=tk.X, padx=16, pady=(14, 6))
        FlatButton(top, "◀", self._prev_month, kind="ghost", theme=theme,
                   padx=6, pady=2, font=(theme.family, 10)).pack(side=tk.LEFT)
        self.sp_year = tk.Spinbox(top, from_=2000, to=2100, width=6,
                                  justify=tk.CENTER, font=theme.body,
                                  bg=C.BG_CARD, fg=C.TEXT, relief=tk.FLAT,
                                  highlightthickness=1, highlightbackground=C.BORDER)
        self.sp_year.delete(0, tk.END)
        self.sp_year.insert(0, str(self._year.get()))
        self.sp_year.pack(side=tk.LEFT, padx=6)
        self.sp_year.bind("<Return>", lambda _e: self._sync_view())
        tk.Label(top, text="年", bg=C.BG_CARD, fg=C.TEXT_2,
                 font=theme.small).pack(side=tk.LEFT)
        self.cb_month = ttk.Combobox(top, state="readonly", width=4,
                                     values=[f"{m:02d}" for m in range(1, 13)],
                                     font=theme.body, justify=tk.CENTER)
        self.cb_month.current(self._month.get() - 1)
        self.cb_month.pack(side=tk.LEFT, padx=6)
        self.cb_month.bind("<<ComboboxSelected>>", lambda _e: self._sync_view())
        tk.Label(top, text="月", bg=C.BG_CARD, fg=C.TEXT_2,
                 font=theme.small).pack(side=tk.LEFT)
        FlatButton(top, "▶", self._next_month, kind="ghost", theme=theme,
                   padx=6, pady=2, font=(theme.family, 10)).pack(side=tk.RIGHT)

        head = tk.Frame(body, bg=C.BG_CARD)
        head.pack(fill=tk.X, padx=16)
        for i, text in enumerate(self.WEEK_HEADERS):
            fg = C.WARN if i >= 5 else C.TEXT_3
            tk.Label(head, text=text, width=6, bg=C.BG_CARD, fg=fg,
                     font=theme.tiny).grid(row=0, column=i, padx=2, pady=2)

        self.days = tk.Frame(body, bg=C.BG_CARD)
        self.days.pack(padx=16, pady=(0, 6))

        legend = tk.Frame(body, bg=C.BG_CARD)
        legend.pack(fill=tk.X, padx=16, pady=(0, 4))
        left = tk.Frame(legend, bg=C.BG_CARD)
        left.pack(side=tk.LEFT)
        RoundedBadge(left, text="休", fill=C.DANGER_SOFT, fg=C.DANGER,
                     font=(theme.family, 10, "bold"), padx=6, pady=1,
                     radius=8, surface=C.BG_CARD).pack(side=tk.LEFT)
        tk.Label(left, text="节假日", bg=C.BG_CARD, fg=C.TEXT_2,
                 font=theme.tiny, padx=6).pack(side=tk.LEFT)
        RoundedBadge(left, text="班", fill=C.WARN_SOFT, fg=C.WARN,
                     font=(theme.family, 10, "bold"), padx=6, pady=1,
                     radius=8, surface=C.BG_CARD).pack(side=tk.LEFT)
        tk.Label(left, text="调休补班", bg=C.BG_CARD, fg=C.TEXT_2,
                 font=theme.tiny, padx=6).pack(side=tk.LEFT)
        self.legend_status = tk.Label(
            legend, text="", bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny)
        self.legend_status.pack(side=tk.RIGHT)

        self.hint = tk.Label(body, text=self._hint_default, bg=C.BG_CARD,
                             fg=C.TEXT_2, font=theme.tiny, anchor=tk.W)
        self.hint.pack(fill=tk.X, padx=16, pady=(0, 6))

        bottom = tk.Frame(body, bg=C.BG_CARD)
        bottom.pack(fill=tk.X, padx=16, pady=(0, 14))
        FlatButton(bottom, "今天", lambda: self._choose(date.today()),
                   kind="secondary", theme=theme, padx=12, pady=5,
                   font=theme.small).pack(side=tk.LEFT)
        FlatButton(bottom, "取消", self._close, kind="secondary", theme=theme,
                   padx=12, pady=5, font=theme.small).pack(side=tk.RIGHT)

    def _sync_view(self) -> None:
        try:
            year = int(self.sp_year.get())
        except (TypeError, ValueError, tk.TclError):
            year = self._year.get()
        try:
            month = int(self.cb_month.get())
        except (TypeError, ValueError, tk.TclError):
            month = self._month.get()
        year = max(2000, min(2100, year))
        month = max(1, min(12, month))
        self._year.set(year)
        self._month.set(month)
        self.sp_year.delete(0, tk.END)
        self.sp_year.insert(0, str(year))
        self.cb_month.current(month - 1)
        self._render()

    def _shift_month(self, delta: int) -> None:
        total = self._year.get() * 12 + (self._month.get() - 1) + delta
        total = max(2000 * 12, min(2100 * 12 + 11, total))
        year, month_index = divmod(total, 12)
        self._year.set(year)
        self._month.set(month_index + 1)
        self.sp_year.delete(0, tk.END)
        self.sp_year.insert(0, str(year))
        self.cb_month.current(month_index)
        self._render()

    def _prev_month(self) -> None:
        self._shift_month(-1)

    def _next_month(self) -> None:
        self._shift_month(1)

    @staticmethod
    def marker_style(info: HolidayInfo | None) -> tuple[str, str, str, str]:
        """返回 (角标文字, 文字色, 角标底色, 边框色)。"""
        if info is None:
            return "", C.TEXT_2, C.BG_CARD, C.BORDER
        if info.holiday:
            text = info.name if info.name and info.name != "节假日" else "休"
            return text[:4], C.DANGER, C.DANGER_SOFT, C.DANGER
        return "补班", C.WARN, C.WARN_SOFT, C.WARN

    def _show_day_hint(self, day: date | None = None,
                       info: HolidayInfo | None = None) -> None:
        if not hasattr(self, "hint"):
            return
        if day is None or info is None:
            self.hint.configure(text=self._hint_default, fg=C.TEXT_2)
            return
        text = f"{day.isoformat()}  {info.name} · {info.status}"
        if info.target:
            text += f" · 关联{info.target}"
        self.hint.configure(text=text,
                            fg=C.DANGER if info.holiday else C.WARN)

    def _render(self) -> None:
        for widget in self.days.winfo_children():
            widget.destroy()
        self._cells.clear()
        year, month = self._year.get(), self._month.get()
        offset = date(year, month, 1).weekday()
        total = calendar.monthrange(year, month)[1]
        today = date.today()
        for i in range(offset):
            tk.Frame(self.days, bg=C.BG_CARD, width=self.CELL_W,
                     height=self.CELL_H).grid(row=0, column=i, padx=2, pady=2)
        for day in range(1, total + 1):
            current = date(year, month, day)
            info = self.holidays.get_info(current) if self.holidays else None
            marker, marker_fg, marker_bg, marker_border = self.marker_style(info)
            is_today = current == today
            is_selected = current == self._selected
            if is_selected or is_today:
                cell_bg, day_fg = C.BRAND_SOFT, C.BRAND
                border = C.BRAND_DARK if is_selected else C.BRAND
            elif info is not None:
                cell_bg, day_fg, border = C.BG_CARD, marker_fg, marker_border
            else:
                cell_bg = C.BG_CARD
                day_fg = C.TEXT_3 if current.isoweekday() >= 6 else C.TEXT
                border = C.BORDER

            cell = RoundedFrame(
                self.days, radius=12, fill=cell_bg, border=border,
                surface=C.BG_CARD, width=self.CELL_W, height=self.CELL_H,
                cursor="hand2",
            )
            cell.pack_propagate(False)
            day_label = tk.Label(
                cell, text=str(day), bg=cell_bg, fg=day_fg, cursor="hand2",
                font=(self.theme.family, 11, "bold"),
            )
            day_label.pack(anchor=tk.CENTER, pady=(4, 0))
            children = [day_label]
            if marker:
                badge = RoundedBadge(
                    cell, text=marker, fill=marker_bg, fg=marker_fg,
                    font=(self.theme.family, 9, "bold"), padx=6, pady=1,
                    radius=7, surface=cell_bg, cursor="hand2",
                )
                badge.pack(anchor=tk.CENTER, pady=(2, 4))
                children.append(badge)

            def on_pick(_event=None, value=current):
                self._choose(value)

            def set_hover(on: bool, bg=cell_bg, frame=cell, labels=tuple(children),
                          badge_bg=marker_bg, has_badge=bool(marker)):
                color = C.BG_HOVER if on else bg
                frame.set_fill(color)
                for index_, label in enumerate(labels):
                    is_badge = has_badge and index_ == len(labels) - 1
                    if is_badge:
                        label.set_fill(badge_bg)
                        label.set_surface(color)
                    else:
                        label.configure(bg=color)

            def on_enter(_event=None, value=current, detail=info):
                set_hover(True)
                self._show_day_hint(value, detail)

            def on_leave(_event=None):
                set_hover(False)
                self._show_day_hint()

            cell.bind("<Button-1>", on_pick)
            cell.bind("<Enter>", on_enter)
            cell.bind("<Leave>", on_leave)
            for child in children:
                child.bind("<Button-1>", on_pick)
                child.bind("<Enter>", on_enter)
                child.bind("<Leave>", on_leave)
            index = offset + day - 1
            cell.grid(row=index // 7, column=index % 7, padx=2, pady=2)
            self._cells[current] = cell
        if hasattr(self, "legend_status"):
            count = len(self.holidays.days) if self.holidays else 0
            self.legend_status.configure(
                text=f"已收录 {count} 天" if count else "数据未加载")
        self._show_day_hint()

    def _choose(self, picked: date) -> None:
        try:
            if self.on_pick:
                self.on_pick(picked.isoformat())
        finally:
            self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class TimePicker(tk.Toplevel):
    """时/分下拉选择器：确认后回写 HH:MM。"""

    QUICK_TIMES = ("07:00", "08:00", "09:00", "12:00",
                   "14:00", "18:00", "20:00", "21:00", "23:59")

    def __init__(self, parent: tk.Widget, initial: str = "", on_pick=None) -> None:
        super().__init__(parent)
        self.on_pick = on_pick
        self.theme = Theme()
        self.title("选择时间")
        self.configure(bg=C.BG_APP)
        self.transient(parent)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        self.bind("<Return>", lambda _e: self._confirm())

        default = datetime.now() + timedelta(minutes=10)
        minutes = parse_time(initial)
        if minutes is None:
            minutes = default.hour * 60 + default.minute
        self._hour = minutes // 60
        self._minute = minutes % 60
        self._build()
        _center_toplevel(self, parent, -40)
        self.grab_set()

    def _build(self) -> None:
        theme = self.theme
        body = RoundedFrame(self, radius=18, fill=C.BG_CARD, border=C.BORDER,
                            surface=C.BG_APP)
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        tk.Label(body, text="选择时间（24 小时制）", bg=C.BG_CARD, fg=C.TEXT_2,
                 font=theme.small).pack(anchor=tk.W, padx=18, pady=(16, 6))
        row = tk.Frame(body, bg=C.BG_CARD)
        row.pack(fill=tk.X, padx=18)
        self.cb_hour = ttk.Combobox(row, state="readonly", width=5,
                                    values=[f"{h:02d}" for h in range(24)],
                                    font=theme.body, justify=tk.CENTER)
        self.cb_hour.current(self._hour)
        self.cb_hour.pack(side=tk.LEFT)
        tk.Label(row, text=":", bg=C.BG_CARD, fg=C.TEXT,
                 font=(theme.family, 12, "bold")).pack(side=tk.LEFT, padx=4)
        self.cb_minute = ttk.Combobox(row, state="readonly", width=5,
                                      values=[f"{m:02d}" for m in range(60)],
                                      font=theme.body, justify=tk.CENTER)
        self.cb_minute.current(self._minute)
        self.cb_minute.pack(side=tk.LEFT)

        quick = tk.Frame(body, bg=C.BG_CARD)
        quick.pack(fill=tk.X, padx=18, pady=10)
        for i, value in enumerate(self.QUICK_TIMES):
            FlatButton(quick, value, lambda v=value: self._choose(v),
                       kind="ghost", theme=theme, padx=8, pady=4,
                       font=theme.small).grid(row=i // 4, column=i % 4,
                                              padx=3, pady=3)

        bottom = tk.Frame(body, bg=C.BG_CARD)
        bottom.pack(fill=tk.X, padx=18, pady=(0, 16))
        FlatButton(bottom, "确定", self._confirm, kind="primary", theme=theme,
                   padx=16, pady=5, font=theme.small).pack(side=tk.RIGHT)
        FlatButton(bottom, "取消", self._close, kind="secondary", theme=theme,
                   padx=12, pady=5, font=theme.small).pack(side=tk.RIGHT, padx=(0, 8))

    def _confirm(self) -> None:
        value = normalize_time(f"{self.cb_hour.get()}:{self.cb_minute.get()}")
        self._choose(value or f"{self._hour:02d}:{self._minute:02d}")

    def _choose(self, value: str) -> None:
        try:
            if self.on_pick:
                self.on_pick(value)
        finally:
            self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class PopupSettingsDialog(tk.Toplevel):
    """提醒弹窗设置：样式、位置、置顶和提示音，支持预览。"""

    def __init__(self, parent: tk.Widget, app: App) -> None:
        super().__init__(parent)
        self.app = app
        self.theme = Theme()
        self._preview_win: tk.Toplevel | None = None
        self._closing = False
        self.title("弹窗设置")
        self.configure(bg=C.BG_APP)
        self.transient(parent)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._build()
        self._apply()
        self.bind("<Escape>", lambda _e: self._close())
        self.grab_set()
        self._center(parent)
        try:
            self.focus_force()
        except tk.TclError:
            pass

    def _build(self) -> None:
        theme = self.theme
        outer = RoundedFrame(self, radius=18, fill=C.BG_CARD,
                             border=C.BORDER, surface=C.BG_APP)
        outer.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        head = tk.Frame(outer, bg=C.BG_CARD)
        head.pack(fill=tk.X, padx=24, pady=(20, 4))
        tk.Label(head, text="弹窗设置", bg=C.BG_CARD, fg=C.TEXT,
                 font=(theme.family, 15, "bold")).pack(anchor=tk.W)
        tk.Label(head, text="选择提醒弹窗的默认样式、出现位置和显示方式",
                 bg=C.BG_CARD, fg=C.TEXT_3, font=theme.small).pack(anchor=tk.W, pady=(2, 0))
        form = tk.Frame(outer, bg=C.BG_CARD)
        form.pack(fill=tk.BOTH, expand=True, padx=24, pady=16)
        self._label(form, "默认弹窗样式").pack(anchor=tk.W, pady=(0, 4))
        self.cb_style = ttk.Combobox(
            form, state="readonly", width=34,
            values=list(POPUP_STYLE_LABELS.keys()), font=theme.body)
        self.cb_style.pack(fill=tk.X, ipady=3)
        self.cb_style.bind("<<ComboboxSelected>>", lambda _e: self._update_style_hint())
        self.lbl_style_hint = tk.Label(
            form, text="", bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny,
            anchor=tk.W, justify=tk.LEFT, wraplength=360)
        self.lbl_style_hint.pack(fill=tk.X, pady=(4, 12))
        self._label(form, "显示位置").pack(anchor=tk.W, pady=(0, 4))
        self.cb_position = ttk.Combobox(
            form, state="readonly", width=34,
            values=list(POPUP_POSITION_LABELS.keys()), font=theme.body)
        self.cb_position.pack(fill=tk.X, ipady=3)
        tk.Label(form, text="弹窗会按所选位置对齐屏幕边缘，并自动避开底部任务栏区域。",
                 bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny,
                 anchor=tk.W, justify=tk.LEFT, wraplength=360).pack(fill=tk.X, pady=(4, 12))
        self.v_topmost = tk.BooleanVar(value=True)
        self.v_sound = tk.BooleanVar(value=True)
        self.chk_topmost = CheckBox(
            form, "弹窗保持置顶（显示在其他窗口上方）", self.v_topmost,
            theme=theme, surface=C.BG_CARD)
        self.chk_topmost.pack(anchor=tk.W, pady=(0, 2))
        self.chk_sound = CheckBox(
            form, "提醒时播放提示音", self.v_sound,
            theme=theme, surface=C.BG_CARD)
        self.chk_sound.pack(anchor=tk.W)
        tk.Label(form, text="关闭置顶后，弹窗仍会显示，但可能被其他窗口遮挡；静默模式下不会弹窗也不会响铃。点击「预览弹窗」会按当前提示音设置试听提示音。",
                 bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny,
                 anchor=tk.W, justify=tk.LEFT, wraplength=360).pack(fill=tk.X, pady=(8, 0))
        btns = tk.Frame(outer, bg=C.BG_CARD)
        btns.pack(fill=tk.X, padx=24, pady=16)
        FlatButton(btns, "预览弹窗", self._preview, kind="ghost", theme=theme,
                   padx=14, pady=7, font=theme.small).pack(side=tk.LEFT)
        FlatButton(btns, "保存设置", self._save, kind="primary", theme=theme,
                   padx=22, pady=8).pack(side=tk.RIGHT)
        FlatButton(btns, "取消", self._close, kind="secondary", theme=theme,
                   padx=18, pady=8).pack(side=tk.RIGHT, padx=(0, 8))

    def _label(self, parent: tk.Widget, text: str) -> tk.Label:
        return tk.Label(parent, text=text, bg=C.BG_CARD, fg=C.TEXT_2,
                        font=self.theme.small)

    def _apply(self) -> None:
        cfg = self.app.config
        style = cfg.get("popup_style", "card")
        if style not in POPUP_STYLES:
            style = "card"
        self.cb_style.set(POPUP_STYLE_TO_LABEL[style])
        position = cfg.get("popup_position", "bottom_right")
        if position not in POPUP_POSITIONS:
            position = "bottom_right"
        self.cb_position.set(POPUP_POSITION_TO_LABEL[position])
        self.v_topmost.set(bool(cfg.get("popup_topmost", True)))
        self.v_sound.set(bool(cfg.get("sound_enabled", True)))
        self._update_style_hint()

    def _update_style_hint(self) -> None:
        style = POPUP_STYLE_LABELS.get(self.cb_style.get(), "card")
        hint = POPUP_STYLE_HINTS.get(style, "")
        self.lbl_style_hint.configure(
            text=f"{hint}\n未单独设置样式的提醒使用此默认样式；可在新建/编辑提醒中点击「弹窗设置」为单条提醒单独设置样式、位置、置顶和提示音。")

    def _current_settings(self) -> dict:
        style = POPUP_STYLE_LABELS.get(self.cb_style.get(), "card")
        position = POPUP_POSITION_LABELS.get(self.cb_position.get(), "bottom_right")
        return {
            "popup_style": style,
            "popup_position": position,
            "popup_topmost": bool(self.v_topmost.get()),
            "sound_enabled": bool(self.v_sound.get()),
        }

    def _preview(self) -> None:
        old = self._preview_win
        self._preview_win = None
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        # 模态抓取会让预览弹窗收不到点击/按键，预览期间先释放，关闭后再恢复。
        try:
            self.grab_release()
        except tk.TclError:
            pass
        sample = Reminder(
            title="预览提醒",
            rtype="daily",
            time=datetime.now().strftime("%H:%M"),
            note="这是一条弹窗样式预览，不会保存。",
        )
        settings = self._current_settings()
        win = self.app._show_due(
            [sample], settings=settings, preview=True)
        if settings.get("sound_enabled"):
            self.app.preview_sound(True)
        self._preview_win = win
        if win is not None:
            win.bind("<Destroy>", self._on_preview_destroy, add="+")
            win.lift()
            try:
                win.focus_force()
            except tk.TclError:
                pass

    def _on_preview_destroy(self, event) -> None:
        if self._closing or event.widget is not self._preview_win:
            return
        self._preview_win = None
        if not self.winfo_exists():
            return
        try:
            self.grab_set()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _save(self) -> None:
        self.app.update_popup_settings(self._current_settings())
        self._close()

    def _close(self) -> None:
        self._closing = True
        if self._preview_win is not None:
            try:
                self._preview_win.destroy()
            except tk.TclError:
                pass
            self._preview_win = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def _center(self, parent: tk.Widget) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = (parent.winfo_screenwidth() - w) // 2
        y = (parent.winfo_screenheight() - h) // 2 - 40
        self.geometry(f"+{max(0, x)}+{max(0, y)}")


class ReminderPopupSettingsDialog(tk.Toplevel):
    """单条提醒的弹窗设置：四项均可「跟随默认」或单独指定，支持预览。"""

    def __init__(self, parent: tk.Widget, defaults: dict,
                 overrides: dict | None = None, app: App | None = None,
                 reminder_title: str = "") -> None:
        super().__init__(parent)
        self.defaults = _normalize_popup_settings(defaults)
        self.app = app
        src = dict(overrides or {})
        self._initial = {
            "popup_style": src.get("popup_style") if src.get("popup_style") in POPUP_STYLES else "",
            "popup_position": src.get("popup_position") if src.get("popup_position") in POPUP_POSITIONS else "",
            "popup_topmost": src.get("popup_topmost") if isinstance(src.get("popup_topmost"), bool) else None,
            "sound_enabled": src.get("sound_enabled") if isinstance(src.get("sound_enabled"), bool) else None,
        }
        self.result: dict | None = None
        self.theme = Theme()
        self._preview_win: tk.Toplevel | None = None
        self._closing = False
        self.title("单条提醒弹窗设置")
        self.configure(bg=C.BG_APP)
        self.transient(parent)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._build(reminder_title)
        self._apply()
        self.bind("<Escape>", lambda _e: self._close())
        self.grab_set()
        self._center(parent)
        try:
            self.focus_force()
        except tk.TclError:
            pass

    def _build(self, reminder_title: str) -> None:
        theme = self.theme
        outer = RoundedFrame(self, radius=18, fill=C.BG_CARD,
                             border=C.BORDER, surface=C.BG_APP)
        outer.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        head = tk.Frame(outer, bg=C.BG_CARD)
        head.pack(fill=tk.X, padx=24, pady=(20, 4))
        tk.Label(head, text="单条提醒弹窗设置", bg=C.BG_CARD, fg=C.TEXT,
                 font=(theme.family, 15, "bold")).pack(anchor=tk.W)
        if reminder_title:
            sub = f"仅对「{reminder_title}」生效；选「{EDIT_POPUP_DEFAULT_LABEL}」的项使用弹窗设置里的默认值"
        else:
            sub = f"仅对当前提醒生效；选「{EDIT_POPUP_DEFAULT_LABEL}」的项使用弹窗设置里的默认值"
        tk.Label(head, text=sub, bg=C.BG_CARD, fg=C.TEXT_3, font=theme.small,
                 anchor=tk.W, justify=tk.LEFT, wraplength=410).pack(anchor=tk.W, pady=(2, 0))
        form = tk.Frame(outer, bg=C.BG_CARD)
        form.pack(fill=tk.BOTH, expand=True, padx=24, pady=(14, 4))

        self._label(form, "弹窗样式").pack(anchor=tk.W, pady=(0, 4))
        self.cb_style = ttk.Combobox(
            form, state="readonly", width=38,
            values=[EDIT_POPUP_DEFAULT_LABEL] + list(POPUP_STYLE_LABELS.keys()),
            font=theme.body)
        self.cb_style.pack(fill=tk.X, ipady=3)
        self.cb_style.bind("<<ComboboxSelected>>", lambda _e: self._update_style_hint())
        self.lbl_style_hint = tk.Label(
            form, text="", bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny,
            anchor=tk.W, justify=tk.LEFT, wraplength=410)
        self.lbl_style_hint.pack(fill=tk.X, pady=(4, 12))

        self._label(form, "显示位置").pack(anchor=tk.W, pady=(0, 4))
        self.cb_position = ttk.Combobox(
            form, state="readonly", width=38,
            values=[EDIT_POPUP_DEFAULT_LABEL] + list(POPUP_POSITION_LABELS.keys()),
            font=theme.body)
        self.cb_position.pack(fill=tk.X, ipady=3)
        pos_default = POPUP_POSITION_TO_LABEL[self.defaults["popup_position"]]
        tk.Label(form,
                 text=f"选「{EDIT_POPUP_DEFAULT_LABEL}」时使用默认位置（当前默认：{pos_default}）；弹窗会自动避开底部任务栏区域。",
                 bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny, anchor=tk.W,
                 justify=tk.LEFT, wraplength=410).pack(fill=tk.X, pady=(4, 12))

        self._label(form, "窗口置顶").pack(anchor=tk.W, pady=(0, 4))
        self.cb_topmost = ttk.Combobox(
            form, state="readonly", width=38,
            values=[EDIT_POPUP_DEFAULT_LABEL] + list(POPUP_TOPMOST_OPTIONS.keys()),
            font=theme.body)
        self.cb_topmost.pack(fill=tk.X, ipady=3)
        top_default = POPUP_TOPMOST_LABEL_BY_BOOL[self.defaults["popup_topmost"]]
        tk.Label(form,
                 text=f"选「{EDIT_POPUP_DEFAULT_LABEL}」时使用默认置顶设置（当前默认：{top_default}）；不置顶时弹窗仍会显示，但可能被其他窗口遮挡。",
                 bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny, anchor=tk.W,
                 justify=tk.LEFT, wraplength=410).pack(fill=tk.X, pady=(4, 12))

        self._label(form, "提示音").pack(anchor=tk.W, pady=(0, 4))
        self.cb_sound = ttk.Combobox(
            form, state="readonly", width=38,
            values=[EDIT_POPUP_DEFAULT_LABEL] + list(POPUP_SOUND_OPTIONS.keys()),
            font=theme.body)
        self.cb_sound.pack(fill=tk.X, ipady=3)
        snd_default = POPUP_SOUND_LABEL_BY_BOOL[self.defaults["sound_enabled"]]
        tk.Label(form,
                 text=f"选「{EDIT_POPUP_DEFAULT_LABEL}」时使用默认提示音设置（当前默认：{snd_default}）；静默模式下不会弹窗也不会响铃。点击「预览弹窗」会按当前选择试听提示音。",
                 bg=C.BG_CARD, fg=C.TEXT_3, font=theme.tiny, anchor=tk.W,
                 justify=tk.LEFT, wraplength=410).pack(fill=tk.X, pady=(4, 0))

        btns = tk.Frame(outer, bg=C.BG_CARD)
        btns.pack(fill=tk.X, padx=24, pady=16)
        if self.app is not None:
            FlatButton(btns, "预览弹窗", self._preview, kind="ghost", theme=theme,
                       padx=14, pady=7, font=theme.small).pack(side=tk.LEFT)
        FlatButton(btns, "确定", self._ok, kind="primary", theme=theme,
                   padx=22, pady=8).pack(side=tk.RIGHT)
        FlatButton(btns, "取消", self._close, kind="secondary", theme=theme,
                   padx=18, pady=8).pack(side=tk.RIGHT, padx=(0, 8))

    def _label(self, parent: tk.Widget, text: str) -> tk.Label:
        return tk.Label(parent, text=text, bg=C.BG_CARD, fg=C.TEXT_2,
                        font=self.theme.small)

    def _apply(self) -> None:
        src = self._initial
        self.cb_style.set(POPUP_STYLE_TO_LABEL.get(
            src["popup_style"], EDIT_POPUP_DEFAULT_LABEL))
        self.cb_position.set(POPUP_POSITION_TO_LABEL.get(
            src["popup_position"], EDIT_POPUP_DEFAULT_LABEL))
        top = src.get("popup_topmost")
        self.cb_topmost.set(
            POPUP_TOPMOST_LABEL_BY_BOOL[top]
            if isinstance(top, bool) else EDIT_POPUP_DEFAULT_LABEL)
        snd = src.get("sound_enabled")
        self.cb_sound.set(
            POPUP_SOUND_LABEL_BY_BOOL[snd]
            if isinstance(snd, bool) else EDIT_POPUP_DEFAULT_LABEL)
        self._update_style_hint()

    def _update_style_hint(self) -> None:
        style = POPUP_STYLE_LABELS.get(self.cb_style.get())
        default_label = POPUP_STYLE_TO_LABEL[self.defaults["popup_style"]]
        base = f"选「{EDIT_POPUP_DEFAULT_LABEL}」时使用默认样式（当前默认：{default_label}）"
        hint = POPUP_STYLE_HINTS.get(style, "") if style else ""
        self.lbl_style_hint.configure(text=f"{hint}\n{base}" if hint else base)

    def _collect_overrides(self) -> dict:
        return {
            "popup_style": POPUP_STYLE_LABELS.get(self.cb_style.get(), ""),
            "popup_position": POPUP_POSITION_LABELS.get(self.cb_position.get(), ""),
            "popup_topmost": POPUP_TOPMOST_OPTIONS.get(self.cb_topmost.get()),
            "sound_enabled": POPUP_SOUND_OPTIONS.get(self.cb_sound.get()),
        }

    def _preview(self) -> None:
        if self.app is None:
            return
        old = self._preview_win
        self._preview_win = None
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        # 模态抓取会让预览弹窗收不到点击/按键，预览期间先释放，关闭后再恢复。
        try:
            self.grab_release()
        except tk.TclError:
            pass
        sample = Reminder(
            title="预览提醒",
            rtype="daily",
            time=datetime.now().strftime("%H:%M"),
            note="这是一条单条提醒弹窗设置预览，不会保存。",
        )
        settings = self.app._popup_settings(self._collect_overrides())
        win = self.app._show_due([sample], settings=settings, preview=True)
        if settings.get("sound_enabled"):
            self.app.preview_sound(True)
        self._preview_win = win
        if win is not None:
            win.bind("<Destroy>", self._on_preview_destroy, add="+")
            win.lift()
            try:
                win.focus_force()
            except tk.TclError:
                pass

    def _on_preview_destroy(self, event) -> None:
        if self._closing or event.widget is not self._preview_win:
            return
        self._preview_win = None
        if not self.winfo_exists():
            return
        try:
            self.grab_set()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _ok(self) -> None:
        self.result = self._collect_overrides()
        self._close()

    def _close(self) -> None:
        self._closing = True
        if self._preview_win is not None:
            try:
                self._preview_win.destroy()
            except tk.TclError:
                pass
            self._preview_win = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def _center(self, parent: tk.Widget) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = (parent.winfo_screenwidth() - w) // 2
        y = (parent.winfo_screenheight() - h) // 2 - 30
        self.geometry(f"+{max(0, x)}+{max(0, y)}")


class EditDialog(tk.Toplevel):
    """添加 / 编辑提醒的模态对话框。确认后 self.result 为新的 Reminder，取消为 None。"""

    def __init__(self, parent: tk.Widget, reminder: Reminder | None = None,
                 holidays: HolidayCache | None = None,
                 default_popup_style: str = "card",
                 default_popup_settings: dict | None = None,
                 app: App | None = None) -> None:
        super().__init__(parent)
        self.reminder = reminder
        self.holidays = holidays
        self.app = app
        if default_popup_settings:
            self.default_popup_settings = _normalize_popup_settings(default_popup_settings)
        else:
            defaults = _normalize_popup_settings(None)
            defaults["popup_style"] = (
                default_popup_style if default_popup_style in POPUP_STYLES else "card")
            self.default_popup_settings = defaults
        self.default_popup_style = self.default_popup_settings["popup_style"]
        self._popup_overrides = _reminder_popup_overrides(reminder)
        self.result: Reminder | None = None
        self.theme = Theme()
        self.title("编辑提醒" if reminder else "新建提醒")
        self.configure(bg=C.BG_APP)
        self.transient(parent)
        self.resizable(False, False)
        self._build()
        self._apply_to_ui()
        self._update_plan_fields()
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()
        self._center(parent)
        self.lift()
        try:
            self.focus_force()
        except tk.TclError:
            pass
        self.e_title.focus_set()

    def _label(self, parent: tk.Widget, text: str, required: bool = False) -> tk.Frame:
        f = tk.Frame(parent, bg=C.BG_CARD)
        tk.Label(f, text=text, bg=C.BG_CARD, fg=C.TEXT_2, font=self.theme.small).pack(side=tk.LEFT)
        if required:
            tk.Label(f, text=" *", bg=C.BG_CARD, fg=C.DANGER,
                     font=self.theme.small).pack(side=tk.LEFT)
        return f

    def _build(self) -> None:
        theme = self.theme
        f = RoundedFrame(self, radius=18, fill=C.BG_CARD, border=C.BORDER,
                         surface=C.BG_APP)
        f.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        head = tk.Frame(f, bg=C.BG_CARD)
        head.pack(fill=tk.X, padx=24, pady=(20, 4))
        tk.Label(head, text="编辑提醒" if self.reminder else "新建提醒", bg=C.BG_CARD,
                 fg=C.TEXT, font=(theme.family, 15, "bold")).pack(anchor=tk.W)
        tk.Label(head, text="设定一个时间，到点我会准时提醒你", bg=C.BG_CARD,
                 fg=C.TEXT_3, font=theme.small).pack(anchor=tk.W, pady=(2, 0))
        form = tk.Frame(f, bg=C.BG_CARD)
        form.pack(fill=tk.BOTH, expand=True, padx=24, pady=16)
        self._label(form, "提醒事项", required=True).pack(anchor=tk.W, pady=(0, 4))
        self.e_title = ttk.Entry(form, width=42, font=theme.body)
        self.e_title.pack(fill=tk.X, ipady=4, pady=(0, 14))
        self._label(form, "重复类型").pack(anchor=tk.W, pady=(0, 4))
        self.cb_type = ttk.Combobox(form, state="readonly", width=40,
                                    values=list(RTYPE_NAMES.values()), font=theme.body)
        self.cb_type.pack(fill=tk.X, ipady=3, pady=(0, 14))
        self.cb_type.bind("<<ComboboxSelected>>", lambda _e: self._update_plan_fields())
        plan_outer = RoundedFrame(form, radius=14, fill=C.BG_APP,
                                  border=C.BORDER, surface=C.BG_CARD)
        plan_outer.pack(fill=tk.X, pady=(0, 14))
        tk.Label(plan_outer, text="提醒计划", bg=C.BG_APP, fg=C.TEXT_2,
                 font=(theme.family, 11, "bold")).pack(anchor=tk.W, padx=14, pady=(10, 2))
        self._plan_host = tk.Frame(plan_outer, bg=C.BG_APP)
        self._plan_host.pack(fill=tk.X, padx=14, pady=(0, 10))
        self._build_plan_widgets(self._plan_host)
        self._label(form, "弹窗设置").pack(anchor=tk.W, pady=(0, 4))
        popup_box = RoundedFrame(form, radius=14, fill=C.BG_APP,
                                 border=C.BORDER, surface=C.BG_CARD)
        popup_box.pack(fill=tk.X, pady=(0, 14))
        popup_row = tk.Frame(popup_box, bg=C.BG_APP)
        popup_row.pack(fill=tk.X, padx=14, pady=10)
        self.lbl_popup_summary = tk.Label(
            popup_row, text="", bg=C.BG_APP, fg=C.TEXT_2, font=theme.small,
            anchor=tk.W, justify=tk.LEFT, wraplength=290)
        self.lbl_popup_summary.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_popup_settings = FlatButton(
            popup_row, "弹窗设置", self._open_popup_settings, kind="secondary",
            theme=theme, padx=12, pady=5, font=theme.small, surface=C.BG_APP)
        self.btn_popup_settings.pack(side=tk.RIGHT, padx=(8, 0))
        self._label(form, "备注（可选）").pack(anchor=tk.W, pady=(0, 4))
        self.e_note = ttk.Entry(form, width=42, font=theme.body)
        self.e_note.pack(fill=tk.X, ipady=4, pady=(0, 14))
        self.v_enabled = tk.BooleanVar(value=True)
        CheckBox(form, "立即启用此提醒", self.v_enabled, theme=theme,
                 surface=C.BG_CARD).pack(anchor=tk.W)
        btns = tk.Frame(f, bg=C.BG_CARD)
        btns.pack(fill=tk.X, padx=24, pady=16)
        FlatButton(btns, "保存提醒", self._ok, kind="primary", theme=theme,
                   padx=24, pady=8).pack(side=tk.RIGHT)
        FlatButton(btns, "取消", self.destroy, kind="secondary", theme=theme,
                   padx=18, pady=8).pack(side=tk.RIGHT, padx=(0, 8))

    def _build_plan_widgets(self, pf: tk.Widget) -> None:
        theme = self.theme
        self._r_date = tk.Frame(pf, bg=C.BG_APP)
        tk.Label(self._r_date, text="日期", bg=C.BG_APP, fg=C.TEXT_2,
                 font=theme.small).pack(side=tk.LEFT, padx=(0, 8))
        self.e_date = ttk.Entry(self._r_date, width=12, font=theme.body)
        self.e_date.pack(side=tk.LEFT, ipady=3)
        FlatButton(self._r_date, "选择", self._open_date_picker, kind="secondary",
                   theme=theme, padx=6, pady=2, font=(theme.family, 10)).pack(
                       side=tk.LEFT, padx=(4, 2))
        tk.Label(self._r_date, text="点击选择或输入 YYYY-MM-DD", bg=C.BG_APP,
                 fg=C.TEXT_3, font=theme.tiny).pack(side=tk.LEFT, padx=4)
        FlatButton(self._r_date, "今天", lambda: self._set_quick_date(0), kind="ghost",
                   theme=theme, padx=8, pady=2, font=(theme.family, 10)).pack(side=tk.LEFT, padx=2)
        FlatButton(self._r_date, "明天", lambda: self._set_quick_date(1), kind="ghost",
                   theme=theme, padx=8, pady=2, font=(theme.family, 10)).pack(side=tk.LEFT, padx=2)
        self._r_time = tk.Frame(pf, bg=C.BG_APP)
        tk.Label(self._r_time, text="时间", bg=C.BG_APP, fg=C.TEXT_2,
                 font=theme.small).pack(side=tk.LEFT, padx=(0, 8))
        self.e_time = ttk.Entry(self._r_time, width=8, font=(theme.family, 12))
        self.e_time.pack(side=tk.LEFT, ipady=3)
        FlatButton(self._r_time, "选择", self._open_time_picker, kind="secondary",
                   theme=theme, padx=6, pady=2, font=(theme.family, 10)).pack(
                       side=tk.LEFT, padx=(4, 2))
        tk.Label(self._r_time, text="点击选择或输入 HH:MM", bg=C.BG_APP,
                 fg=C.TEXT_3, font=theme.tiny).pack(side=tk.LEFT, padx=4)
        self._r_week = tk.Frame(pf, bg=C.BG_APP)
        tk.Label(self._r_week, text="星期", bg=C.BG_APP, fg=C.TEXT_2,
                 font=theme.small).pack(side=tk.LEFT, padx=(0, 8))
        self._day_vars: dict[int, tk.BooleanVar] = {}
        self._day_chips: dict[int, RoundedBadge] = {}
        self._hover_day: int | None = None
        for d in range(1, 8):
            var = tk.BooleanVar(value=False)
            self._day_vars[d] = var
            chip = RoundedBadge(
                self._r_week, text=f"周{WEEKDAY_LABELS[d]}", cursor="hand2",
                fill=C.BG_CARD, fg=C.TEXT_2, padx=10, pady=4,
                radius=12, surface=C.BG_APP, font=(theme.family, 10),
            )
            chip.pack(side=tk.LEFT, padx=2, pady=2)
            chip.bind("<Button-1>", lambda _e, day=d: self._toggle_day(day))
            chip.bind("<Enter>", lambda _e, day=d: self._set_hover_day(day))
            chip.bind("<Leave>", lambda _e: self._set_hover_day(None))
            var.trace_add("write", lambda *_a, day=d: self._refresh_day_chip(day))
            self._day_chips[d] = chip
            self._refresh_day_chip(d)
        self._r_month = tk.Frame(pf, bg=C.BG_APP)
        tk.Label(self._r_month, text="每月", bg=C.BG_APP, fg=C.TEXT_2,
                 font=self.theme.small).pack(side=tk.LEFT, padx=(0, 8))
        self.sp_day = tk.Spinbox(self._r_month, from_=1, to=31, width=5,
                                 justify=tk.CENTER, font=theme.body,
                                 bg=C.BG_CARD, fg=C.TEXT, relief=tk.FLAT,
                                 highlightthickness=1, highlightbackground=C.BORDER)
        self.sp_day.pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(self._r_month, text="日", bg=C.BG_APP, fg=C.TEXT_2,
                 font=theme.small).pack(side=tk.LEFT, padx=(0, 12))
        self._v_last = tk.BooleanVar(value=False)
        CheckBox(self._r_month, "每月最后一天", self._v_last,
                 command=self._on_last_toggle, theme=theme,
                 surface=C.BG_APP).pack(side=tk.LEFT)
        for w in (self._r_date, self._r_time, self._r_week, self._r_month):
            w.grid(in_=pf, sticky=tk.W, pady=4)

    def _toggle_day(self, day: int) -> None:
        self._day_vars[day].set(not self._day_vars[day].get())

    def _set_hover_day(self, day: int | None) -> None:
        previous = self._hover_day
        self._hover_day = day
        if previous is not None:
            self._refresh_day_chip(previous)
        if day is not None:
            self._refresh_day_chip(day)

    def _refresh_day_chip(self, day: int) -> None:
        chip = self._day_chips.get(day)
        var = self._day_vars.get(day)
        if chip is None or var is None:
            return
        on = bool(var.get())
        hovered = self._hover_day == day
        if on:
            fill, fg = (C.BRAND_DARK if hovered else C.BRAND), "#ffffff"
        elif hovered:
            fill, fg = C.BG_HOVER, C.TEXT_2
        else:
            fill, fg = C.BG_CARD, C.TEXT_2
        chip.set_content(fill=fill, fg=fg)

    @staticmethod
    def _set_entry(entry, value: str) -> None:
        entry.delete(0, tk.END)
        entry.insert(0, value)

    def _set_date_value(self, value) -> None:
        self._set_entry(self.e_date, value.isoformat() if isinstance(value, date) else value)

    def _set_time_value(self, value: str) -> None:
        self._set_entry(self.e_time, value)

    def _set_quick_date(self, delta: int) -> None:
        self._set_date_value(date.today() + timedelta(days=delta))

    def _open_date_picker(self) -> None:
        DatePicker(self, self.e_date.get(), self._set_date_value,
                   holidays=self.holidays)

    def _open_time_picker(self) -> None:
        TimePicker(self, self.e_time.get(), self._set_time_value)

    def _apply_to_ui(self) -> None:
        rem = self.reminder
        if rem is None:
            self.cb_type.current(0)
            self.e_time.insert(0, (datetime.now() + timedelta(minutes=10)).strftime("%H:%M"))
            self.e_date.insert(0, date.today().isoformat())
            self.sp_day.delete(0, tk.END)
            self.sp_day.insert(0, "1")
            self._update_popup_summary()
            return
        self.e_title.insert(0, rem.title)
        self.e_note.insert(0, rem.note)
        idx = list(RTYPE_NAMES.keys()).index(rem.rtype) if rem.rtype in RTYPE_NAMES else 0
        self.cb_type.current(idx)
        self._popup_overrides = _reminder_popup_overrides(rem)
        self.e_time.insert(0, normalize_time(rem.time) or "09:00")
        self.e_date.insert(0, rem.date or date.today().isoformat())
        for d, v in self._day_vars.items():
            v.set(d in (rem.days or []))
        self.sp_day.delete(0, tk.END)
        self.sp_day.insert(0, str(rem.day_of_month or 1))
        self._v_last.set(bool(rem.last_of_month))
        self.v_enabled.set(bool(rem.enabled))
        self._on_last_toggle()
        self._update_popup_summary()

    def _update_popup_summary(self) -> None:
        self.lbl_popup_summary.configure(
            text=_popup_summary(self._popup_overrides, self.default_popup_settings))

    def _open_popup_settings(self) -> None:
        dlg = ReminderPopupSettingsDialog(
            self, self.default_popup_settings,
            overrides=dict(self._popup_overrides), app=self.app,
            reminder_title=self.e_title.get().strip(),
        )
        self.wait_window(dlg)
        if not self.winfo_exists():
            return
        try:
            self.grab_set()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass
        if dlg.result is not None:
            self._popup_overrides = dlg.result
            self._update_popup_summary()

    def _current_type(self) -> str:
        name = self.cb_type.get()
        for k, v in RTYPE_NAMES.items():
            if v == name:
                return k
        return "once"

    def _update_plan_fields(self) -> None:
        try:
            rtype = self._current_type()
            for w in (self._r_date, self._r_time, self._r_week, self._r_month):
                try:
                    w.grid_remove()
                except Exception:
                    pass
            if rtype == "once":
                self._r_date.grid(row=0, column=0, sticky=tk.W, pady=3)
                self._r_time.grid(row=1, column=0, sticky=tk.W, pady=3)
            elif rtype == "weekly":
                self._r_time.grid(row=0, column=0, sticky=tk.W, pady=3)
                self._r_week.grid(row=1, column=0, sticky=tk.W, pady=3)
            elif rtype == "monthly":
                self._r_time.grid(row=0, column=0, sticky=tk.W, pady=3)
                self._r_month.grid(row=1, column=0, sticky=tk.W, pady=3)
            else:
                self._r_time.grid(row=0, column=0, sticky=tk.W, pady=3)
        except Exception as exc:
            log.warning("切换提醒类型失败: %s", exc)

    def _on_last_toggle(self) -> None:
        try:
            self.sp_day.config(state=tk.DISABLED if self._v_last.get() else tk.NORMAL)
        except Exception:
            pass

    def _ok(self) -> None:
        rem = Reminder.from_dict(self.reminder.to_dict()) if self.reminder else Reminder()
        rem.title = self.e_title.get().strip()
        rem.note = self.e_note.get().strip()
        rem.rtype = self._current_type()
        rem.time = normalize_time(self.e_time.get()) or rem.time
        rem.enabled = bool(self.v_enabled.get())
        overrides = self._popup_overrides
        rem.popup_style = (
            overrides.get("popup_style")
            if overrides.get("popup_style") in POPUP_STYLES else "")
        rem.popup_position = (
            overrides.get("popup_position")
            if overrides.get("popup_position") in POPUP_POSITIONS else "")
        rem.popup_topmost = (
            overrides.get("popup_topmost")
            if isinstance(overrides.get("popup_topmost"), bool) else None)
        rem.sound_enabled = (
            overrides.get("sound_enabled")
            if isinstance(overrides.get("sound_enabled"), bool) else None)
        if rem.rtype == "once":
            rem.date = self.e_date.get().strip()
            rem.days = []
        elif rem.rtype == "weekly":
            rem.days = sorted(d for d, v in self._day_vars.items() if v.get())
        elif rem.rtype == "monthly":
            try:
                rem.day_of_month = int(self.sp_day.get())
            except (ValueError, tk.TclError):
                rem.day_of_month = 1
            rem.last_of_month = bool(self._v_last.get())
        else:
            rem.days = []
        ok, msg = validate(rem)
        if not ok:
            messagebox.showwarning("请检查输入", msg, parent=self)
            return
        self.result = rem
        self.destroy()

    def _center(self, parent: tk.Widget) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = (parent.winfo_screenwidth() - w) // 2
        y = (parent.winfo_screenheight() - h) // 2 - 60
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
