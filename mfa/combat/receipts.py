"""Reduce callbacks from one admitted Core task. Chain completion alone proves no battle."""

from ..jobs import extras, nodes


def checkpoint(d, job, key, result):
    d.scheduler.checkpoint(job["attempt_id"], key, result)
    job["progress"][key] = result


def proof(event):
    if (
        not isinstance(event.get("log"), str)
        or not event["log"].strip()
        or type(event.get("line")) is not int
        or event["line"] < 1
        or type(event.get("received_at_ms")) is not int
    ):
        raise RuntimeError("作战回执缺少日志行号或时间")
    return {key: event[key] for key in ("log", "line", "received_at_ms")}


def callbacks(events, what):
    return [e for e in events if e["message"] == 20003 and e["payload"].get("what") == what]


def steps(events):
    for e in events:
        if e["message"] == 20002:
            details = e["payload"].get("details", {})
            name = details.get("full_task") or details.get("task")
            if name:
                yield name.rsplit("@", 1)[-1], e


def insufficient_sanity(events):
    stops = extras(events, "FightStopped")
    if (
        len(stops) != 1
        or extras(events, "StageDrops")
        or nodes(events, "FightMissionFailed")
        or nodes(events, "FightMissionFailedAndStop")
    ):
        return False
    stop = stops[0]
    current, cost = stop.get("current_sanity"), stop.get("sanity_cost")
    return (
        type(stop.get("times_finished")) is int
        and stop["times_finished"] == 0
        and (
            stop.get("reason") == "insufficient_sanity"
            or stop.get("reason") == "exceeded_limit"
            and type(current) is int
            and type(cost) is int
            and 0 <= current < cost
        )
    )


def check_fight(events):
    stops = extras(events, "FightStopped")
    if (
        len(stops) > 1
        or any(s.get("times_finished") == 0 for s in stops)
        and extras(events, "StageDrops")
        or nodes(events, "FightMissionFailed")
        or nodes(events, "FightMissionFailedAndStop")
        or any(s.get("reason") in {"offline", "defeat", "stage_without_reward"} for s in stops)
    ):
        raise RuntimeError("作战失败，未确认正常结算")


def settlement(events, code, *, proxy=None):
    """A rerun proxy must settle exactly once. Fight stats are cumulative within this batch."""
    check_fight(events)
    drops = callbacks(events, "StageDrops")
    if not drops or (proxy and len(drops) != 1):
        raise RuntimeError(f"{code} 缺少有效的关卡掉落回执")
    for event in drops:
        payload = event["payload"]
        row = payload["details"]
        stage = row.get("stage", {})
        sid, count = stage.get("stageId"), row.get("cur_times", 1)
        if (
            payload.get("subtask") != "StageDropsTask"
            or stage.get("stageCode", "").upper() != code.upper()
            or not isinstance(sid, str)
            or not isinstance(row.get("drops"), list)
            or row.get("stars") != 3
            or type(count) is not int
            or count < 1
            or (proxy and (count != 1 or sid not in ("", proxy, proxy + "_rep")))
        ):
            raise RuntimeError(f"{code} 的掉落关卡、次数或星级不一致")
    totals = {}
    for item in row.get("stats", []):
        identifier, quantity = item.get("itemId"), item.get("quantity")
        if not identifier:
            continue
        if identifier in totals or type(quantity) is not int or quantity < 0:
            raise RuntimeError(f"{code} 掉落统计无效")
        totals[identifier] = quantity
    return proof(drops[-1]), totals


def add_drops(snapshot, totals):
    stock = snapshot["inventory"]
    for item, count in totals.items():
        stock[item] = stock.get(item, 0) + count
