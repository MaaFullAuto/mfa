"""Join the Official recommendations to game-table identities and opening times."""

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from ..planning import cleared_stages


def window(activity):
    zone = timezone(timedelta(hours=activity["TimeZone"]))

    def parse(field):
        value = datetime.strptime(activity[field], "%Y/%m/%d %H:%M:%S")
        return int(value.replace(tzinfo=zone).timestamp())

    start, end = parse("UtcStartTime"), parse("UtcExpireTime")
    if start >= end:
        raise ValueError("活动时间范围无效")
    return start, end


def official(data):
    section = data["Official"]
    for story in section["sideStoryStage"].values():
        window(story["Activity"])
        if not story["Activity"]["StageName"] or not isinstance(story["Stages"], list):
            raise ValueError("缺少活动名称或推荐关卡")
        for stage in story["Stages"]:
            if not all(isinstance(stage.get(k), str) for k in ("Value", "Drop")):
                raise ValueError("推荐关卡缺少关卡名或掉落")
    if section.get("resourceCollection"):
        window(section["resourceCollection"])
    return section


def _recommendations(story, items):
    by_stage = defaultdict(dict)
    for row in story.get("Stages", ()):
        code, drop = row["Value"], row["Drop"].strip()
        if re.fullmatch(r"搓玉效率\s*[0-9]+(?:\.[0-9]+)?", drop):
            by_stage[code]["efficiency"] = drop.removeprefix("搓玉效率").strip()
        elif drop in items:
            item = items[drop]
            if item.get("rarity") == "TIER_3" and item.get("itemType", "MATERIAL") == "MATERIAL":
                by_stage[code].update(item_id=drop, name=item["name"], tier="T3")
    return by_stage


def _plain(text):
    return re.sub(r"<[^>]*>", "", text or "").strip()


def _labels(game, activity_id, name, zones):
    activity = game["activity_table"]
    style = activity.get("activityTemplateMissionStyles", {}).get(activity_id, {})
    hints = style.get("bigRewardParamList") or []
    missions = [
        _plain(m.get("description"))
        for m in activity.get("missionData", [])
        if m.get("missionGroup") == activity_id and m.get("id")
    ]
    labels = [name.removesuffix("·复刻"), *zones.values()]
    return {
        "activity_id": activity_id,
        "activity_name": name,
        "activity_labels": list(dict.fromkeys(filter(None, labels))),
        "mission_texts": list(dict.fromkeys(filter(None, missions))),
        "mission_common_title": style.get("titleType") == "COMMON",
        "mission_page_hints": [_plain(hints[1])] if len(hints) > 1 and hints[1] else [],
    }


def _ends(window, default):
    # Game times are inclusive. -1 means the parent zone supplies the deadline.
    value = window.get("endTs", -1)
    return min(default, value + 1) if value >= 0 else default


def _trailing_stories(rows):
    """A same-zone story is trailing only if it unlocks no further combat."""
    by_id = {r["stage_id"]: r for r in rows}
    pending = [r for r in rows if not r["story"]]
    trailing = {r["stage_id"] for r in rows if r["story"]}
    while pending:
        row = pending.pop()
        for condition in row["unlockCondition"]:
            parent = condition["stageId"]
            if parent in trailing and by_id[parent]["zone_id"] == row["zone_id"]:
                trailing.remove(parent)
                pending.append(by_id[parent])
    return trailing


def _rows(game, activity_id, basic, story, now):
    tables = game["stage_table"]
    stages = tables["stages"]
    zone_table = game["zone_table"]
    zones = {
        key: (zone_table["zones"].get(key, {}).get("zoneNameSecond") or "").strip('“”" ')
        for key, owner in game["activity_table"]["zoneToActivity"].items()
        if owner == activity_id
    }
    labels = _labels(game, activity_id, basic["name"], zones)
    recommendations = _recommendations(story, game["item_table"]["items"])
    reopen = bool(basic.get("isReplicate")) or activity_id.endswith("sre")
    opening, deadline = basic["startTime"], basic["endTime"] + 1
    shop_end = max(deadline, (basic.get("rewardEndTime") or 0) + 1)
    rows = []
    complete = zones.keys() <= zone_table["zones"].keys()
    for sid, raw in stages.items():
        zone = raw.get("zoneId")
        if zone not in zones or raw.get("difficulty") != "NORMAL":
            continue
        code = raw["code"]
        if sid != raw["stageId"] or not code:
            raise ValueError("活动关卡编号不匹配")
        raid = raw.get("hardStagedId")
        if raid:
            target = stages.get(raid, {})
            if target.get("zoneId") != zone or target.get("difficulty") != "FOUR_STAR":
                complete = False
                raid = None
        validity = zone_table.get("zoneValidInfo", {}).get(zone, {})
        stage_time = tables.get("stageValidInfo", {}).get(sid, {})
        if not (0 < validity.get("startTs", 0) < validity.get("endTs", 0)):
            complete = False
        start = max(opening, validity.get("startTs", 0), stage_time.get("startTs", 0))
        end = _ends(stage_time, _ends(validity, deadline))
        is_story = bool(raw.get("isStoryOnly")) or "-ST-" in code
        normal = bool(re.fullmatch(r"[A-Za-z0-9]+-[0-9]+", code))
        needs_raid = bool(raid and (not reopen or code.endswith("-EX-8")))
        if not reopen and "hardStagedId" not in raw:
            complete = False
        rows.append(
            {
                **labels,
                **recommendations[code],
                "stage_id": sid,
                "stage": code,
                "zone_id": zone,
                "zone_name": zones[zone],
                "start_ts": start,
                "end_ts": end,
                "shop_end_ts": shop_end,
                "difficulty": "NORMAL",
                "story": is_story,
                "reopen": reopen,
                "hardStagedId": raid,
                "unlockCondition": raw.get("unlockCondition") or [],
                "shop_required": normal if reopen else not is_story,
                "raid_required": needs_raid,
            }
        )
    # Do not permit automatic recovery medicine while any region is still locked.
    complete &= {r["zone_id"] for r in rows} == set(zones)
    if reopen:
        complete &= any(r["shop_required"] for r in rows)
        complete &= sum(r["raid_required"] for r in rows) == 1
    else:
        tails = _trailing_stories(rows)
        for row in rows:
            if row["stage_id"] in tails:
                row["shop_required"] = True
    all_open = complete and all(r["start_ts"] <= now < r["end_ts"] for r in rows)
    for row in rows:
        row["catalog_complete"] = complete
        row["recovery"] = all_open
    return rows


def stage_rows(game, section, snapshot, now):
    """Include future regions and activities in their redemption-only period."""
    stories = section.get("sideStoryStage", {})
    rows = []
    for aid, basic in game["activity_table"]["basicInfo"].items():
        last = max(basic["endTime"], basic.get("rewardEndTime") or 0)
        if not basic["startTime"] <= now <= last:
            continue
        name = basic["name"].removesuffix("·复刻")
        candidates = []
        for key, story in stories.items():
            activity = story["Activity"]
            if name != activity["StageName"].removesuffix("·复刻"):
                continue
            if key.lower() == "ssreopen" and not basic.get("isReplicate"):
                continue
            start, end = window(activity)
            if start <= basic["endTime"] and end > basic["startTime"]:
                candidates.append(story)
        if not candidates and not re.fullmatch(r"act[0-9]+(?:side|sre)", aid):
            continue
        story = candidates[0] if len(candidates) == 1 else {}
        rows.extend(_rows(game, aid, basic, story, now))
    confirmed = cleared_stages(snapshot, rows)
    for row in rows:
        row["cleared"] = not row["reopen"] and row["stage_id"] in confirmed
        row["unlocked"] = row["stage_id"] in confirmed and row["start_ts"] <= now < row["end_ts"]
    return rows
