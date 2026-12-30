# -*- coding: utf-8 -*-
"""端到端冒烟：jx3 App(config) + Monitor 线程 + 到点弹窗链路。"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from main import _single_instance
from models import Reminder
from monitor import Monitor
import config as config_mod
import monitor as monitor_mod
import ui as ui_mod

# ---- 单实例（独立端口）----
assert _single_instance(45901)[0] is False
holder = _single_instance(45901)[1]
assert _single_instance(45901)[0] is True, "占位后应检测到已运行"
holder.close()
print("[PASS] 单实例检测")

tmp_dir = Path(tempfile.mkdtemp(prefix="reminder_smoke_"))
cfg_path = tmp_dir / "config.json"


def _write(cfg):
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


config_mod.CONFIG_PATH = cfg_path
config_mod.save_config = _write
monitor_mod.save_config = _write
ui_mod.CONFIG_PATH = cfg_path
ui_mod.save_config = _write

today = datetime.now()
safe = (today + timedelta(minutes=7)).strftime("%H:%M")
cfg = {
    "notify_mode": "popup", "sound_enabled": True,
    "popup_style": "card", "popup_position": "bottom_right", "popup_topmost": True,
    "snooze_minutes": 5,
    "reminders": [
        Reminder(title="喝水提醒", rtype="daily", time=safe).to_dict(),
        Reminder(title="周会", rtype="weekly", days=[1, 3, 5], time=safe).to_dict(),
        Reminder(title="发工资", rtype="monthly", day_of_month=15, time=safe).to_dict(),
        Reminder(title="打卡", rtype="workday", time=safe).to_dict(),
        Reminder(title="过期的一次性", rtype="once", date="2020-01-01", time="00:00").to_dict(),
        Reminder(title="稍后测试", rtype="daily", time=safe,
                 snooze_until=(today + timedelta(minutes=3)).isoformat(timespec="seconds")).to_dict(),
    ],
}
_write(cfg)

# ---- Monitor 真实跑一轮 ----
q = ui_mod.queue.Queue()
mon = Monitor(cfg, q)
mon._detect()
assert q.empty(), "当前分钟无匹配，队列应为空"

from ui import App
app = App(cfg)
app.root.withdraw()
app.refresh()
children = app.tree.get_children()
assert len(children) == 6, f"列表应有 6 行，实际 {len(children)}"
values = {app.tree.item(c)["values"][0]: app.tree.item(c)["values"][2] for c in children}
assert "过期" in values["过期的一次性"], values
assert "启用" in values["喝水提醒"], values
print("[PASS] 主窗口创建、列表刷新")

# ---- 现在造一条“当前分钟到点”的提醒，验证 调度→队列 链路 ----
due = Reminder(title="端到端到点提醒", rtype="daily", time=today.strftime("%H:%M"))
cfg["reminders"].append(due.to_dict())
_write(cfg)
mon.update_config(cfg)
due_list = mon._detect()
assert any(r.id == due.id for r in due_list), "应检测到到点提醒"
fired = next(r for r in cfg["reminders"] if r["id"] == due.id)
assert fired["last_fired"], "触发后应写入 last_fired"
again = mon._detect()
assert not any(r.id == due.id for r in again), "同一分钟不应重复触发"
print("[PASS] 调度→去重 链路")

app.root.after(800, app.root.destroy)
app.root.mainloop()
shutil.rmtree(tmp_dir, ignore_errors=True)
print("\n冒烟测试全部通过 ✅")
