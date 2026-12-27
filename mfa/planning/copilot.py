"""Stage access, observed progress and own-roster Copilot formations."""

from collections import defaultdict
from copy import deepcopy

from .fight import active
from .observations import player, roster


def _usable(operator, owned):
    stats = owned.get(operator["name"])
    req = operator.get("requirements") or {}
    skill = operator.get("skill") or 1
    if (
        stats is None
        or not isinstance(req, dict)
        or type(skill) is not int
        or skill not in (1, 2, 3)
    ):
        return False
    elite, required_skill = req.get("elite", 0), req.get("skill_level", 0)
    actual = stats.get("skill_level", 0)
    return (
        type(elite) is int
        and -1 <= elite <= 2
        and type(stats.get("elite")) is int
        and max(skill - 1, elite) <= stats["elite"] <= 2
        and type(required_skill) is int
        and -1 <= required_skill <= 10
        and (required_skill <= 0 or type(actual) is int and min(7, required_skill) <= actual <= 7)
    )


def formation(document, owned):
    """Pin one distinct eligible operator per group by augmenting paths."""
    if "opers" not in document and "groups" not in document:
        raise ValueError("作业缺少干员要求")
    result = deepcopy(document)
    fixed = result.get("opers", [])
    named = {o["name"] for o in fixed}
    if len(named) != len(fixed) or not all(_usable(o, owned) for o in fixed):
        raise ValueError("固定干员缺失、重复或未达到要求")
    groups, assigned = result.get("groups", []), {}

    def match(index, seen):
        for oper in groups[index]["opers"]:
            name = oper["name"]
            if name in named or name in seen or not _usable(oper, owned):
                continue
            seen.add(name)
            if name not in assigned or match(assigned[name][0], seen):
                assigned[name] = (index, oper)
                return True
        return False

    if not all(match(i, set()) for i in range(len(groups))):
        raise ValueError("无法使用自有干员完成作业编队")
    for index, operator in assigned.values():
        groups[index]["opers"] = [operator]
    return result


def _id(row):
    return row.get("stage_id", row.get("stageId"))


def _parents(row):
    return {
        item["stageId"]
        for item in row.get("unlockCondition", [])
        if item["completeState"] in ("PASS", "COMPLETE")
    }


def cleared_stages(snapshot, stages):
    """A zone count proves only a full clear or an unambiguous ordered prefix."""
    reports = defaultdict(list)
    for activity in player(snapshot).get("activity", []):
        for zone in activity.get("zones", []):
            reports[activity["actId"], zone["zoneId"]].append(zone)
    grouped = defaultdict(list)
    for row in stages:
        if _id(row) and row.get("difficulty", "NORMAL") == "NORMAL":
            grouped[row.get("activity_id"), row.get("zone_id", row.get("zoneId"))].append(row)
    confirmed = set()
    for key, rows in grouped.items():
        if len(reports[key]) != 1:
            continue
        report = reports[key][0]
        count, total = report.get("clearedStage"), report.get("totalStage")
        ids = {_id(row) for row in rows}
        if type(count) is not int or not 0 < count <= len(ids) == total == len(rows):
            continue
        if count == total:
            confirmed.update(ids)
            continue
        if any(
            "unlockCondition" not in r or len(_parents(r)) != len(r["unlockCondition"])
            for r in rows
        ):
            continue
        remaining = {_id(row): _parents(row) & ids for row in rows}
        for _ in range(count):
            ready = [
                sid for sid, parents in remaining.items() if not parents.intersection(remaining)
            ]
            if len(ready) != 1:
                break
            confirmed.add(ready[0])
            remaining.pop(ready[0])
    return confirmed


def select_job(row, raid, owned):
    for candidate in row.get("jobs", []):
        doc = candidate.get("document", candidate)
        modes = (2, 3) if raid else (0, 1, 3)
        if (
            doc.get("stage_name") != _id(row)
            or doc.get("type") == "SSS"
            or doc.get("difficulty", 0) not in modes
            or not isinstance(doc.get("actions"), list)
        ):
            continue
        try:
            return {
                "action": "copilot",
                "document": formation(doc, owned),
                "filename": candidate.get("filename"),
            }
        except (KeyError, ValueError, TypeError):
            continue
    return {"action": "missing"}


def plan_clearance(snapshot, stages, *, cleared=(), now=None):
    """Return prerequisite-ordered targets. An action is never proof of access."""
    stages = list(stages)
    local = defaultdict(set)
    for row in stages:
        local[row.get("activity_id")].update((_id(row), row.get("hardStagedId")))
    # Zone counts must match the full catalog, including any unopened stages.
    completed = set(cleared) | cleared_stages(snapshot, [r for r in stages if not r.get("reopen")])
    stages = [
        r
        for r in stages
        if _id(r) and r.get("difficulty", "NORMAL") == "NORMAL" and (now is None or active(r, now))
    ]
    completed.update(_id(r) for r in stages if r.get("cleared"))
    remaining = {_id(r): r for r in stages}
    targets = []
    owned = roster(snapshot) if any(r.get("jobs") for r in stages) else {}
    while remaining:
        ready = [k for k, row in remaining.items() if not _parents(row).intersection(remaining)]
        if not ready:
            raise ValueError("活动关卡解锁条件存在循环")
        for sid in ready:
            row = remaining.pop(sid)
            stage = row.get("stage", row.get("code"))
            for raid, key in ((False, sid), (True, row.get("hardStagedId"))):
                if not key or key in completed or raid and row.get("hard_cleared"):
                    continue
                # Only repeat numbered missions and the final EX raid during a rerun.
                # A historical first clear permits navigation, not a rerun receipt.
                if row.get("reopen") and not (
                    row.get("raid_required", stage.endswith("-EX-8"))
                    if raid
                    else row.get("shop_required", stage.split("-", 1)[-1].isdigit())
                ):
                    continue
                if not raid and (row.get("story") or "-ST-" in stage):
                    job = {"action": "story"}
                elif row.get("reopen") and not raid:
                    job = {"action": "proxy"}
                else:
                    job = select_job(row, raid, owned)
                targets.append(
                    job
                    | {
                        "stage": stage,
                        "stage_id": key,
                        "raid": raid,
                        "activity_id": row.get("activity_id"),
                        "prerequisites": [sid]
                        if raid
                        else sorted(_parents(row) & local[row.get("activity_id")]),
                    }
                )
    return targets
