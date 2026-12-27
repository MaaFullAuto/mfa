"""Child-only MaaCore ABI and callback reduction for a single connected session."""

import ctypes as c
import json
import os
import queue
import re
import time
from pathlib import Path

from ._windows import gpu_selector
from .devices import MuMu12, _file

Callback = getattr(c, "WINFUNCTYPE", c.CFUNCTYPE)(None, c.c_int32, c.c_char_p, c.c_void_p)
Handle, Text, Bool, Int = c.c_void_p, c.c_char_p, c.c_uint8, c.c_int32
SIGNATURES = {
    "AsstGetVersion": (Text,),
    "AsstSetUserDir": (Bool, Text),
    "AsstLoadResource": (Bool, Text),
    "AsstSetStaticOption": (Bool, Int, Text),
    "AsstCreateEx": (Handle, Callback, Handle),
    "AsstSetInstanceOption": (Bool, Handle, Int, Text),
    "AsstSetConnectionExtras": (None, Text, Text),
    "AsstConnect": (Bool, Handle, Text, Text, Text),
    "AsstAppendTask": (Int, Handle, Text, Text),
    "AsstStart": (Bool, Handle),
    "AsstRunning": (Bool, Handle),
    "AsstStop": (Bool, Handle),
    "AsstDestroy": (None, Handle),
    "AsstAsyncScreencap": (Int, Handle, Bool),
    "AsstGetImage": (c.c_uint64, Handle, c.c_void_p, c.c_uint64),
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def _check(ok, name):
    if not ok:
        raise RuntimeError(f"MaaCore {name}失败")


def check_version(version, expected):
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:-[^+\s]+)?\+patches\.[1-9][0-9]*", version):
        raise RuntimeError("core_patch_required:account_switch")
    if expected and expected.removeprefix("v") != version.removeprefix("v"):
        raise RuntimeError(f"MaaCore 版本 {version} 与预期 {expected} 不符")


def _load_error(error):
    message = f"加载 MaaCore.dll 失败，{error}。"
    for name in (
        "VCRUNTIME140",
        "VCRUNTIME140_1",
        "MSVCP140",
        "MSVCP140_1",
        "MSVCP140_ATOMIC_WAIT",
        "CONCRT140",
    ):
        try:
            c.WinDLL(f"{name}.dll", winmode=0x1000)
        except OSError:
            return (
                message + f"无法加载 {name}.dll，请安装或修复 Microsoft VC++ x64 运行库。"
                "https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist"
            )
    return message + "请保留数据目录，重新解压完整便携包并检查配套 DLL。"


class NativeCore:
    def __init__(self, path, sink):
        if os.name != "nt" or c.sizeof(Handle) != 8:
            raise RuntimeError("MaaCore 需要 Windows x64")
        dll = _file(Path(path))
        self._directory = os.add_dll_directory(str(dll.parent))
        try:
            self.dll = c.WinDLL(str(dll), winmode=0x1100)
        except OSError as exc:
            raise RuntimeError(_load_error(exc)) from exc
        for name, (result, *args) in SIGNATURES.items():
            function = getattr(self.dll, name, None)
            if function is None:
                raise RuntimeError(f"MaaCore 缺少接口 {name}")
            function.restype, function.argtypes = result, args
        raw = self.dll.AsstGetVersion()
        _check(raw, "读取版本")
        self.version = raw.decode()
        self.handle = None
        # Keep a strong reference until AsstDestroy has joined the native callback thread.
        self._callback = Callback(sink)

    def prepare(self, request):
        dll = self.dll
        _check(dll.AsstSetUserDir(request["work_dir"].encode()), "设置工作目录")
        config = request.get("ocr") or {}
        backend = config if isinstance(config, str) else config.get("backend", "auto")
        if backend == "cpu":
            _check(dll.AsstSetStaticOption(1, b"1"), "CPU OCR")
        elif backend == "gpu" and isinstance(config, dict):
            _check(dll.AsstSetStaticOption(2, gpu_selector(config)), "GPU OCR")
        elif backend != "auto":
            raise RuntimeError("OCR 配置无效")
        for root in request["resources"]:
            self.load_resource(root)
        self.handle = dll.AsstCreateEx(self._callback, None)
        _check(self.handle, "创建实例")
        mode = request["touch_mode"]
        touch = mode if mode == "MumuExtras" else mode.lower()
        for key, value in [(2, touch.encode()), (5, b"0"), (6, b"Official")]:
            _check(dll.AsstSetInstanceOption(self.handle, key, value), f"设置选项 {key}")

    def connect(self, request):
        self.prepare(request)
        dll = self.dll
        device = request["device"]
        MuMu12().verify(device)
        preset = b"MuMuEmulator12"
        dll.AsstSetConnectionExtras(
            preset,
            encode(
                {
                    "path": device["path"],
                    "index": device["index"],
                    "client_type": "Official",
                    "touch": request["touch_mode"] == "MumuExtras",
                }
            ),
        )
        _check(
            dll.AsstConnect(
                self.handle, device["adb"].encode(), device["address"].encode(), preset
            ),
            "连接设备",
        )

    def load_resource(self, root):
        _check(self.dll.AsstLoadResource(root.encode()), "加载资源")

    def append(self, name, params):
        task_id = self.dll.AsstAppendTask(self.handle, name.encode(), encode(params))
        _check(task_id > 0, f"添加 {name} 任务")
        return task_id

    def start(self):
        _check(self.dll.AsstStart(self.handle), "启动任务")

    def running(self):
        return bool(self.dll.AsstRunning(self.handle))

    def request_capture(self):
        call = self.dll.AsstAsyncScreencap(self.handle, 0)
        _check(call > 0, "请求截图")
        return call

    def capture(self):
        limit = 32 * 1024 * 1024
        buffer = c.create_string_buffer(limit)
        size = self.dll.AsstGetImage(self.handle, buffer, limit)
        _check(8 <= size <= limit and buffer[:8] == b"\x89PNG\r\n\x1a\n", "获取图像")
        return buffer[:size]

    def close(self):
        if self.handle:
            try:
                _check(self.dll.AsstStop(self.handle), "停止任务")
            finally:
                self.dll.AsstDestroy(self.handle)
                self.handle = None


HOME = {"StartUp", "StartAtHome", "Home", "ToggleSettingsMenu", "StartWithSanity"}
BATTLES = {"Fight", "Copilot", "SSSCopilot", "StrongholdProtocol", "Roguelike"}


def _leaf(payload):
    details = payload.get("details") or {}
    if payload.get("subtask") == "ProcessTask" and isinstance(details, dict):
        return (details.get("full_task") or details.get("task") or "").rsplit("@", 1)[-1]
    return ""


class Session:
    """Core idle and matching terminal evidence are both required before advancing."""

    def __init__(self, pipe):
        self.pipe = pipe
        self.pending = queue.SimpleQueue()
        self.ids = set()
        self.enhanced = False
        self.day = (time.time() + 4 * 3600) // 86400

    def receive(self, message, raw, _context=None):
        # Never throw through C or perform I/O on MaaCore's callback thread.
        self.pending.put((message, raw, time.time_ns() // 1_000_000))

    def check(self):
        if self.pipe.poll():
            raise RuntimeError("cancelled")
        if (time.time() + 4 * 3600) // 86400 != self.day:
            raise RuntimeError("已跨越游戏日刷新时间")

    def event(self, wait=0, *, recoverable=None):
        try:
            msg, raw, stamp = self.pending.get(timeout=wait)
        except queue.Empty:
            return None
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise TypeError("MaaCore 回调格式无效")
        self.pipe.send(("event", {"message": msg, "payload": payload, "received_at_ms": stamp}))
        what = payload.get("what")
        details = payload.get("details") or {}
        if msg == 2 and what == "FastestWayToScreencap":
            self.enhanced = details.get("method") == "MumuExtras"
            _check(self.enhanced, "验证 MuMu 增强截图")
        identity = (payload.get("taskid"), payload.get("taskchain"))
        if (
            msg in (0, 1, 10004)
            or (msg == 10000 and (identity != recoverable or details))
            or (msg == 2 and what in {"Disconnect", "ResolutionChanged"})
            or (msg == 20003 and what == "FightStopped" and details.get("reason") == "offline")
            or (
                msg == 20001
                and payload.get("taskchain") != "StartUp"
                and _leaf(payload) in {"OfflineConfirm", "OfflineConfirmAfterBattle"}
            )
        ):
            raise RuntimeError(f"MaaCore 执行失败或连接中断（回调 {msg}）")
        return msg, payload, stamp

    def screenshot(self, api):
        # AsstGetImage only encodes the cache. Wait for a fresh frame or fail.
        call = api.request_capture()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.check()
            event = self.event(0.05)
            if event:
                msg, p, _ = event
                if msg == 4 and p.get("what") == "Screencap" and p.get("async_call_id") == call:
                    _check(p["details"].get("ret") is True, "截图")
                    return api.capture()
        raise RuntimeError("截图超时")

    def task(self, api, name, params, *, allow_exhausted=False, allow_no_proxy=False):
        self.check()
        task_id = api.append(name, params)
        if task_id <= 0 or task_id in self.ids:
            raise RuntimeError("任务编号无效或重复")
        self.ids.add(task_id)
        self.check()
        api.start()
        started = complete = switched = navigating = False
        # Patch 0008 emits a chain error after a verified, exhausted retry budget.
        # Only the caller's reducer may consume this specific failure as an outcome.
        copilot = (
            allow_exhausted
            and name == "Copilot"
            and params.get("auto_restart") is True
            and params.get("wait_for_result") is True
            and params.get("auto_restart_times") == 2
        )
        annihilation = (
            allow_exhausted
            and allow_no_proxy
            and name == "Fight"
            and params.get("stage") == "Annihilation"
        )
        defeated = exhausted = no_proxy = battle = False
        home = idle = None
        start = progress = time.monotonic()
        stall = 1200 if name in BATTLES else 300
        while True:
            self.check()
            now = time.monotonic()
            if (
                now - progress >= stall
                or (name == "Infrast" and now - start >= 1800)
                or (name == "StartUp" and now - start >= 300)
            ):
                raise RuntimeError(f"{name} 执行超时")
            recoverable = exhausted or (no_proxy and not battle)
            event = self.event(0.05, recoverable=(task_id, name) if recoverable else None)
            if event:
                msg, p, stamp = event
                if p.get("taskid") != task_id or p.get("taskchain") != name:
                    continue
                if msg == 10001:
                    started = True
                elif msg in (10002, 10000):
                    _check(started, f"{name} 启动验证")
                    complete = True
                elif started and annihilation:
                    if (
                        p.get("what") in ("StageDrops", "FightStopped")
                        or _leaf(p) == "StartButton1"
                    ):
                        battle = True
                    if (
                        msg == 20002
                        and p.get("subtask") == "ProcessTask"
                        and (p.get("details") or {}).get("full_task", "").split("@")[-2:]
                        == ["Annihilation", "UnableToAgent2"]
                    ):
                        no_proxy = True
                elif started and copilot and msg == 20003:
                    details = p.get("details") or {}
                    if p.get("what") == "CopilotBattleResult":
                        exhausted = False
                        defeated = (
                            details.get("outcome") in ("defeat", "abandoned_leak")
                            and details.get("will_restart") is False
                            and details.get("attempt") == 3
                        )
                    if p.get("what") == "CopilotAutoRestart":
                        exhausted = (
                            defeated
                            and details.get("state") == "LimitReached"
                            and details.get("times") == details.get("max_times") == 2
                        )
                elif started and name == "StartUp":
                    details = p.get("details") or {}
                    if msg == 20003 and p.get("what") == "StartUpStage":
                        stage = details.get("stage")
                        if stage in ("account_switch", "restart_game"):
                            switched = stage == "account_switch"
                            navigating, home = False, None
                        if stage == "login_navigation":
                            navigating = switched
                    if msg == 20003 and p.get("what") == "AccountSwitch":
                        _check(
                            details.get("account_name") == params["account_name"],
                            "账号身份核对",
                        )
                    if navigating and msg == 20002 and _leaf(p) in HOME:
                        home = stamp
                if msg in (10001, 10002, 10003, 20001, 20002, 20003):
                    progress = now
            if not api.running():
                if complete:
                    if name == "StartUp":
                        _check(home, "登录后首页验证")
                    return task_id, home
                if idle is None:
                    idle = now
                if now - idle > 30:
                    raise RuntimeError(f"未收到对应的 {name} 终态回调")

    def execute(self, request, factory):
        api = factory(request["core"], self.receive)
        try:
            check_version(api.version, request.get("expected_version"))
            self.pipe.send(("version", api.version))
            if request.get("probe"):
                if request.get("resources"):
                    # No device connection. The two JustReturn chains only exercise
                    # the DLL, callback thread and post-creation resource reload.
                    api.prepare(request)
                    for node, root in request["checks"]:
                        api.load_resource(root)
                        self.task(api, "Custom", {"task_names": [node]})
                    api.append(
                        "RecruitSlot",
                        {
                            "slot": 1,
                            "expected_tags": ["资深干员", "召唤", "远程位", "医疗干员", "治疗"],
                            "tags": ["资深干员"],
                            "time": 540,
                            "enable": False,
                        },
                    )
                return
            api.connect(request)
            deadline = time.monotonic() + 5
            while not self.enhanced:
                self.check()
                if time.monotonic() >= deadline:
                    raise RuntimeError("未确认启用 MuMu 增强截图")
                self.event(0.05)
            if request.get("startup"):
                self.pipe.send(("starting", None))
                _, stamp = self.task(api, "StartUp", request["startup"])
                self.pipe.send(("login", stamp))
            index = 0
            batch = request["tasks"]
            capture = request.get("capture", False)
            while batch:
                identities = []
                for task in batch:
                    self.check()
                    self.pipe.send(("admit", index))
                    if self.pipe.recv() != "run":
                        raise RuntimeError("cancelled")
                    task_id, _ = self.task(
                        api,
                        task["type"],
                        task["params"],
                        allow_exhausted=request.get("follow_up") and len(batch) == 1,
                        allow_no_proxy=task.get("allow_no_proxy") is True,
                    )
                    identities.append((task_id, task["type"]))
                    index += 1
                self.check()
                self.pipe.send(
                    ("drain", (index, identities, self.screenshot(api) if capture else None))
                )
                reply = self.pipe.recv()
                if reply == "stop":
                    raise RuntimeError("cancelled")
                batch, overlay, capture = reply
                if overlay:
                    self.check()
                    api.load_resource(overlay)
        finally:
            api.close()
            while not self.pending.empty():
                self.event()


def worker(pipe, factory):
    try:
        request = pipe.recv()
        Session(pipe).execute(request, factory)
    except Exception as exc:  # noqa: BLE001 - always report a failed child at the IPC boundary
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        pipe.send(("result", reason or "MaaCore 执行进程失败"))
    else:
        pipe.send(("result", None))
    finally:
        pipe.close()
