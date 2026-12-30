# -*- coding: utf-8 -*-
"""提醒数据模型：类型定义、字段校验、触发判断、下次触发时间计算。纯标准库，无第三方依赖。"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, time as dtime, timedelta
from typing import Callable

from config import POPUP_POSITIONS, POPUP_STYLES

# 提醒类型 → 中文名（界面下拉框用）
RTYPE_NAMES = {
    "once": "一次性",
    "daily": "每天",
    "weekly": "每周（点选星期）",
    "monthly": "每月固定日期",
    "workday": "工作日（节假日/调休）",
    "offday": "非工作日（节假日/调休）",
}

# 星期：1=周一 … 7=周日（isoweekday 约定）
WEEKDAY_LABELS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日"}
WORKDAY_DAYS = (1, 2, 3, 4, 5)
OFFDAY_DAYS = (6, 7)

# 工作日判断 provider：由启动流程注入节假日缓存；未注入时回退周一到周五。
_WORKDAY_PROVIDER: Callable[[date], bool | None] | None = None


def set_workday_provider(provider: Callable[[date], bool | None] | None) -> None:
    """注入工作日判断函数；传 None 恢复内置的周一到周五逻辑。"""
    global _WORKDAY_PROVIDER
    _WORKDAY_PROVIDER = provider


def is_workday(day: date) -> bool:
    """判断某天是否工作日，优先使用注入的节假日数据。"""
    if _WORKDAY_PROVIDER is not None:
        try:
            value = _WORKDAY_PROVIDER(day)
            if value is not None:
                return bool(value)
        except Exception:  # noqa: BLE001 - provider 异常时回退本地规则
            pass
    return day.isoweekday() in WORKDAY_DAYS


_TIME_RE = re.compile(r"^(\d{1,2}):(\d{1,2})$")


def parse_time(s: str):
    """把 'HH:MM'（允许 H/M 一位数）解析为当天分钟数；非法返回 None。"""
    m = _TIME_RE.match((s or "").strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def normalize_time(s: str):
    """把 '9:5' 规范成 '09:05'；非法返回 None。"""
    mins = parse_time(s)
    if mins is None:
        return None
    return f"{mins // 60:02d}:{mins % 60:02d}"


def parse_date(s: str):
    """把 'YYYY-MM-DD' 解析为 date；非法返回 None。"""
    parts = (s or "").strip().split("-")
    if len(parts) != 3:
        return None
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return None


def minute_key(dt: datetime) -> str:
    """某一分钟的唯一标识，用于防止同一分钟重复触发。"""
    return dt.strftime("%Y-%m-%d %H:%M")


def last_day_of_month(y: int, m: int) -> int:
    """某年某月的天数（1~31）。"""
    if m == 12:
        return (date(y + 1, 1, 1) - timedelta(days=1)).day
    return (date(y, m + 1, 1) - timedelta(days=1)).day


@dataclass
class Reminder:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = ""
    rtype: str = "once"                 # once/daily/weekly/monthly/workday/offday
    note: str = ""
    time: str = "09:00"                 # "HH:MM"
    date: str = ""                      # "YYYY-MM-DD"，仅 once
    days: list = field(default_factory=list)   # [1..7]，仅 weekly
    day_of_month: int = 1               # 1..31，仅 monthly
    last_of_month: bool = False         # True = 每月最后一天，仅 monthly
    popup_style: str = ""               # "" = 跟随默认；card / compact / banner
    popup_position: str = ""            # "" = 跟随默认；top_left / ... / bottom_right
    popup_topmost: bool | None = None   # None = 跟随默认；True / False 单独指定
    sound_enabled: bool | None = None   # None = 跟随默认；True / False 单独指定
    enabled: bool = True
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    last_fired: str = ""                # 最近一次触发过的分钟 key（YYYY-MM-DD HH:MM）
    snooze_until: str = ""              # “稍后提醒”临时截止时间（ISO 字符串，不持久化为计划）

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d or {})
        if not isinstance(d.get("days"), list):
            d["days"] = []
        keys = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in keys})


def validate(rem: Reminder):
    """返回 (是否合法, 错误信息)。"""
    if not rem.title.strip():
        return False, "标题不能为空"
    if rem.rtype not in RTYPE_NAMES:
        return False, "未知的提醒类型"
    if rem.rtype == "once" and parse_date(rem.date) is None:
        return False, "日期格式应为 YYYY-MM-DD，例如 2026-12-25"
    if parse_time(rem.time) is None:
        return False, "时间格式应为 HH:MM，例如 09:30"
    if rem.rtype == "weekly" and not any(d in WEEKDAY_LABELS for d in rem.days):
        return False, "每周提醒至少要勾选一天"
    if rem.rtype == "monthly" and not (rem.last_of_month or 1 <= rem.day_of_month <= 31):
        return False, "每月日期应在 1 ~ 31 之间"
    if rem.popup_style not in ("",) + tuple(POPUP_STYLES):
        return False, "弹窗样式无效"
    if rem.popup_position not in ("",) + tuple(POPUP_POSITIONS):
        return False, "弹窗位置无效"
    if rem.popup_topmost is not None and not isinstance(rem.popup_topmost, bool):
        return False, "置顶设置无效"
    if rem.sound_enabled is not None and not isinstance(rem.sound_enabled, bool):
        return False, "提示音设置无效"
    return True, ""


def effective_sound_enabled(rem: Reminder, default: bool = True) -> bool:
    """单条提醒指定了提示音开关则用独立值，否则跟随全局默认。"""
    value = getattr(rem, "sound_enabled", None)
    return value if isinstance(value, bool) else bool(default)


def is_due(rem: Reminder, now: datetime, now_key: str) -> bool:
    """当前所在的这一分钟，该提醒是否应该触发。（“稍后提醒”的判断由调度线程负责）"""
    if not rem.enabled:
        return False
    if rem.last_fired == now_key:
        return False
    mins = parse_time(rem.time)
    if mins is None or now.hour * 60 + now.minute != mins:
        return False
    if rem.rtype == "once":
        return rem.date == now.strftime("%Y-%m-%d")
    if rem.rtype == "daily":
        return True
    wd = now.isoweekday()
    if rem.rtype == "weekly":
        return wd in rem.days
    if rem.rtype == "workday":
        return is_workday(now.date())
    if rem.rtype == "offday":
        return not is_workday(now.date())
    if rem.rtype == "monthly":
        if rem.last_of_month:
            return now.day == last_day_of_month(now.year, now.month)
        # 超过当月天数的日期（如 2 月 31 日）按当月最后一天触发
        return now.day == min(rem.day_of_month, last_day_of_month(now.year, now.month))
    return True


def next_fire(rem: Reminder, now: datetime):
    """计算下一次触发时间；未来不会再触发（如已过期的一次性提醒）返回 None。"""
    if not rem.enabled:
        return None
    mins = parse_time(rem.time)
    if mins is None:
        return None
    t = dtime(mins // 60, mins % 60)

    if rem.rtype == "once":
        d = parse_date(rem.date)
        if d is None:
            return None
        dt = datetime.combine(d, t)
        return dt if dt >= now else None

    if rem.rtype == "daily":
        dt = datetime.combine(now.date(), t)
        return dt if dt >= now else dt + timedelta(days=1)

    if rem.rtype in ("workday", "offday"):
        # 节假日可能连续多天，向后多找一个月更稳妥
        for i in range(31):
            d = now.date() + timedelta(days=i)
            work = is_workday(d)
            hit = work if rem.rtype == "workday" else not work
            if hit:
                dt = datetime.combine(d, t)
                if dt >= now:
                    return dt
        return None

    if rem.rtype == "weekly":
        want = [d for d in rem.days if d in WEEKDAY_LABELS]
    else:  # monthly
        y, m = now.year, now.month
        for _ in range(13):  # 往后最多找 13 个月，必能定位
            lday = last_day_of_month(y, m)
            day = lday if rem.last_of_month else min(rem.day_of_month, lday)
            dt = datetime.combine(date(y, m, day), t)
            if dt >= now:
                return dt
            m += 1
            if m > 12:
                m, y = 1, y + 1
        return None

    # 周类：未来 8 天里必有命中
    for i in range(8):
        d = now.date() + timedelta(days=i)
        if d.isoweekday() in want:
            dt = datetime.combine(d, t)
            if dt >= now:
                return dt
    return None


def fmt_plan(rem: Reminder) -> str:
    """把提醒计划渲染成一段可读文字，用于列表与弹窗展示。"""
    tm = normalize_time(rem.time) or rem.time
    if rem.rtype == "once":
        return f"{rem.date} {tm}"
    if rem.rtype == "daily":
        return f"每天 {tm}"
    if rem.rtype == "workday":
        return f"工作日（节假日/调休）{tm}"
    if rem.rtype == "offday":
        return f"非工作日（节假日/调休）{tm}"
    if rem.rtype == "weekly":
        ds = "、".join(f"周{WEEKDAY_LABELS[d]}" for d in sorted(set(rem.days)) if d in WEEKDAY_LABELS)
        return f"每周 {ds} {tm}" if ds else f"每周（未选星期）{tm}"
    if rem.rtype == "monthly":
        if rem.last_of_month:
            return f"每月最后一天 {tm}"
        return f"每月第 {rem.day_of_month} 日 {tm}"
    return rem.rtype
