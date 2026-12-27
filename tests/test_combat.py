"""Replay one admitted batch at a time, checking the next Core submission."""

import json
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mfa.combat import fight, insufficient_sanity
from mfa.planning import plan_clearance, plan_fight
from mfa.state import State

NOW = 1_798_401_600


def stage(code, **changes):
    return {
        "activity_id": "act",
        "activity_name": "测试活动",
        "stage_id": code.lower(),
        "stage": code,
        "zone_name": "测试特区",
        "zone_id": "area",
        "start_ts": NOW - 100,
        "end_ts": NOW + 100,
        "unlockCondition": [],
        "shop_end_ts": NOW + 200,
        "shop_required": True,
        "raid_required": False,
        "catalog_complete": True,
        **changes,
    }


def doc(sid, **changes):
    return {"stage_name": sid, "actions": [], "opers": [{"name": "甲"}], **changes}


def event(message, **payload):
    return {
        "message": message,
        "payload": payload,
        "received_at_ms": NOW * 1000,
        "log": "callbacks.jsonl",
        "line": 42,
    }


def extra(what, **details):
    return event(20003, what=what, details=details)


def node(name, text=None):
    return event(20002, subtask="ProcessTask", details={"task": name, "result": {"text": text}})


def drops(code, **totals):
    stats = [{"itemId": k, "quantity": v} for k, v in totals.items()]
    details = {
        "stage": {"stageCode": code, "stageId": code.lower()},
        "stars": 3,
        "cur_times": 1,
        "stats": stats,
        "drops": stats,
    }
    return event(20003, subtask="StageDropsTask", what="StageDrops", details=details)


def spent():
    return extra("FightStopped", reason="insufficient_sanity", times_finished=0)


def battle(options, attempts=1, *, win=True):
    (entry,) = options["copilot_list"]
    filename = entry["filename"]
    sid = json.loads(Path(filename).read_bytes())["stage_name"]
    results = [extra("CopilotListLoadTaskFileSuccess", id=0, file_name=filename, stage_name=sid)]
    for attempt in range(1, attempts + 1):
        victory = win and attempt == attempts
        results.append(
            extra(
                "CopilotBattleResult",
                stage_name=sid,
                outcome="victory" if victory else "defeat",
                stars=3 if victory else 0,
                is_adverse=entry["is_raid"] if victory else False,
                attempt=attempt,
                will_restart=attempt != attempts,
            )
        )
    if not win:
        results.extend([extra("CopilotAutoRestart", state="LimitReached"), event(10000)])
    return results


def params(tasks, kind="Fight"):
    (task,) = tasks if isinstance(tasks, list) else tasks["tasks"]
    assert task["type"] == kind
    return task["params"]


@pytest.fixture
def r(tmp_path, monkeypatch):
    job = {
        "account": "测试",
        "character_uid": "1",
        "attempt_id": "a",
        "policy": {"fight": {"annihilation": False}, "inventory": {"materials": {"T3": 10}}},
        "progress": {},
    }
    state, catalog = State(tmp_path), Mock()
    rows = []
    catalog.stages.return_value = rows
    catalog.all_resources_open.return_value = True
    snapshot = {"inventory": {}, "operators": {"甲": {"elite": 2}}}
    d = SimpleNamespace(clock=lambda: NOW, catalog=catalog, scheduler=Mock(), state=state)
    shop = SimpleNamespace(needed=set(), calls=[])

    def settle(d, job, data, root, stages, *, farmed):
        shop.calls.append((data["inventory"], stages, farmed))
        if getattr(shop, "fail", False):
            raise RuntimeError("商店未确认")
        yield from ()

    shop.settle = settle
    shop.shop_needed = lambda *args: shop.needed
    monkeypatch.setitem(sys.modules, "mfa.shop", shop)
    yield SimpleNamespace(
        job=job,
        policy=job["policy"],
        snapshot=snapshot,
        d=d,
        rows=rows,
        shop=shop,
        run=lambda: fight(d, job, snapshot, tmp_path),
    )
    state.close()


def test_first_clear_unlocks_immediately_and_survives_retry(r):
    r.rows.extend(
        [
            stage("EV-1", item_id="a", jobs=[doc("ev-1")]),
            stage(
                "EV-2", item_id="b", unlockCondition=[{"stageId": "ev-1", "completeState": "PASS"}]
            ),
        ]
    )
    r.policy["core"] = {
        "Copilot": {"formation_index": 3, "support_unit_usage": 2, "filename": "bad"}
    }
    r.policy["inventory"]["materials"]["b"] = "+inf"
    original = deepcopy(r.rows)
    g = r.run()
    nav = next(g)
    assert [t["params"]["task_names"][0].split("@")[-1] for t in nav["tasks"]] == [
        "ToHome",
        "Terminal",
        "Activity",
        "Area",
    ]
    assert nav["graph"]["Planner@Clearance0@Map"]["text"] == ["EV-1", "EV-2"]
    cp = params(g.send([node("Map")]), "Copilot")
    assert cp["formation"] and cp["formation_index"] == 3 and cp["support_unit_usage"] == 0
    assert "filename" not in cp and cp["auto_restart_times"] == 2
    assert params(g.send(battle(cp, 2))) == {
        "stage": "EV-1",
        "medicine_expire_days": 2,
        "drops": {"a": 10},
    }
    assert r.job["progress"]["clearance"]["status"] == "failed"
    assert r.rows == original
    # Simulate preemption while farming. The next observation supersedes the old deficit.
    g.close()
    r.snapshot["inventory"]["a"] = 8
    g = r.run()
    assert params(next(g))["drops"] == {"a": 2}
    r.shop.fail = True
    with pytest.raises(RuntimeError, match="商店"):
        g.send([drops("EV-1", a=1)])
    assert r.job["progress"]["farm"]["activity_ids"] == ["act"]
    assert r.shop.calls[-1][0] == {"a": 9}
    assert r.shop.calls[-1][1][0]["cleared"] and r.shop.calls[-1][2]
    r.shop.fail = False
    assert not list(r.run())
    assert not r.shop.calls[-1][2] and r.snapshot["inventory"] == {"a": 8}
    assert r.d.state.get("测试", "clearance:1:act")["ev-1"]["line"] == 42
    r.job.update(character_uid="2", progress={})
    assert next(r.run())["tasks"][0]["type"] == "Custom"


def test_three_confirmed_defeats_farm_only_proven_stage_with_expiring_medicine(r):
    r.rows.extend(
        [stage("EV-1", item_id="a", cleared=True), stage("EV-2", item_id="b", jobs=[doc("ev-2")])]
    )
    r.policy["inventory"]["materials"]["b"] = "+inf"
    g = r.run()
    next(g)
    cp = params(g.send([node("Map")]), "Copilot")
    result = params(g.send(battle(cp, 3, win=False)))
    assert result == {"stage": "EV-1", "drops": {"a": 10}, "medicine_expire_days": 2}
    assert "三次战败" in r.job["progress"]["clearance"]["reason"]
    with pytest.raises(StopIteration):
        g.send([spent()])
    assert not r.shop.calls[0][1][1]["unlocked"]


@pytest.mark.parametrize("bad", ["stage", "file", "log", "stars", "restart", "window"])
def test_disputed_battle_never_unlocks_a_stage(r, bad):
    r.rows.append(stage("EV-1", jobs=[doc("ev-1")]))
    g = r.run()
    next(g)
    cp = params(g.send([node("Map")]), "Copilot")
    events = battle(cp)
    if bad == "stage":
        events[-1]["payload"]["details"]["stage_name"] = "wrong"
    if bad == "file":
        events[0]["payload"]["details"]["file_name"] = "wrong"
    if bad == "log":
        events[-1].pop("line")
    if bad == "window":
        events[-1]["received_at_ms"] += 100_000
    if bad == "stars":
        events[-1]["payload"]["details"]["stars"] = 2
    if bad == "restart":
        events[-1]["payload"]["details"]["will_restart"] = True
    with pytest.raises(RuntimeError):
        g.send(events)
    assert not r.d.state.get("测试", "clearance:1:act") and not r.job["progress"]


def test_story_unlocks_following_stage_only_after_ordered_skip(r):
    r.rows.extend(
        [
            stage(
                "EV-ST-1",
                story=True,
                unlockCondition=[{"stageId": "main_01-10", "completeState": "PASS"}],
            ),
            stage(
                "EV-2",
                jobs=[doc("ev-2")],
                item_id="b",
                unlockCondition=[{"stageId": "ev-st-1", "completeState": "PASS"}],
            ),
        ]
    )
    r.policy["inventory"]["materials"]["b"] = "+inf"
    events = [
        node(s)
        for s in (
            "PlotPanel",
            "BattleStartPlot",
            "SkipBattlePlotConfirm",
            "EndOfPlot",
            "PlotReturned",
        )
    ]
    for ok in (False, True):
        g = r.run()
        next(g)
        nav = g.send([node("Map")])
        assert nav["graph"]["Planner@Clearance0@PlotPanel"]["text"] == ["EV-ST-1"]
        if not ok:
            with pytest.raises(RuntimeError, match="剧情"):
                g.send(events[::-1])
            continue
        assert g.send(events)["tasks"][0]["type"] == "Custom"
        cp = params(g.send([node("Map")]), "Copilot")
        choice = params(g.send(battle(cp)))
        assert choice["stage"] == "EV-2" and choice["medicine"] == 2**31 - 1


@pytest.mark.parametrize("badge", ["Unknown", "Completed", "Incomplete"])
def test_challenge_requires_matching_badge_or_adverse_result(r, badge):
    row = stage("EV-EX-8", hardStagedId="raid", cleared=True, jobs=[doc("ev-ex-8", difficulty=2)])
    r.rows.append(row)
    g = r.run()
    next(g)
    probe = g.send([node("Map")])
    assert all(path.is_file() for path in probe["templates"].values())
    receipt = [node("ClickedCorrectStage", row["stage"]), node(badge)]
    if badge == "Unknown":
        with pytest.raises(RuntimeError, match="徽章"):
            g.send(receipt)
        return
    pending = g.send(receipt)
    if badge == "Incomplete":
        cp = params(pending, "Copilot")
        assert cp["copilot_list"][0]["is_raid"]
        pending = g.send(battle(cp))
    assert params(pending)["stage"] == "1-7"
    assert "raid" in r.d.state.get("测试", "clearance:1:act")


def test_rerun_requires_this_events_proxy_win_and_repeats_ex8(r):
    r.rows.extend(
        [
            stage("EV-1", reopen=True, unlocked=True),
            stage("EV-EX-1", reopen=True, shop_required=False, hardStagedId="raid1"),
            stage(
                "EV-EX-8",
                reopen=True,
                shop_required=False,
                raid_required=True,
                hardStagedId="raid8",
                jobs=[doc("ev-ex-8", difficulty=2)],
            ),
        ]
    )
    r.snapshot["activity"] = [
        {"actId": "act", "zones": [{"zoneId": "area", "clearedStage": 3, "totalStage": 3}]}
    ]
    assert [t["stage_id"] for t in plan_clearance(r.snapshot, r.rows)] == ["ev-1", "raid8"]
    g = r.run()
    next(g)
    probe = g.send([node("Map")])
    assert params(probe, "Custom")["task_names"][0].endswith("StageNavigationBegin")
    proxy = g.send([node("ClickedCorrectStage", "EV-1"), node("UsePrtsSuccessCheck")])
    assert params(proxy) == {"times": 1, "series": 1, "medicine_expire_days": 2}
    assert g.send([drops("EV-1")])["tasks"][0]["type"] == "Custom"
    probe = g.send([node("Map")])
    assert "templates" in probe
    cp = params(g.send([node("ClickedCorrectStage", "EV-EX-8"), node("Completed")]), "Copilot")
    assert cp["copilot_list"][0]["is_raid"]
    assert params(g.send(battle(cp)))["stage"] == "1-7"
    assert set(r.d.state.get("测试", "clearance:1:act")) == {"raid8", "ev-1"}


def test_rerun_no_proxy_selects_owned_compatible_job(r):
    jobs = [doc("ev-1", opers=[{"name": "乙"}]), doc("ev-1")]
    r.rows.append(stage("EV-1", reopen=True, jobs=jobs))
    g = r.run()
    next(g)
    g.send([node("Map")])
    cp = params(g.send([node("ClickedCorrectStage", "EV-1"), node("NoProxy")]), "Copilot")
    assert (
        json.loads(Path(cp["copilot_list"][0]["filename"]).read_bytes())["opers"][0]["name"] == "甲"
    )


def test_drop_rotation_uses_last_cumulative_stats_with_stage_bound_medicine(r):
    r.rows.append(stage("EV-1", item_id="a", cleared=True, recovery=True))
    r.policy["inventory"]["purchase_certificates"] = 10
    g = r.run()
    assert params(next(g))["medicine"] == 2**31 - 1
    task = params(g.send([drops("EV-1", a=4), drops("EV-1", a=10)]))
    assert task == {"stage": "AP-5", "drops": {"4006": 10}, "medicine_expire_days": 2}
    task = params(g.send([drops("AP-5", **{"4006": 12})]))
    assert task == {"stage": "1-7", "medicine_expire_days": 2}
    with pytest.raises(StopIteration):
        g.send([spent()])
    assert r.shop.calls[0][0] == {"a": 10, "4006": 12}


def test_shop_needed_is_per_activity_and_no_automatic_token_refill(r):
    r.rows.extend(
        [
            stage("A-8", activity_id="a", item_id="a", cleared=True, recovery=True),
            stage("B-8", activity_id="b", item_id="b", cleared=True, recovery=True),
        ]
    )
    r.snapshot["inventory"] = {"a": 10, "b": 10}
    r.shop.needed = {"b"}
    r.policy["core"] = {"Fight": {"stone": 2, "medicine": 5, "expiring_medicine": 10}}
    result = params(next(r.run()))
    assert result == {"stage": "B-8", "stone": 0, "medicine": 0, "medicine_expire_days": 0}
    assert plan_fight(r.policy, r.snapshot, r.rows, now=NOW, shop_needed=True)[0]["stage"] == "A-8"


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [drops("EV-1")],
        [drops("1-7"), extra("FightStopped", reason="defeat")],
        [drops("1-7"), spent()],
    ],
)
def test_unknown_or_contradictory_farm_wont_authorize_shop(r, bad):
    g = r.run()
    next(g)
    with pytest.raises(RuntimeError):
        g.send(bad)
    assert "farm" not in r.job["progress"] and not r.shop.calls


def test_spent_only_from_positive_evidence():
    assert insufficient_sanity([spent()])
    assert not insufficient_sanity([spent(), drops("1-7")])
    assert not insufficient_sanity([spent(), spent()])
    info = {"reason": "exceeded_limit", "times_finished": 0, "sanity_cost": 6}
    assert insufficient_sanity([extra("FightStopped", current_sanity=5, **info)])
    assert not insufficient_sanity([extra("FightStopped", current_sanity=6, **info)])


@pytest.mark.parametrize("error", ["ambiguous", "wrong", "unowned", "order", "changed", None])
def test_live_no_proxy_rescue_requires_unique_map_owned_job_and_verified_delegation(r, error):
    r.policy["fight"]["annihilation"] = True
    r.policy["core"] = {"Copilot": {"support_unit_usage": 3}}
    candidate = {"stage_id": "camp_r_12", "name": "测试图", "start_ts": NOW - 1, "end_ts": NOW + 10}
    catalog = r.d.catalog
    catalog.campaigns.return_value = [candidate] * (2 if error == "ambiguous" else 1)
    operator = "乙" if error == "unowned" else "甲"
    catalog.rescue.return_value = [{"document": doc("camp_r_12", opers=[{"name": operator}])}]
    g = r.run()
    first = next(g)
    assert first[0]["allow_no_proxy"] and params(first)["stage"] == "Annihilation"
    task = g.send([node("Annihilation@UnableToAgent2"), event(10000)])
    if error != "ambiguous":
        assert params(task, "Custom")["task_names"] == ["Planner@Rescue@Stage0"]
        task = g.send([node("Stage0", "错误" if error == "wrong" else "测试图")])
    if error in ("ambiguous", "wrong"):
        catalog.rescue.assert_not_called()
    elif error != "unowned":
        click = params(task, "Copilot")
        assert click["support_unit_usage"] == 0 and not click["auto_restart"]
        assert params(g.send([]), "Custom")["task_names"] == ["Planner@Rescue@Wait"]
        result = [node("Settled"), node("Ready")]
        task = g.send(result[::-1] if error == "order" else result)
        if error != "order":
            task = g.send([node("Stage0", "错误" if error == "changed" else "测试图")])
    if not error:
        assert params(task)["stage"] == "Annihilation"
        task = g.send([extra("StageDrops", annihilation_weekly_process=[1800, 1800])])
        assert r.job["progress"]["annihilation"]["status"] == "succeeded"
    else:
        assert r.job["progress"]["annihilation"]["status"] == "failed"
    assert params(task)["stage"] == "1-7"
    g.close()
    assert params(next(r.run()))["stage"] == "1-7"


def test_locked_activity_cannot_be_chosen_through_fallback(r):
    r.rows.append(stage("EV-1", item_id="a", start_ts=NOW + 10))
    r.policy["fight"]["fallback_stages"] = ["EV-1", "1-7"]
    assert params(next(r.run()))["stage"] == "1-7"
    assert r.policy["fight"]["fallback_stages"] == ["EV-1", "1-7"]


def test_missing_annihilation_entry_is_a_notified_skip(r):
    r.policy["fight"]["annihilation"] = True
    g = r.run()
    assert params(next(g))["stage"] == "Annihilation"
    assert params(g.send([extra("AnnihilationEntryNotFound")]))["stage"] == "1-7"
    assert r.job["progress"]["annihilation"]["status"] == "skipped"
    r.d.catalog.rescue.assert_not_called()


@pytest.mark.parametrize("fixed", [{"times": 3}, {"drops": {"a": 10}}])
def test_native_fight_limits_are_not_refreshed_on_goal(r, fixed):
    r.policy["core"] = {"Fight": fixed}
    r.rows.append(stage("EV-1", item_id="a", cleared=True))
    g = r.run()
    assert params(next(g))["stage"] == "EV-1"
    with pytest.raises(StopIteration):
        g.send([drops("EV-1", a=10)])
    assert r.job["progress"]["farm"]["rounds"][0]["line"] == 42


def test_other_unavailable_proxy_cannot_authorize_annihilation_rescue(r):
    r.policy["fight"]["annihilation"] = True
    g = r.run()
    next(g)
    with pytest.raises(RuntimeError, match="无代理"):
        g.send([node("Other@UnableToAgent2")])
    r.d.catalog.campaigns.assert_not_called()
    r.d.catalog.rescue.assert_not_called()
