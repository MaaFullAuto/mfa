"""Activity claims and guarded shop purchases within the current Fight session."""

from .combat.receipts import callbacks, checkpoint, insufficient_sanity, proof, settlement
from .graphs import custom, graph
from .jobs import extras, native
from .planning import plan_shop
from .planning.fight import UNLIMITED, active


def _activities(stages):
    groups = {}
    for row in stages:
        if activity := row.get("activity_id"):
            groups.setdefault(activity, []).append(row)
    return groups


def _open(rows, now):
    return min(r["start_ts"] for r in rows) <= now < min(r["shop_end_ts"] for r in rows)


def _eligible(rows, now):
    # Keep unopened zones in the scope. In a rerun EX-8 can require only its raid.
    return (
        _open(rows, now)
        and any(r["shop_required"] for r in rows)
        and all(
            r["catalog_complete"]
            and (not r["shop_required"] or (r["start_ts"] <= now and r.get("cleared")))
            and (not r["raid_required"] or (r["start_ts"] <= now and r.get("hard_cleared")))
            for r in rows
        )
    )


def _scope(job, rows):
    blacklist = job["policy"].get("sidestory", {}).get("shop_blacklist", [])
    if not isinstance(blacklist, list) or any(
        not isinstance(x, str) or not x.strip() for x in blacklist
    ):
        raise ValueError("活动商店黑名单需要非空商品名称列表")
    return {
        "uid": job["character_uid"],
        "activity": rows[0]["activity_id"],
        "blacklist": blacklist,
        "required": sorted(
            [
                r["zone_id"],
                r["stage_id"] if r["shop_required"] else "",
                r["hardStagedId"] if r["raid_required"] else "",
            ]
            for r in rows
        ),
    }


def _completed(d, job, rows, now):
    fact = d.state.get(job["account"], f"shop:{rows[0]['activity_id']}", {})
    return (
        fact.get("reason") in ("completed", "unlimited_reached")
        and fact.get("scope") == _scope(job, rows)
        and fact.get("log")
        and type(fact.get("line")) is int
        and type(fact.get("chain_line")) is int
        and 0 < fact["line"] < fact["chain_line"]
        and type(fact.get("at")) is int
        and _open(rows, fact["at"])
        and fact["at"] <= now
    )


def shop_needed(d, job, stages):
    """Pending shops can affect stage choice. Only a live receipt can authorize medicine."""
    now = d.clock()
    return {
        activity
        for activity, rows in _activities(stages).items()
        if any(active(r, now) for r in rows)
        and _open(rows, now)
        and not _completed(d, job, rows, now)
    }


def _navigate(prefix, row, nav, role, start):
    """Build each role independently. Every background has its own click offset."""
    p = prefix + "@"
    result = graph("home", prefix) | graph("terminal", prefix)
    entries = []
    for i, template in enumerate(nav[role]):
        name = f"Entry{i}" if i else "Entry"
        click = nav["rect_move"][template]
        result.update(
            graph("shop-entry", prefix, {"template": template, "rect_move": click}, {"Entry": name})
        )
        entries.append(p + name)
    labels = list(dict.fromkeys([row["activity_name"], *row["activity_labels"]]))
    result.update(graph("entry", prefix, {"text": labels, "next": entries}, {"Root": "Open"}))

    anchors = []
    if role == "missions":
        result.update(graph("rewards", prefix, {"mission_texts": row["mission_texts"]}))
        anchors.append(p + "MissionReady")
        if hints := row.get("mission_page_hints"):
            result[p + "MissionRewardHint"] = {
                "algorithm": "OcrDetect",
                "text": hints,
                "fullMatch": False,
                "roi": [0, 620, 420, 100],
                "action": "DoNothing",
                "next": result[p + "MissionReady"]["next"],
            }
            anchors.append(p + "MissionRewardHint")
        if row.get("mission_common_title"):
            anchors.append(p + "MissionCommonTitle")
        else:
            result.pop(p + "MissionCommonTitle")
    patches = graph(
        "reward-navigation",
        prefix,
        {"after_entry": [*anchors, *entries, p + "MissionAllCompleted"]},
    )
    for name in ("Home", "TerminalReady", "OpenOcr", "OpenTemplate"):
        result[p + name].update(patches[p + name])
    if role == "missions":
        result[p + "HomeRoute"] = result[p + "ToHome"].copy()
        direct = []
        for i, entry in enumerate(entries):
            result[entry].update(patches[p + "Entry"])
            candidate = p + f"DirectEntry{i}"
            result[candidate] = result[entry] | patches[p + "DirectEntry"]
            direct.append(candidate)
        result[p + "ToHome"]["next"] = [*direct, p + "HomeRoute"]
    else:
        direct = [p + "ShopReady", *entries]
        result.update(
            graph(
                "shop",
                prefix,
                {"shop_ready": nav["shop_banner"], "direct": [*direct, p + "DirectMiss"]},
            )
        )
        result[p + "DirectMiss"]["next"] = [p + "ToHome"]
        result.update(
            graph(
                "page",
                prefix,
                {"candidates": [*direct, p + "BackToActivity"]},
                {"Root": "FromActivity"},
            )
        )
        result[p + "BackToActivity"].update(exceededNext=[p + "ToHome"], onErrorNext=[p + "ToHome"])
    names = nav[role] + (nav["shop_banner"] if role == "shop" else [])
    templates = {key: path for key, path in nav.get("templates", {}).items() if key in names}
    return custom(p + start, graph=result, templates=templates)


def _hits(events, prefix):
    for event in events:
        payload = event["payload"]
        if event["message"] != 20002 or payload.get("subtask") != "ProcessTask":
            continue
        details = payload["details"]
        name = details.get("full_task") or details.get("task", "")
        if name.startswith(prefix + "@"):
            yield name.removeprefix(prefix + "@"), event
        elif "@" not in name and any(s.startswith(prefix + "@") for s in payload.get("first", [])):
            yield name, event


def _confirm_banner(events, prefix, banners):
    for name, event in _hits(events, prefix):
        if name == "ShopReady":
            proof(event)
            template = event["payload"]["details"].get("result", {}).get("template")
            if template is None or template in banners:
                return
            break
    raise RuntimeError("未确认目标商店横幅")


def _claimed(events, prefix):
    page = controls = clicked = False
    for name, event in _hits(events, prefix):
        reference = proof(event)
        if name in {
            "MissionReady",
            "MissionRewardHint",
            "MissionCommonTitle",
            "MissionAllCompleted",
        }:
            page = True
        elif name == "MissionControls" and page:
            controls = True
        elif name == "Claim" and controls:
            clicked = True
        elif (
            (name == "Received" and clicked)
            or (name == "NoClaim" and page and not clicked)
            or (name in {"Incomplete", "Locked"} and page)
        ):
            return reference | {"result": name}
    raise RuntimeError("活动任务页或领取结果未确认")


def _purchase(events):
    # The plugin emits the same result as extra info and subtask completion.
    # A failure or contradictory receipt must never authorize another purchase or dose.
    receipt = end = None
    for event in events:
        msg, payload = event["message"], event["payload"]
        if msg == 10002:
            end = proof(event)
        plugin = payload.get("subtask") == "EventShopTask"
        if msg == 20000 and plugin:
            raise RuntimeError("活动商店兑换失败")
        details = payload.get("details")
        if not (
            (msg == 20003 and payload.get("what") == "EventShopResult")
            or (msg == 20002 and plugin and details)
        ):
            continue
        if not isinstance(details, dict) or not plugin:
            raise RuntimeError("活动商店回执格式错误")
        count = details.get("purchased_count")
        reason = details.get("reason")
        if (
            type(count) is not int
            or count < 0
            or details.get("error")
            or reason not in ("completed", "unlimited_reached", "underfunded")
            or (receipt and (receipt["reason"], receipt["count"]) != (reason, count))
        ):
            raise RuntimeError("活动商店回执异常或冲突")
        receipt = proof(event) | {"reason": reason, "count": count}
    if (
        not receipt
        or not end
        or end["log"] != receipt["log"]
        or end["line"] <= receipt["line"]
        or end["received_at_ms"] < receipt["received_at_ms"]
    ):
        raise RuntimeError("未确认活动商店兑换结果")
    return receipt | {"chain_line": end["line"], "at": end["received_at_ms"] // 1000}


def _refilled(events, stage):
    uses = callbacks(events, "UseMedicine")
    if extras(events, "UseStone"):
        raise RuntimeError("活动补药作战出现异常碎石回执")
    if not uses and insufficient_sanity(events):
        proof(callbacks(events, "FightStopped")[0])
        return False
    count = uses[0]["payload"]["details"].get("count") if len(uses) == 1 else None
    if type(count) is not int or count != 1:
        raise RuntimeError("未确认活动补药恰好一瓶")
    use = proof(uses[0])
    drop, _ = settlement(events, stage)
    if use["log"] != drop["log"] or use["line"] >= drop["line"]:
        raise RuntimeError("补药后缺少指定关卡的结算回执")
    return True


def settle(d, job, snapshot, root, stages, *, farmed: bool):
    """Checkpoint each activity separately. A retry never inherits refill permission."""
    if "direct" in job["policy"].get("fight", {}):
        return
    progress = job["progress"]
    farm = progress.get("farm", {})

    for index, (activity, rows) in enumerate(_activities(stages).items()):
        now = d.clock()
        if not _open(rows, now):
            continue
        row = rows[0]
        nav = d.catalog.navigation(activity)
        reward, store = f"reward:{activity}", f"shop:{activity}"
        rewards_prefix, shop_prefix = f"Planner@Rewards{index}", f"Planner@Shop{index}"
        completed = _completed(d, job, rows, now)
        visited = activity in farm.get("activity_ids", [])
        can_refill = farmed and visited and not completed
        while _open(rows, d.clock()):
            claimed = False
            if not progress.get(reward):
                if nav["missions"] and row.get("mission_texts"):
                    events = yield _navigate(rewards_prefix, row, nav, "missions", "ToHome")
                    if not _open(rows, d.clock()):
                        break
                    checkpoint(d, job, reward, _claimed(events, rewards_prefix))
                    claimed = True
                else:
                    d.state.alert(
                        f"{activity} 缺少任务入口或页面依据，暂缓领奖", job["account"], "fight"
                    )
            if progress.get(store) or (completed and not visited) or not _eligible(rows, d.clock()):
                break
            if not nav["shop"] or not nav["shop_banner"]:
                d.state.alert(f"{activity} 缺少商店入口或横幅，暂缓兑换", job["account"], "fight")
                break

            start = "FromActivity" if claimed else "Direct"
            events = yield _navigate(shop_prefix, row, nav, "shop", start)
            _confirm_banner(events, shop_prefix, nav["shop_banner"])
            if not _eligible(rows, d.clock()):
                break
            scope = _scope(job, rows)
            events = yield native(
                "Custom",
                {
                    "task_names": ["SS@Store@Begin"],
                    "params": {
                        "event_shop": {"blacklist": scope["blacklist"], "unlimited_item": "龙门币"}
                    },
                },
            )
            result = _purchase(events)
            now = d.clock()
            if not _eligible(rows, result["at"]) or result["at"] > now:
                raise RuntimeError("商店回执不在本期兑换时间内")
            d.state.put(job["account"], store, result | {"scope": scope})
            params = None
            if (
                result["reason"] == "underfunded"
                and can_refill
                and claimed
                and _eligible(rows, now)
                and all(active(r, now) for r in rows)
            ):
                params = plan_shop(
                    job["policy"],
                    snapshot,
                    rows,
                    now=now,
                    insufficient=True,
                    farmed=can_refill,
                    claimed=claimed,
                )["refill"]
            if not params:
                checkpoint(d, job, store, result)
                break
            # The previous claim remains valid, but another battle may unlock new rewards.
            last_claim = progress[reward]
            checkpoint(d, job, reward, None)
            params.pop("expiring_medicine", None)
            events = yield native("Fight", params | {"series": 0, "times": UNLIMITED, "drops": {}})
            if not _refilled(events, params["stage"]):
                checkpoint(d, job, reward, last_claim)
                checkpoint(d, job, store, result)
                break
