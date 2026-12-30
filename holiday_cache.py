# -*- coding: utf-8 -*-
"""中国节假日缓存：启动时拉取年度数据，工作日判断只读本地缓存。

数据源为 timor.tech 免费节假日 API，包含国务院公布的放假与调休安排。
网络失败、缓存缺失或未覆盖的年份，一律回退到“周一到周五”。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen

from config import APP_DIR
from parser import WORKDAY_DAYS

API_URL = "https://timor.tech/api/holiday/year/{year}/"
CACHE_PATH = APP_DIR / "holidays.json"
TIMEOUT = 5
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HolidayInfo:
    """某一天的节假日展示信息；holiday=True 为放假，False 为调休补班。"""

    name: str
    holiday: bool
    wage: int | None = None
    after: bool | None = None
    target: str = ""

    @property
    def kind(self) -> str:
        return "holiday" if self.holiday else "makeup"

    @property
    def status(self) -> str:
        return "放假" if self.holiday else "补班"

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "holiday": self.holiday,
            "wage": self.wage,
            "after": self.after,
            "target": self.target,
        }


class HolidayCache:
    """本地节假日缓存；days 存“是否工作日”，details 存展示信息。"""

    def __init__(self, path: Path | str = CACHE_PATH) -> None:
        self.path = Path(path)
        self.days: dict[str, bool] = {}
        self.details: dict[str, HolidayInfo] = {}
        self.years: set[int] = set()
        self.updated_at = ""
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        self.updated_at = str(raw.get("updated_at", ""))
        for year, payload in (raw.get("years") or {}).items():
            if not isinstance(payload, dict) or not isinstance(payload.get("days"), dict):
                continue
            try:
                year_int = int(year)
            except (TypeError, ValueError):
                continue
            if year_int < 2000:
                continue
            self.years.add(year_int)
            covered: list[str] = []
            for day, is_workday in payload["days"].items():
                if not isinstance(day, str) or not isinstance(is_workday, bool):
                    continue
                try:
                    date.fromisoformat(day)
                except ValueError:
                    continue
                self.days[day] = is_workday
                covered.append(day)
            raw_details = payload.get("details")
            if isinstance(raw_details, dict):
                for day, item in raw_details.items():
                    info = self._info_from_item(day, item)
                    if info is not None:
                        self.details[day] = info
            # 兼容旧缓存：只有布尔值时仍显示通用的“休/班”标记。
            for day in covered:
                if day not in self.details:
                    self.details[day] = HolidayInfo(
                        name="节假日" if not self.days[day] else "补班",
                        holiday=not self.days[day],
                    )

    @staticmethod
    def _info_from_item(day: object, item: object) -> HolidayInfo | None:
        if not isinstance(day, str) or not isinstance(item, dict):
            return None
        try:
            date.fromisoformat(day)
        except ValueError:
            return None
        holiday = bool(item.get("holiday"))
        name = str(item.get("name") or "").strip()
        if not name:
            name = "节假日" if holiday else "补班"
        wage = item.get("wage")
        after = item.get("after")
        target = str(item.get("target") or "").strip()
        return HolidayInfo(
            name=name,
            holiday=holiday,
            wage=wage if isinstance(wage, int) else None,
            after=after if isinstance(after, bool) else None,
            target=target,
        )

    def _save(self) -> None:
        payload: dict[str, object] = {
            "updated_at": self.updated_at,
            "years": {},
        }
        years = payload["years"]
        assert isinstance(years, dict)
        for year in sorted(self.years):
            days = {
                day: value for day, value in self.days.items()
                if day.startswith(f"{year}-")
            }
            details = {
                day: self.details[day].to_dict()
                for day in sorted(days)
                if day in self.details
            }
            years[str(year)] = {"days": days, "details": details}
        try:
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            log.warning("节假日缓存写入失败: %s", exc)

    def apply_year(self, year: int, payload: dict) -> None:
        """把一年的 API 响应写入内存缓存（便于离线测试）。"""
        if payload.get("code") != 0:
            raise ValueError(f"节假日 API 返回异常: {payload.get('code')}")
        entries = payload.get("holiday")
        if not isinstance(entries, dict):
            raise ValueError("节假日 API 响应缺少 holiday 数据")
        for item in entries.values():
            if not isinstance(item, dict):
                continue
            day = str(item.get("date", ""))
            info = self._info_from_item(day, item)
            if info is None:
                continue
            # holiday=true 表示放假；false 表示调休补班，需要上班
            self.days[day] = not info.holiday
            self.details[day] = info
        self.years.add(int(year))

    def refresh(self, years: list[int] | None = None) -> bool:
        """拉取年度数据；返回是否至少成功更新了一年。"""
        today = date.today()
        if years is None:
            years = [today.year]
            if today.month >= 11:
                years.append(today.year + 1)
        updated = False
        for year in years:
            try:
                request = Request(
                    API_URL.format(year=year),
                    headers={"User-Agent": "ReminderTool/1.0"},
                )
                with urlopen(request, timeout=TIMEOUT) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.apply_year(year, payload)
                updated = True
            except Exception as exc:  # noqa: BLE001 - 网络异常不能影响主程序
                log.warning("节假日数据获取失败(%s): %s", year, exc)
        if updated:
            self.updated_at = datetime.now().isoformat(timespec="seconds")
            self._save()
        return updated

    def refresh_async(self, years: list[int] | None = None) -> None:
        Thread(target=self.refresh, args=(years,), name="holiday-cache", daemon=True).start()

    def get_info(self, day: date) -> HolidayInfo | None:
        """返回日期的节假日展示信息；未收录的日期返回 None。"""
        key = day.isoformat()
        info = self.details.get(key)
        if info is not None:
            return info
        value = self.days.get(key)
        if value is None:
            return None
        return HolidayInfo(
            name="节假日" if not value else "补班",
            holiday=not value,
        )

    def is_workday(self, day: date) -> bool:
        """优先查缓存，未覆盖的日期回退到周一到周五。"""
        value = self.days.get(day.isoformat())
        if value is None:
            return day.isoweekday() in WORKDAY_DAYS
        return bool(value)
