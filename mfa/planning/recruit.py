"""Choose at most one rare recruitment option from each validated Core slot."""

from fractions import Fraction

from .observations import player

RARE = (1, 5, 6)
FIRST_TAGS = {
    "char_155_tiger": ["近卫干员", "近战位", "输出", "生存"],
    "char_163_hpsts": ["重装干员", "近战位", "生存", "防护", "输出"],
}


def _roster(policy, snapshot):
    ranks = {}
    for row in player(snapshot).get("chars", []):
        key, rank = row.get("charId"), row.get("potentialRank")
        if not key or key in ranks or type(rank) is not int or not 0 <= rank <= 5:
            raise ValueError("森空岛干员编号或潜能无效")
        ranks[key] = rank
    owned = snapshot.get("cultivate", {}).get("characters")
    if not ranks or not owned or any(row.get("id") not in ranks for row in owned):
        raise ValueError("森空岛持有干员名单不完整，无法判断 NEW")
    settings = policy.get("recruit", {}).get("indra_vulcan", {})
    target = next((key for key in FIRST_TAGS if ranks.get(key) != 5), None)
    return ranks, target if settings.get("enabled", True) else None


def recruit_params(policy, snapshot):
    params = {"times": 4, "select": [4], "confirm": [3, 4], "refresh": True}
    params.update(policy.get("core", {}).get("Recruit", {}))
    if params.get("set_time") is False or policy.get("core", {}).get("RecruitSlot"):
        raise ValueError("定向公招必须核对槽号和时长，不能覆盖 RecruitSlot")
    if not params["times"] or not params.get("enable", True):
        return params
    ranks, target = _roster(policy, snapshot)
    if target:
        params.setdefault("first_tags", FIRST_TAGS[target].copy())
    for key in ("select", "confirm"):
        params[key] = [level for level in params[key] if level not in RARE]
    params["defer_rare"] = True
    params["maxed_operator_ids"] = sorted(k for k, v in ranks.items() if v == 5)
    return params


def plan_recruit(policy, snapshot, details):
    """Accept RecruitRareSlot.details, including five visible tags and all options."""
    ranks, target = _roster(policy, snapshot)
    config = policy.get("recruit", {})
    priority = config.get("priority", [5])
    core = policy.get("core", {}).get("Recruit", {})
    slot, tags, options = details["slot"], details["tags"], details["options"]
    if (
        type(slot) is not int
        or slot not in range(1, 5)
        or len(tags) != 5
        or len(set(tags)) != 5
        or any(not t.strip() for t in tags)
    ):
        raise ValueError("公招槽位或标签无效")
    for option in options:
        chosen, level = option["tags"], option["level"]
        if (
            level not in RARE
            or not 1 <= len(chosen) <= 3
            or len(set(chosen)) != len(chosen)
            or not set(chosen) <= set(tags)
            or level == 6
            and "高级资深干员" not in chosen
            or not option["opers"]
            or any(not op["id"] or not op["name"] for op in option["opers"])
        ):
            raise ValueError("公招稀有组合缺失或不匹配")
    levels = {o["level"] for o in options}
    if any(
        tag in tags and level not in levels for tag, level in (("资深干员", 5), ("高级资深干员", 6))
    ):
        raise ValueError("公招回执缺失保底组合")
    if all(ranks.get(op["id"]) == 5 for o in options if o["level"] == 1 for op in o["opers"]):
        levels.discard(1)
    unauthorized = [o for o in options if o["level"] in levels and o["level"] not in priority]
    if (
        unauthorized
        or set(core.get("preserve_tags", ())) & set(tags)
        or details.get("can_submit") is not True
        or not core.get("times", 4)
        or not core.get("enable", True)
    ):
        return {"action": "preserve", "slot": slot, "unauthorized": unauthorized}
    if not levels:
        return {"action": "ordinary", "slot": slot}
    level = next(n for n in priority if n in levels)
    skip_new = level == 5 and config.get("indra_vulcan", {}).get("allow_skip_new", False)

    def score(option):
        ids = {op["id"] for op in option["opers"]}
        new = Fraction(len(ids - ranks.keys()), len(ids))
        wanted = Fraction(int(level == 5 and target in ids), len(ids))
        potential = Fraction(sum(ranks.get(key) != 5 for key in ids), len(ids))
        return (wanted, new, potential) if skip_new else (new, wanted, potential)

    best = max(
        (o for o in options if o["level"] == level), key=lambda o: (score(o), -len(o["tags"]))
    )
    return {
        "action": "recruit",
        "level": level,
        "params": {
            "slot": slot,
            "tags": best["tags"],
            "expected_tags": tags,
            "time": 230 if level == 1 else 540,
        },
    }
