"""配置管理：默认值、加载、校验与保存。

照抄 jx3-horse-monitor 的 config.py 框架：config.json 与本程序同目录，
源码运行用脚本目录，PyInstaller 单文件打包后用 exe 所在目录。
提醒事项（reminders）也保存在这份配置里，由界面/后台线程共同读写。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

CONFIG_PATH = APP_DIR / "config.json"
EXAMPLE_PATH = APP_DIR / "config.example.json"
LEGACY_DATA_PATH = APP_DIR / "reminders.json"

NOTIFY_MODES = ("popup", "off")
LEGACY_NOTIFY_MODES = {
    "toast_sound": "popup",
    "popup_sound": "popup",
    "toast_only": "popup",
    "popup_only": "popup",
}
POPUP_STYLES = ("card", "compact", "banner")
POPUP_POSITIONS = (
    "top_left", "top_right", "center",
    "bottom_left", "bottom_center", "bottom_right",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "notify_mode": "popup",
    "sound_enabled": True,
    "popup_style": "card",
    "popup_position": "bottom_right",
    "popup_topmost": True,
    "snooze_minutes": 5,
    "reminders": [],
}


class ConfigError(Exception):
    """配置错误。"""


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _validate(cfg: dict) -> None:
    if cfg.get("notify_mode") not in NOTIFY_MODES:
        raise ConfigError("notify_mode 取值无效")
    if not isinstance(cfg.get("sound_enabled"), bool):
        raise ConfigError("sound_enabled 必须是布尔值")
    if cfg.get("popup_style") not in POPUP_STYLES:
        raise ConfigError("popup_style 取值无效")
    if cfg.get("popup_position") not in POPUP_POSITIONS:
        raise ConfigError("popup_position 取值无效")
    if not isinstance(cfg.get("popup_topmost"), bool):
        raise ConfigError("popup_topmost 必须是布尔值")
    minutes = cfg.get("snooze_minutes")
    if not isinstance(minutes, int) or not (1 <= minutes <= 120):
        raise ConfigError("snooze_minutes 必须是 1~120 之间的整数")
    reminders = cfg.get("reminders")
    if not isinstance(reminders, list) or not all(
        isinstance(item, dict) for item in reminders
    ):
        raise ConfigError("reminders 必须是对象数组")


def load_config(path: Path = CONFIG_PATH) -> dict:
    """加载配置；缺失时优先用打包内置配置/旧版 reminders.json，否则用默认值。"""
    should_save = False
    if not path.exists():
        # 单文件 exe 首次运行：把打包时内置的 config.json 落到 exe 同级目录
        bundled = getattr(sys, "_MEIPASS", None)
        bundled_config = Path(bundled) / "config.json" if bundled else None
        if bundled_config and bundled_config.exists():
            try:
                path.write_bytes(bundled_config.read_bytes())
            except OSError:
                pass
        if not path.exists():
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            # 从旧版数据文件迁移，避免升级后丢失已建提醒
            legacy = LEGACY_DATA_PATH if path == CONFIG_PATH else path.with_name("reminders.json")
            if legacy.exists():
                try:
                    raw = json.loads(legacy.read_text(encoding="utf-8"))
                    items = raw.get("reminders", []) if isinstance(raw, dict) else raw
                    if isinstance(items, list):
                        cfg["reminders"] = items
                except (OSError, json.JSONDecodeError):
                    pass
            save_config(cfg, path)
            return cfg
        should_save = True
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"读取配置失败: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是对象")
    old_mode = raw.get("notify_mode")
    if old_mode in LEGACY_NOTIFY_MODES:
        raw["notify_mode"] = LEGACY_NOTIFY_MODES[old_mode]
        should_save = True
    for key in ("notify_mode", "popup_style", "popup_position", "popup_topmost"):
        if key not in raw:
            should_save = True
            break
    cfg = _deep_merge(DEFAULT_CONFIG, raw)
    _validate(cfg)
    if should_save:
        save_config(cfg, path)
    return cfg


def save_config(cfg: dict, path: Path = CONFIG_PATH) -> None:
    """保存配置到本地 JSON 文件。"""
    _validate(cfg)
    try:
        path.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        raise ConfigError(f"保存配置失败: {exc}") from exc
