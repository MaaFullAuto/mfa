"""Automatic fight runs one authenticated session, resuming at unfinished phases."""

from ..jobs import native
from ..planning import inventory, plan_fight, plan_shop
from ..planning.fight import UNLIMITED, active
from .annihilation import annihilate
from .clearance import clear, restore
from .receipts import add_drops, callbacks, checkpoint, insufficient_sanity, proof, settlement

__all__ = ["fight", "insufficient_sanity"]


def _select(d, job, snapshot, stages, needed):
    now = d.clock()
    snapshot["all_resources_open"] = d.catalog.all_resources_open(now)
    policy = job["policy"]
    config = policy.get("fight", {})
    if "fallback_stages" in config:
        blocked = {r["stage"].upper() for r in stages if not r["unlocked"] or not active(r, now)}
        fallback = [code for code in config["fallback_stages"] if code.upper() not in blocked]
        policy = policy | {"fight": config | {"fallback_stages": fallback}}
    tasks = plan_fight(policy, snapshot, stages, now=now, shop_needed=needed)
    params = tasks[-1]
    rows = [row for row in stages if row["stage"].upper() == params["stage"].upper()]
    event = None
    if rows:
        available = [r for r in rows if r["unlocked"] and active(r, now)]
        if len(available) != 1:
            raise RuntimeError(f"{params['stage']} 未能确认唯一可刷的活动关卡")
        event = available[0]["activity_id"]
        if (
            event in needed
            and available[0].get("recovery")
            and (job["progress"]["clearance"]["status"] != "failed")
        ):
            activity = [r for r in stages if r["activity_id"] == event]
            if plan_shop(job["policy"], snapshot, activity, now=now)["materials_complete"]:
                # Extra potions for tokens are a separate, one-at-a-time shop decision.
                params.update(medicine=0, medicine_expire_days=0, stone=0)
                params.pop("expiring_medicine", None)
    return tasks, event


def _farm(d, job, snapshot, root, stages):
    from ..shop import shop_needed

    core = job["policy"].get("core", {}).get("Fight", {})
    rotate = "drops" not in core and core.get("times", UNLIMITED) == UNLIMITED
    rounds = []
    needed = shop_needed(d, job, stages)
    while True:
        tasks, event = _select(d, job, snapshot, stages, needed)
        if len(tasks) == 2 and "annihilation" not in job["progress"]:
            yield from annihilate(d, job, snapshot, root, tasks[0])
            continue
        params = tasks[-1]
        code = params["stage"]
        d.state.log(f"刷理智选关 {code}", job["account"], "fight")
        events = yield native("Fight", params)
        if insufficient_sanity(events):
            receipt = proof(callbacks(events, "FightStopped")[0])
            totals, status = {}, "skipped"
        else:
            receipt, totals = settlement(events, code)
            status = "succeeded"
            add_drops(snapshot, totals)
        rounds.append(receipt | {"stage": code, "activity_id": event, "status": status})
        goals = params.get("drops", {})
        if not rotate or not goals or not all(totals.get(k, 0) >= v for k, v in goals.items()):
            break
    activities = sorted({r["activity_id"] for r in rounds if r["activity_id"]})
    checkpoint(
        d,
        job,
        "farm",
        {
            "stage": code,
            "activity_ids": activities,
            "rounds": rounds,
            "status": "succeeded" if len(rounds) > 1 else status,
        },
    )


def fight(d, job, snapshot, root):
    from ..shop import settle

    if "direct" in job["policy"].get("fight", {}) or "stage" in job["policy"].get("core", {}).get(
        "Fight", {}
    ):
        raise ValueError("自动作战不能同时指定关卡，请改用 fight.direct")
    current = snapshot | {"inventory": inventory(snapshot)}
    stages = [dict(r) for r in d.catalog.stages(snapshot, d.clock())]
    restore(d, job, current, stages)
    farmed = "farm" not in job["progress"]
    if farmed:
        if "clearance" not in job["progress"]:
            yield from clear(d, job, current, root, stages)
        yield from _farm(d, job, current, root, stages)
    yield from settle(d, job, current, root, stages, farmed=farmed)
