"""Authorize workshop recipes and budget batches against a frozen inventory."""

import re
from collections import Counter
from graphlib import TopologicalSorter
from math import inf

from .observations import inventory, material_target, roster, unsigned

DEER = "九色鹿"
TABS = {
    "F_EVOLVE": "EliteMaterials",
    "F_SKILL": "SkillSummaries",
    "F_BUILDING": "BuildingMaterials",
    "F_ASC": "Chips",
}


def _recipes(catalog):
    if not isinstance(catalog, dict):
        return list(catalog), {}
    items = catalog["item_table"]["items"]
    formulas = catalog["building_data"]["workshopFormulas"].values()
    outputs = Counter(f["itemId"] for f in formulas)
    rows = []
    dependencies = TopologicalSorter()
    for f in sorted(formulas, key=lambda f: f.get("sortId", 0)):
        key = f["itemId"]
        item = items.get(key)
        tab = f["formulaType"]
        # The UI cannot disambiguate formulas for the same output (e.g. 家具零件).
        if outputs[key] != 1 or not item or tab not in TABS:
            continue
        if tab == "F_EVOLVE" and item.get("itemType", "MATERIAL") != "MATERIAL":
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key) or not item["name"]:
            raise ValueError("加工配方物品编号或名称无效")
        costs = Counter()
        for value in f["costs"]:
            count = unsigned(value["count"])
            if not count:
                raise ValueError("加工配方用料无效")
            costs[value["id"]] += count
        output = unsigned(f["count"])
        if not costs or not output:
            raise ValueError("加工配方缺少原料或产物")
        if gold := unsigned(f["goldCost"]):
            costs["4001"] += gold
        if tab == "F_EVOLVE":
            dependencies.add(key, *costs)
        mood, remainder = divmod(unsigned(f.get("apCost", 0)), 360000)
        rows.append(
            {
                "item_id": key,
                "name": item["name"],
                "formula_id": f["formulaId"],
                "tier": item["rarity"].replace("TIER_", "T"),
                "tab": tab,
                "costs": dict(costs),
                "output": output,
                "mood_cost": 0 if remainder else mood,
            }
        )
    dependencies.prepare()  # Reject cyclic material conversions before any crafts.
    return rows, items


def _reserve(policy, key, item):
    config = policy.get("inventory", {})
    if key in ("3301", "3302", "3303"):
        i = int(key[-1]) - 1
        return unsigned(config.get("skill_summaries", [0, 0, 0])[i]) + (20, 50, 0)[i]
    if key in ("3112", "3113", "3114"):
        return unsigned(config.get("carbons", [0, 0, 0])[int(key[-1]) - 2])
    if re.fullmatch(r"32[1-8][12]", key):
        chips = config.get("chips", 0)
        return unsigned(
            chips.get(key, chips.get(item.get("name"), 0)) if isinstance(chips, dict) else chips
        )
    return material_target(
        policy, key, item.get("name", key), item.get("rarity", "").replace("TIER_", "T")
    )


def _padding(policy, rows, items, tokens):
    # Prefer the cheapest unambiguous conversion for each input, e.g. 碳 → 碳素.
    choices = {}
    for row in rows:
        inputs = row["costs"].keys() - {"4001"}
        if len(inputs) != 1 or not 1 <= row.get("mood_cost", 0) <= 4:
            continue
        if row.get("tab", "F_EVOLVE") == "F_EVOLVE" and row["tier"] in ("T4", "T5"):
            continue
        key = inputs.pop()
        if items and key not in items:
            continue
        if key not in choices or row["costs"].get("4001", 0) < choices[key]["costs"].get("4001", 0):
            choices[key] = row
    for token in tokens:
        matched = False
        for key, row in choices.items():
            item = items.get(key, {})
            tier = item.get("rarity", "").replace("TIER_", "T")
            if token not in (key, item.get("name")) and not (
                token == tier and tier in ("T1", "T2") and row.get("tab") == "F_EVOLVE"
            ):
                continue
            matched = True
            keep = _reserve(policy, key, item)
            if keep != inf:
                yield row | {"kind": "padding", "reserve": (key, keep)}
        if not matched:
            raise ValueError(f"不支持的九色鹿垫刀原料 {token}")


def _allowed(row, rules):
    positive = {t for t in rules if not t.startswith("-")}
    negative = {t[1:] for t in rules if t.startswith("-")}
    names = {row["tier"], row["name"], row["item_id"]}
    return rules and not names & negative and (not positive or names & positive)


def workshop_orders(policy, snapshot, recipes):
    """Keep operator priority and game-table ordering independent of current stock."""
    config = policy.get("infrast", {}).get("processing", {})
    strategy = config.get("strategy", {})
    padding = config.get("nine_colored_deer", {}).get("padding_materials", [])
    if not strategy and not padding:
        return {}
    rows, items = _recipes(recipes)
    if items:
        known = (
            set(items) | {v.get("name") for v in items.values()} | {"T1", "T2", "T3", "T4", "T5"}
        )
        unknown = policy.get("inventory", {}).get("materials", {}).keys() - known
        if unknown:
            raise ValueError(f"库存目标含未知材料 {sorted(unknown)}")
    operators = roster(snapshot)
    regular = [
        row | {"target": material_target(policy, row["item_id"], row["name"], row["tier"])}
        for row in rows
        if row.get("tab", "F_EVOLVE") == "F_EVOLVE"
    ]
    orders = {}
    if padding and DEER in operators:
        if not isinstance(padding, list) or not all(isinstance(t, str) and t for t in padding):
            raise ValueError("九色鹿垫刀原料需为非空字符串列表")
        choices = list(_padding(policy, rows, items, padding))
        if choices:
            orders[DEER] = choices + [
                row | {"kind": "crit"}
                for row in regular
                if row["tier"] == "T4" and row["target"] and row.get("mood_cost") == 4
            ]

    names = {k for r in regular for k in (r["item_id"], r["name"])} | {"T1", "T2", "T3", "T4", "T5"}
    seen = set()
    for spec, rules in strategy.items():
        operator, sep, threshold = spec.partition(":")
        required = {"": 0, "精一": 1, "精二": 2}.get(threshold)
        if (
            operator == DEER
            or not operator
            or operator in seen
            or required is None
            or (sep and not threshold)
        ):
            raise ValueError(f"专职加工干员配置无效 {spec}")
        seen.add(operator)
        if not isinstance(rules, list) or any(
            not isinstance(t, str) or t.removeprefix("-") not in names for t in rules
        ):
            raise ValueError(f"{operator} 的加工范围有未知材料")
        if operator not in operators or unsigned(operators[operator]["elite"]) < required:
            continue
        orders[operator] = [
            row | {"kind": "normal"}
            for row in sorted(regular, key=lambda r: r["tier"])
            if row["target"] and _allowed(row, rules)
        ]
    return orders


def batches(orders, stock, points=None, blocked=()):
    """Yield independent batches. Only the executor may reuse confirmed outputs."""
    stock = stock.copy()
    produced = Counter()
    for operator, rows in orders.items():
        if operator == DEER:
            if points is None:
                continue
            points = unsigned(points)
            if points >= 40:
                raise ValueError("九色鹿因果值超出范围")
            kind = "crit" if points >= 36 else "padding"
            rows = [row for row in rows if row["kind"] == kind]
            if kind == "crit":
                rows.sort(key=lambda r: stock.get(r["item_id"], 0))
        for row in rows:
            key = row["item_id"]
            if key in blocked:
                continue
            costs, output = row["costs"], row.get("output", 1)
            if not costs or not unsigned(output) or any(not unsigned(n) for n in costs.values()):
                raise ValueError("加工配方用量无效")
            limit = min(99, *(stock.get(k, 0) // unit for k, unit in costs.items()))
            if row["kind"] == "padding":
                raw, keep = row["reserve"]
                excess = (stock.get(raw, 0) - keep) // costs[raw]
                limit = min(limit, excess, min(24, 39 - points) // row["mood_cost"])
            elif row["kind"] == "crit":
                limit = min(limit, 1)
            elif row["target"] != inf:
                deficit = row["target"] - stock.get(key, 0) - produced[key]
                limit = min(limit, (deficit + output - 1) // output)
            if limit <= 0:
                continue
            batch = {k: v for k, v in row.items() if k not in ("target", "reserve")}
            yield batch | {"operator": operator, "count": limit}
            for item, unit in costs.items():
                stock[item] -= unit * limit
            produced[key] += output * limit
            if operator == DEER:
                break  # Read the live counter before choosing another deer recipe.


def plan_processing(policy, snapshot, recipes=()):
    orders = workshop_orders(policy, snapshot, recipes)
    return (
        list(batches(orders, inventory(snapshot), snapshot.get("deer_causality"))) if orders else []
    )
