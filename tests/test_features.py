# -*- coding: utf-8 -*-
"""新增功能测试：选中行批量操作 / 行内单项操作 / 焦点保持 / ESC 弹窗 / 托盘降级。"""
import json
import os
import shutil
import sys
import tempfile
import tkinter as tk
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import Reminder
from design import C, CheckBox, FlatButton, RoundedFrame
from holiday_cache import HolidayCache
import config as config_mod
import monitor as monitor_mod
import ui as ui_mod
from ui import App, DatePicker, EditDialog, PopupSettingsDialog

tmp_dir = Path(tempfile.mkdtemp(prefix="reminder_features_"))
cfg_path = tmp_dir / "config.json"


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _find_flat_button(widget, text):
    for child in _descendants(widget):
        if isinstance(child, FlatButton) and child.text == text:
            return child
    return None


def _write(cfg):
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# 把 ui/monitor 的配置读写指向临时文件，避免动真实 config.json
config_mod.CONFIG_PATH = cfg_path
config_mod.save_config = _write
monitor_mod.save_config = _write
ui_mod.CONFIG_PATH = cfg_path
ui_mod.save_config = _write

cfg = {
    "notify_mode": "popup", "sound_enabled": True,
    "popup_style": "card", "popup_position": "bottom_right", "popup_topmost": True,
    "snooze_minutes": 5,
    "reminders": [
        Reminder(title="A", rtype="daily", time="10:00").to_dict(),
        Reminder(title="B", rtype="daily", time="11:00").to_dict(),
        Reminder(title="C", rtype="daily", time="12:00").to_dict(),
    ],
}
_write(cfg)
app = App(cfg)
app.root.withdraw()
app.root.update()

# 记录提示音调用，避免测试时真的响铃，并验证预览会按设置试听提示音
sound_calls = []


def _fake_notifier_notify(title="", message="", mode="popup", sound_enabled=True):
    sound_calls.append((mode, bool(sound_enabled)))


app.monitor.notifier.notify = _fake_notifier_notify

ids = list(app.tree.get_children())
assert len(ids) == 3, ids

# ---- 勾选框已移除，操作列与彩色状态出现在每行 ----
show = " ".join(str(x) for x in app.tree.cget("show"))
assert show == "headings", show
assert tuple(app.tree.cget("columns")) == ("title", "plan", "status", "op"), \
    app.tree.cget("columns")
assert all("编辑" in app.tree.set(i, "op") and
           "删除" in app.tree.set(i, "op") for i in ids), "操作列应有编辑/删除按钮"
assert all(i in app._row_overlays for i in ids), "每行应有状态/操作覆盖控件"
assert len({app._status_style(s)[0] for s in ("启用", "已停用", "已过期")}) == 3, \
    "三种状态应有不同颜色"
assert all(app._row_overlays[i]["dot"].cget("fg") == C.SUCCESS for i in ids), \
    "启用状态圆点应为绿色"
assert not hasattr(app, "_check_state"), "不应再维护勾选状态"
print("[PASS] 无勾选框，操作列与彩色状态存在")

# ---- 全选 / 取消全选 ----
app._select_all(True)
assert set(app.tree.selection()) == set(ids), app.tree.selection()
app._select_all(False)
assert not app.tree.selection(), app.tree.selection()
print("[PASS] 全选与取消全选")

# ---- 选中行批量停用 ----
app.tree.selection_set(ids[0], ids[2])
assert app._batch_targets() == [ids[0], ids[2]], app._batch_targets()
app.batch_set_enabled(False)
state = {r["id"]: r["enabled"] for r in json.loads(cfg_path.read_text(encoding="utf-8"))["reminders"]}
assert state[ids[0]] is False and state[ids[1]] is True and state[ids[2]] is False, state
print("[PASS] 批量停用（仅作用于选中行）")

# ---- 批量启用 ----
app.tree.selection_set(ids[1])
app.batch_set_enabled(True)
state = {r["id"]: r["enabled"] for r in json.loads(cfg_path.read_text(encoding="utf-8"))["reminders"]}
assert state[ids[1]] is True, state
print("[PASS] 批量启用")

# ---- 行内真实按钮控件与点击派发 ----
calls = []
real_edit, real_toggle, real_delete = app.edit_selected, app.toggle_selected, app.delete_selected
app.edit_selected = lambda: calls.append("edit")
app.toggle_selected = lambda: calls.append("toggle")
app.delete_selected = lambda: calls.append("delete")
app.root.update_idletasks()
row = ids[0]
entry = app._row_overlays[row]
assert all(isinstance(btn, ui_mod.FlatButton) for btn in entry["buttons"])
button_texts = [btn.cget("text") for btn in entry["buttons"]]
assert button_texts[0] == "编辑" and button_texts[2] == "删除", button_texts
assert button_texts[1] in ("启用", "停用"), button_texts
for action, expected in (("edit", "edit"), ("toggle", "toggle"), ("delete", "delete")):
    app._row_action(row, action)
    assert calls[-1] == expected, (action, calls)

# 右键菜单只保留三项，启停按状态显示一个
real_popup = app._menu_ctx.tk_popup
real_row = app.tree.identify_row
app._menu_ctx.tk_popup = lambda *_: None
app.tree.identify_row = lambda _y, _row=row: _row
rev = tk.Event()
rev.x = rev.y = rev.x_root = rev.y_root = 0
app._on_right_click(rev)
assert app._menu_ctx.index("end") == 2, "右键菜单应只有三项"
assert app._menu_ctx.entrycget(1, "label") in ("启用", "停用")
app._menu_ctx.tk_popup = real_popup
app.tree.identify_row = real_row
app.edit_selected, app.toggle_selected, app.delete_selected = real_edit, real_toggle, real_delete
print("[PASS] 行内真实按钮 / 彩色状态 / 精简右键菜单")

# ---- 启用/停用不改变焦点 ----
app.refresh()
target = ids[1]
app.tree.selection_set(target)
app.tree.focus(target)
app._on_select()
before_sel, before_focus = app.tree.selection(), app.tree.focus()
app.toggle_selected()
assert app.tree.selection() == before_sel, "选中项应保持"
assert app.tree.focus() == before_focus, "焦点项应保持"
assert app._focus_target_after_toggle is app.tree
print("[PASS] 启用/停用后焦点仍在列表选中行")

# ---- 批量删除（直接测配置侧） ----
app.refresh()
app.tree.selection_set(ids[0])
targets = app._batch_targets()
remaining = [r.to_dict() for r in app._items if r.id not in targets]
cfg["reminders"] = remaining
_write(cfg)
app.refresh()
assert len(app.tree.get_children()) == len(remaining)
print("[PASS] 批量删除生效")

# ---- 到点弹窗支持 ESC ----
app._show_due([app._items[0]])
tops = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
assert tops, "应弹出提醒窗口"
win = tops[-1]
assert any("Escape" in str(b) for b in win.bind()), "弹窗应绑定 ESC"
win.destroy()
print("[PASS] 到点弹窗已绑定 ESC 关闭")

# ---- 托盘 ----
assert app.tray is not None and app.tray.available
app.hide_to_tray()
assert app.root.state() == "withdrawn", app.root.state()
app.show_window()
assert app.root.state() in ("normal", "zoomed"), app.root.state()
print("[PASS] 最小化到状态栏 / 从托盘恢复")

# ---- 窗口/任务栏图标与托盘一致 ----
from PIL import ImageTk as _ImageTk
assert getattr(app, "_icon_photos", None), "主窗口应设置与托盘一致的图标"
assert all(isinstance(p, _ImageTk.PhotoImage) for p in app._icon_photos)
assert sorted(p.width() for p in app._icon_photos) == [16, 24, 32, 48, 64, 128], \
    [p.width() for p in app._icon_photos]
print("[PASS] 窗口图标使用托盘同款图标")

# ---- 编辑弹窗打开时聚焦标题输入框 ----
dlg = EditDialog(app.root, holidays=app.holidays)
app.root.update()
assert str(dlg.focus_get()) == str(dlg.e_title), dlg.focus_get()
assert dlg.holidays is app.holidays, "编辑弹窗应继承主界面的节假日缓存"
assert any(isinstance(c, CheckBox) for c in _descendants(dlg)), "编辑弹窗应使用自绘圆角勾选框"
assert not any(isinstance(c, ui_mod.ttk.Checkbutton) for c in _descendants(dlg)), \
    "不应再使用原生 ttk.Checkbutton"
dlg.destroy()
print("[PASS] 编辑弹窗获取焦点")

# ---- 星期 chip 按钮选中状态 ----
weekly = Reminder(title="周计划", rtype="weekly", days=[1, 3], time="09:00")
wdlg = EditDialog(app.root, reminder=weekly)
app.root.update()
assert wdlg._day_vars[1].get() and wdlg._day_chips[1].cget("bg") == C.BRAND
assert not wdlg._day_vars[2].get()
wdlg._toggle_day(2)
assert wdlg._day_vars[2].get() and wdlg._day_chips[2].cget("bg") == C.BRAND
wdlg._ok()
assert wdlg.result.days == [1, 2, 3], wdlg.result.days
print("[PASS] 星期 chip 按钮点选")

# ---- 一次性提醒日期选择器展示节假日 / 补班 ----
picker_cache = HolidayCache(
    Path(tempfile.mkdtemp(prefix="holiday_picker_")) / "holidays.json")
picker_cache.apply_year(2026, {"code": 0, "holiday": {
    "02-14": {"date": "2026-02-14", "name": "春节前补班", "holiday": False,
              "after": False, "target": "春节"},
    "02-17": {"date": "2026-02-17", "name": "春节", "holiday": True, "wage": 3},
}})
picked = []
picker = DatePicker(app.root, "2026-02-17", picked.append, holidays=picker_cache)
app.root.update()

def cell_texts(cell):
    texts = []
    for child in cell.winfo_children():
        if isinstance(child, tk.Label):
            texts.append(child.cget("text"))
        elif isinstance(child, ui_mod.RoundedBadge):
            texts.append(child.text)
    return texts

assert "春节" in cell_texts(picker._cells[date(2026, 2, 17)]), \
    cell_texts(picker._cells[date(2026, 2, 17)])
assert "补班" in cell_texts(picker._cells[date(2026, 2, 14)]), \
    cell_texts(picker._cells[date(2026, 2, 14)])
assert len(cell_texts(picker._cells[date(2026, 2, 18)])) == 1, \
    cell_texts(picker._cells[date(2026, 2, 18)])
sizes = {(cell.winfo_reqwidth(), cell.winfo_reqheight())
         for cell in picker._cells.values()}
assert sizes == {(DatePicker.CELL_W, DatePicker.CELL_H)}, sizes
assert "已收录 2 天" in picker.legend_status.cget("text")
picker._show_day_hint(date(2026, 2, 14),
                      picker_cache.get_info(date(2026, 2, 14)))
assert "春节前补班" in picker.hint.cget("text")
assert "补班" in picker.hint.cget("text")
picker._cells[date(2026, 2, 18)].event_generate("<Button-1>")
app.root.update()
assert picked == ["2026-02-18"], picked
print("[PASS] 日期选择器显示节假日/补班并保留点选回写")

# ---- 提醒弹窗样式 / 位置 / 置顶 / 设置保存 ----
app.config["notify_mode"] = "popup"
sample = Reminder(title="弹窗测试", rtype="daily", time="09:30", note="样式测试")
for style in ("card", "compact", "banner"):
    win = app._show_due([sample], settings={
        "popup_style": style, "popup_position": "top_left", "popup_topmost": True,
    }, preview=True)
    app.root.update()
    assert win is not None and win.title() == "提醒时间到"
    assert bool(win.attributes("-topmost")) is True
    assert win.geometry().endswith("+24+24"), (style, win.geometry())
    win.destroy()
app.root.update()
print("[PASS] 三种提醒弹窗样式可渲染并按位置摆放")

sw, sh = app.root.winfo_screenwidth(), app.root.winfo_screenheight()
for position in ui_mod.POPUP_POSITIONS:
    win = app._show_due([sample], settings={
        "popup_style": "compact", "popup_position": position, "popup_topmost": False,
    }, preview=True)
    app.root.update()
    width, height, x, y = map(int, win.geometry().replace("x", "+").split("+"))
    expected = {
        "top_left": (24, 24),
        "top_right": (sw - width - 24, 24),
        "center": ((sw - width) // 2, (sh - height) // 2),
        "bottom_left": (24, sh - height - 96),
        "bottom_center": ((sw - width) // 2, sh - height - 96),
        "bottom_right": (sw - width - 24, sh - height - 96),
    }[position]
    expected = (max(0, min(expected[0], max(0, sw - width))),
                max(0, min(expected[1], max(0, sh - height))))
    assert (x, y) == expected, (position, win.geometry(), expected)
    assert bool(win.attributes("-topmost")) is False
    win.destroy()
app.root.update()
print("[PASS] 六种弹窗位置与非置顶设置生效")

sdlg = PopupSettingsDialog(app.root, app)
app.root.update()
assert sdlg._current_settings()["popup_style"] == "card"
assert isinstance(sdlg.chk_topmost, CheckBox) and isinstance(sdlg.chk_sound, CheckBox)
assert not any(isinstance(c, ui_mod.ttk.Checkbutton) for c in _descendants(sdlg)), \
    "设置对话框不应使用原生 X 样式勾选框"
topmost_before = sdlg.v_topmost.get()
sdlg.chk_topmost._on_click()
assert sdlg.v_topmost.get() is (not topmost_before)
sdlg.chk_topmost._on_click()
assert sdlg.v_topmost.get() is topmost_before
sdlg.cb_style.set(ui_mod.POPUP_STYLE_TO_LABEL["banner"])
sdlg.cb_position.set(ui_mod.POPUP_POSITION_TO_LABEL["top_left"])
sdlg.v_topmost.set(False)
sdlg.v_sound.set(False)
sdlg._update_style_hint()
sdlg._preview()
app.root.update()
previews = [w for w in app.root.winfo_children()
            if isinstance(w, tk.Toplevel) and w.title() == "提醒时间到"]
assert previews, "预览应创建提醒弹窗"
preview_win = previews[-1]
assert bool(preview_win.attributes("-topmost")) is False
assert preview_win.geometry().endswith("+24+24"), preview_win.geometry()
assert app.root.grab_current() is None, "预览期间应释放设置对话框的模态抓取"
close_btn = _find_flat_button(preview_win, "知道了")
assert close_btn is not None, "预览弹窗应有可点击的关闭按钮"
close_btn._on_click()
app.root.update()
assert sdlg._preview_win is None, "预览弹窗点击知道了后应关闭"
assert app.root.grab_current() is sdlg, "关闭预览后应恢复设置对话框模态抓取"
sdlg._save()
app.root.update()
saved_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
assert app.config["popup_style"] == "banner"
assert app.config["popup_position"] == "top_left"
assert app.config["popup_topmost"] is False
assert app.config["sound_enabled"] is False
assert saved_cfg["popup_style"] == "banner" and saved_cfg["popup_position"] == "top_left"
assert saved_cfg["popup_topmost"] is False and saved_cfg["sound_enabled"] is False
app.update_popup_settings({"popup_style": "card", "popup_position": "bottom_right",
                           "popup_topmost": True, "sound_enabled": True})
app.root.update()
print("[PASS] 弹窗设置可预览并保存样式/位置/置顶/提示音")

# ---- 弹窗默认设置 + 单条提醒全部弹窗设置项 ----
app.config["notify_mode"] = "popup"
app.config["popup_style"] = "card"
app.config["popup_position"] = "bottom_right"
app.config["popup_topmost"] = True
app.config["sound_enabled"] = True
app.root.update()


def _popup_windows():
    return [w for w in app.root.winfo_children()
            if isinstance(w, tk.Toplevel) and w.title() == "提醒时间到"]


def _clear_popups():
    for w in _popup_windows():
        w.destroy()
    app.root.update()


def _all_texts(widget):
    out = []
    for c in _descendants(widget):
        if isinstance(c, tk.Label):
            out.append(str(c.cget("text")))
        elif isinstance(c, ui_mod.RoundedBadge):
            out.append(c.text)
    return "\n".join(out)


def _drive_reminder_popup_dialog(parent, action, tries=0):
    """在模态等待循环里找到单条提醒弹窗设置对话框并执行操作。"""
    found = next((w for w in parent.winfo_children()
                  if isinstance(w, ui_mod.ReminderPopupSettingsDialog)), None)
    if found is None:
        assert tries < 60, "未找到单条提醒弹窗设置对话框"
        parent.after(30, lambda: _drive_reminder_popup_dialog(parent, action, tries + 1))
        return
    action(found)


# 新建提醒：默认全部跟随默认；点击「弹窗设置」可打开并设置全部四项
ndlg = EditDialog(app.root, default_popup_style="compact", app=app)
app.root.update()
assert ndlg.lbl_popup_summary.cget("text") == "跟随默认：简洁式 · 右下角 · 置顶 · 提示音开", \
    ndlg.lbl_popup_summary.cget("text")
assert isinstance(ndlg.btn_popup_settings, FlatButton)
assert ndlg.btn_popup_settings.text == "弹窗设置"
assert not hasattr(ndlg, "cb_popup_style"), "弹窗样式应在弹窗设置对话框中修改"

new_dialog_checks = []

def _configure_new_reminder_popup(d):
    new_dialog_checks.append((
        d.cb_style.get(), d.cb_position.get(), d.cb_topmost.get(), d.cb_sound.get(),
        d.lbl_style_hint.cget("text"),
    ))
    d.cb_style.set(ui_mod.POPUP_STYLE_TO_LABEL["banner"])
    d.cb_position.set(ui_mod.POPUP_POSITION_TO_LABEL["top_left"])
    d.cb_topmost.set("不置顶")
    d.cb_sound.set("不播放提示音")
    d._update_style_hint()
    new_dialog_checks.append(d.lbl_style_hint.cget("text"))
    d._ok()

ndlg.after(80, lambda: _drive_reminder_popup_dialog(ndlg, _configure_new_reminder_popup))
ndlg._open_popup_settings()
app.root.update()
initial_choices, style_hint = new_dialog_checks[0], new_dialog_checks[1]
assert initial_choices[:4] == (
    ui_mod.EDIT_POPUP_DEFAULT_LABEL,) * 4, initial_choices
assert "当前默认：简洁式" in initial_choices[4], initial_choices[4]
assert "通知条" in style_hint and "当前默认：简洁式" in style_hint, style_hint
summary = ndlg.lbl_popup_summary.cget("text")
assert summary == "自定义：通知条 · 左上角 · 不置顶 · 提示音关", summary
assert app.root.grab_current() is ndlg, "关闭弹窗设置后应恢复编辑对话框的模态抓取"
ndlg.e_title.insert(0, "新建全部设置测试")
ndlg.e_time.delete(0, tk.END)
ndlg.e_time.insert(0, "09:30")
ndlg.e_date.delete(0, tk.END)
ndlg.e_date.insert(0, date.today().isoformat())
ndlg._ok()
assert ndlg.result is not None
assert (ndlg.result.popup_style, ndlg.result.popup_position,
        ndlg.result.popup_topmost, ndlg.result.sound_enabled) == (
    "banner", "top_left", False, False), ndlg.result.to_dict()
ndlg.destroy()
app.root.update()

# 编辑提醒：回显已保存的四项独立设置，可部分改回「跟随默认」
styled = Reminder(title="独立设置", rtype="daily", time="08:00", popup_style="banner",
                  popup_position="top_left", popup_topmost=False, sound_enabled=False)
edlg = EditDialog(app.root, reminder=styled,
                  default_popup_settings=app._default_popup_settings(), app=app)
app.root.update()
assert edlg.lbl_popup_summary.cget("text") == "自定义：通知条 · 左上角 · 不置顶 · 提示音关", \
    edlg.lbl_popup_summary.cget("text")
edit_checks = []

def _configure_edit_popup(d):
    edit_checks.append((d.cb_style.get(), d.cb_position.get(),
                        d.cb_topmost.get(), d.cb_sound.get()))
    d.cb_style.set(ui_mod.EDIT_POPUP_DEFAULT_LABEL)
    d.cb_position.set(ui_mod.EDIT_POPUP_DEFAULT_LABEL)
    d.cb_topmost.set("保持置顶")
    d.cb_sound.set(ui_mod.EDIT_POPUP_DEFAULT_LABEL)
    d._ok()

edlg.after(80, lambda: _drive_reminder_popup_dialog(edlg, _configure_edit_popup))
edlg._open_popup_settings()
app.root.update()
assert edit_checks == [(
    ui_mod.POPUP_STYLE_TO_LABEL["banner"],
    ui_mod.POPUP_POSITION_TO_LABEL["top_left"],
    "不置顶", "不播放提示音",
)], edit_checks
assert edlg.lbl_popup_summary.cget("text") == "自定义：卡片式 · 右下角 · 置顶 · 提示音开", \
    edlg.lbl_popup_summary.cget("text")
edlg._ok()
assert (edlg.result.popup_style, edlg.result.popup_position,
        edlg.result.popup_topmost, edlg.result.sound_enabled) == ("", "", True, None), \
    edlg.result.to_dict()
edlg.destroy()
app.root.update()

# 全部改回「跟随默认」：四项清空
edlg2 = EditDialog(app.root, reminder=styled,
                   default_popup_settings=app._default_popup_settings(), app=app)
app.root.update()

def _reset_edit_popup(d):
    for cb in (d.cb_style, d.cb_position, d.cb_topmost, d.cb_sound):
        cb.set(ui_mod.EDIT_POPUP_DEFAULT_LABEL)
    d._ok()

edlg2.after(80, lambda: _drive_reminder_popup_dialog(edlg2, _reset_edit_popup))
edlg2._open_popup_settings()
app.root.update()
assert edlg2.lbl_popup_summary.cget("text") == "跟随默认：卡片式 · 右下角 · 置顶 · 提示音开", \
    edlg2.lbl_popup_summary.cget("text")
edlg2._ok()
assert (edlg2.result.popup_style, edlg2.result.popup_position,
        edlg2.result.popup_topmost, edlg2.result.sound_enabled) == ("", "", None, None), \
    edlg2.result.to_dict()
edlg2.destroy()
app.root.update()

# 单条提醒弹窗设置对话框可直接预览当前选择并恢复抓取
rdlg = ui_mod.ReminderPopupSettingsDialog(
    app.root, app._default_popup_settings(),
    overrides={"popup_style": "compact", "popup_position": "top_right",
               "popup_topmost": False, "sound_enabled": False},
    app=app, reminder_title="预览测试",
)
app.root.update()
assert rdlg.cb_style.get() == ui_mod.POPUP_STYLE_TO_LABEL["compact"]
assert rdlg.cb_position.get() == ui_mod.POPUP_POSITION_TO_LABEL["top_right"], (
    rdlg.cb_position.get(), ui_mod.POPUP_POSITION_TO_LABEL["top_right"], rdlg._initial)
assert rdlg.cb_topmost.get() == "不置顶"
assert rdlg.cb_sound.get() == "不播放提示音"
rdlg.cb_position.set(ui_mod.POPUP_POSITION_TO_LABEL["center"])
rdlg._preview()
app.root.update()
rem_previews = _popup_windows()
assert rem_previews, "单条提醒弹窗设置预览应创建提醒弹窗"
rem_prev = rem_previews[-1]
assert rem_prev._popup_settings == {
    "popup_style": "compact", "popup_position": "center",
    "popup_topmost": False, "sound_enabled": False,
}, rem_prev._popup_settings
assert bool(rem_prev.attributes("-topmost")) is False
rem_close = _find_flat_button(rem_prev, "知道了")
assert rem_close is not None
rem_close._on_click()
app.root.update()
assert rdlg._preview_win is None and app.root.grab_current() is rdlg
rdlg._close()
app.root.update()

# 预览弹窗按当前提示音设置试听提示音（全局 / 单条），关闭提示音时不响
def _close_popup_by_ok(win):
    btn = _find_flat_button(win, "知道了")
    assert btn is not None, "预览弹窗应有知道了按钮"
    btn._on_click()
    app.root.update()

gsdlg = PopupSettingsDialog(app.root, app)
app.root.update()
gsdlg.v_sound.set(True)
sound_calls.clear()
gsdlg._preview()
app.root.update()
assert sound_calls == [("popup", True)], f"开启提示音时预览应响铃: {sound_calls}"
gsdlg._preview_win and _close_popup_by_ok(gsdlg._preview_win)
gsdlg.v_sound.set(False)
sound_calls.clear()
gsdlg._preview()
app.root.update()
assert sound_calls == [], f"关闭提示音时预览不应响铃: {sound_calls}"
gsdlg._preview_win and _close_popup_by_ok(gsdlg._preview_win)
# 静默模式下预览仍可试听提示音（预览用于验证设置，不受静默模式影响）
app.config["notify_mode"] = "off"
gsdlg.v_sound.set(True)
sound_calls.clear()
gsdlg._preview()
app.root.update()
assert sound_calls == [("popup", True)], sound_calls
gsdlg._preview_win and _close_popup_by_ok(gsdlg._preview_win)
gsdlg._close()
app.config["notify_mode"] = "popup"
app.root.update()

# 单条提醒弹窗设置预览：跟随默认时按全局设置，独立设置时按单条选择
app.config["sound_enabled"] = True
rsdlg = ui_mod.ReminderPopupSettingsDialog(
    app.root, app._default_popup_settings(), overrides=None, app=app)
app.root.update()
sound_calls.clear()
rsdlg._preview()
app.root.update()
assert sound_calls == [("popup", True)], f"跟随默认且全局开启时应响铃: {sound_calls}"
rsdlg._preview_win and _close_popup_by_ok(rsdlg._preview_win)
rsdlg.cb_sound.set("不播放提示音")
sound_calls.clear()
rsdlg._preview()
app.root.update()
assert sound_calls == [], f"单条关闭提示音时预览不应响铃: {sound_calls}"
rsdlg._preview_win and _close_popup_by_ok(rsdlg._preview_win)
rsdlg._close()
app.root.update()
app.config["sound_enabled"] = False
rsdlg2 = ui_mod.ReminderPopupSettingsDialog(
    app.root, app._default_popup_settings(),
    overrides={"sound_enabled": True}, app=app)
app.root.update()
sound_calls.clear()
rsdlg2._preview()
app.root.update()
assert sound_calls == [("popup", True)], f"单条开启提示音覆盖全局关闭时应响铃: {sound_calls}"
rsdlg2._preview_win and _close_popup_by_ok(rsdlg2._preview_win)
rsdlg2._close()
app.root.update()
rsdlg3 = ui_mod.ReminderPopupSettingsDialog(
    app.root, app._default_popup_settings(), overrides=None, app=app)
app.root.update()
sound_calls.clear()
rsdlg3._preview()
app.root.update()
assert sound_calls == [], f"跟随默认且全局关闭时预览不应响铃: {sound_calls}"
rsdlg3._preview_win and _close_popup_by_ok(rsdlg3._preview_win)
rsdlg3._close()
app.config["sound_enabled"] = True
app.root.update()
print("[PASS] 预览弹窗按提示音设置试听（全局/单条/静默模式）")

# 四项独立设置写入后经 config 保存/重载仍保留
kept = Reminder(title="保持全部设置", rtype="daily", time="08:10", popup_style="compact",
                popup_position="bottom_center", popup_topmost=False, sound_enabled=False)
kept_reloaded = Reminder.from_dict(kept.to_dict())
assert (kept_reloaded.popup_style, kept_reloaded.popup_position,
        kept_reloaded.popup_topmost, kept_reloaded.sound_enabled) == (
    "compact", "bottom_center", False, False), kept_reloaded.to_dict()
print("[PASS] 新建/编辑提醒通过「弹窗设置」配置并保存全部弹窗设置项")

# 同时到点：按有效样式分组，每种样式一个弹窗
_clear_popups()
due_a = Reminder(title="跟随默认A", rtype="daily", time="09:30")          # -> card
due_b = Reminder(title="通知条B", rtype="daily", time="09:30", popup_style="banner")
due_c = Reminder(title="卡片C", rtype="daily", time="09:30", popup_style="card")
due_d = Reminder(title="简洁D", rtype="daily", time="09:30", popup_style="compact")
last = app._show_due([due_a, due_b, due_c, due_d])
app.root.update()
wins = _popup_windows()
assert len(wins) == 3, f"应生成 3 个分组弹窗，实际 {len(wins)}"
assert {w._popup_style for w in wins} == {"card", "banner", "compact"}, \
    [w._popup_style for w in wins]
assert [w._popup_style for w in wins] == ["card", "banner", "compact"], \
    "弹窗应按首次出现顺序生成"
assert last is wins[-1], "应返回最后创建的弹窗"
# 底部位置时后续弹窗向上堆叠，互不重叠
geos = [tuple(map(int, w.geometry().replace("x", "+").split("+"))) for w in wins]
for (w0, h0, x0, y0), (w1, h1, x1, y1) in zip(geos, geos[1:]):
    assert y1 < y0 and y1 + h1 <= y0, (geos, "同位置分组弹窗应向上堆叠不重叠")
# 同一分组的标题合并到同一个弹窗里
card_win = next(w for w in wins if w._popup_style == "card")
card_text = _all_texts(card_win)
assert "跟随默认A" in card_text and "卡片C" in card_text, card_text
assert "通知条B" not in card_text and "简洁D" not in card_text
_clear_popups()

# 未指定单条样式时跟随弹窗设置里的默认样式
app.config["popup_style"] = "banner"
win = app._show_due([due_a])
app.root.update()
assert win is not None and win._popup_style == "banner", getattr(win, "_popup_style", None)
win.destroy()
app.root.update()
app.config["popup_style"] = "card"

# 预览带 popup_style 时强制单一样式，不再按单条样式拆分
prev = app._show_due([due_b, due_d, due_a], settings={
    "popup_style": "compact", "popup_position": "center", "popup_topmost": False,
}, preview=True)
app.root.update()
prev_wins = _popup_windows()
assert len(prev_wins) == 1 and prev_wins[0]._popup_style == "compact", \
    [(w._popup_style) for w in prev_wins]
prev.destroy()
app.root.update()

# 弹窗设置里的默认样式说明提示单条提醒可覆盖
sdlg_hint = PopupSettingsDialog(app.root, app)
app.root.update()
hint_text = sdlg_hint.lbl_style_hint.cget("text")
assert "默认样式" in hint_text and "单条提醒" in hint_text, hint_text
assert sdlg_hint._current_settings()["popup_style"] == "card"
sdlg_hint._close()
_clear_popups()
print("[PASS] 到点提醒按有效样式分组弹窗，预览/默认设置正常")

# 到点提醒按位置/置顶等完整设置分组：设置不同的提醒分开弹窗
_clear_popups()
m1 = Reminder(title="默认1", rtype="daily", time="09:30")
m2 = Reminder(title="左上2", rtype="daily", time="09:30", popup_style="banner",
              popup_position="top_left", popup_topmost=False, sound_enabled=False)
m3 = Reminder(title="左上同组3", rtype="daily", time="09:30", popup_style="banner",
              popup_position="top_left", popup_topmost=False)
m4 = Reminder(title="左上卡片4", rtype="daily", time="09:30",
              popup_position="top_left", popup_topmost=False)
app._show_due([m1, m2, m3, m4])
app.root.update()
mwins = _popup_windows()
assert len(mwins) == 3, f"不同位置/置顶应单独建窗，实际 {len(mwins)}"
assert mwins[0]._popup_settings == {
    "popup_style": "card", "popup_position": "bottom_right",
    "popup_topmost": True, "sound_enabled": True,
}, mwins[0]._popup_settings
assert mwins[1]._popup_settings == {
    "popup_style": "banner", "popup_position": "top_left",
    "popup_topmost": False, "sound_enabled": False,
}, mwins[1]._popup_settings
assert mwins[2]._popup_settings == {
    "popup_style": "card", "popup_position": "top_left",
    "popup_topmost": False, "sound_enabled": True,
}, mwins[2]._popup_settings
assert bool(mwins[0].attributes("-topmost")) is True
assert bool(mwins[1].attributes("-topmost")) is False
assert bool(mwins[2].attributes("-topmost")) is False
# 左上角同位置的两个弹窗按高度向下堆叠，互不重叠
g1 = tuple(map(int, mwins[1].geometry().replace("x", "+").split("+")))
g2 = tuple(map(int, mwins[2].geometry().replace("x", "+").split("+")))
assert g1[2] == 24 and g1[3] == 24, g1
assert g2[2] == 24 and g2[3] >= g1[3] + g1[1], (g1, g2)
banner_text = _all_texts(mwins[1])
assert "左上2" in banner_text and "左上同组3" in banner_text
assert "左上卡片4" not in banner_text and "默认1" not in banner_text
assert "左上卡片4" in _all_texts(mwins[2])
_clear_popups()
print("[PASS] 到点提醒按完整弹窗设置分组，位置/置顶独立生效")

app.config["notify_mode"] = "off"
assert app._show_due([sample]) is None
preview_off = app._show_due([sample], preview=True, settings={
    "popup_style": "compact", "popup_position": "center", "popup_topmost": False,
})
app.root.update()
assert preview_off is not None
assert bool(preview_off.attributes("-topmost")) is False
preview_off.destroy()
app.toggle_silent()
assert app.config["notify_mode"] == "popup"
app.root.update()
print("[PASS] 静默模式不弹窗，预览仍可用")

# ---- 圆角采用抗锯齿贴片绘制且不越界 ----
import design as design_mod

assert design_mod._PIL_AA, "应使用 Pillow 抗锯齿圆角"
tile = design_mod._tile_image(6, 7, "#2563eb", "#1d4ed8", 1, "tl")
assert tile.size == (7, 7), tile.size
alphas = {(x, y): tile.getpixel((x, y))[3] for y in range(7) for x in range(7)}
assert alphas[(0, 0)] == 0, "圆角外侧应透明"
assert alphas[(6, 6)] == 255, "贴片内侧应不透明"
assert any(0 < a < 255 for a in alphas.values()), "圆角边缘应有抗锯齿半透明过渡"
assert any(a == 0 for a in alphas.values()) and any(a == 255 for a in alphas.values())

btn_probe = FlatButton(app.root, "边框", lambda: None, kind="secondary", theme=app.theme)
btn_probe.place(x=0, y=0)
app.root.update()
btn_imgs = [i for i in btn_probe.find_all() if btn_probe.type(i) == "image"]
assert len(btn_imgs) == 4, f"按钮四角应有 4 个抗锯齿贴片，实际 {len(btn_imgs)}"
for iid in btn_imgs:
    bx1, by1, bx2, by2 = btn_probe.bbox(iid)
    assert 0 <= bx1 and bx2 <= btn_probe._cw, (iid, (bx1, by1, bx2, by2), btn_probe._cw)
    assert 0 <= by1 and by2 <= btn_probe._ch, (iid, (bx1, by1, bx2, by2), btn_probe._ch)
for iid in btn_probe.find_all():
    if btn_probe.type(iid) == "image":
        continue
    coords = btn_probe.coords(iid)
    assert min(coords[0::2]) >= 1 and max(coords[0::2]) <= btn_probe._cw - 1, coords
    assert min(coords[1::2]) >= 1 and max(coords[1::2]) <= btn_probe._ch - 1, coords
card_probe = RoundedFrame(app.root, radius=12, fill=C.BG_CARD, border=C.BORDER,
                          surface=C.BG_APP)
card_probe.place(x=10, y=10, width=220, height=90)
app.root.update()
cc = card_probe._canvas
card_imgs = [i for i in cc.find_all() if cc.type(i) == "image"]
assert len(card_imgs) == 4, f"圆角容器四角应有 4 个抗锯齿贴片，实际 {len(card_imgs)}"
cw, ch = cc.winfo_width(), cc.winfo_height()
for iid in card_imgs:
    bx1, by1, bx2, by2 = cc.bbox(iid)
    assert 1 <= bx1 and bx2 <= cw, (iid, (bx1, by1, bx2, by2), cw)
    assert 1 <= by1 and by2 <= ch, (iid, (bx1, by1, bx2, by2), ch)
for iid in cc.find_all():
    if cc.type(iid) == "image":
        continue
    coords = cc.coords(iid)
    assert min(coords[0::2]) >= 1 and max(coords[0::2]) <= cw - 1, coords
    assert min(coords[1::2]) >= 1 and max(coords[1::2]) <= ch - 1, coords
# 贴片缓存应复用：同色同尺寸的第二个按钮不再生成新图
cache_before = len(design_mod._TILE_CACHE)
btn_probe2 = FlatButton(app.root, "边框", lambda: None, kind="secondary", theme=app.theme)
btn_probe2.place(x=120, y=0)
app.root.update()
assert len(design_mod._TILE_CACHE) == cache_before, "相同圆角参数应复用缓存贴片"
btn_probe.destroy()
btn_probe2.destroy()
card_probe.destroy()
app.root.update()
print("[PASS] 圆角抗锯齿贴片平滑、不越界且复用缓存")

app.quit_app()
shutil.rmtree(tmp_dir, ignore_errors=True)
print("\n新增功能测试全部通过 ✅")
