"""Replay individual Core batches without an emulator or network access."""

from types import SimpleNamespace

import pytest

from mfa.graphs import EDGES
from mfa.shop import settle, shop_needed
from mfa.state import State

REWARD = "reward:act1side"
STORE = "shop:act1side"
MISSIONS = "Planner@Rewards0@"
SHOP = "Planner@Shop0@"


@pytest.fixture
def run(tmp_path):
    row = {
        "activity_id": "act1side",
        "activity_name": "活动",
        "activity_labels": ["活动", "别名"],
        "mission_texts": ["通关 EV-8"],
        "mission_page_hints": ["活动奖励"],
        "mission_common_title": True,
        "zone_id": "zone",
        "stage_id": "act1_08",
        "stage": "EV-8",
        "hardStagedId": None,
        "shop_required": True,
        "raid_required": False,
        "catalog_complete": True,
        "cleared": True,
        "unlocked": True,
        "item_id": "1",
        "tier": "T3",
        "start_ts": 100,
        "end_ts": 300,
        "shop_end_ts": 400,
        "recovery": True,
    }
    nav = {
        "missions": ["dark.png", "light.png"],
        "shop": ["shop1.png", "shop2.png"],
        "shop_banner": ["banner.png", "banner2.png"],
        "rect_move": {
            key: [i + 1, 5, 1, 1]
            for i, key in enumerate(["dark.png", "light.png", "shop1.png", "shop2.png"])
        },
    }
    nav["templates"] = {
        name: str(tmp_path / name) for name in nav["missions"] + nav["shop"] + nav["shop_banner"]
    }
    policy = {
        "sidestory": {"shop_blacklist": ["家具零件"]},
        "inventory": {"materials": {"T3": 20}},
        "core": {
            "Fight": {
                "stone": 4,
                "medicine": 8,
                "medicine_expire_days": 2,
                "expiring_medicine": 5,
                "times": 12,
                "series": 6,
                "drops": {"1": 2},
            }
        },
    }
    job = {
        "account": "alpha",
        "attempt_id": "attempt",
        "character_uid": "123",
        "policy": policy,
        "progress": {"farm": {"activity_ids": ["act1side"], "stage": "EV-8"}},
    }
    saved = {}
    daemon = SimpleNamespace(
        state=State(tmp_path),
        clock=lambda: 200,
        catalog=SimpleNamespace(navigation=lambda activity: nav),
        scheduler=SimpleNamespace(
            checkpoint=lambda attempt, key, value: saved.update({key: value})
        ),
    )
    stages = [row]
    yield SimpleNamespace(
        d=daemon,
        job=job,
        nav=nav,
        row=row,
        stages=stages,
        saved=saved,
        policy=policy,
        flow=lambda farmed=True: settle(
            daemon, job, {"inventory": {"1": 20}}, tmp_path, stages, farmed=farmed
        ),
        needed=lambda: shop_needed(daemon, job, stages),
    )
    daemon.state.close()


def event(msg=20002, *, line=1, **payload):
    return {
        "message": msg,
        "payload": payload,
        "log": "callbacks.jsonl",
        "line": line,
        "received_at_ms": 200000,
    }


def hits(*names, prefix=MISSIONS):
    return [
        event(subtask="ProcessTask", details={"full_task": prefix + name, "task": name}, line=index)
        for index, name in enumerate(names, 1)
    ]


def purchase(reason="underfunded", count=1):
    details = {"reason": reason, "purchased_count": count}
    return [
        event(10001),
        event(20003, line=2, subtask="EventShopTask", what="EventShopResult", details=details),
        event(20002, line=3, subtask="EventShopTask", details=details),
        event(10002, line=4),
    ]


def dose(stage="EV-8", count=1):
    return [
        event(20003, what="UseMedicine", details={"count": count}),
        event(
            20003,
            line=2,
            what="StageDrops",
            subtask="StageDropsTask",
            details={"stars": 3, "stage": {"stageCode": stage, "stageId": "act1_08"}, "drops": []},
        ),
    ]


def check_graph(batch, prefix, names):
    graph = batch["graph"]
    for name, node in graph.items():
        assert name.startswith(prefix)
        for label in EDGES & node.keys():
            assert all(ref in graph for ref in node[label] if ref.startswith("Planner@"))
    assert graph[prefix + "OpenOcr"]["text"] == ["活动", "别名"]
    entries = graph[prefix + "OpenTemplate"]["next"]
    assert [graph[key]["template"] for key in entries] == names
    return graph


def to_shop(run, farmed=True):
    flow = run.flow(farmed)
    next(flow)
    flow.send(hits("MissionReady", "NoClaim"))
    flow.send(hits("ShopReady", prefix=SHOP))
    return flow


def test_two_doses_each_require_new_missions_banner_and_currency_receipts(run):
    assert run.needed() == {"act1side"}
    flow = run.flow()
    missions = next(flow)
    for _ in range(2):
        graph = check_graph(missions, MISSIONS, run.nav["missions"])
        assert list(missions["templates"]) == run.nav["missions"]
        assert MISSIONS + "ShopReady" not in graph
        assert graph[MISSIONS + "DirectEntry1"]["rectMove"] == [2, 5, 1, 1]
        assert graph[MISSIONS + "MissionReady"]["text"] == ["通关 EV-8"]
        shop = flow.send(hits("MissionRewardHint", "MissionControls", "Claim", "Received"))
        assert run.saved[REWARD]["result"] == "Received"
        assert shop["tasks"][0]["params"]["task_names"] == [SHOP + "FromActivity"]
        graph = check_graph(shop, SHOP, run.nav["shop"])
        assert list(shop["templates"]) == run.nav["shop"] + run.nav["shop_banner"]
        assert graph[SHOP + "Entry1"]["rectMove"] == [4, 5, 1, 1]
        assert graph[SHOP + "ShopReady"]["template"] == run.nav["shop_banner"]
        (purchase_task,) = flow.send(hits("ShopReady", prefix=SHOP))
        assert purchase_task["params"] == {
            "task_names": ["SS@Store@Begin"],
            "params": {"event_shop": {"blacklist": ["家具零件"], "unlimited_item": "龙门币"}},
        }
        (fight,) = flow.send(purchase())
        assert fight == {
            "type": "Fight",
            "params": {
                "stage": "EV-8",
                "stone": 0,
                "medicine": 1,
                "medicine_expire_days": 0,
                "times": 2147483647,
                "series": 0,
                "drops": {},
            },
        }
        assert STORE not in run.saved
        assert run.needed() == {"act1side"}
        missions = flow.send(dose())
    flow.send(hits("MissionAllCompleted", "NoClaim"))
    flow.send(hits("ShopReady", prefix=SHOP))
    with pytest.raises(StopIteration):
        flow.send(purchase("unlimited_reached"))
    assert run.saved[STORE]["reason"] == "unlimited_reached"
    assert run.saved[STORE]["chain_line"] == 4
    assert run.needed() == set()
    assert list(run.flow(False)) == []
    run.policy["sidestory"]["shop_blacklist"] = []
    assert run.needed() == {"act1side"}


@pytest.mark.parametrize("missing", ["shop", "shop_banner"])
def test_missing_store_assets_allow_rewards_only(run, missing):
    run.nav[missing] = []
    flow = run.flow()
    next(flow)
    with pytest.raises(StopIteration):
        flow.send(hits("MissionReady", "NoClaim"))
    assert run.saved[REWARD]["result"] == "NoClaim"
    assert STORE not in run.saved
    assert run.d.state.logs(errors=True)["entries"]


def test_no_mission_entry_does_not_block_verified_shop_or_allow_a_dose(run):
    run.nav["missions"] = []
    flow = run.flow()
    assert next(flow)["tasks"][0]["params"]["task_names"] == [SHOP + "Direct"]
    flow.send(hits("ShopReady", prefix=SHOP))
    with pytest.raises(StopIteration):
        flow.send(purchase())
    assert REWARD not in run.saved
    assert run.saved[STORE]["reason"] == "underfunded"


@pytest.mark.parametrize(
    "bad",
    [
        hits("Received"),
        hits("MissionReady", "Claim", "Received"),
        hits("NoClaim"),
        hits("MissionReady", "MissionControls", "Claim", "NoReceipt"),
        hits("MissionReady", "NoClaim", prefix="Planner@Rewards1@"),
    ],
)
def test_unproven_reward_never_counts(run, bad):
    flow = run.flow()
    next(flow)
    with pytest.raises(RuntimeError):
        flow.send(bad)
    assert not run.saved


def test_raid_and_catalog_gate_only_the_purchase(run):
    run.row.update(raid_required=True, hardStagedId="hard", hard_cleared=False)
    flow = run.flow()
    next(flow)
    with pytest.raises(StopIteration):
        flow.send(hits("MissionCommonTitle", "NoClaim"))
    run.row.update(hard_cleared=True, catalog_complete=False)
    assert list(run.flow()) == []
    run.row.update(catalog_complete=True)
    flow = run.flow(False)
    assert next(flow)["tasks"][0]["params"]["task_names"] == [SHOP + "Direct"]
    with pytest.raises(RuntimeError, match="商店横幅"):
        flow.send(hits("ShopReady", prefix="Planner@Shop1@"))
    assert STORE not in run.saved
    flow = run.flow(False)
    next(flow)
    flow.send(hits("ShopReady", prefix=SHOP))
    with pytest.raises(StopIteration):
        flow.send(purchase())


@pytest.mark.parametrize(
    "bad",
    [
        [event(10002)],
        purchase(count=True),
        purchase(count=-1),
        purchase("unexpected"),
        purchase()[:-1],
        purchase()[:2] + purchase("completed")[2:],
        purchase()[:-1] + [event(20000, subtask="EventShopTask"), event(10002, line=4)],
        purchase()[:2]
        + [event(20003, what="EventShopResult", subtask="EventShopTask", details={})],
    ],
)
def test_uncertain_result_authorizes_neither_completion_nor_refill(run, bad):
    flow = to_shop(run)
    with pytest.raises(RuntimeError):
        flow.send(bad)
    assert STORE not in run.saved
    assert run.d.state.get("alpha", STORE) is None


@pytest.mark.parametrize("case", ["unmet", "infinite", "retry", "other_activity", "combat_closed"])
def test_underfunded_alone_cannot_authorize_dose(run, case):
    if case in ("unmet", "infinite"):
        run.policy["inventory"]["materials"]["T3"] = 21 if case == "unmet" else "+inf"
    if case == "other_activity":
        run.job["progress"]["farm"]["activity_ids"] = ["act2side"]
    if case == "combat_closed":
        run.row["end_ts"] = 200
    flow = to_shop(run, farmed=case != "retry")
    with pytest.raises(StopIteration):
        flow.send(purchase())
    assert run.saved[STORE]["reason"] == "underfunded"


@pytest.mark.parametrize("bad", [dose(count=2), dose(stage="EV-7"), dose()[:1], dose()[1:]])
def test_incomplete_refill_stops_before_another_dose(run, bad):
    flow = to_shop(run)
    flow.send(purchase())
    with pytest.raises(RuntimeError):
        flow.send(bad)
    assert STORE not in run.saved
    assert run.job["progress"]["farm"]["stage"] == "EV-8"
    assert next(run.flow(False))["tasks"][0]["params"]["task_names"] == [MISSIONS + "ToHome"]


def test_confirmed_no_sanity_stops_loop(run):
    flow = to_shop(run)
    flow.send(purchase())
    with pytest.raises(StopIteration):
        flow.send(
            [
                event(
                    20003,
                    what="FightStopped",
                    details={"reason": "insufficient_sanity", "times_finished": 0},
                )
            ]
        )
    assert run.saved[STORE]["reason"] == "underfunded"
    assert run.saved[REWARD]["result"] == "NoClaim"


def test_expiry_after_navigation_prevents_purchase(run):
    flow = run.flow()
    next(flow)
    flow.send(hits("MissionReady", "NoClaim"))
    run.d.clock = lambda: 400
    with pytest.raises(StopIteration):
        flow.send(hits("ShopReady", prefix=SHOP))
    assert STORE not in run.saved


def test_mismatched_banner_blocks_purchase_even_after_navigation(run):
    flow = run.flow()
    next(flow)
    flow.send(hits("MissionReady", "NoClaim"))
    ready = hits("ShopReady", prefix=SHOP)
    ready[0]["payload"]["details"]["result"] = {"template": "other-banner.png"}
    with pytest.raises(RuntimeError, match="商店横幅"):
        flow.send(ready)
    assert STORE not in run.saved


def test_expired_and_unbound_receipts_are_not_reused_for_other_characters(run):
    flow = to_shop(run)
    with pytest.raises(StopIteration):
        flow.send(purchase("completed"))
    assert not run.needed()
    run.job["character_uid"] = "456"
    assert run.needed()
    run.job["character_uid"] = "123"
    run.row["stage_id"] = "other"
    assert run.needed()
    run.row["stage_id"] = "act1_08"
    run.d.clock = lambda: 199
    assert run.needed()
    run.d.clock = lambda: 300
    assert not run.needed()


def test_live_combat_handoff_and_retry_have_different_permissions(run, tmp_path):
    from mfa.combat import fight

    run.policy["fight"] = {"annihilation": False}
    run.job["progress"] = {"clearance": {"status": "succeeded"}}
    run.d.catalog.all_resources_open = lambda now: False
    run.d.catalog.stages = lambda snapshot, now: run.stages
    snapshot = {"inventory": {"1": 20}}
    flow = fight(run.d, run.job, snapshot, tmp_path)
    (natural,) = next(flow)
    assert natural["params"]["stage"] == "EV-8"
    for key in ("medicine", "medicine_expire_days", "stone", "expiring_medicine"):
        assert not natural["params"].get(key)
    flow.send(dose()[1:])
    assert run.saved["farm"]["activity_ids"] == ["act1side"]
    flow.send(hits("MissionReady", "NoClaim"))
    flow.send(hits("ShopReady", prefix=SHOP))
    with pytest.raises(RuntimeError):
        flow.send([event(10002)])
    retry = fight(run.d, run.job, snapshot, tmp_path)
    assert next(retry)["tasks"][0]["params"]["task_names"] == [SHOP + "Direct"]
    retry.send(hits("ShopReady", prefix=SHOP))
    with pytest.raises(StopIteration):
        retry.send(purchase())
