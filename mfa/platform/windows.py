"""User-session integration. Import Windows APIs only on their native host."""

import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from .. import WEB

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP = "MAA Full Auto"


def _command(root, core):
    # Keep a venv's interpreter path even when it is a link to the base interpreter.
    python = Path(sys.executable).absolute()
    windowless = python.with_name("pythonw.exe")
    if python.name.lower() == "python.exe" and windowless.is_file():
        python = windowless
    return subprocess.list2cmdline(
        [python, "-m", "mfa", "--data-dir", root.absolute(), "--core", core.absolute(), "serve"]
    )


def _stale(entry):
    # Allow a moved installation to re-register, but preserve other live workspaces.
    match = re.fullmatch(r'("[^"]+\.exe"|\S+\.exe) -m mfa --data-dir .+ --core .+ serve', entry)
    if not match:
        return False
    exe = Path(match[1].strip('"'))
    return exe.is_absolute() and not exe.exists()


def startup(root, core, enabled=None):
    if sys.platform != "win32":
        if enabled is not None:
            raise ValueError("登录自启仅支持 Windows")
        return {"enabled": False, "writable": False}
    import winreg

    expected = _command(root, core)
    fits = len(expected.encode("utf-16-le")) <= 520
    if enabled and not fits:
        raise ValueError("登录自启命令超过 260 个 UTF-16 代码单元，请缩短安装或工作区路径")
    try:
        if enabled:
            key = winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
            )
        else:
            access = winreg.KEY_QUERY_VALUE
            if enabled is False:
                access |= winreg.KEY_SET_VALUE
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)
    except FileNotFoundError:
        return {"enabled": False, "writable": fits}
    with key:
        try:
            value, kind = winreg.QueryValueEx(key, APP)
            current = value if kind == winreg.REG_SZ else ""
        except FileNotFoundError:
            current = None
        owned = current == expected
        writable = owned or (fits and (current is None or _stale(current)))
        if enabled is None or enabled == owned:
            return {"enabled": owned, "writable": writable}
        if not writable:
            raise ValueError("登录自启项已由其他安装或工作区使用")
        if enabled:
            winreg.SetValueEx(key, APP, 0, winreg.REG_SZ, expected)
        else:
            winreg.DeleteValue(key, APP)
        return {"enabled": enabled, "writable": True}


def reveal(path):
    if sys.platform != "win32":
        raise ValueError("仅支持在 Windows 中打开执行现场")
    # Select a file in Explorer. Never dispatch a file to its associated application.
    explorer = Path(os.environ["SystemRoot"], "explorer.exe")
    args = [explorer, path] if path.is_dir() else [explorer, "/select,", path]
    subprocess.Popen(args)


def _windows(devices, names, visible, state):
    for name in names:
        try:
            devices.set_window_visible(name, visible)
        except (OSError, ValueError, RuntimeError):
            state.log(
                f"{name} 模拟器窗口操作失败，请检查实例是否运行", channel="device", level="warning"
            )


def _tray(daemon, url):
    from PIL import Image
    from pystray import Icon, Menu, MenuItem

    def show(visible):
        with daemon.lock:
            if daemon.shutdown.is_set():
                return
            daemon._background(
                "tray", _windows, daemon.devices, sorted(daemon.instances), visible, daemon.state
            )

    def stop():
        daemon.shutdown.set()
        daemon.wake.set()

    menu = Menu(
        MenuItem("打开 WebUI", lambda: os.startfile(url), default=True),
        MenuItem("显示模拟器", lambda: show(True)),
        MenuItem("隐藏模拟器", lambda: show(False)),
        MenuItem("打开数据目录", lambda: reveal(daemon.workspace.root)),
        Menu.SEPARATOR,
        MenuItem("安全退出", stop),
    )
    with Image.open(WEB / "icon.png") as image:
        icon = Icon(APP, image.copy(), APP, menu)
    icon.run_detached()
    return icon


@contextmanager
def tray(daemon, url):
    icon = None
    if sys.platform == "win32":
        try:
            icon = _tray(daemon, url)
        except (ImportError, OSError, RuntimeError) as exc:
            daemon.state.log(f"无法创建托盘图标，{type(exc).__name__}", level="warning")
    try:
        yield
    finally:
        if icon:
            icon.stop()
