"""Readers for a frozen Skland response. No clock, filesystem or device access."""

from datetime import datetime, timedelta, timezone
from math import inf

SHANGHAI = timezone(timedelta(hours=8))


def local_time(at):
    if isinstance(at, datetime):
        return at.astimezone(SHANGHAI) if at.tzinfo else at.replace(tzinfo=SHANGHAI)
    return datetime.fromtimestamp(at, SHANGHAI)


def unsigned(raw):
    if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
        raw = int(raw)
    if type(raw) is not int or raw < 0:
        raise ValueError("数量必须是非负整数")
    return raw


def inventory(snapshot):
    """An absent item means zero only after validating the complete inventory."""
    items = snapshot.get("inventory")
    if isinstance(items, dict):
        rows = items.items()
    else:
        items = snapshot.get("cultivate", {}).get("items")
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise ValueError("森空岛仓库记录缺失")
        rows = ((x.get("id"), x.get("count")) for x in items)
    stock = {}
    for key, count in rows:
        if not isinstance(key, str) or not key.strip() or key in stock:
            raise ValueError("仓库物品编号无效或重复")
        stock[key] = unsigned(count)
    return stock


def material_target(policy, item_id, name, tier):
    targets = policy.get("inventory", {}).get("materials", {})
    target = targets.get(item_id, targets.get(name, targets.get(tier, 0)))
    return inf if target in ("+inf", inf) else unsigned(target)


def player(snapshot):
    return snapshot.get("player_info", snapshot)


def names_by_id(snapshot):
    return {
        data.get("id", key): data["name"]
        for key, data in player(snapshot).get("charInfoMap", {}).items()
    }


def roster(snapshot):
    """Return name -> training details, never treating charInfoMap as ownership."""
    if "operators" in snapshot:
        return snapshot["operators"]
    names = names_by_id(snapshot)
    rows = snapshot.get("cultivate", {}).get("characters", player(snapshot).get("chars"))
    if not isinstance(rows, list):
        raise TypeError("森空岛持有干员名单缺失")
    result = {}
    for row in rows:
        name = row.get("name") or names.get(row.get("id", row.get("charId")))
        if not name:
            raise ValueError("森空岛干员名称缺失")
        result[name] = {
            "elite": row.get("evolvePhase", 0),
            "level": row.get("level", 0),
            "skill_level": row.get("mainSkillLevel", 0),
            "mastery": [s.get("level", 0) for s in row.get("skills", ())],
        }
    return result
