# -*- coding: utf-8 -*-
"""后台调度线程：轮询检查有没有到点的提醒，把结果放进队列交给主界面弹出。"""
from __future__ import annotations

import threading
from datetime import datetime

from parser import is_due, minute_key


class Scheduler(threading.Thread):
    INTERVAL = 5.0  # 触发精度到分钟，5 秒轮询一次足够

    def __init__(self, storage, queue, interval=INTERVAL):
        super().__init__(daemon=True, name="reminder-scheduler")
        self.storage = storage
        self.queue = queue
        self.interval = interval
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:  # 调度线程绝不能因异常退出
                try:
                    self.queue.put(("error", str(e)))
                except Exception:
                    pass
            self._stop.wait(self.interval)

    def _tick(self):
        now = datetime.now()
        key = minute_key(now)
        due = []
        changed = False
        for rem in self.storage.all():
            if not rem.enabled:
                continue
            # “稍后提醒”还没到期 → 本轮跳过（也不记录触发）
            if rem.snooze_until:
                try:
                    until = datetime.fromisoformat(rem.snooze_until)
                except ValueError:
                    until = None
                if until and now < until:
                    continue
            if is_due(rem, now, key):
                rem.snooze_until = ""
                rem.last_fired = key
                changed = True
                due.append(rem)
        if changed:
            self.storage.save()  # 把 last_fired / snooze 清除落盘
        if due:
            self.queue.put(("due", due))
