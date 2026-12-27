"""Public entry points. Only a disposable spawn child may load MaaCore."""

import json
import math
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path

from ._core import NativeCore, check_version, encode, worker
from ._windows import worker_job
from .devices import close_client

REQUIRED_PATCHES = {
    "0001": "terminal_callbacks",
    "0002": "startup_task_id",
    "0003": "template_paths",
    "0005": "event_shop_result",
    "0006": "structured_fight_callbacks",
    "0007": "originium_shard_recipe",
    "0008": "copilot_battle_result",
    "0009": "sss_formation",
    "0010": "unlimited_item",
    "0011": "account_switch",
    "0012": "recruit_slot",
}


def _library(core, expected_version):
    path = Path(core).absolute()
    # Explicit DLL paths are for development. Bundles carry the build manifest
    # because release revisions restart at each upstream tag.
    if path.is_dir():
        manifest = json.loads((path / "manifest.json").read_bytes())
        if (
            not isinstance(manifest, dict)
            or manifest.get("target") != "win-x64"
            or manifest.get("core_library") != "MaaCore.dll"
        ):
            raise ValueError("配套 MaaCore 的目标平台或文件名无效")
        patches = manifest.get("applied_patches")
        if not isinstance(patches, list) or not all(isinstance(p, str) for p in patches):
            raise ValueError("配套 MaaCore 补丁清单无效")
        applied = {name.partition("-")[0] for name in patches}
        for key, feature in REQUIRED_PATCHES.items():
            if key not in applied:
                raise ValueError(f"core_patch_required:{feature}")
        label = manifest["version_label"]
        check_version(label, expected_version)
        expected_version = label
        path /= "MaaCore.dll"
    # The embedded runtime is isolated and always loads its own bundled DLL.
    override = None if sys.flags.isolated else os.getenv("MAA_FULLAUTO_CORE_LIBRARY")
    if override:
        path = Path(override)
        if not path.is_absolute() or path.suffix.lower() != ".dll":
            raise ValueError("MAA_FULLAUTO_CORE_LIBRARY 需要 DLL 的绝对路径")
    return {"core": str(path), "expected_version": expected_version}


def _roots(resources):
    result = []
    for item in resources:
        root = Path(item).absolute()
        if root.name.casefold() == "resource" and not (root / "resource").is_dir():
            root = root.parent
        if not (root / "resource").is_dir():
            raise ValueError(f"{root} 下缺少 MaaCore 的 resource 目录")
        result.append(str(root))
    if not result:
        raise ValueError("缺少 MaaCore 基础资源")
    return result


def _overlay(work, graph, templates):
    overlay = work / "overlay"
    # MaaCore loads the template directory only when this root has task data.
    if graph or templates:
        graph = graph or {}
        if not all(k.startswith("Planner@") and isinstance(v, dict) for k, v in graph.items()):
            raise ValueError("自定义节点必须使用 Planner@ 前缀")
        tasks = overlay / "resource/tasks"
        tasks.mkdir(parents=True)
        (tasks / "custom.json").write_bytes(encode(graph))
    if templates:
        folder = overlay / "resource/template/custom-maa-planner"
        folder.mkdir(parents=True)
        for key, source in templates.items():
            name = key.removeprefix("custom-maa-planner/")
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.png", name):
                raise ValueError("自定义模板名无效")
            with Path(source).open("rb") as src, (folder / name).open("xb") as dst:
                shutil.copyfileobj(src, dst)
    return str(overlay)


def _mask(phone):
    if not isinstance(phone, str) or not re.fullmatch(r"[0-9]{11}", phone):
        raise ValueError("共享设备的每个账号都需要 11 位手机号")
    return phone[:3] + "****" + phone[-4:]


def _startup(phone, peers, options):
    login = _mask(phone)
    if any(_mask(peer) == login for peer in peers):
        raise ValueError("共享设备的多个账号具有相同的脱敏手机号")
    params = dict(options or {})
    if (
        params.get("account_name", login) != login
        or params.get("client_type", "Official") != "Official"
    ):
        raise ValueError("StartUp 登录信息与账号配置冲突")
    return {
        "start_game_enabled": True,
        **params,
        "enable": True,
        "client_type": "Official",
        "account_name": login,
    }


def _tasks(tasks, *, combat=False):
    if not tasks:
        raise ValueError("业务任务列表为空")
    normalized = []
    for task in tasks:
        name = task["type"]
        params = task.get("params", {})
        if (
            not isinstance(name, str)
            or not name.isascii()
            or not name.isalnum()
            or name in ("StartUp", "CloseDown")
            or not isinstance(params, dict)
            or params.get("enable", True) is not True
            or params.get("client_type", "Official") != "Official"
        ):
            raise ValueError("业务任务无效或已停用")
        if name == "SSSCopilot":
            if params.get("auto_restart") or params.get("loop_times", 1) != 1:
                raise ValueError("保全派驻不允许自动重开")
            combat = True
        if (
            combat
            and name == "Custom"
            and any(
                n.startswith("Planner@SSS") and "proxy" in n.casefold()
                for n in params.get("task_names", [])
            )
        ):
            raise ValueError("保全实战后禁止全权委托")
        row = {"type": name, "params": params}
        if task.get("allow_no_proxy") is True:
            row["allow_no_proxy"] = True
        normalized.append(row)
    return json.loads(encode(normalized))


def _report():
    return {
        "ok": False,
        "error": None,
        "dispatched": False,
        "logged_in": False,
        "login_at_ms": None,
        "events": [],
        "version": None,
        "started": False,
    }


@contextmanager
def _lifetime(process, parent):
    with worker_job(process):
        try:
            yield
        finally:
            if process.is_alive():
                try:
                    parent.send("stop")
                except (EOFError, OSError):
                    pass
                process.join(2)


def _supervise(
    request,
    stop=None,
    timeout=0,
    on_event=None,
    before_dispatch=None,
    before_task=None,
    *,
    factory=NativeCore,
    follow_up=None,
):
    """Admission happens in the parent. Never release a device while its child is alive."""
    result = _report()
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("执行超时时长无效")
    if stop is not None and stop.is_set():
        return {**result, "error": "cancelled"}
    deadline = time.monotonic() + (timeout or 86460)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=worker, args=(child, factory), daemon=True)
    log_path = Path(request["work_dir"], "callbacks.jsonl") if "work_dir" in request else None
    process.start()
    child.close()
    try:
        with _lifetime(process, parent), log_path.open("xb") if log_path else nullcontext() as log:
            parent.send({**request, "follow_up": follow_up is not None})
            next_task = 0
            offset = None
            tasks = request.get("tasks", []).copy()
            silence = time.monotonic() + 300
            while True:
                now = time.monotonic()
                if stop is not None and stop.is_set():
                    result["error"] = "cancelled"
                    break
                if now >= min(deadline, silence):
                    result["error"] = "timeout"
                    break
                if not parent.poll(0.05):
                    if not process.is_alive():
                        raise EOFError
                    continue
                kind, value = parent.recv()
                silence = time.monotonic() + (1260 if result["dispatched"] else 300)
                if kind == "version":
                    result["version"] = value
                elif kind == "starting":
                    result["started"] = True
                elif kind == "login":
                    result.update(logged_in=True, login_at_ms=value)
                elif kind == "event":
                    value.update(line=len(result["events"]) + 1, log=str(log_path))
                    log.write(encode(value) + b"\n")
                    log.flush()
                    result["events"].append(value)
                    if on_event:
                        on_event(value)
                elif kind == "admit":
                    if value != next_task or (request.get("startup") and not result["logged_in"]):
                        raise RuntimeError("MaaCore 任务下发顺序无效")
                    if offset is None:
                        offset = len(result["events"])
                    if value == 0 and before_dispatch and before_dispatch() is False:
                        raise RuntimeError("业务任务未获准执行")
                    if before_task and before_task(tasks[value]) is False:
                        raise RuntimeError("MaaCore 任务未获准执行")
                    if stop is not None and stop.is_set():
                        result["error"] = "cancelled"
                        break
                    if time.monotonic() >= deadline:
                        result["error"] = "timeout"
                        break
                    result["dispatched"] = True
                    next_task += 1
                    parent.send("run")
                elif kind == "drain":
                    value, identities, png = value
                    if value != next_task or next_task != len(tasks) or offset is None:
                        raise RuntimeError("MaaCore 本批任务数量不符")
                    # Only the trusted controller owns this callback. Nothing callable
                    # crosses the process boundary or is read from a schedule.
                    events = [
                        event
                        for event in result["events"][offset:]
                        if (event["payload"].get("taskid"), event["payload"].get("taskchain"))
                        in identities
                    ]
                    if png is not None:
                        events.append({"message": -1, "png": png})
                    more = follow_up(events) if follow_up else None
                    capture = False
                    offset = None
                    overlay = None
                    if isinstance(more, dict):
                        capture = more.get("capture") is True
                        if more.get("graph") or more.get("templates"):
                            overlay = _overlay(
                                Path(request["work_dir"], f"batch-{value}"),
                                more.get("graph"),
                                more.get("templates"),
                            )
                        more = more["tasks"]
                    batch = (
                        _tasks(more, combat=any(t["type"] == "SSSCopilot" for t in tasks))
                        if more
                        else []
                    )
                    tasks.extend(batch)
                    parent.send((batch, overlay, capture))
                elif kind == "result":
                    result["error"] = value
                    process.join(5)
                    if not value:
                        if (
                            process.exitcode != 0
                            or not result["version"]
                            or next_task != len(tasks)
                        ):
                            raise RuntimeError("MaaCore 回执不完整或执行进程异常退出")
                        if log:
                            os.fsync(log.fileno())
                        result["ok"] = True
                    break
                else:
                    raise RuntimeError("MaaCore 执行进程返回意外消息")
    except (EOFError, BrokenPipeError, ConnectionError):
        result["error"] = "MaaCore 执行进程崩溃或连接中断"
    except Exception as exc:  # noqa: BLE001 - caller hooks must not bypass child cleanup/reporting
        result["error"] = (
            str(exc)
            if isinstance(exc, (RuntimeError, ValueError))
            else f"执行进程错误（{type(exc).__name__}）"
        )
    finally:
        if process.is_alive():
            process.kill()
        process.join()
        parent.close()
        process.close()
    return result


def probe_core(core, expected_version=None, timeout=30, *, resources=None, work_dir=None):
    """Check exports and optionally exercise an offline pair of custom task chains."""
    try:
        request = {"probe": True, **_library(core, expected_version)}
        if resources is not None:
            parent = Path(work_dir).absolute()
            parent.mkdir(parents=True, exist_ok=True)
            work = Path(tempfile.mkdtemp(prefix="probe-", dir=parent))
            checks = []
            for node in ("Planner@Probe@First", "Planner@Probe@Second"):
                root = _overlay(work / str(len(checks)), {node: {"algorithm": "JustReturn"}}, None)
                checks.append((node, root))
            request.update(
                resources=_roots(resources),
                work_dir=str(work),
                checks=checks,
                touch_mode="MiniTouch",
                ocr="cpu",
            )
        result = _supervise(request, timeout=timeout)
        if resources is not None and result["ok"]:
            observed = [
                event["payload"].get("details", {}).get("full_task")
                for event in result["events"]
                if event["message"] == 20002
            ]
            if not all(name in observed for name, _ in checks):
                result.update(ok=False, error="未收到对应的 MaaCore 探测节点回调")
        return result
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        return {**_report(), "error": str(exc) or type(exc).__name__}


def _execute(
    *,
    device,
    core,
    resources,
    work_dir,
    startup,
    tasks,
    stop=None,
    timeout=0,
    on_event=None,
    before_dispatch=None,
    before_task=None,
    graph=None,
    templates=None,
    expected_version=None,
    close_game=True,
    touch_mode="MiniTouch",
    ocr="auto",
    follow_up=None,
    capture=False,
):
    roots = _roots(resources)
    work_dir = Path(work_dir).absolute()
    work_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="session-", dir=work_dir))
    if graph or templates:
        roots.append(_overlay(work, graph, templates))
    request = {
        **_library(core, expected_version),
        "resources": roots,
        "work_dir": str(work),
        "device": device,
        "startup": startup,
        "tasks": _tasks(tasks),
        "capture": capture,
        "touch_mode": touch_mode,
        "ocr": ocr,
    }
    result = _supervise(
        request, stop, timeout, on_event, before_dispatch, before_task, follow_up=follow_up
    )
    if close_game and result["started"]:
        try:
            close_client(device)
        except (OSError, ValueError, RuntimeError) as exc:
            result.update(ok=False, error=result["error"] or f"关闭游戏失败，{exc}")
    return result


def run_session(
    *,
    device,
    core,
    resources,
    work_dir,
    phone,
    tasks,
    stop=None,
    timeout=0,
    startup=None,
    peer_phones=(),
    on_event=None,
    before_dispatch=None,
    before_task=None,
    graph=None,
    templates=None,
    expected_version=None,
    close_game=True,
    touch_mode="MiniTouch",
    ocr="auto",
    follow_up=None,
    capture=False,
):
    """Run one business with a fresh authenticated session. ok describes Core transport.

    follow_up receives only the current business batch events and may return
    additional tasks or a dict with tasks, graph, templates and capture. None or [] ends.
    capture=True appends a transient PNG event only to the next follow_up call.
    Interpret business-specific evidence from events. A true dispatched flag means
    execution was admitted and may have started, even if the worker crashed.
    """
    try:
        return _execute(
            device=device,
            core=core,
            resources=resources,
            work_dir=work_dir,
            startup=_startup(phone, peer_phones, startup),
            tasks=tasks,
            stop=stop,
            timeout=timeout,
            on_event=on_event,
            before_dispatch=before_dispatch,
            before_task=before_task,
            graph=graph,
            templates=templates,
            expected_version=expected_version,
            close_game=close_game,
            touch_mode=touch_mode,
            ocr=ocr,
            follow_up=follow_up,
            capture=capture,
        )
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        return {**_report(), "error": str(exc) or type(exc).__name__}
