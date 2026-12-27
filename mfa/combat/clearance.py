"""First clears, story skips, challenge badges and separately evidenced reruns."""

import json

from .. import PACKAGE
from ..config import write_json
from ..graphs import custom, graph
from ..jobs import native, nodes
from ..planning.copilot import cleared_stages, plan_clearance, select_job
from ..planning.fight import active
from ..planning.observations import roster
from .receipts import (
    add_drops,
    callbacks,
    checkpoint,
    insufficient_sanity,
    proof,
    settlement,
    steps,
)

ASSETS = PACKAGE / "resources"


def _key(job, row):
    return f"clearance:{job['character_uid']}:{row['activity_id']}"


def _won(row, event):
    return bool(
        event
        and event.get("log")
        and event.get("line")
        and active(row, event["received_at_ms"] // 1000)
    )


def restore(d, job, snapshot, stages):
    confirmed = cleared_stages(snapshot, [s for s in stages if not s.get("reopen")])
    fields = {_key(job, row) for row in stages}
    ledger = {field: d.state.get(job["account"], field, {}) for field in fields}
    for row in stages:
        facts = ledger[_key(job, row)]
        sid = row["stage_id"]
        row["cleared"] = (
            _won(row, facts.get(sid))
            or sid in confirmed
            or (not row.get("reopen") and bool(row.get("cleared")))
        )
        row["unlocked"] = row["cleared"] or bool(row.get("unlocked"))
        row["hard_cleared"] = _won(row, facts.get(row.get("hardStagedId")))


def _record(d, job, row, raid, receipt):
    if not active(row, receipt["received_at_ms"] // 1000):
        raise RuntimeError(f"{row['stage']} 通关回执不在开放期内")
    field = _key(job, row)
    facts = d.state.get(job["account"], field, {})
    facts[row["hardStagedId" if raid else "stage_id"]] = receipt
    d.state.put(job["account"], field, facts)
    if raid:
        row["hard_cleared"] = True
    else:
        row["cleared"] = row["unlocked"] = True


def _navigation(prefix, row, stages):
    region = row["zone_name"].strip('“”" ')
    if not region:
        raise RuntimeError(f"{row['stage']} 缺少可核对的活动分区名称")
    codes = [s["stage"] for s in stages if s["zone_id"] == row["zone_id"]]
    labels = list(dict.fromkeys([row["activity_name"], *row.get("activity_labels", []), region]))
    nav = (
        graph("home", prefix)
        | graph("terminal", prefix)
        | graph("entry", prefix, {"text": labels, "next": []}, {"Root": "Activity"})
        | graph("clearance", prefix, {"region": region, "codes": codes})
    )
    # Each phase is one ProcessTask. task_names within a Custom task are alternatives.
    return {
        "graph": nav,
        "tasks": [
            custom(f"{prefix}@{key}")["tasks"][0]
            for key in ("ToHome", "Terminal", "Activity", "Area")
        ],
    }


def _story(prefix, code):
    events = yield custom(prefix + "@PlotBegin", graph=graph("story", prefix, {"code": code}))
    order = iter(name for name, _ in steps(events))
    if not nodes(events, "PlotPanel") or not all(
        key in order
        for key in ("BattleStartPlot", "SkipBattlePlotConfirm", "EndOfPlot", "PlotReturned")
    ):
        raise RuntimeError(f"{code} 未确认跳过剧情并回到地图")
    return proof(nodes(events, "PlotReturned")[-1])


def _badge(prefix, code):
    raid = json.loads(
        (ASSETS / "raid-completion.json").read_text("utf-8").replace("Planner@Raid@", prefix + "@")
    )
    for key in ("ClickStageName", "ClickedCorrectStage"):
        raid[f"{prefix}@{key}"]["text"] = [code]
    templates = {
        f"custom-maa-planner-raid-{state}.png": ASSETS / "custom-maa-planner" / f"raid-{state}.png"
        for state in ("completed", "incomplete")
    }
    events = yield custom(prefix + "@Begin", graph=raid, templates=templates)
    verdicts = [
        (name, event)
        for name, event in steps(events)
        if name in {"Completed", "Incomplete", "Unknown"}
    ]
    if len(verdicts) != 1 or verdicts[0][0] == "Unknown":
        raise RuntimeError(f"{code} 突袭徽章状态不明")
    verdict, event = verdicts[0]
    _confirm_stage(events, code, event)
    return verdict, proof(event)


def _confirm_stage(events, code, last):
    headers = [e for name, e in steps(events) if name in ("ConfirmStage", "ClickedCorrectStage")]
    if (
        len(headers) != 1
        or headers[0]["payload"]["details"].get("result", {}).get("text") != code
        or events.index(headers[0]) >= events.index(last)
    ):
        raise RuntimeError(f"无法核实已选中 {code}")


def _proxy(prefix, row, d, job, snapshot):
    code = row["stage"]
    events = yield custom(
        prefix + "@StageNavigationBegin", graph=graph("reopen", prefix, {"code": code})
    )
    steps_seen = list(steps(events))
    if not steps_seen:
        raise RuntimeError(f"未能确认 {code} 的代理状态")
    status, event = steps_seen[-1]
    _confirm_stage(events, code, event)
    if status in ("NoProxy", "NoProxyAlt"):
        return None
    if status != "UsePrtsSuccessCheck" or not active(row, d.clock()):
        raise RuntimeError(f"{code} 未确认可用代理")
    # Fight without a stage starts on the *selected* panel. Never retarget it.
    core = job["policy"].get("core", {}).get("Fight", {})
    params = {"medicine_expire_days": 2} | core | {"times": 1, "series": 1}
    params.pop("drops", None)
    events = yield native("Fight", params)
    if insufficient_sanity(events):
        return {"reason": "理智不足", **proof(callbacks(events, "FightStopped")[0])}
    receipt, totals = settlement(events, code, proxy=row["stage_id"])
    add_drops(snapshot, totals)
    return receipt


def copilot_params(job):
    params = job["policy"].get("core", {}).get("Copilot", {}).copy()
    for key in ("filename", "copilot_list", "support_unit_name"):
        params.pop(key, None)
    return params | {"formation": True, "support_unit_usage": 0, "loop_times": 1}


def _battle(job, path, target, doc):
    write_json(path, doc)
    entry = {
        "id": 0,
        "filename": str(path),
        "nav_name_override": target["stage"],
        "is_raid": target["raid"],
    }
    params = (
        {"use_sanity_potion": True}
        | copilot_params(job)
        | {
            "copilot_list": [entry],
            "wait_for_result": True,
            "auto_restart": True,
            "auto_restart_times": 2,  # two restarts after the initial attempt
        }
    )
    events = yield native("Copilot", params)
    loaded = callbacks(events, "CopilotListLoadTaskFileSuccess")
    results = callbacks(events, "CopilotBattleResult")
    expected = {"id": 0, "file_name": str(path), "stage_name": doc["stage_name"]}
    if (
        len(loaded) != 1
        or not expected.items() <= loaded[0]["payload"]["details"].items()
        or not 1 <= len(results) <= 3
        or events.index(loaded[0]) > events.index(results[0])
    ):
        raise RuntimeError(f"{target['stage']} 作业文件或结算回执不匹配")
    for index, event in enumerate(results, 1):
        row = event["payload"]["details"]
        restarting = index < len(results)
        if (
            row.get("stage_name") != doc["stage_name"]
            or row.get("attempt") != index
            or row.get("will_restart") is not restarting
            or restarting
            and row.get("outcome") not in ("defeat", "abandoned_leak")
        ):
            raise RuntimeError("推关重开次数或关卡不匹配")
    receipt = proof(results[-1])
    if len(results) == 3 and row.get("outcome") in ("defeat", "abandoned_leak"):
        return receipt | {"reason": "连续三次战败"}
    if (
        row.get("outcome") != "victory"
        or row.get("is_adverse") is not target["raid"]
        or row.get("stars") != 3
        or any(e["message"] == 10000 for e in events)
    ):
        raise RuntimeError(f"{target['stage']} 未确认目标难度的三星结算")
    return receipt


def _attempt(d, job, snapshot, root, stages, target, row, index):
    code, raid = target["stage"], target["raid"]
    if target["action"] == "missing" and (not raid or row.get("reopen")):
        return {"reason": "没有匹配自有干员的作业"}
    prefix = f"Planner@Clearance{index}"
    events = yield _navigation(prefix, row, stages)
    if locked := nodes(events, "Locked"):
        return proof(locked[-1]) | {"reason": "分区未解锁"}
    if not nodes(events, "Map") or not active(row, d.clock()):
        raise RuntimeError(f"{code} 未能确认活动分区或关卡已关闭")
    if target["action"] == "story":
        return (yield from _story(prefix, code))
    if raid:
        # On a rerun the prior white badge confirms access, but does not earn EX-8 again.
        verdict, receipt = yield from _badge(f"Planner@Raid{index}", code)
        if verdict == "Completed" and not row.get("reopen"):
            return receipt
    if target["action"] == "proxy":
        receipt = yield from _proxy(prefix, row, d, job, snapshot)
        if receipt:
            return receipt
        target = target | select_job(row, False, roster(snapshot))
    if target["action"] == "missing":
        return {"reason": "没有匹配自有干员的作业"}
    if not active(row, d.clock()):
        raise RuntimeError(f"{code} 关卡已关闭")
    return (yield from _battle(job, root / f"clearance-{index}.json", target, target["document"]))


def clear(d, job, snapshot, root, stages):
    rows = {s["stage_id"]: s for s in stages}
    rows.update({s["hardStagedId"]: s for s in stages if s.get("hardStagedId")})
    completed = {s["stage_id"] for s in stages if s["cleared"]}
    completed.update(s["hardStagedId"] for s in stages if s.get("hard_cleared"))
    targets = plan_clearance(snapshot, stages, cleared=completed, now=d.clock())
    status = {"status": "succeeded" if targets else "skipped"}
    for index, target in enumerate(targets):
        row = rows[target["stage_id"]]
        if not active(row, d.clock()):
            continue
        if not row.get("reopen") and not completed.issuperset(target["prerequisites"]):
            result = {"reason": "前置关卡尚未确认"}
        else:
            result = yield from _attempt(d, job, snapshot, root, stages, target, row, index)
        if "reason" in result:
            status = result | {"stage": target["stage"], "status": "failed"}
            d.state.alert(
                f"{target['stage']} 推关暂停，{result['reason']}。继续在已解锁关卡刷理智。",
                job["account"],
                "fight",
            )
            break
        _record(d, job, row, target["raid"], result)
        completed.add(target["stage_id"])
    checkpoint(d, job, "clearance", status)
