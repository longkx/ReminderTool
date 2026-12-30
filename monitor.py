"""后台调度：定时检查到点提醒，向界面队列推送快照与提醒事件。

照抄 jx3-horse-monitor 的 monitor.py 结构（后台线程 + 事件队列 + Notifier），
把「拉取接口/检测马驹刷新」换成「按配置里的时间计划检测提醒」。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime

from config import save_config
from notifier import Notifier
from parser import Reminder, effective_sound_enabled, fmt_plan, is_due, minute_key

log = logging.getLogger(__name__)


class Monitor:
    """在后台线程检查到点提醒，向 UI 队列推送事件。"""

    INTERVAL = 5.0  # 触发精度到分钟，5 秒轮询一次足够

    def __init__(
        self,
        config: dict,
        event_queue: queue.Queue,
    ) -> None:
        self.config = config
        self.queue = event_queue
        self.notifier = Notifier()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_update: datetime | None = None
        self.last_error: str | None = None

    def update_config(self, config: dict) -> None:
        """界面保存配置后热更新，后台下次轮询即用新数据。"""
        self.config = config

    def start(self) -> None:
        if self.running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name="reminder-monitor", daemon=True
        )
        self._thread.start()
        log.info("提醒调度线程已启动")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._thread = None
        log.info("提醒调度线程已停止")

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def reminders(self) -> list[Reminder]:
        return [Reminder.from_dict(item) for item in self.config.get("reminders", [])]

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                due = self._detect()
                self.last_update = datetime.now()
                self.last_error = None
                self.queue.put(
                    ("snapshot", self.reminders, self.last_update, None)
                )
                for rem in due:
                    self.queue.put(("due", rem))
                    self.notifier.notify(
                        rem.title,
                        fmt_plan(rem) or rem.note,
                        mode=self.config.get("notify_mode", "popup"),
                        sound_enabled=effective_sound_enabled(
                            rem, bool(self.config.get("sound_enabled", True))),
                    )
            except Exception as exc:  # noqa: BLE001 - 保证线程不因意外异常退出
                self.last_error = str(exc)
                log.exception("提醒调度循环异常")
                self.queue.put(("error", str(exc)))
            elapsed = time.monotonic() - started
            self._stop_event.wait(max(0.5, self.INTERVAL - elapsed))

    def _detect(self) -> list[Reminder]:
        """检查这一分钟到点的提醒，写回 last_fired/snooze 并返回需通知的项。"""
        now = datetime.now()
        key = minute_key(now)
        reminders = self.reminders
        due: list[Reminder] = []
        changed = False
        for rem in reminders:
            if not rem.enabled:
                continue
            if rem.snooze_until:
                try:
                    until = datetime.fromisoformat(rem.snooze_until)
                except ValueError:
                    until = None
                if until and now < until:
                    continue
                rem.snooze_until = ""
                changed = True
            if is_due(rem, now, key):
                rem.snooze_until = ""
                rem.last_fired = key
                changed = True
                due.append(rem)
        if changed:
            self.config["reminders"] = [rem.to_dict() for rem in reminders]
            save_config(self.config)
        return due
