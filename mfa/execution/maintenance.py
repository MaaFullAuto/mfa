"""One already-admitted, idle maintenance batch for the Official game client."""

import re
import struct
import tempfile
import zipfile
import zlib
from http.client import HTTPException
from pathlib import Path

from ._apk import OfficialAPK, check_cancelled
from .devices import PACKAGE, MuMu12, close_client, command
from .session import _execute

PREFIX = "Planner@GameResources@"
CHECK = PREFIX + "Check"
READY = PREFIX + "Ready"
UPDATE_ERRORS = (
    RuntimeError,
    ValueError,
    OSError,
    KeyError,
    HTTPException,
    struct.error,
    zipfile.BadZipFile,
    zlib.error,
)


def readiness_graph():
    return {
        CHECK: {
            "algorithm": "JustReturn",
            "next": [READY, PREFIX + "DownloadPrompt", PREFIX + "Wait"],
        },
        READY: {
            "baseTask": "GameStart",
            "template": "GameStart.png",
            "action": "DoNothing",
            "next": [],
            "sub": [],
            "onErrorNext": [],
            "exceededNext": [],
            "reduceOtherTimes": [],
            "postDelay": 0,
        },
        PREFIX + "Wait": {
            "algorithm": "JustReturn",
            "action": "DoNothing",
            "postDelay": 10000,
            "maxTimes": 2147483647,
            "next": [CHECK],
        },
        PREFIX + "DownloadPrompt": {
            "algorithm": "OcrDetect",
            "text": ["下载资源", "资源下载", "资源更新", "更新资源", "客户端资源"],
            "roi": [200, 150, 880, 350],
            "action": "DoNothing",
            "next": [PREFIX + "ConfirmDownload", PREFIX + "Wait"],
        },
        PREFIX + "ConfirmDownload": {
            "algorithm": "OcrDetect",
            "text": ["确定", "确认", "开始下载", "立即下载"],
            "fullMatch": True,
            "roi": [550, 350, 650, 260],
            "action": "ClickSelf",
            "postDelay": 1000,
            "next": [PREFIX + "Wait"],
        },
    }


def _ready(events):
    task_id = None
    matched = None
    for event in events:
        p = event["payload"]
        msg = event["message"]
        if p.get("taskchain") != "Custom":
            continue
        if msg == 10001:
            task_id = p.get("taskid")
        if not task_id or p.get("taskid") != task_id:
            continue
        if msg == 20002 and p.get("subtask") == "ProcessTask":
            details = p.get("details") or {}
            name = details.get("full_task") or details.get("task")
            if name == READY or (
                name == "Ready" and p.get("pre_task") == CHECK and p.get("first") == [CHECK]
            ):
                matched = {"log": event["log"], "line": event["line"]}
        if msg in (10000, 10004) or (msg == 20000 and matched):
            break
        if msg == 10002 and matched:
            return matched
    raise RuntimeError("未确认出现黄色 START 界面")


def _adb(device, *args, timeout=15):
    return command(device["adb"], "-s", device["address"], *args, timeout=timeout)


def _installed(device):
    raw = _adb(device, "shell", "dumpsys", "package", PACKAGE)
    code = re.search(r"\bversionCode=([0-9]+)\b", raw)
    name = re.search(r"\bversionName=(\S+)", raw)
    if not code or not name:
        raise RuntimeError("请先安装并登录明日方舟官服客户端")
    return {"package": PACKAGE, "version_code": int(code[1]), "version_name": name[1]}


def _launch(device):
    intent = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
    result = _adb(
        device, "shell", "cmd", "package", "resolve-activity", "--brief", *intent, "-p", PACKAGE
    )
    component = result.splitlines()[-1] if result else ""
    if not re.fullmatch(re.escape(PACKAGE) + r"/[A-Za-z0-9._$]+", component):
        raise RuntimeError("找不到官服客户端启动入口")
    output = _adb(device, "shell", "am", "start", "-W", *intent, "-n", f"'{component}'", timeout=60)
    if not re.search(r"^Status:\s*ok\s*$", output, re.MULTILINE):
        raise RuntimeError("官服客户端启动失败")


def _resources(device, **options):
    launched = False

    def start():
        nonlocal launched
        close_client(device)
        launched = True
        _launch(device)

    try:
        report = _execute(
            device=device,
            startup=None,
            tasks=[{"type": "Custom", "params": {"task_names": [CHECK]}}],
            graph=readiness_graph(),
            timeout=3600,
            before_dispatch=start,
            close_game=False,
            **options,
        )
        if not report["ok"]:
            raise RuntimeError(report["error"])
        return _ready(report["events"])
    finally:
        if launched:
            close_client(device)


def _error(exc):
    return str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__


def maintain(
    *,
    devices,
    names,
    core,
    resources,
    work_dir,
    expected_version=None,
    stop=None,
    before_install=None,
    pending=None,
):
    """Caller owns the 06:00 exemption, idle gate, enabled profile set and durable install notices."""
    names = list(dict.fromkeys(names))
    pending = pending or {}
    reports = {name: {"ok": False, "status": "failed", "error": None} for name in names}
    if not names:
        return reports
    work = Path(work_dir).absolute()
    work.mkdir(parents=True, exist_ok=True)
    try:
        release = OfficialAPK(stop)
        target = release.target
    except UPDATE_ERRORS as exc:
        target = None
        for name, item in reports.items():
            if name not in pending:
                item["error"] = _error(exc)

    with tempfile.TemporaryDirectory(dir=work, prefix="apk-") as temp:
        artifact = None
        for name, report in reports.items():
            if report["error"]:
                continue
            # A saved install admission can be reconciled without the network.
            # Never overwrite a newer installation or retry an unavailable APK.
            desired = target or pending[name]
            report["target"] = desired
            if name in pending:
                report["status"] = "recovery_required"
            device = None
            try:
                check_cancelled(stop)
                device = devices.ensure(name, stop)
                current = _installed(device)
                report["current"] = current
                if current["version_code"] > desired["version_code"]:
                    report.update(ok=True, status="ahead")
                    continue
                if current["version_code"] == desired["version_code"] and current != desired:
                    raise RuntimeError("官服客户端版本信息不一致")
                if current != desired:
                    if target is None:
                        raise RuntimeError("离线状态无法核实待确认的安装")
                    if artifact is None:
                        path = Path(temp) / "official.apk"
                        release.download(path)
                        artifact = path
                    check_cancelled(stop)
                    MuMu12().verify(device)
                    if _installed(device) != current:
                        raise RuntimeError("维护期间已安装的 APK 发生变化")
                    if before_install and before_install(name, target) is False:
                        raise RuntimeError("本次未获准安装 APK")
                    check_cancelled(stop)
                    close_client(device)
                    check_cancelled(stop)
                    report["status"] = "recovery_required"
                    # Never cancel the install or its verification after handing it to Android.
                    reply = _adb(device, "install", "-r", str(artifact), timeout=900)
                    MuMu12().verify(device)
                    if "Success" not in reply.splitlines() or _installed(device) != target:
                        raise RuntimeError("无法确认 APK 是否安装成功")
                    report["current"] = target
                report["status"] = "resources_pending"
                report["evidence"] = _resources(
                    device,
                    core=core,
                    resources=resources,
                    work_dir=work,
                    expected_version=expected_version,
                    stop=stop,
                )
                report.update(ok=True, status="ready")
            except UPDATE_ERRORS as exc:
                report["error"] = _error(exc)
            finally:
                if device is not None:
                    devices.release(name)
    return reports
