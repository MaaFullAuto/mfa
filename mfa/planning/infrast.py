"""Freeze a normal shift, including its selected plan and Expert 243 recipe."""

from collections import Counter
from copy import deepcopy
from datetime import datetime

from .observations import inventory, local_time, player, unsigned

FACILITIES = (
    "Trade",
    "Mfg",
    "Control",
    "Power",
    "Office",
    "Reception",
    "Recycle",
    "Processing",
    "Training",
    "Dorm",
    "AssistantChange",
)
MODES = {"normal", "three_gold", "sell_only", "orundum"}
RECIPES = {"Orirock": ("30012", "rock", 2), "Device": ("30062", "device", 1)}
LIMITS = {
    "rock_exit": 140,
    "rock_enter": 240,
    "device_exit": 70,
    "device_enter": 120,
    "lmd_min": 100000,
    "gold_low": 500,
    "gold_high": 2000,
    "shards_low": 10,
    "shards_high": 100,
}


def select_plan(document, scheduled_at, index="auto"):
    """Match the original due time in UTC+8. MaaCore periods include both ends."""
    plans = document.get("plans")
    if not isinstance(plans, list) or not plans or not all(isinstance(p, dict) for p in plans):
        raise ValueError("基建排班缺少 plans")
    if index != "auto":
        if type(index) is not int or not 0 <= index < len(plans):
            raise ValueError("基建排班 plan_index 越界")
        return index
    if len(plans) == 1 and "period" not in plans[0]:
        return 0

    time = local_time(scheduled_at).strftime("%H:%M")
    matches = set()
    for i, plan in enumerate(plans):
        if not plan.get("period"):
            raise ValueError("自动选班需要每班声明 period")
        for start, end in plan["period"]:
            for value in (start, end):
                if datetime.strptime(value, "%H:%M").strftime("%H:%M") != value:
                    raise ValueError("排班时间必须为 HH:MM")
            if start <= time <= end or start > end and (start <= time or time <= end):
                matches.add(i)
    if len(matches) != 1:
        raise ValueError(f"原定时刻 {time} 必须匹配唯一班次")
    return matches.pop()


def _production(snapshot):
    if "production" in snapshot:
        data = snapshot["production"]
        if data["mode"] not in MODES:
            raise ValueError("无效的 243 生产模式")
        return data["mode"], data.get("recipe"), unsigned(data.get("queued_shards", 0))

    info = player(snapshot)
    building = info["building"]
    formulas = info["manufactureFormulaInfoMap"]
    factories, trades = building["manufactures"], building["tradings"]
    if len(factories) != 4 or len(trades) != 2:
        raise ValueError("Expert 243 需要四间制造站和两间贸易站")
    products = Counter()
    orders = Counter(room["strategy"] for room in trades)
    for room in factories:
        formula = formulas[str(room["formulaId"])]
        products[formula["itemId"]] += 1
        if formula["itemId"] == "3141":
            shard_room, shard_formula = room, formula
    if orders == {"O_DIAMOND": 1, "O_GOLD": 1}:
        if products == {"3003": 2, "2003": 1, "3141": 1}:
            costs = {row["id"] for row in shard_formula["costs"]}
            recipes = [key for key, (item, _, _) in RECIPES.items() if item in costs]
            if len(recipes) != 1:
                raise ValueError("无法确认当前搓玉配方")
            return "orundum", recipes[0], unsigned(shard_room["remain"])
        if products == {"3003": 2, "2003": 2}:
            return "sell_only", None, 0
    if orders == {"O_GOLD": 2} and products == {"3003": 3, "2003": 1}:
        return "three_gold", None, 0
    # A partial changeover also recovers via the ordinary gold/shard thresholds.
    return "normal", None, 0


def _expert(config, snapshot, requested):
    limits = LIMITS | config.get("inventory", {})
    stock = inventory(snapshot)
    current, recipe, queued = _production(snapshot)
    lmd_ok = stock.get("4001", 0) >= limits["lmd_min"]
    ready = [
        key
        for key, (item, name, _) in RECIPES.items()
        if stock.get(item, 0) > limits[name + "_enter"]
    ]
    reason = ""
    if requested and lmd_ok and ready:
        return "orundum", ready[0], "手动搓玉请求已接受"
    if current == "orundum" and lmd_ok:
        if recipe not in RECIPES:
            raise ValueError("无法确认当前搓玉配方")
        item, name, unit = RECIPES[recipe]
        if stock.get(item, 0) + queued * unit >= limits[name + "_exit"]:
            return "orundum", recipe, "计入在途材料后仍满足维持条件"
        if ready:
            return "orundum", ready[0], "原材料不足，切换搓玉配方"
    if requested:
        reason = "龙门币不足，未进入搓玉。" if not lmd_ok else "材料不足，未进入搓玉。"
    shards = stock.get("3141", 0)
    if shards > limits["shards_high"] or current == "sell_only" and shards >= limits["shards_low"]:
        return "sell_only", None, reason + f"源石碎片 {shards}，只卖不搓"
    gold = stock.get("3003", 0)
    three = gold < limits["gold_low"] or current == "three_gold" and gold <= limits["gold_high"]
    return "three_gold" if three else "normal", None, reason + f"按赤金库存 {gold} 选班"


def resolve_infrast(policy, snapshot, scheduled_at, plans=None, *, orundum=False):
    """Accept loaded JSON or an Expert mode -> JSON mapping. Caller binds filename."""
    config = policy.get("infrast", {})
    params = deepcopy(policy.get("core", {}).get("Infrast", {}))
    for field in ("filename", "originium_shard_recipe", "plan_index"):
        params.pop(field, None)
    params["facility"] = list(config.get("facility_order", FACILITIES))
    if plans is None:
        if config.get("file") or config.get("plans"):
            raise ValueError("缺少指定的基建排班文件")
        return {
            "mode": "auto",
            "document": None,
            "params": params | {"mode": 0},
            "reason": "Core 自动换班",
        }

    mode, production, recipe, reason = "fixed", None, None, "使用固定排班"
    if not isinstance(plans.get("plans"), list):
        if set(plans) != MODES:
            raise ValueError("Expert 243 需要四套排班")
        mode = "expert"
        production, recipe, reason = _expert(config, snapshot, orundum)
        plans = plans[production]
    document = deepcopy(plans)
    index = select_plan(document, scheduled_at, config.get("plan_index", "auto"))
    rooms = document["plans"][index].get("rooms")
    if not isinstance(rooms, dict):
        raise TypeError("选定的排班缺少 rooms")
    if recipe:
        production_rooms = rooms.get("manufacture", []) + rooms.get("trading", [])
        expected = {
            "Pure Gold": 2,
            "Battle Record": 1,
            "Originium Shard": 1,
            "Orundum": 1,
            "LMD": 1,
        }
        products = Counter(r.get("product") for r in production_rooms if not r.get("skip"))
        if products != expected or not {"Trade", "Mfg"}.issubset(params["facility"]):
            raise ValueError("搓玉方案必须安排完整的四制造站和两贸易站产物")
        params["originium_shard_recipe"] = recipe
    return {
        "mode": mode,
        "production": production,
        "reason": reason,
        "document": document,
        "params": params | {"mode": 10000, "plan_index": index},
    }
