# -*- coding: utf-8 -*-
"""models 核心逻辑的快速自测：python tests/test_models.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date, datetime

import parser as parser_mod
from holiday_cache import HolidayCache

from models import (
    Reminder,
    effective_sound_enabled,
    fmt_plan,
    is_due,
    minute_key,
    next_fire,
    normalize_time,
    parse_date,
    validate,
)

now = datetime(2026, 12, 11, 9, 30, 0)  # 2026-12-11 周五
key = minute_key(now)


def eq(name, got, want):
    ok = got == want
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}" + ("" if ok else f"  want={want!r}"))
    if not ok:
        raise SystemExit(1)


# ---- 时间工具 ----
eq("normalize_time", normalize_time("9:5"), "09:05")
eq("normalize_time 非法", normalize_time("25:00"), None)
eq("parse_date", parse_date("2026-12-25"), date(2026, 12, 25))
eq("parse_date 非法", parse_date("2026-02-30"), None)

# ---- 校验 ----
r = Reminder(title="", rtype="once", date="2026-12-25", time="09:00")
eq("标题必填", validate(r)[0], False)
r.title = "测试"
eq("once 合法", validate(r)[0], True)
r.date = "2026/12/25"
eq("日期格式", validate(r)[0], False)
r.date = "2026-12-25"
r.time = "9:30"
eq("时间补全/合法", validate(r)[0], True)
r.rtype = "weekly"
r.days = []
eq("每周至少一天", validate(r)[0], False)
r.days = [1, 3, 5]
eq("weekly 合法", validate(r)[0], True)
r.rtype = "monthly"
r.day_of_month = 0
eq("每月日期非法", validate(r)[0], False)
r.day_of_month = 15
eq("monthly 合法", validate(r)[0], True)

# ---- 单条提醒弹窗设置（四项均可跟随默认或独立指定）----
defaults_rem = Reminder(title="t")
eq("默认弹窗样式为空(跟随默认)", defaults_rem.popup_style, "")
eq("默认弹窗位置为空(跟随默认)", defaults_rem.popup_position, "")
eq("默认置顶为 None(跟随默认)", defaults_rem.popup_topmost, None)
eq("默认提示音为 None(跟随默认)", defaults_rem.sound_enabled, None)
old_rem = Reminder.from_dict({"title": "t", "time": "09:00"})
eq("旧数据缺 popup_style 视为跟随默认", old_rem.popup_style, "")
eq("旧数据缺 popup_position 视为跟随默认", old_rem.popup_position, "")
eq("旧数据缺 popup_topmost 视为跟随默认", old_rem.popup_topmost, None)
eq("旧数据缺 sound_enabled 视为跟随默认", old_rem.sound_enabled, None)
r.rtype = "once"
r.date = "2026-12-25"
eq("全部跟随默认合法", validate(Reminder.from_dict(r.to_dict()))[0], True)
for style in ("card", "compact", "banner"):
    r.popup_style = style
    eq(f"popup_style={style} 合法", validate(r)[0], True)
r.popup_style = "invalid"
eq("非法 popup_style 被拒绝", validate(r)[0], False)
eq("非法 popup_style 错误文案", validate(r)[1], "弹窗样式无效")
r.popup_style = ""
for pos in ("top_left", "top_right", "center", "bottom_left", "bottom_center", "bottom_right"):
    r.popup_position = pos
    eq(f"popup_position={pos} 合法", validate(r)[0], True)
r.popup_position = "middle"
eq("非法 popup_position 被拒绝", validate(r)[0], False)
eq("非法 popup_position 错误文案", validate(r)[1], "弹窗位置无效")
r.popup_position = ""
for top in (None, True, False):
    r.popup_topmost = top
    eq(f"popup_topmost={top!r} 合法", validate(r)[0], True)
r.popup_topmost = "yes"
eq("非法 popup_topmost 被拒绝", validate(r)[0], False)
eq("非法 popup_topmost 错误文案", validate(r)[1], "置顶设置无效")
r.popup_topmost = None
for snd in (None, True, False):
    r.sound_enabled = snd
    eq(f"sound_enabled={snd!r} 合法", validate(r)[0], True)
r.sound_enabled = 1
eq("非布尔 sound_enabled 被拒绝", validate(r)[0], False)
eq("非法 sound_enabled 错误文案", validate(r)[1], "提示音设置无效")
r.sound_enabled = None
eq("四项独立设置序列化可往返", Reminder.from_dict(
    Reminder(title="t", rtype="once", date="2026-12-25", popup_style="banner",
             popup_position="top_left", popup_topmost=False, sound_enabled=False).to_dict()
).popup_position, "top_left")
eq("有效提示音跟随全局默认", effective_sound_enabled(Reminder(title="t"), True), True)
eq("有效提示音跟随全局关闭", effective_sound_enabled(Reminder(title="t"), False), False)
eq("单条关闭提示音覆盖全局开启",
   effective_sound_enabled(Reminder(title="t", sound_enabled=False), True), False)
eq("单条开启提示音覆盖全局关闭",
   effective_sound_enabled(Reminder(title="t", sound_enabled=True), False), True)

# ---- 触发判断（当前分钟 09:30，周五）----
base = dict(title="t", time="09:30")

once_today = Reminder(**base, rtype="once", date="2026-12-11")
eq("once 今天触发", is_due(once_today, now, key), True)
once_yesterday = Reminder(**base, rtype="once", date="2026-12-10")
eq("once 非今天不触发", is_due(once_yesterday, now, key), False)
once_fired = Reminder(**base, rtype="once", date="2026-12-11", last_fired=key)
eq("同分钟不重复触发", is_due(once_fired, now, key), False)

daily = Reminder(**base, rtype="daily")
eq("daily 触发", is_due(daily, now, key), True)
daily_off = Reminder(**base, rtype="daily", enabled=False)
eq("停用不触发", is_due(daily_off, now, key), False)

weekly_hit = Reminder(**base, rtype="weekly", days=[5])   # 周五
eq("weekly 命中", is_due(weekly_hit, now, key), True)
weekly_miss = Reminder(**base, rtype="weekly", days=[1])
eq("weekly 未命中", is_due(weekly_miss, now, key), False)

workday = Reminder(**base, rtype="workday")
eq("workday 周五触发", is_due(workday, now, key), True)
offday = Reminder(**base, rtype="offday")
eq("offday 周五不触发", is_due(offday, now, key), False)
offday_sat = Reminder(**base, rtype="offday")
eq("offday 周六触发", is_due(offday_sat, datetime(2026, 12, 12, 9, 30), minute_key(datetime(2026, 12, 12, 9, 30))), True)

monthly_15 = Reminder(**base, rtype="monthly", day_of_month=15)
eq("monthly 15日不触发", is_due(monthly_15, now, key), False)
monthly_11 = Reminder(**base, rtype="monthly", day_of_month=11)
eq("monthly 11日触发", is_due(monthly_11, now, key), True)
monthly_last = Reminder(**base, rtype="monthly", last_of_month=True)
eq("monthly 最后一天不触发", is_due(monthly_last, now, key), False)
m28 = Reminder(**base, rtype="monthly", day_of_month=28)
eq("monthly day>月末按月末", is_due(m28, datetime(2026, 2, 28, 9, 30), minute_key(datetime(2026, 2, 28, 9, 30))), True)

# ---- 下次触发时间 ----
b = dict(title="t")  # next 用例需要显式控制时间，不复用 base 的 09:30
eq("next once 未来", next_fire(Reminder(**b, rtype="once", date="2026-12-18", time="09:30"), now), datetime(2026, 12, 18, 9, 30))
eq("next once 过期", next_fire(Reminder(**b, rtype="once", date="2026-12-10"), now), None)
eq("next daily 今天", next_fire(Reminder(**b, rtype="daily", time="09:30"), now), datetime(2026, 12, 11, 9, 30))
eq("next daily 已过今天", next_fire(Reminder(**b, rtype="daily", time="08:00"), now), datetime(2026, 12, 12, 8, 0))
eq("next workday 周六→周一", next_fire(Reminder(**b, rtype="workday", time="08:00"), datetime(2026, 12, 12, 7, 0)), datetime(2026, 12, 14, 8, 0))
eq("next weekly 下周三", next_fire(Reminder(**b, rtype="weekly", days=[3], time="08:00"), now), datetime(2026, 12, 16, 8, 0))
eq("next monthly 本月15", next_fire(Reminder(**b, rtype="monthly", day_of_month=15, time="08:00"), now), datetime(2026, 12, 15, 8, 0))
eq("next monthly 月末跨月", next_fire(Reminder(**b, rtype="monthly", last_of_month=True, time="08:00"), now), datetime(2026, 12, 31, 8, 0))
eq("next 停用为None", next_fire(Reminder(**b, rtype="daily", enabled=False), now), None)

# ---- 计划文案 ----
eq("fmt once", fmt_plan(Reminder(title="t", rtype="once", date="2026-12-25", time="09:00")), "2026-12-25 09:00")
eq("fmt weekly", fmt_plan(Reminder(title="t", rtype="weekly", days=[1, 3, 5], time="09:00")), "每周 周一、周三、周五 09:00")
eq("fmt monthly", fmt_plan(Reminder(title="t", rtype="monthly", day_of_month=15, time="09:00")), "每月第 15 日 09:00")
eq("fmt last", fmt_plan(Reminder(title="t", rtype="monthly", last_of_month=True, time="09:00")), "每月最后一天 09:00")

# ---- 工作日 provider 与节假日缓存 ----
parser_mod.set_workday_provider(lambda d: d == date(2026, 12, 14))
key_1214 = minute_key(datetime(2026, 12, 14, 9, 30))
eq("provider 覆盖周五", is_due(workday, now, key), False)
eq("provider 指定工作日", is_due(workday, datetime(2026, 12, 14, 9, 30), key_1214), True)

blocked = {date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)}
parser_mod.set_workday_provider(
    lambda d: False if d in blocked else d.isoweekday() in parser_mod.WORKDAY_DAYS
)
eq("连续假期跳到下个工作日",
   next_fire(Reminder(**b, rtype="workday", time="08:00"), datetime(2026, 12, 12, 7, 0)),
   datetime(2026, 12, 17, 8, 0))
parser_mod.set_workday_provider(None)

tmp_cache = Path(tempfile.mkdtemp(prefix="holiday_cache_"))
cache = HolidayCache(tmp_cache / "holidays.json")
cache.apply_year(2026, {"code": 0, "holiday": {
    "01-01": {"date": "2026-01-01", "name": "元旦", "holiday": True, "wage": 3},
    "02-28": {"date": "2026-02-28", "name": "春节后补班", "holiday": False,
              "after": True, "target": "春节"},
}})
eq("缓存节假日为非工作日", cache.is_workday(date(2026, 1, 1)), False)
eq("缓存调休补班为工作日", cache.is_workday(date(2026, 2, 28)), True)
eq("缓存未覆盖回退周一", cache.is_workday(date(2026, 12, 14)), True)
new_year_info = cache.get_info(date(2026, 1, 1))
eq("节假日名称", new_year_info.name if new_year_info else None, "元旦")
eq("节假日类型", new_year_info.kind if new_year_info else None, "holiday")
makeup_info = cache.get_info(date(2026, 2, 28))
eq("补班名称", makeup_info.name if makeup_info else None, "春节后补班")
eq("补班类型", makeup_info.kind if makeup_info else None, "makeup")
eq("补班状态文案", makeup_info.status if makeup_info else None, "补班")
eq("未收录日期无展示信息", cache.get_info(date(2026, 12, 14)), None)

cache._save()
reloaded = HolidayCache(cache.path)
reloaded_info = reloaded.get_info(date(2026, 2, 28))
eq("缓存重载保留补班名称", reloaded_info.name if reloaded_info else None, "春节后补班")
eq("缓存重载保留补班关联", reloaded_info.target if reloaded_info else None, "春节")
legacy = tmp_cache / "legacy.json"
legacy.write_text(json.dumps({"years": {"2026": {"days": {
    "2026-05-01": False, "2026-05-09": True,
}}}}), encoding="utf-8")
old_cache = HolidayCache(legacy)
old_holiday = old_cache.get_info(date(2026, 5, 1))
old_makeup = old_cache.get_info(date(2026, 5, 9))
eq("旧缓存通用休假标记", old_holiday.name if old_holiday else None, "节假日")
eq("旧缓存通用补班标记", old_makeup.name if old_makeup else None, "补班")

print("\n全部通过 ✅")
