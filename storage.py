# -*- coding: utf-8 -*-
"""提醒数据的 JSON 持久化：原子写入、线程安全、格式校验与自动升级。

参照 jx3-horse-monitor 的 config.py：
- DEFAULT_PAYLOAD 定义完整默认结构，旧文件缺字段时用深度合并平滑补全
- save 前做结构校验，避免写出坏数据
- 文件损坏时自动备份，不静默丢用户数据
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from pathlib import Path

from parser import Reminder, validate as validate_reminder

log = logging.getLogger(__name__)

DATA_VERSION = 1

# 完整默认结构：新增字段只要加在这里，旧数据文件会自动补全
DEFAULT_PAYLOAD = {
    "version": DATA_VERSION,
    "reminders": [],
}


class StorageError(Exception):
    """数据读写或格式错误。"""


def _deep_merge(base: dict, override: dict) -> dict:
    """把 override 合并进 base 的副本：字典递归合并，其余值直接覆盖。"""
    result = json.loads(json.dumps(base)) if base else {}
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Storage:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._items: list[Reminder] = []
        self.load()

    # ---------------- 读写 ----------------
    def load(self):
        """加载数据文件；缺失返回空列表，损坏则备份后重置。"""
        with self.lock:
            self._items = []
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.error("数据文件读取失败，已备份并重建: %s", exc)
                self._backup_broken()
                return

            if not isinstance(raw, dict):
                # 兼容早期直接把列表写在根层的格式
                raw = {"reminders": raw if isinstance(raw, list) else []}

            payload = _deep_merge(DEFAULT_PAYLOAD, raw)
            items = []
            for entry in payload.get("reminders") or []:
                if not isinstance(entry, dict):
                    continue
                try:
                    items.append(Reminder.from_dict(entry))
                except Exception as exc:
                    log.warning("跳过一条无法解析的提醒: %s", exc)
            self._items = items

            # 旧版本缺 version 字段等情况：补写一次，完成格式升级
            if raw.get("version") != DATA_VERSION:
                log.info("数据格式从 %s 升级到 %s", raw.get("version"), DATA_VERSION)
                self.save()

    def _backup_broken(self):
        """把损坏的文件改名备份，避免直接覆盖丢数据。"""
        try:
            backup = self.path.with_suffix(f".broken-{os.getpid()}.json")
            shutil.copy2(self.path, backup)
            log.info("损坏文件已备份到: %s", backup)
        except Exception as exc:
            log.warning("备份损坏文件失败: %s", exc)

    def save(self):
        """原子写入：先写临时文件再替换，避免写入中断产生半截文件。"""
        with self.lock:
            payload = {
                "version": DATA_VERSION,
                "reminders": [r.to_dict() for r in self._items],
            }
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                os.replace(tmp, self.path)
            except OSError as exc:
                raise StorageError(f"保存提醒数据失败: {exc}") from exc

    # ---------------- 查询 ----------------
    def all(self) -> list:
        with self.lock:
            return list(self._items)

    def get(self, rid):
        with self.lock:
            return next((r for r in self._items if r.id == rid), None)

    def count(self) -> int:
        with self.lock:
            return len(self._items)

    # ---------------- 修改 ----------------
    def add(self, rem):
        ok, msg = validate_reminder(rem)
        if not ok:
            raise StorageError(msg)
        with self.lock:
            self._items.append(rem)
            self.save()

    def update(self, rem):
        """整体替换同 id 的提醒；保留原有触发记录与创建时间。"""
        ok, msg = validate_reminder(rem)
        if not ok:
            raise StorageError(msg)
        with self.lock:
            for i, r in enumerate(self._items):
                if r.id == rem.id:
                    rem.last_fired = r.last_fired
                    rem.created_at = r.created_at
                    self._items[i] = rem
                    break
            else:
                # 编辑时原条目已不存在（例如被并发删除）：按新增处理
                self._items.append(rem)
            self.save()

    def remove(self, rid):
        with self.lock:
            self._items = [r for r in self._items if r.id != rid]
            self.save()

    def set_enabled(self, rid, enabled: bool):
        with self.lock:
            for r in self._items:
                if r.id == rid:
                    r.enabled = bool(enabled)
                    break
            self.save()

    def clear_all(self):
        with self.lock:
            self._items = []
            self.save()
