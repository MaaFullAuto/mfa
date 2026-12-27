"""MuMu 12 adapter and per-instance lifecycle shared by schedules and maintenance."""

import ipaddress
import json
import stat
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import _windows

IDLE_SECONDS = 300
PACKAGE = "com.hypergryph.arknights"


def command(executable, *args, timeout=15, env=None):
    try:
        result = subprocess.run(
            [executable, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=timeout,
            env=env,
        )
        return result.stdout.decode("utf-8-sig").strip()
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise RuntimeError(f"{Path(executable).name} 执行失败（{type(exc).__name__}）") from exc


def _file(path: Path):
    if not path.is_absolute() or not path.is_file():
        raise RuntimeError(f"可执行文件不存在或路径不是绝对路径，{path}")
    for item in [path, *path.parents]:
        if (
            item.is_symlink()
            or getattr(item.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise RuntimeError(f"可执行文件路径中存在链接，{item}")
    return path.resolve()


def locate_root(path=None):
    found = set()
    for root in [Path(path)] if path else _windows.installations():
        try:
            for binary in ("MuMuManager.exe", "adb.exe"):
                _file(root / "nx_main" / binary)
            found.add(root.resolve())
        except (RuntimeError, OSError):
            if path:
                raise
    if len(found) != 1:
        raise RuntimeError("请指定唯一的 MuMu 12 安装目录")
    return found.pop()


def parse_instances(raw):
    rows = json.loads(raw.lstrip("\ufeff"))
    if not isinstance(rows, dict) or "error_code" in rows:
        raise RuntimeError("MuMu 多开管理器返回格式无效")
    instances = []
    for key, row in rows.items():
        if not (
            key.isascii()
            and key.isdigit()
            and str(int(key)) == key
            and isinstance(row, dict)
            and isinstance(row.get("name"), str)
            and row["name"].strip()
            and isinstance(row.get("is_process_started"), bool)
            and not row.get("error_code")
        ):
            raise RuntimeError("MuMu 实例记录无效")
        host, port = row.get("adb_host_ip"), row.get("adb_port")
        address = None
        if host and port and port != "0":
            if not str(port).isdigit() or int(port) > 65535:
                raise RuntimeError("MuMu ADB 端口无效")
            address = f"{ipaddress.IPv4Address(host)}:{int(port)}"
        instances.append(
            {
                "name": row["name"],
                "index": int(key),
                "running": row["is_process_started"],
                "address": address,
            }
        )
    return instances


class MuMu12:
    def __init__(self, run=command, *, locate=locate_root, check_session=_windows.check_session):
        self.run, self.locate, self.check_session = run, locate, check_session

    def _manager(self, root, *args):
        return self.run(root / "nx_main/MuMuManager.exe", *args, timeout=30)

    def list_instances(self, path=None):
        root = self.locate(path)
        return [
            {**item, "path": str(root), "adb": str(root / "nx_main/adb.exe")}
            for item in parse_instances(self._manager(root, "info", "-v", "all"))
        ]

    def _match(self, device, previous=None):
        name = device.get("instance") or device["name"]
        rows = self.list_instances(device.get("path"))
        hits = [i for i in rows if i["name"].casefold() == name.casefold()]
        if len(hits) != 1:
            raise RuntimeError(f"无法唯一确定名称为 {name!r} 的 MuMu 实例")
        target = hits[0]
        if previous and any(previous[k] != target[k] for k in ("path", "index", "name")):
            raise RuntimeError("MuMu 实例身份发生变化")
        if (
            target["address"]
            and sum(i["running"] and i["address"] == target["address"] for i in rows) > 1
        ):
            raise RuntimeError("多个 MuMu 实例使用相同的 ADB 地址")
        return target

    def verify(self, ready):
        current = self._match(ready, ready)
        if (
            not current["running"]
            or not current["address"]
            or current["address"] != ready["address"]
        ):
            raise RuntimeError("MuMu 实例的运行状态或地址已变化")
        self.check_session(Path(ready["path"]), ready["index"], self.run)

    def _control(self, target, action):
        raw = self._manager(Path(target["path"]), "control", "-v", str(target["index"]), action)
        if raw and raw.startswith("{"):
            result = json.loads(raw)
            if result.get("errcode") or result.get("error_code"):
                raise RuntimeError(f"MuMu 拒绝执行 {action}")

    def ready(self, device, stop, close_manager=False, timeout=180):
        if stop.is_set():
            raise RuntimeError("cancelled")
        target = self._match(device)
        root = Path(target["path"])
        adb = str(_file(Path(device["adb"]))) if device.get("adb") else target["adb"]
        launched = not target["running"]
        if launched:
            if stop.is_set():
                raise RuntimeError("cancelled")
            self._control(target, "launch")
        deadline = time.monotonic() + timeout
        while not stop.is_set():
            current = self._match(device, target)
            address = current["address"]
            if current["running"] and address:
                try:
                    self.run(adb, "connect", address)
                    boot = self.run(adb, "-s", address, "shell", "getprop", "sys.boot_completed")
                except RuntimeError:
                    boot = ""
                if boot.strip() == "1":
                    ready = {**current, "type": "mumu", "adb": adb}
                    self.verify(ready)
                    if launched and close_manager:
                        self._manager(root, "main", "kill")
                    return ready
            if time.monotonic() >= deadline:
                raise RuntimeError("等待 MuMu 安卓系统或 ADB 就绪超时")
            stop.wait(1)
        raise RuntimeError("cancelled")

    def shutdown(self, ready):
        if not self._match(ready, ready)["running"]:
            return
        self.verify(ready)
        self._control(ready, "shutdown")
        deadline = time.monotonic() + 45
        while self._match(ready, ready)["running"]:
            if time.monotonic() >= deadline:
                raise RuntimeError("无法确认 MuMu 已关闭")
            time.sleep(1)

    def set_window_visible(self, device, visible):
        target = self._match(device)
        self.verify(target)
        self._control(target, "show_window" if visible else "hide_window")


def close_client(device):
    """Only stop the official game after rechecking device ownership and address."""
    MuMu12().verify(device)
    command(device["adb"], "-s", device["address"], "shell", "am", "force-stop", PACKAGE)


@dataclass
class _Slot:
    config: dict
    lock: threading.Lock = field(default_factory=threading.Lock)
    leased: bool = False
    ready: dict | None = None
    idle: float | None = None

    @property
    def resident(self):
        return self.config.get("mode", "resident") == "resident"


class DeviceManager:
    """A lease must span the whole job, including cancellation and worker exit."""

    def __init__(self, devices, close_manager=False, *, adapter=None, clock=time.monotonic):
        self.adapter = adapter or MuMu12()
        self.clock = clock
        self.close_manager = close_manager
        self._slots = {}
        bindings = set()
        for device in devices:
            name = device["name"]
            if device.get("type", "mumu") != "mumu" or device.get("mode", "resident") not in (
                "resident",
                "on_demand",
            ):
                raise ValueError("不支持此设备类型或运行模式")
            # One declaration per physical instance. Profiles share the declaration.
            binding = (device.get("instance") or name).casefold()
            if name in self._slots or binding in bindings:
                raise ValueError("设备名称或 MuMu 实例绑定重复")
            bindings.add(binding)
            self._slots[name] = _Slot(dict(device))

    def list_instances(self, path=None):
        return self.adapter.list_instances(path)

    def _slot(self, name):
        if name not in self._slots:
            raise ValueError(f"设备 {name!r} 尚未声明")
        return self._slots[name]

    def ensure(self, name, stop=None):
        slot = self._slot(name)
        with slot.lock:
            if slot.leased:
                raise RuntimeError(f"设备 {name} 正在使用")
            slot.ready = self.adapter.ready(
                slot.config, stop or threading.Event(), self.close_manager
            )
            slot.leased = True
            slot.idle = None
            return dict(slot.ready)

    def release(self, name):
        slot = self._slot(name)
        with slot.lock:
            if slot.leased:
                slot.leased = False
                slot.idle = self.clock()

    def set_window_visible(self, name, visible):
        self.adapter.set_window_visible(self._slot(name).config, visible)

    def prewarm(self, name, stop=None):
        slot = self._slot(name)
        with slot.lock:
            if slot.leased:
                return
            slot.ready = self.adapter.ready(
                slot.config, stop or threading.Event(), self.close_manager
            )
            slot.idle = self.clock()

    def startup(self, stop=None):
        errors = {}
        for name, slot in self._slots.items():
            if slot.resident:
                try:
                    self.prewarm(name, stop)
                except (RuntimeError, OSError, ValueError) as exc:
                    errors[name] = str(exc)
        return errors

    def tick(self, busy=(), *, exiting=False):
        errors = {}
        for name, slot in self._slots.items():
            if slot.resident or not slot.lock.acquire(blocking=False):
                continue
            try:
                if slot.leased or slot.idle is None:
                    continue
                if name in busy:
                    slot.idle = self.clock()
                elif exiting or self.clock() - slot.idle >= IDLE_SECONDS:
                    try:
                        self.adapter.shutdown(slot.ready)
                        slot.idle = slot.ready = None
                    except (RuntimeError, OSError, ValueError) as exc:
                        errors[name] = str(exc)
                        slot.idle = self.clock()
            finally:
                slot.lock.release()
        return errors

    def shutdown(self):
        return self.tick(exiting=True)
