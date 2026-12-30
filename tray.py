"""系统托盘：图标、右键菜单与线程安全的事件回传。

照抄 jx3-horse-monitor 的 tray.py（pystray）：回调运行在 pystray 自己的线程，
不能直接操作 tkinter 控件，因此统一把动作名放进界面队列，由主线程轮询后执行。
"""
from __future__ import annotations

import threading
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

try:
    import pystray
    PYSTRAY_AVAILABLE = True
except Exception:  # pragma: no cover - 取决于运行环境
    PYSTRAY_AVAILABLE = False

C_HEADER = "#2563eb"
C_ACCENT = "#f59e0b"
FONT_PATHS = (
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
)


def make_icon(size: int = 64) -> Image.Image:
    """生成托盘图标：蓝色圆角底 + 白色「铃」字，右上角橙点作状态灯。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=size // 6, fill=C_HEADER
    )
    draw.ellipse(
        [size * 0.68, size * 0.11, size * 0.89, size * 0.32], fill=C_ACCENT
    )
    font = None
    for path in FONT_PATHS:
        try:
            font = ImageFont.truetype(path, int(size * 0.56))
            break
        except OSError:
            continue
    if font is not None:
        text = "铃"
        box = draw.textbbox((0, 0), text, font=font)
        x = (size - (box[2] - box[0])) / 2 - box[0]
        y = (size - (box[3] - box[1])) / 2 - box[1] - size * 0.03
        draw.text((x, y), text, font=font, fill="#FFFFFF")
    else:  # pragma: no cover - 极少数无中文字体的环境
        draw.ellipse(
            [size * 0.22, size * 0.22, size * 0.78, size * 0.78],
            outline="#FFFFFF", width=max(2, size // 16),
        )
    return img


class TrayIcon:
    """在独立线程运行托盘图标；菜单动作通过 enqueue 交给主线程。"""

    def __init__(
        self,
        enqueue: Callable[[tuple], None],
        title: str = "提醒小工具",
    ) -> None:
        self.enqueue = enqueue
        self.title = title
        self.icon: object | None = None
        self._silent = False

    @property
    def available(self) -> bool:
        return True  # pystray 已随打包内置

    def start(self) -> None:
        if self.icon is not None:
            return
        try:
            self.icon = pystray.Icon(
                "reminder_tool",
                make_icon(),
                self.title,
                menu=self._build_menu(),
            )
            threading.Thread(target=self._run, name="tray-icon", daemon=True).start()
        except Exception as exc:  # noqa: BLE001 - 托盘不可用时不影响主程序
            self.icon = None
            print("托盘启动失败:", exc)

    def _run(self) -> None:
        try:
            self.icon.run()  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            print("托盘线程异常:", exc)

    def stop(self) -> None:
        if self.icon is None:
            return
        try:
            self.icon.stop()  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
        self.icon = None

    def _act(self, name: str):
        def handler(_icon: object, _item: object) -> None:
            self.enqueue(("tray_action", name))
        return handler

    def _build_menu(self):
        return pystray.Menu(
            pystray.MenuItem("显示主窗口", self._act("show"), default=True),
            pystray.MenuItem(
                "静默模式（关闭通知和声音）",
                self._act("toggle_silent"),
                checked=lambda _item: self._silent,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._act("quit")),
        )

    def set_silent(self, value: bool) -> None:
        self._silent = bool(value)
        if self.icon is not None:
            try:
                self.icon.update_menu()  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                pass

    def set_status(self, text: str) -> None:
        self.title = text
        if self.icon is not None:
            try:
                self.icon.title = text  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                pass

    def notify(self, message: str, title: str = "提醒小工具") -> None:
        if self.icon is None:
            return
        try:
            self.icon.notify(message, title)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
