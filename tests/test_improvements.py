# -*- coding: utf-8 -*-
"""新增能力测试：配置深度合并/校验、通知降级链、托盘稳健性。"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import Reminder
from storage import DATA_VERSION, DEFAULT_PAYLOAD, Storage, StorageError, _deep_merge

BASE = Path(__file__).parent / "_config_data"
shutil.rmtree(BASE, ignore_errors=True)
BASE.mkdir()

fails = []


def check(label, cond, detail=""):
    if cond:
        print(f"[PASS] {label}")
    else:
        fails.append(label)
        print(f"[FAIL] {label} {detail}")


# ---------- 1. 深度合并 ----------
base = {"a": 1, "nested": {"x": 1, "y": 2}}
over = {"nested": {"y": 99, "z": 3}, "b": 2}
merged = _deep_merge(base, over)
check("深度合并保留默认键", merged["nested"]["x"] == 1, merged)
check("深度合并覆盖同名键", merged["nested"]["y"] == 99, merged)
check("深度合并新增键", merged["nested"]["z"] == 3 and merged["b"] == 2, merged)
check("深度合并不污染原字典", base["nested"]["y"] == 2, base)

# ---------- 2. 新建空库 ----------
p1 = BASE / "new.json"
st = Storage(p1)
check("空库条目为0", st.count() == 0)
st.add(Reminder(title="测试", rtype="daily", time="09:00"))
check("新增后条目为1", st.count() == 1)
saved = json.loads(p1.read_text(encoding="utf-8"))
check("落盘含 version", saved.get("version") == DATA_VERSION, saved)
check("落盘含 reminders", isinstance(saved.get("reminders"), list))

# ---------- 3. 旧格式（缺 version / 根层是列表）自动升级 ----------
p2 = BASE / "legacy.json"
p2.write_text(json.dumps([
    {"id": "old1", "title": "旧格式", "rtype": "daily", "time": "10:00",
     "date": "", "days": [], "day_of_month": 1, "last_of_month": False,
     "enabled": True, "created_at": "2026-01-01T00:00:00",
     "last_fired": "", "snooze_until": ""}
], ensure_ascii=False), encoding="utf-8")
st2 = Storage(p2)
check("旧列表格式可读", st2.count() == 1, st2.count())
upgraded = json.loads(p2.read_text(encoding="utf-8"))
check("旧格式自动升级为对象+version",
      isinstance(upgraded, dict) and upgraded.get("version") == DATA_VERSION, upgraded)

# ---------- 4. 缺字段的旧数据自动补全 ----------
p3 = BASE / "partial.json"
p3.write_text(json.dumps({
    "reminders": [{"id": "p1", "title": "缺字段", "rtype": "daily", "time": "11:00"}]
}, ensure_ascii=False), encoding="utf-8")
st3 = Storage(p3)
got = st3.get("p1")
check("缺字段条目可读出", got is not None)
check("缺失字段有默认值", got is not None and got.enabled is True and got.days == [])

# ---------- 5. 损坏文件备份不丢 ----------
p4 = BASE / "broken.json"
p4.write_text("{ this is not json", encoding="utf-8")
st4 = Storage(p4)
check("损坏文件不抛异常且库为空", st4.count() == 0)
backups = list(BASE.glob("broken.broken-*.json"))
check("损坏文件已备份", len(backups) == 1, [b.name for b in backups])

# ---------- 6. 保存前校验 ----------
st5 = Storage(BASE / "validate.json")
try:
    st5.add(Reminder(title="", rtype="daily", time="09:00"))
    check("空标题被拒绝", False)
except StorageError:
    check("空标题被拒绝", True)
try:
    st5.add(Reminder(title="x", rtype="weekly", days=[], time="09:00"))
    check("每周未选天被拒绝", False)
except StorageError:
    check("每周未选天被拒绝", True)

# ---------- 7. 原子写入无残留 tmp ----------
st5.add(Reminder(title="正常", rtype="daily", time="09:00"))
check("无残留 .tmp 文件", not (BASE / "validate.tmp").exists())

# ---------- 8. update 保留 last_fired ----------
rid = st5.all()[0].id
r = st5.get(rid)
r.last_fired = "2026-12-14 09:00"
st5.save()
edited = Reminder.from_dict(st5.get(rid).to_dict())
edited.title = "改名"
st5.update(edited)
check("update 保留 last_fired", st5.get(rid).last_fired == "2026-12-14 09:00",
      st5.get(rid).last_fired)
check("update 生效", st5.get(rid).title == "改名")

# ---------- 9. 应用内通知：不再使用系统 toast ----------
import notifier as notifier_mod
from notifier import Notifier
check("已移除 winotify 系统通知依赖",
      not hasattr(notifier_mod, "WINOTIFY_AVAILABLE"))
n = Notifier()
calls = []
n._beep = lambda: calls.append("beep")
n.notify("t", "m", mode="popup", sound_enabled=True)
check("弹窗模式播放提示音", calls == ["beep"], calls)
calls.clear()
n.notify("t", "m", mode="off", sound_enabled=True)
check("静默模式不响铃", calls == [], calls)
calls.clear()
n.notify("t", "m", mode="popup", sound_enabled=False)
check("关闭提示音不响铃", calls == [], calls)

# ---------- 9b. 旧通知配置迁移与弹窗配置校验 ----------
import config as config_mod
legacy_cfg_path = BASE / "legacy_config.json"
legacy_cfg_path.write_text(json.dumps({
    "notify_mode": "toast_sound", "sound_enabled": True,
    "snooze_minutes": 5, "reminders": [],
}), encoding="utf-8")
loaded = config_mod.load_config(legacy_cfg_path)
check("旧通知模式迁移为应用内弹窗", loaded.get("notify_mode") == "popup", loaded)
check("旧配置补齐弹窗默认值",
      loaded.get("popup_style") == "card"
      and loaded.get("popup_position") == "bottom_right"
      and loaded.get("popup_topmost") is True, loaded)
saved_legacy = json.loads(legacy_cfg_path.read_text(encoding="utf-8"))
check("迁移结果已写回配置",
      saved_legacy.get("notify_mode") == "popup" and "popup_style" in saved_legacy,
      saved_legacy)
try:
    config_mod.save_config(dict(loaded, popup_style="invalid"), legacy_cfg_path)
    check("非法弹窗样式被拒绝", False)
except config_mod.ConfigError:
    check("非法弹窗样式被拒绝", True)

# ---------- 10. 托盘（jx3 pystray）----------
from tray import TrayIcon, make_icon
img = make_icon(64)
check("图标可生成", img is not None and img.size == (64, 64))
t = TrayIcon(enqueue=lambda x: None)
check("托盘 available", t.available)
t.stop()
t.stop()
check("未启动时 stop 幂等", True)
t2 = TrayIcon(enqueue=lambda x: None)
check("pystray 未启动时 icon 为 None", t2.icon is None)
t2.set_silent(True)
check("set_silent 在未启动时不抛异常", t2._silent is True)

print(f"\n失败 {len(fails)} 项" + (f": {fails}" if fails else " —— 全部通过 ✅"))
shutil.rmtree(BASE, ignore_errors=True)
if fails:
    sys.exit(1)
