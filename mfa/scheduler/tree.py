"""Compile schedule references and evaluate seq/queue without touching the database."""

from copy import deepcopy

TERMINAL = {"succeeded", "failed", "cancelled", "skipped"}
WAITING = {"pending", "retry_waiting"}
TASKS = {
    "infrast",
    "processing",
    "sss",
    "fight",
    "recruit",
    "rewards",
    "credit",
    "roguelike",
    "stronghold_protocol",
}
FIELDS = {
    "seq": {"items"},
    "queue": {"items"},
    "atom": {"tasks", "account", "policy"},
    "ref": {"schedule"},
}


def validate_policy(policy):
    if not isinstance(policy, dict) or any(
        not isinstance(policy.get(k, {}), dict) for k in ("fight", "sss")
    ):
        raise ValueError("业务策略必须为对象")
    if {"file", "tool_men"} & policy.get("sss", {}).keys():
        raise ValueError("不再支持 sss.file 或 sss.tool_men")
    fight = policy.get("fight", {})
    if "direct" in fight:
        direct = fight["direct"]
        if (
            not isinstance(direct, dict)
            or not isinstance(direct.get("stage"), str)
            or not direct["stage"].strip()
        ):
            raise ValueError("fight.direct 需要指定关卡")
        if "times" in direct and (type(direct["times"]) is not int or direct["times"] <= 0):
            raise ValueError("fight.direct.times 必须为正整数")


def atoms(node):
    if node["kind"] == "atom":
        yield node
    else:
        for child in node["items"]:
            yield from atoms(child)


def binding(profile, account):
    return (profile.get("device", account), profile.get("character_uid"), profile.get("instance"))


def expand(node, profiles, schedules, *, temporary=False, force=None, inherited=False, path=()):
    if not isinstance(node, dict) or not node or not isinstance(node.get("kind"), str):
        raise ValueError("日程节点必须是对象")
    kind = node.get("kind")
    fields = FIELDS.get(kind, set()) | {"kind", "interruptible"}
    if not temporary and isinstance(node.get("id"), str) and schedules.get(node["id"]) is node:
        fields |= {"id", "enabled", "times"}
    if extra := node.keys() - fields:
        raise ValueError(f"日程节点存在未知字段 {sorted(extra)}")
    if "policy" in node and (not temporary or kind != "atom"):
        raise ValueError("仅临时任务的 atom 支持 policy")
    interruptible = node.get("interruptible", inherited) if force is None else force
    if type(interruptible) is not bool:
        raise ValueError("interruptible 必须为布尔值")
    if kind == "ref":
        target = node.get("schedule")
        if not isinstance(target, str) or target not in schedules or target in path:
            raise ValueError(f"无效的日程引用或存在循环 {target}")
        return expand(schedules[target], profiles, schedules, force=force, path=(*path, target))
    if kind in ("queue", "seq"):
        items = node.get("items")
        if not isinstance(items, list) or not items:
            raise ValueError("queue / seq 需要非空 items")
        return {
            "kind": kind,
            "interruptible": interruptible,
            "items": [
                expand(
                    child,
                    profiles,
                    schedules,
                    temporary=temporary,
                    force=force,
                    inherited=interruptible,
                    path=path,
                )
                for child in items
            ],
        }
    if kind != "atom":
        raise ValueError("未知日程节点")
    account, tasks = node.get("account"), node.get("tasks")
    if not isinstance(account, str) or account not in profiles:
        raise ValueError(f"账号不存在 {account}")
    if (
        not isinstance(tasks, list)
        or not tasks
        or not all(isinstance(t, str) and t for t in tasks)
        or len(tasks) != len(set(tasks))
    ):
        raise ValueError("需要非空且不重复的业务列表")
    if unknown := set(tasks) - TASKS:
        raise ValueError(f"未知业务 {sorted(unknown)}")
    overrides = node.get("policy", {})
    validate_policy(overrides)
    device, uid, instance = binding(profiles[account], account)
    return {
        "kind": kind,
        "account": account,
        "tasks": tasks.copy(),
        "interruptible": interruptible,
        "device": device,
        "uid": uid,
        "instance": instance,
        "overrides": deepcopy(overrides),
    }


def ready(node, now):
    """Yield eligible leaves. A waiting seq branch remains a barrier even when it yields nothing."""
    if node["kind"] == "atom":
        if node["status"] in WAITING and node["due_at"] <= now:
            yield node
        return
    for child in node["items"]:
        if any(a["status"] not in TERMINAL for a in atoms(child)):
            yield from ready(child, now)
            if node["kind"] == "seq":
                break


def defer(node, atom):
    """A retry moves its branch behind its peers at every enclosing queue, never in seq."""
    if node["kind"] == "atom":
        return node is atom
    items = node["items"]
    for index, child in enumerate(items):
        if defer(child, atom):
            if node["kind"] == "queue":
                items.append(items.pop(index))
            return True
    return False


def priority(run, atom):
    """Compare across runs only. Within one run the player's tree order wins."""
    if run["trigger"] == "audit_repair":
        return (0,)
    if run["preempt"] is True:
        return (1, -run["scheduled_at"])
    if run["preempt"] is not False and not atom["interruptible"]:
        return (2, "infrast" not in atom["remaining"], run["scheduled_at"])
    if run["trigger"] == "scheduled":
        return (3, -run["scheduled_at"])
    return (4, run["scheduled_at"])


def end(atom, status, now, reason=None):
    atom.update(status=status, finished_at=now, reason=reason)
    # Keep result evidence, but release frozen inputs as soon as the leaf no longer resumes.
    for key in ("overrides", "policy", "progress", "uid", "instance"):
        atom.pop(key, None)


def expire(atom, obsolete, now):
    """Only the expired business is retired. Unrelated daily work survives the new cycle."""
    remaining = atom["remaining"]
    expired = obsolete.intersection(remaining)
    if not expired:
        return
    if atom["status"] == "running":
        # Do not mutate a live worker's tasks. Stop continuous play at the next cycle,
        # then filter unfinished work once the device has actually been released.
        if expired.intersection(("roguelike", "stronghold_protocol")) and not atom["stop"]:
            atom["stop"] = "cancel" if len(expired) == len(remaining) else "yield"
        return
    for task in remaining.copy():
        if task in expired:
            remaining.remove(task)
            atom["business_results"].append({"kind": task, "status": "skipped"})
    if not remaining:
        failed = any(r["status"] == "failed" for r in atom["business_results"])
        end(atom, "failed" if failed else "skipped", now, "已有更新的班次")


def cancel(atom, now):
    if atom["status"] in WAITING:
        end(atom, "cancelled", now)
    elif atom["status"] == "running":
        atom["stop"] = "cancel"


def settle(run, now):
    statuses = {a["status"] for a in atoms(run["root"])}
    if statuses <= TERMINAL:
        run["status"] = next(
            s for s in ("failed", "cancelled", "succeeded", "skipped") if s in statuses
        )
        run["finished_at"] = now


def view(run):
    result = deepcopy(run)
    for atom in atoms(result["root"]):
        for key in ("overrides", "policy", "uid", "instance", "progress", "attempts"):
            atom.pop(key, None)
    return result


def detail(run, atom):
    return {
        "occurrence_id": atom["occurrence_id"],
        "run_id": run["run_id"],
        "schedule_id": run["schedule_id"],
        "profile": atom["account"],
        "tasks": atom["tasks"],
        "status": atom["status"],
        "phase": atom["status"],
        "reason": atom.get("reason"),
        "retry_number": atom["retry_number"],
        "due_at": atom["due_at"],
        "scheduled_at": run["scheduled_at"],
        "finished_at": atom.get("finished_at"),
        "attempt_id": atom.get("attempt_id"),
        "attempts": atom["attempts"],
        "remaining": atom["remaining"],
        "business_results": atom["business_results"],
    }
