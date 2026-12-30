# -*- coding: utf-8 -*-
"""界面设计系统：统一配色、字体、圆角卡片与按钮工厂。

全部基于 tkinter 标准控件自绘（Canvas + Frame + Label），不依赖第三方库。
"""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont

try:
    from PIL import Image, ImageDraw, ImageTk
    _PIL_AA = True
except Exception:  # 缺少 Pillow 时退回原有的多边形绘制
    _PIL_AA = False

# ---------------- 配色（浅色主题，层次分明） ----------------
class C:
    # 背景层次
    BG_APP = "#eef1f6"        # 窗口底色
    BG_CARD = "#ffffff"       # 卡片
    BG_SIDEBAR = "#1e293b"    # 顶部品牌条
    BG_HOVER = "#f1f5f9"      # 悬停
    BG_STRIPE = "#f8fafc"     # 隔行
    BG_SEL = "#dbeafe"        # 选中行
    BORDER = "#e2e8f0"        # 描边
    BORDER_SOFT = "#eef2f7"

    # 文字
    TEXT = "#0f172a"          # 主文字
    TEXT_2 = "#475569"        # 次要
    TEXT_3 = "#94a3b8"        # 弱化
    TEXT_ON_DARK = "#f8fafc"

    # 品牌 / 语义色
    BRAND = "#2563eb"
    BRAND_DARK = "#1d4ed8"
    BRAND_SOFT = "#eff6ff"
    SUCCESS = "#059669"
    SUCCESS_SOFT = "#ecfdf5"
    WARN = "#d97706"
    WARN_SOFT = "#fffbeb"
    DANGER = "#dc2626"
    DANGER_SOFT = "#fef2f2"
    MUTED = "#94a3b8"
    MUTED_SOFT = "#f1f5f9"


def pick_font() -> str:
    """挑一个系统里存在的中文字体，避免方框。"""
    try:
        available = set(tkfont.families())
    except Exception:
        return "Microsoft YaHei UI"
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI"):
        if name in available:
            return name
    return "Microsoft YaHei UI"


class Theme:
    """字体与间距常量，界面里统一引用。"""

    def __init__(self, family: str | None = None):
        self.family = family or pick_font()

    def __call__(self, size=10, weight="normal", slant="roman"):
        return (self.family, size, weight, slant) if weight != "normal" or slant != "roman" else (self.family, size)

    # 常用组合
    @property
    def h1(self):
        return (self.family, 17, "bold")

    @property
    def h2(self):
        return (self.family, 12, "bold")

    @property
    def body(self):
        return (self.family, 11)

    @property
    def small(self):
        return (self.family, 10)

    @property
    def tiny(self):
        return (self.family, 10)


def _rounded_points(x1, y1, x2, y2, r=8, steps=8):
    """生成圆角矩形路径点：四角用圆弧采样（仅作无 Pillow 时的回退）。"""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    if r <= 0:
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    points = []
    corners = (
        (x1 + r, y1 + r, 180, 270),
        (x2 - r, y1 + r, 270, 360),
        (x2 - r, y2 - r, 0, 90),
        (x1 + r, y2 - r, 90, 180),
    )
    for cx, cy, start, end in corners:
        for i in range(steps + 1):
            angle = math.radians(start + (end - start) * i / steps)
            points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


_AA_SCALE = 8          # 超采样倍率：8 倍绘制后缩小，圆角边缘有平滑过渡
_TILE_CACHE: dict = {}  # (tk, 半径, 尺寸, 填充, 描边, 线宽, 角) -> PhotoImage

try:
    _RESAMPLE = Image.Resampling.HAMMING   # 无振铃，边缘颜色干净
except AttributeError:  # 兼容旧版 Pillow
    _RESAMPLE = Image.HAMMING


def _tile_image(radius: float, size: int, fill: str, outline: str,
                width: int, corner: str):
    """生成某个角的抗锯齿圆角贴片（RGBA，圆角外侧透明）。"""
    ss = _AA_SCALE
    w = size * ss
    r = max(0.0, float(radius)) * ss
    # 画布放大到足以只包含左上角弧线，其余三边延伸到贴片之外
    big = int(math.ceil(w + r + 2 * ss))
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    box = (0, 0, big - 1, big - 1)
    if fill:
        draw.rounded_rectangle(box, radius=r, fill=fill)
    if outline and width > 0:
        draw.rounded_rectangle(
            box, radius=r, outline=outline,
            width=max(1, int(round(width * ss))))
    tile = img.crop((0, 0, w, w)).resize((size, size), _RESAMPLE)
    if corner in ("tr", "br"):
        tile = tile.transpose(Image.FLIP_LEFT_RIGHT)
    if corner in ("bl", "br"):
        tile = tile.transpose(Image.FLIP_TOP_BOTTOM)
    return tile


def _corner_photo(canvas: tk.Canvas, radius: float, fill: str, outline: str,
                  width: int, size: int, corner: str):
    if not _PIL_AA:
        return None
    key = (
        canvas.tk, round(float(radius), 2), int(size), fill or "",
        (outline or "") if width > 0 else "", int(width), corner,
    )
    photo = _TILE_CACHE.get(key)
    if photo is None:
        try:
            img = _tile_image(
                radius, size, fill, outline if width > 0 else "", width, corner)
            photo = ImageTk.PhotoImage(img, master=canvas)
        except Exception:
            return None
        _TILE_CACHE[key] = photo
    return photo


def _rounded_rect_poly(canvas: tk.Canvas, x1, y1, x2, y2, r, fill, outline,
                       width, tags):
    points = _rounded_points(x1, y1, x2, y2, r=r)
    flat = [coord for point in points for coord in point]
    item = canvas.create_polygon(flat, fill=fill, outline="", width=0, tags=tags)
    if outline and width:
        canvas.create_line(
            *flat, flat[0], flat[1], fill=outline, width=width,
            capstyle=tk.ROUND, joinstyle=tk.ROUND, tags=tags,
        )
    return item


def rounded_rect(canvas: tk.Canvas, x1, y1, x2, y2, r=8, **kw):
    """在 Canvas 上画抗锯齿圆角矩形，返回首个 item id。

    圆角用 Pillow 超采样贴片绘制（四角缓存复用），主体与直边描边仍用
    Canvas 原生矩形；无 Pillow 时回退为多边形路径。
    """
    fill = kw.pop("fill", "")
    outline = kw.pop("outline", "")
    width = kw.pop("width", 1)
    tags = kw.pop("tags", None)
    tags = tags or ()
    if not _PIL_AA:
        return _rounded_rect_poly(
            canvas, x1, y1, x2, y2, r, fill, outline, width, tags)
    X1, Y1, X2, Y2 = (int(round(v)) for v in (x1, y1, x2, y2))
    if X2 <= X1 or Y2 <= Y1:
        return None
    r = max(0.0, min(float(r), (X2 - X1) / 2.0, (Y2 - Y1) / 2.0))
    T = int(math.ceil(r)) + 1
    bw = max(0, int(width)) if outline and width else 0
    xa, xb = X1 + T - 1, X2 - T + 1
    ya, yb = Y1 + T - 1, Y2 - T + 1
    items = []
    # 中间横向/纵向填充带（与四角贴片重叠 1px，避免接缝）
    if fill:
        if yb >= ya:
            items.append(canvas.create_rectangle(
                X1, ya, X2, yb, fill=fill, outline="", width=0, tags=tags))
        if xb >= xa:
            items.append(canvas.create_rectangle(
                xa, Y1, xb, Y2, fill=fill, outline="", width=0, tags=tags))
    # 直边描边
    if bw:
        if xb >= xa:
            items.append(canvas.create_rectangle(
                xa, Y1, xb, Y1 + bw - 1, fill=outline, outline="", width=0, tags=tags))
            items.append(canvas.create_rectangle(
                xa, Y2 - bw + 1, xb, Y2, fill=outline, outline="", width=0, tags=tags))
        if yb >= ya:
            items.append(canvas.create_rectangle(
                X1, ya, X1 + bw - 1, yb, fill=outline, outline="", width=0, tags=tags))
            items.append(canvas.create_rectangle(
                X2 - bw + 1, ya, X2, yb, fill=outline, outline="", width=0, tags=tags))
    # 四角抗锯齿贴片最后绘制，覆盖在填充带之上
    for corner, px, py in (
        ("tl", X1, Y1),
        ("tr", X2 - T + 1, Y1),
        ("bl", X1, Y2 - T + 1),
        ("br", X2 - T + 1, Y2 - T + 1),
    ):
        photo = _corner_photo(canvas, r, fill, outline, bw, T, corner)
        if photo is not None:
            items.append(canvas.create_image(
                px, py, anchor=tk.NW, image=photo, tags=tags))
    return items[0] if items else None


def _surface_color(widget: tk.Misc, fallback: str = C.BG_APP) -> str:
    """取父容器背景，确保圆角外侧与页面底色自然衔接。"""
    if isinstance(widget, (RoundedFrame, RoundedBadge)):
        return widget.fill
    try:
        return str(widget.cget("bg"))
    except Exception:
        return fallback


class RoundedFrame(tk.Frame):
    """带 Canvas 圆角背景的容器，子控件仍可直接 pack/grid。"""

    def __init__(self, parent, radius=14, fill=C.BG_CARD, border=C.BORDER,
                 surface=None, **kw):
        self.radius = max(0, int(radius))
        self.fill = fill
        self.border = border
        self._surface = surface if surface is not None else _surface_color(parent)
        kw.pop("bg", None)
        kw.pop("highlightthickness", None)
        kw.pop("highlightbackground", None)
        kw.pop("highlightcolor", None)
        super().__init__(parent, bg=self._surface, highlightthickness=0, bd=0, **kw)
        canvas_kw = {
            "bg": self._surface, "highlightthickness": 0, "bd": 0, "takefocus": 0,
        }
        if kw.get("cursor"):
            canvas_kw["cursor"] = kw["cursor"]
        self._canvas = tk.Canvas(self, **canvas_kw)
        self._canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        self._canvas.bind("<Configure>", self._redraw)
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None):
        c = self._canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 2 or h <= 2:
            w, h = self.winfo_width(), self.winfo_height()
        if w <= 2 or h <= 2:
            return
        c.delete("round_bg")
        r = min(self.radius, w / 2 - 0.5, h / 2 - 0.5)
        rounded_rect(
            c, 1, 1, w - 1, h - 1, r=r, fill=self.fill,
            outline=self.border or "", width=1 if self.border else 0,
            tags="round_bg",
        )
        c.tag_lower("round_bg")

    def set_fill(self, color: str):
        self.fill = color
        self._redraw()

    def set_border(self, color: str):
        self.border = color
        self._redraw()

    def set_surface(self, color: str):
        self._surface = color
        tk.Frame.configure(self, bg=color)
        self._canvas.configure(bg=color)
        self._redraw()

    def bind(self, sequence=None, func=None, add=None):
        # 圆角背景 Canvas 会盖住 Frame 的空白区，把交互事件同步给它。
        if sequence is None:
            return super().bind()
        if self._canvas is not None:
            try:
                self._canvas.bind(sequence, func, add)
            except tk.TclError:
                pass
        return super().bind(sequence, func, add)


class RoundedBadge(tk.Canvas):
    """圆角胶囊徽章/标签，支持自定义填充色、文字色和点击区域。"""

    def __init__(self, parent, text="", fill=C.BG_HOVER, fg=C.TEXT_2,
                 font=None, padx=10, pady=2, radius=None, surface=None, **kw):
        self._text = str(text)
        self.fill = fill
        self.fg = fg
        self._font = font or ("Microsoft YaHei UI", 10)
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._surface = surface if surface is not None else _surface_color(parent)
        super().__init__(parent, bg=self._surface, highlightthickness=0, bd=0,
                         takefocus=0, **kw)
        self._measure()
        self._redraw()

    @property
    def text(self) -> str:
        return self._text

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "bg":
            return self.fill
        return super().cget(key)

    def _measure(self):
        font_obj = tkfont.Font(font=self._font)
        lines = self._text.split("\n") or [""]
        text_w = max(font_obj.measure(line) for line in lines)
        text_h = font_obj.metrics("linespace") * len(lines)
        self._cw = max(1, text_w + self._padx * 2)
        self._ch = max(1, text_h + self._pady * 2)
        self.configure(width=self._cw, height=self._ch)

    def _redraw(self):
        w, h = self._cw, self._ch
        self.delete("all")
        r = self._radius if self._radius is not None else h / 2
        r = min(r, w / 2, h / 2)
        rounded_rect(self, 0, 0, w, h, r=r,
                     fill=self.fill, outline="", width=0)
        self.create_text(w / 2, h / 2, text=self._text, font=self._font,
                         fill=self.fg, justify="center")

    def set_fill(self, color: str):
        self.fill = color
        self._redraw()

    def set_fg(self, color: str):
        self.fg = color
        self._redraw()

    def set_surface(self, color: str):
        self._surface = color
        super().configure(bg=color)

    def set_content(self, text=None, fill=None, fg=None):
        redraw = False
        if text is not None and str(text) != self._text:
            self._text = str(text)
            self._measure()
            redraw = True
        if fill is not None:
            self.fill = fill
            redraw = True
        if fg is not None:
            self.fg = fg
            redraw = True
        if redraw:
            self._redraw()


class Pill(RoundedBadge):
    """胶囊徽章：状态标签用。"""

    STYLES = {
        "ok": (C.SUCCESS, C.SUCCESS_SOFT),
        "off": (C.MUTED, C.MUTED_SOFT),
        "expired": (C.TEXT_3, C.MUTED_SOFT),
        "warn": (C.WARN, C.WARN_SOFT),
        "brand": (C.BRAND, C.BRAND_SOFT),
    }

    def __init__(self, parent, text="", kind="ok", fonts=None, **kw):
        fg, bg = self.STYLES.get(kind, self.STYLES["brand"])
        super().__init__(parent, text=text, fill=bg, fg=fg,
                         font=(fonts or "Microsoft YaHei UI", 10),
                         padx=10, pady=2, radius=10, **kw)


class Card(RoundedFrame):
    """圆角卡片容器（白色填充 + 1px 描边）。"""

    def __init__(self, parent, radius=16, bg=C.BG_CARD, border=C.BORDER, **kw):
        kw.pop("surface", None)
        super().__init__(parent, radius=radius, fill=bg, border=border, **kw)


class FlatButton(tk.Canvas):
    """圆角扁平按钮：支持 primary / secondary / danger / ghost 与悬停/禁用状态。"""

    def __init__(self, parent, text, command, kind="secondary", theme=None,
                 padx=14, pady=6, font=None, width=None, radius=None,
                 surface=None, border=None):
        self.theme = theme
        self.kind = kind
        self.command = command
        self._enabled = True
        self._chover = False
        self._text = str(text)
        self._font = font or (theme.h2 if theme else ("Microsoft YaHei UI", 10))
        self._padx = padx
        self._pady = pady
        self._fixed_width = None
        if width:
            font_obj = tkfont.Font(font=self._font)
            self._fixed_width = max(1, int(width)) * max(1, font_obj.measure("0"))
        self._surface = surface if surface is not None else _surface_color(parent)
        self._pal = self._palette(kind)
        self._border = border if border is not None else self._pal.get("border", "")
        self._radius = 6 if radius is None else radius
        self._measure()
        super().__init__(parent, width=self._cw, height=self._ch, bg=self._surface,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self._draw()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    @property
    def text(self) -> str:
        return self._text

    def cget(self, key):
        if key == "text":
            return self._text
        return super().cget(key)

    @staticmethod
    def _palette(kind):
        return {
            "primary": {
                "bg": C.BRAND, "fg": "#ffffff", "hover": C.BRAND_DARK,
                "border": C.BRAND_DARK, "hover_border": C.BRAND_DARK,
                "disabled_bg": "#bfdbfe", "disabled_fg": "#ffffff",
                "disabled_border": "#bfdbfe",
            },
            "secondary": {
                "bg": C.BG_CARD, "fg": C.TEXT_2, "hover": C.BG_HOVER,
                "border": "#cbd5e1", "hover_border": "#94a3b8",
                "disabled_bg": C.BG_HOVER, "disabled_fg": "#b6c2d4",
                "disabled_border": "#d5dde8",
            },
            "danger": {
                "bg": C.DANGER_SOFT, "fg": C.DANGER, "hover": "#fee2e2",
                "border": "#fca5a5", "hover_border": "#f87171",
                "disabled_bg": C.BG_CARD, "disabled_fg": "#cbd5e1",
                "disabled_border": "#fecaca",
            },
            "ghost": {
                "bg": C.BG_APP, "fg": C.TEXT_2, "hover": C.BG_HOVER,
                "border": C.BG_APP, "hover_border": "#cbd5e1",
                "disabled_bg": C.BG_APP, "disabled_fg": "#cbd5e1",
                "disabled_border": C.BG_APP,
            },
        }.get(kind, {
            "bg": C.BG_CARD, "fg": C.TEXT_2, "hover": C.BG_HOVER,
            "border": C.BORDER, "hover_border": "#cbd5e1",
            "disabled_bg": C.BG_CARD, "disabled_fg": "#cbd5e1",
            "disabled_border": C.BORDER,
        })

    def _measure(self):
        font_obj = tkfont.Font(font=self._font)
        lines = self._text.split("\n") or [""]
        text_w = max(font_obj.measure(line) for line in lines)
        text_h = font_obj.metrics("linespace") * len(lines)
        base_w = self._fixed_width if self._fixed_width else text_w
        self._cw = max(1, base_w + self._padx * 2)
        self._ch = max(1, text_h + self._pady * 2)

    def _active_palette(self):
        pal = self._pal
        if not self._enabled:
            return pal["disabled_bg"], pal["disabled_fg"], pal.get("disabled_border", self._border)
        if self._chover:
            return pal["hover"], pal["fg"], pal.get("hover_border", self._border)
        return pal["bg"], pal["fg"], self._border

    def _draw(self):
        self.configure(width=self._cw, height=self._ch, bg=self._surface)
        self.delete("all")
        bg, fg, border = self._active_palette()
        r = self._radius if self._radius is not None else self._ch / 2
        r = min(r, self._cw / 2 - 0.5, self._ch / 2 - 0.5)
        rounded_rect(self, 1, 1, self._cw - 1, self._ch - 1, r=r,
                     fill=bg, outline=border or "", width=1 if border else 0)
        self.create_text(self._cw / 2, self._ch / 2, text=self._text,
                         font=self._font, fill=fg, justify="center")

    def _on_enter(self, _=None):
        if self._enabled:
            self._chover = True
            self._draw()

    def _on_leave(self, _=None):
        self._chover = False
        self._draw()

    def _on_click(self, _=None):
        if self._enabled and self.command:
            self.command()

    def set_enabled(self, on: bool):
        self._enabled = bool(on)
        self.configure(cursor="hand2" if on else "arrow")
        self._draw()

    def set_text(self, text):
        self._text = str(text)
        self._measure()
        self._draw()

    def set_surface(self, color: str):
        self._surface = color
        self._draw()


class CheckBox(tk.Canvas):
    """圆角复选框：Canvas 自绘，替代 clam 主题下带 X 的原生 Checkbutton。"""

    def __init__(self, parent, text, variable, command=None, theme=None,
                 surface=None, font=None, padx=0, pady=4):
        self.variable = variable
        self.command = command
        self._text = str(text)
        self._font = font or (theme.small if theme else ("Microsoft YaHei UI", 10))
        self._surface = surface if surface is not None else _surface_color(parent)
        self._box = 16
        self._gap = 8
        self._padx = padx
        self._pady = pady
        self._hover = False
        self._enabled = True
        font_obj = tkfont.Font(font=self._font)
        text_w = font_obj.measure(self._text)
        linespace = font_obj.metrics("linespace")
        self._cw = self._padx * 2 + 1 + self._box + self._gap + text_w + 1
        self._ch = max(self._box, linespace) + self._pady * 2
        super().__init__(parent, width=self._cw, height=self._ch, bg=self._surface,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self._trace_name = self.variable.trace_add("write", self._on_var_change)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    @property
    def text(self) -> str:
        return self._text

    def cget(self, key):
        if key == "text":
            return self._text
        return super().cget(key)

    def get(self) -> bool:
        return bool(self.variable.get())

    def set(self, value: bool) -> None:
        self.variable.set(bool(value))

    def _draw(self):
        self.delete("all")
        x1 = self._padx + 1
        y1 = (self._ch - self._box) / 2
        x2 = x1 + self._box
        y2 = y1 + self._box
        checked = bool(self.variable.get())
        if not self._enabled:
            fill, border, check, fg = C.BG_HOVER, C.BORDER, C.TEXT_3, C.TEXT_3
        elif checked:
            fill = C.BRAND_DARK if self._hover else C.BRAND
            border = fill
            check, fg = "#ffffff", C.TEXT
        else:
            fill, border = C.BG_CARD, (C.BRAND if self._hover else "#cbd5e1")
            check, fg = "#ffffff", C.TEXT
        rounded_rect(self, x1, y1, x2, y2, r=4, fill=fill, outline=border, width=1)
        if checked:
            self.create_line(
                x1 + 4, y1 + 8.4, x1 + 7, y1 + 11.2, x1 + 12, y1 + 5.4,
                fill=check, width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        self.create_text(x2 + self._gap, self._ch / 2, text=self._text,
                         font=self._font, fill=fg, anchor=tk.W)

    def _on_var_change(self, *_args):
        try:
            if self.winfo_exists():
                self._draw()
        except tk.TclError:
            pass

    def _on_enter(self, _=None):
        if self._enabled:
            self._hover = True
            self._draw()

    def _on_leave(self, _=None):
        self._hover = False
        self._draw()

    def _on_click(self, _=None):
        if not self._enabled:
            return
        self.variable.set(not bool(self.variable.get()))
        if self.command:
            self.command()

    def set_enabled(self, on: bool) -> None:
        self._enabled = bool(on)
        self.configure(cursor="hand2" if on else "arrow")
        self._draw()

    def _on_destroy(self, event=None):
        if event is not None and event.widget is not self:
            return
        try:
            self.variable.trace_remove("write", self._trace_name)
        except (tk.TclError, ValueError):
            pass
