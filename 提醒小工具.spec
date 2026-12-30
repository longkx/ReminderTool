# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('config.json', '.')],
    hiddenimports=[
        'winsound', 'pystray', 'pystray._win32',
        'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageFont', 'PIL.ImageTk',
        'config', 'parser', 'holiday_cache', 'monitor', 'notifier', 'tray', 'design',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='提醒小工具',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# 构建后把成品 exe 标为 High 完整性级别，避免从带「Low Mandatory Level」标签的
# 工作区目录启动时，UIPI 拦截托盘图标注册（Shell_NotifyIcon 返回 WinError 5，
# 图标不显示）。与 jx3 唯一的环境适配；不影响正常目录里的运行。
import os as _os
import subprocess as _subprocess

_final_exe = _os.path.join(str(DISTPATH), "提醒小工具.exe")
if _os.path.isfile(_final_exe):
    try:
        _subprocess.run(
            ["icacls", _final_exe, "/setintegritylevel", "High"],
            check=False, stdout=_subprocess.DEVNULL, stderr=_subprocess.DEVNULL,
        )
    except OSError:
        pass
