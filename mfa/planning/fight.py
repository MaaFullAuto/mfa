"""Choose one farming session from observed stocks and proven stage access."""

from datetime import timedelta
from decimal import Decimal
from math import inf

from .observations import inventory, local_time, material_target, player

UNLIMITED = 2**31 - 1
CHIP_STAGES = {"A": (6, 3), "B": (5, 4), "C": (1, 7), "D": (2, 8)}
CHIP_NAMES = ("先锋", "近卫", "重装", "狙击", "术师", "医疗", "辅助", "特种")
WEEKDAYS = {
    "PR-A": "1457",
    "PR-B": "1256",
    "PR-C": "3467",
    "PR-D": "2367",
    "AP": "1467",
    "CA": "2357",
    "CE": "2467",
    "SK": "1356",
}
PRIORITY = ("chips", "purchase_certificates", "lmd", "skill_summaries")


def active(row, now):
    return row.get("start_ts", -inf) <= now < row.get("end_ts", inf)


def _annihilation(snapshot, now, stages):
    day = local_time(now) - timedelta(hours=4)
    monday = day.date() - timedelta(days=day.weekday())
    start = day.replace(
        year=monday.year,
        month=monday.month,
        day=monday.day,
        hour=4,
        minute=0,
        second=0,
        microsecond=0,
    ).timestamp()
    info = player(snapshot)
    reward = info.get("campaign", {}).get("reward", {})
    observed = info.get("status", {}).get("storeTs", 0)
    if (
        start <= observed <= now
        and reward.get("total", 0) > 0
        and reward["total"] == reward.get("current")
    ):
        return False
    return not any(s.get("recovery") and s.get("end_ts", inf) <= start + 6 * 86400 for s in stages)


def _stock_run(policy, stock, now, all_open):
    config, goals = policy.get("fight", {}), policy.get("inventory", {})
    weekday = str((local_time(now) - timedelta(hours=4)).isoweekday())

    def available(stage):
        return all_open or weekday in WEEKDAYS.get(stage.rsplit("-", 1)[0], "1234567")

    for key in config.get("priority", PRIORITY):
        goal = goals.get(key, 0)
        if key == "chips":
            choices = []
            for zone, pair in CHIP_STAGES.items():
                for tier in (1, 2):
                    code = f"PR-{zone}-{tier}"
                    if not available(code):
                        continue
                    for role in pair:
                        item = f"32{role}{tier}"
                        name = CHIP_NAMES[role - 1] + ("芯片" if tier == 1 else "芯片组")
                        target = (
                            goal.get(item, goal.get(name, 0)) if isinstance(goal, dict) else goal
                        )
                        count = stock.get(item, 0)
                        if count < target:
                            choices.append((count, code, item, target - count))
            if choices:
                _, stage, item, missing = min(choices)
                return {"stage": stage, "drops": {item: min(missing, UNLIMITED)}}
        elif key == "purchase_certificates" and available("AP-5"):
            missing = goal - stock.get("4006", 0)
            if missing > 0:
                return {"stage": "AP-5", "drops": {"4006": min(missing, UNLIMITED)}}
        elif key == "lmd" and stock.get("4001", 0) < goal and available("CE-6"):
            return {"stage": "CE-6"}
        elif key == "skill_summaries" and goal and available("CA-5"):
            one = max(0, stock.get("3301", 0) - goal[0])
            two = max(0, stock.get("3302", 0) - goal[1])
            if stock.get("3303", 0) + (one // 3 + two) // 3 < goal[2]:
                return {"stage": "CA-5"}
    for stage in config.get("fallback_stages", ["1-7"]):
        if available(stage):
            return {"stage": stage}
    raise ValueError("今天没有开放的后备关卡")


def _materials(policy, stock, stages, cleared):
    for stage in stages:
        item = stage.get("item_id") or stage.get("drop")
        code = stage.get("stage") or stage.get("value") or stage.get("code")
        tier = stage.get("tier", "T3")
        if not code or not item or tier != "T3" or item.startswith("搓玉效率"):
            continue
        name = stage.get("name", item)
        target = material_target(policy, item, name, tier)
        available = stage.get("unlocked", stage.get("cleared", False)) or code in cleared
        yield stage | {
            "stage": code,
            "item_id": item,
            "target": target,
            "stock": stock.get(item, 0),
            "unlocked": available,
        }


def _event_run(rows, shop_needed):
    # Compare absolute stock, giving +inf exactly the same rank as a finite goal.
    available = [r for r in rows if r["unlocked"]]
    pending = [r for r in available if r["stock"] < r["target"]]
    if pending:
        row = min(pending, key=lambda r: r["stock"])
        params = {"stage": row["stage"]}
        if row["target"] == inf or row.get("recovery"):
            params["medicine"] = UNLIMITED
        if row["target"] != inf:
            params["drops"] = {row["item_id"]: min(row["target"] - row["stock"], UNLIMITED)}
        return params
    if available and shop_needed:
        preferred = [r for r in available if r["target"]] or available
        chosen = min(preferred, key=lambda r: (-Decimal(str(r.get("efficiency", 0))), r["stock"]))
        return {"stage": chosen["stage"]}
    return None


def plan_fight(policy, snapshot, stages=(), *, now=None, shop_needed=False):
    """Return ready-to-submit Core Fight parameters. Direct never needs a snapshot."""
    fight = policy.get("fight", {})
    core = {"medicine_expire_days": 2} | policy.get("core", {}).get("Fight", {})
    if "direct" in fight:
        direct = fight["direct"]
        if not isinstance(direct.get("stage"), str) or not direct["stage"].strip():
            raise ValueError("指定作战必须填写关卡")
        if "times" in direct and (type(direct["times"]) is not int or direct["times"] <= 0):
            raise ValueError("指定作战次数必须是正整数")
        return [core | direct]
    if "stage" in core:
        raise ValueError("请使用 fight.direct 指定关卡")
    if now is None:
        now = player(snapshot).get("status", {}).get("storeTs", snapshot.get("store_ts"))
    if now is None:
        raise ValueError("自动作战需要选关时刻")
    stock = inventory(snapshot)
    stages = [s for s in stages if active(s, now)]
    tasks = []
    if fight.get("annihilation", True) and _annihilation(snapshot, now, stages):
        tasks.append(core | {"stage": "Annihilation"})
    activities = {}
    for stage in sorted(stages, key=lambda s: s.get("end_ts", inf)):
        activities.setdefault(stage.get("activity_id"), []).append(stage)
    for activity_id, stages_for_event in activities.items():
        rows = list(
            _materials(policy, stock, stages_for_event, set(snapshot.get("cleared_stages", ())))
        )
        needed = shop_needed if isinstance(shop_needed, bool) else activity_id in shop_needed
        choice = _event_run(rows, needed)
        if choice:
            return tasks + [choice | core]
    choice = _stock_run(policy, stock, now, snapshot.get("all_resources_open", False))
    return tasks + [choice | core]


def plan_shop(
    policy,
    snapshot,
    stages,
    *,
    now,
    insufficient=False,
    farmed=False,
    claimed=False,
    completed=False,
):
    """One activity per call. Only this session's reward and farm evidence counts."""
    stages = [s for s in stages if active(s, now)]
    ids = {s.get("activity_id") for s in stages}
    if len(ids) > 1:
        raise ValueError("商店复查不能混用不同活动")
    rows = list(
        _materials(policy, inventory(snapshot), stages, set(snapshot.get("cleared_stages", ())))
    )
    met = bool(rows) and all(r["stock"] >= r["target"] for r in rows)
    refill = None
    if (
        insufficient
        and farmed
        and claimed
        and not completed
        and met
        and "direct" not in policy.get("fight", {})
    ):
        choice = _event_run(rows, True)
        if choice:
            core = policy.get("core", {}).get("Fight", {})
            refill = core | choice | {"medicine": 1, "medicine_expire_days": 0, "stone": 0}
            refill.pop("drops", None)
    return {
        "blacklist": list(policy.get("sidestory", {}).get("shop_blacklist", [])),
        "unlimited_item": "龙门币",
        "materials_complete": met,
        "refill": refill,
    }
