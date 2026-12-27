"""Drive one Atom through a single authenticated worker and successive Core receipts."""

import json
from collections import deque

from . import planning
from .config import write_json
from .skland import ServiceError


def needs_snapshot(job):
    policy, tasks = job["policy"], job["tasks"]
    return bool(
        {"recruit", "processing", "sss"} & set(tasks)
        or "fight" in tasks
        and "direct" not in policy.get("fight", {})
        or "infrast" in tasks
        and "infrast" not in job["progress"]
        and policy.get("infrast", {}).get("plans")
    )


def extras(events, what):
    return [
        e["payload"]["details"]
        for e in events
        if e["message"] == 20003 and e["payload"].get("what") == what
    ]


def leaf(details):
    return (details.get("full_task") or details.get("task") or "").rsplit("@", 1)[-1]


def last_confirmation(events):
    """A later attempt or a training swap invalidates an earlier room confirmation."""
    confirmed = None
    for event in events:
        payload = event.get("payload", {})
        details = payload.get("details") or {}
        subtask = payload.get("subtask")
        if subtask == "InfrastAssistantChangeTask":
            continue
        node = leaf(details)
        if (
            subtask == "InfrastTrainingTask"
            or "InfrastTraining" in node
            or event["message"] == 20001
            and node == "InfrastDormConfirmButton"
            or event["message"] == 20003
            and payload.get("what") == "CustomInfrastRoomOperators"
        ):
            confirmed = None
        if event["message"] == 20003 and payload.get("what") == "InfrastConfirmButton":
            facility = details.get("facility")
            confirmed = None
            if (
                facility
                and facility != "Training"
                and subtask == f"Infrast{facility}Task"
                and type(details.get("index")) is int
                and event.get("received_at_ms")
            ):
                confirmed = event["received_at_ms"] / 1000
    return confirmed


def nodes(events, name):
    return [
        e
        for e in events
        if e["message"] == 20002 and leaf(e["payload"].get("details") or {}) == name
    ]


def native(kind, params):
    return [{"type": kind, "params": params}]


def recruit(policy, snapshot, alert):
    params = planning.recruit_params(policy, snapshot)
    if not params.get("enable", True) or not params["times"]:
        return "skipped"
    events = yield native("Recruit", params)
    slots = {}
    for details in extras(events, "RecruitRareSlot"):
        slot = details["slot"]
        if slots.setdefault(slot, details) != details:
            slots[slot] = None
    choices = []
    for slot, details in sorted(slots.items()):
        if details is None:
            alert(f"公招第 {slot} 槽数据不一致，已留给玩家")
            continue
        choice = planning.plan_recruit(policy, snapshot, details)
        if choice["action"] == "recruit":
            choices.append(choice["params"])
        elif choice.get("unauthorized"):
            lines = [f"公招第 {slot} 槽有未授权星级，已保留整槽"]
            for item in choice["unauthorized"]:
                names = "、".join(op["name"] for op in item["opers"])
                lines.append(f"{item['level']} 星 {' + '.join(item['tags'])} → {names}")
            alert("\n".join(lines))
    budget = max(0, params["times"] - len(nodes(events, "RecruitConfirm")))
    for choice in choices[:budget]:
        events = yield native("RecruitSlot", choice)
        receipts = extras(events, "RecruitSlotResult")
        if len(receipts) != 1:
            raise RuntimeError("未确认公招槽位回执")
        result = receipts[0]
        if (
            result.get("slot") != choice["slot"]
            or result.get("time") != choice["time"]
            or sorted(result.get("tags", [])) != sorted(choice["tags"])
            or not (
                result.get("status") == "skipped"
                or (result.get("status") == "confirmed" and result.get("reason") == "recruiting")
            )
        ):
            raise RuntimeError("公招回执与预期不符")


def shift(d, job, snapshot, root):
    name, aid = job["account"], job["attempt_id"]
    decision = job["progress"].get("infrast")
    if not decision:
        config = job["policy"].get("infrast", {})

        def read(path):
            return json.loads((d.workspace.root / path).read_text("utf-8-sig"))

        plans = None
        if config.get("file"):
            plans = read(config["file"])
        elif config.get("plans"):
            plans = {key: read(path) for key, path in config["plans"].items()}
        with d.lock:
            requested = d.state.get(name, "orundum")
            decision = planning.resolve_infrast(
                job["policy"], snapshot, job["due_at"], plans, orundum=bool(requested)
            )
            d.scheduler.checkpoint(aid, "infrast", decision)
            if requested and decision["mode"] == "expert":
                d.state.put(name, "orundum", None)
        d.state.log(decision["reason"], name, "infrast")
    params = dict(decision["params"])
    if decision["document"]:
        path = root / "shift.json"
        write_json(path, decision["document"])
        params["filename"] = str(path)
    events = yield native("Infrast", params)
    original = decision.get("original", decision)
    with d.lock:
        if decision.get("production"):
            d.state.put(name, "mode", {"mode": decision["production"]})
        if planning.needs_audit(original):
            now = d.clock()
            d.state.put(
                name,
                "audit",
                {
                    "decision": original,
                    "uid": job["character_uid"],
                    "attempts": decision.get("attempts", 0),
                    "finished_at": now,
                    "confirmed_at": last_confirmation(events),
                    "next_at": now + 60,
                },
            )


def business(d, job, task, snapshot, root):
    policy, name = job["policy"], job["account"]
    core = policy.get("core", {})
    if task == "rewards":
        yield native("Award", core.get("Award", {}))
    elif task == "credit":
        today = (d.clock() + 14400) // 86400
        receipt = d.state.get(name, "credit", {})
        fight = policy.get("credit", {}).get("support_battle", True) and receipt.get("day") != today
        events = yield native("Mall", {"credit_fight": fight} | core.get("Mall", {}))
        success = nodes(events, "StageDrops-Stars-3")
        if success and not nodes(events, "FightMissionFailed"):
            event = success[0]
            if event.get("log") and event.get("line"):
                d.state.put(
                    name, "credit", {"day": today, "log": event["log"], "line": event["line"]}
                )
    elif task == "recruit":
        return (
            yield from recruit(policy, snapshot, lambda msg: d.state.alert(msg, name, "recruit"))
        )
    elif task == "infrast":
        yield from shift(d, job, snapshot, root)
    elif task == "fight" and "direct" in policy["fight"]:
        from .combat.receipts import settlement

        (params,) = planning.plan_fight(policy, snapshot)
        events = yield native("Fight", params)
        receipt, _ = settlement(events, params["stage"])
        d.scheduler.checkpoint(job["attempt_id"], "direct", receipt)
    elif task == "fight":
        from .combat import fight

        return (yield from fight(d, job, snapshot, root))
    elif task == "processing":
        from .workshop import processing

        return (yield from processing(d, job, snapshot, root))
    elif task == "sss":
        from .sss import sss

        return (yield from sss(d, job, snapshot, root))
    elif task in ("roguelike", "stronghold_protocol"):
        from .modes import roguelike, stronghold_protocol

        route = roguelike if task == "roguelike" else stronghold_protocol
        return (yield from route(d, job, snapshot, root))
    else:
        raise ValueError("未知业务")


def run_job(d, job, stop):
    name, aid = job["account"], job["attempt_id"]
    root = d.workspace.root / "runs" / aid
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    account = d.accounts.local(name)
    if account["character_uid"] != job["character_uid"]:
        return "failed", "账号角色与日程绑定不符"
    peers = [
        d.accounts.local(k)["phone"]
        for k, p in d.profiles.items()
        if k != name and p["device"] == job["device"]
    ]
    try:
        snapshot = d.accounts.perform(name, "snapshot") if needs_snapshot(job) else {}
    except ServiceError as exc:
        return "snapshot_unavailable", str(exc)

    remaining = deque(job["tasks"])
    started = False

    def fail_processing(reason):
        d.scheduler.fail_task(aid, "processing", reason)
        d.state.alert("加工未确认，仍将尝试正式换班。" + reason, name, "processing")
        remaining.popleft()

    def sequence():
        nonlocal started
        while remaining:
            task = remaining[0]
            started = False
            if stop.is_set():
                raise InterruptedError("已中断")
            try:
                outcome = yield from business(d, job, task, snapshot, root)
            except (RuntimeError, ValueError, OSError) as exc:
                if task != "processing" or "infrast" not in remaining or stop.is_set():
                    raise
                fail_processing(str(exc))
                continue
            if task == "fight" and any(
                job["progress"].get(k, {}).get("status") == "failed"
                for k in ("clearance", "annihilation")
            ):
                d.scheduler.fail_task(aid, task, "已执行后续作战，但推关或剿灭未完成")
            elif outcome == "skipped":
                d.scheduler.complete_task(aid, task, status="skipped")
            else:
                d.scheduler.complete_task(aid, task)
            remaining.popleft()
        themes = d.workspace.profiles[name].get("themes")
        if themes and started and not stop.is_set():
            yield native("SwitchTheme", {"themes": themes})

    def before_task(task):
        nonlocal started
        if stop.is_set():
            return False
        if not started:
            current = remaining[0]
            d.scheduler.start_task(aid, current)
            d.current_tasks[aid] = current
            d.state.log(f"开始执行 {current}", name, "execution")
            if current == "infrast":
                with d.lock:
                    d.state.put(name, "audit", None)
            started = True
        if task["type"] == "SSSCopilot":
            d.scheduler.mark_sss_combat(aid)

    def follow_up(events):
        try:
            return flow.send(events)
        except StopIteration:
            return None

    device = None
    try:
        while remaining:
            flow = sequence()
            initial = next(flow, None)
            if initial is None:
                break
            if stop.is_set():
                return "interrupted", "已中断"
            if device is None:
                try:
                    device = d.devices.ensure(job["device"], stop)
                except (OSError, RuntimeError):
                    return (
                        ("interrupted", "已中断") if stop.is_set() else ("failed", "模拟器启动失败")
                    )
            options = d.workspace.settings
            batch = initial if isinstance(initial, dict) else {"tasks": initial}
            report = d.session(
                device=device,
                core=d.core,
                resources=d.resources(),
                work_dir=root,
                phone=account["phone"],
                peer_phones=peers,
                stop=stop,
                startup=job["policy"].get("core", {}).get("StartUp", {}),
                timeout=options.get("execution_timeout", 0),
                touch_mode=options.get("touch_mode", "MiniTouch"),
                ocr=options.get("ocr", {}),
                before_task=before_task,
                follow_up=follow_up,
                **batch,
            )
            flow.close()
            if report.get("login_at_ms"):
                d.state.put("", "login", report["login_at_ms"] // 1000)
            if stop.is_set():
                return "interrupted", "已中断"
            if report["ok"] and not remaining:
                break
            reason = report.get("error") or "未收到完整业务回执"
            # A failed native processing chain may leave the UI in an unknown room.
            # Only a new authenticated session can safely proceed to the shift.
            if started and remaining and remaining[0] == "processing" and "infrast" in remaining:
                fail_processing(reason)
                continue
            return "retry", reason
        return "succeeded", ""
    except InterruptedError:
        return "interrupted", "已中断"
    except (RuntimeError, ValueError, OSError) as exc:
        return "failed", str(exc)
    finally:
        if device is not None:
            d.devices.release(job["device"])
