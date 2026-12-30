"""提醒小工具入口。照抄 jx3-horse-monitor 的 main.py：日志 + 配置 + App(config).run()。"""
from __future__ import annotations

import logging
import socket
import sys
import traceback

from config import APP_DIR, CONFIG_PATH, ConfigError, load_config
from holiday_cache import HolidayCache
import parser as parser_mod
from ui import App

PORT = 43761


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(APP_DIR / "reminder.log", encoding="utf-8"),
        ],
    )


def _log_error(msg: str) -> None:
    logging.getLogger("reminder").error(msg)


def _single_instance(port: int = PORT):
    """占用本地端口实现单实例；返回 (是否已有实例在跑, 占位 socket)。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        return True, None
    sock.listen(1)
    return False, sock


def _fatal(title: str, msg: str) -> None:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(title, msg)
    root.destroy()


def main() -> None:
    setup_logging()
    log = logging.getLogger("reminder")
    log.info("提醒小工具启动，数据目录: %s", APP_DIR)

    running, holder = _single_instance()
    if running:
        _fatal("提醒小工具", "程序已在运行，请从任务栏切换（若最小化了，点任务栏图标即可恢复）。")
        return

    try:
        config = load_config()
    except ConfigError as exc:
        log.exception("配置错误")
        _fatal("提醒小工具", f"配置错误：{exc}\n\n请编辑：{CONFIG_PATH}")
        return

    holidays = HolidayCache()
    parser_mod.set_workday_provider(holidays.is_workday)
    log.info("节假日缓存已加载 %d 个日期，后台检查更新", len(holidays.days))
    holidays.refresh_async()

    try:
        app = App(config, holidays=holidays)
    except Exception:
        log.exception("创建界面失败")
        _fatal("提醒小工具", "创建界面失败，详情见 reminder.log")
        return

    try:
        app.run()
    except Exception:
        log.error("主循环异常:\n%s", traceback.format_exc())
    finally:
        try:
            app.monitor.stop()
            app.tray.stop()
        except Exception:
            pass
        if holder:
            holder.close()
        log.info("提醒小工具退出")


if __name__ == "__main__":
    main()
