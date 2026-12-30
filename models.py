# -*- coding: utf-8 -*-
"""兼容垫片：数据模型已移到 parser.py（照 jx3-horse-monitor 的文件布局）。"""
from parser import *  # noqa: F401,F403
from parser import (  # noqa: F401
    RTYPE_NAMES, WEEKDAY_LABELS, WORKDAY_DAYS, OFFDAY_DAYS,
    Reminder, effective_sound_enabled, fmt_plan, is_due, last_day_of_month,
    minute_key, next_fire, normalize_time, parse_date, parse_time, validate,
)
