"""提醒提示音封装。

按要求提醒不再调用 Windows 系统通知：应用内弹窗由 ui.py 统一渲染，
这里只负责在非静默模式下按配置播放提示音。
"""
from __future__ import annotations

import threading

try:
    import winsound
    WINSOUND_AVAILABLE = True
except Exception:  # pragma: no cover
    WINSOUND_AVAILABLE = False


class Notifier:
    """提醒提示音：不发送系统 toast，不直接弹窗。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def notify(
        self,
        title: str = "",
        message: str = "",
        mode: str = "popup",
        sound_enabled: bool = True,
    ) -> None:
        del title, message  # 保留参数兼容旧调用；弹窗内容由界面队列处理
        if mode == "off" or not sound_enabled:
            return
        with self._lock:
            self._beep()

    def _beep(self) -> None:
        if not WINSOUND_AVAILABLE:
            return
        try:
            winsound.PlaySound(
                "SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC
            )
        except Exception:
            try:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except Exception:
                pass
