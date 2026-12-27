"""Retry delegation only after a live, owned-roster rescue of the current rotation."""

from ..config import write_json
from ..graphs import custom, graph
from ..jobs import native, nodes
from ..planning.copilot import select_job
from ..planning.fight import active
from ..planning.observations import roster
from .clearance import copilot_params
from .receipts import callbacks, check_fight, checkpoint, insufficient_sanity, proof, steps


def _rescue(d, job, snapshot, root, trigger):
    maps = d.catalog.campaigns(d.clock())
    if len(maps) != 1 or not active(maps[0], trigger["received_at_ms"] // 1000):
        return "无法确定当前轮换图"
    stage = maps[0]
    prefix = "Planner@Rescue"
    identify = prefix + "@Stage0"
    events = yield custom(identify, graph=graph("rescue", prefix, {"stage": stage["name"]}))
    if not _matches(events, stage) or not active(stage, d.clock()):
        return "未能核实剿灭关名称"

    candidates = stage | {"jobs": d.catalog.rescue(stage["stage_id"])}
    action = select_job(candidates, False, roster(snapshot))
    if action["action"] != "copilot" or not active(stage, d.clock()):
        return "没有匹配当前轮换图和自有干员的作业"
    path = root / "annihilation-rescue.json"
    write_json(path, action["document"])
    # Wait owns settlement so that Core leaves the delegation state visible for verification.
    params = copilot_params(job) | {
        "filename": str(path),
        "auto_restart": False,
        "wait_for_result": False,
    }
    yield native("Copilot", params)
    events = yield custom(prefix + "@Wait")
    settled = ready = False
    for name, _ in steps(events):
        if name in ("Settled", "SettledGeneric"):
            settled = True
        if name == "Ready" and settled:
            ready = True
    if not ready or nodes(events, "Defeat"):
        return "战后未能确认全权委托可用"
    events = yield custom(identify)
    if not _matches(events, stage) or not active(stage, d.clock()):
        return "补救后的轮换图不匹配"
    return None


def _matches(events, stage):
    matches = nodes(events, "Stage0")
    return (
        len(matches) == 1
        and matches[0]["payload"]["details"].get("result", {}).get("text") == stage["name"]
    )


def annihilate(d, job, snapshot, root, params):
    for first in (True, False):
        events = yield [{"type": "Fight", "params": params, "allow_no_proxy": True}]
        check_fight(events)
        progress = callbacks(events, "StageDrops")
        no_proxy = nodes(events, "UnableToAgent2")
        missing = callbacks(events, "AnnihilationEntryNotFound")
        if missing and not progress and not no_proxy:
            d.state.alert("未找到剿灭入口，本轮跳过，周进度仍以森空岛为准", job["account"], "fight")
            result = proof(missing[-1]) | {"status": "skipped"}
        elif insufficient_sanity(events):
            result = proof(callbacks(events, "FightStopped")[0]) | {"status": "skipped"}
        elif no_proxy and not progress and not callbacks(events, "FightStopped"):
            trigger = proof(no_proxy[-1])
            payload = no_proxy[-1]["payload"]
            details = payload["details"]
            full_name = details.get("full_task") or details.get("task", "")
            if (
                payload.get("subtask") != "ProcessTask"
                or not full_name.endswith("Annihilation@UnableToAgent2")
                or nodes(events, "StartButton1")
            ):
                raise RuntimeError("剿灭无代理回执不匹配")
            reason = "补救后仍不能代理"
            if first:
                reason = yield from _rescue(d, job, snapshot, root, trigger)
                if reason is None:
                    continue
            d.state.alert(f"剿灭补救暂停，{reason}", job["account"], "fight")
            result = trigger | {"status": "failed", "reason": reason}
        elif progress and not no_proxy:
            event = progress[-1]
            quota = event["payload"]["details"].get("annihilation_weekly_process")
            if not (
                isinstance(quota, list)
                and len(quota) == 2
                and all(type(n) is int for n in quota)
                and 0 <= quota[0] <= quota[1]
                and quota[1]
            ):
                raise RuntimeError("剿灭结算缺少有效的周进度")
            result = proof(event) | {"status": "succeeded", "quota": quota}
        else:
            raise RuntimeError("未能核实本次剿灭的结算状态")
        checkpoint(d, job, "annihilation", result)
        return
