"""Only a confirmed result retires a business. Direct Fight has an extra dispatch barrier."""

from copy import deepcopy
from uuid import uuid4

from .tree import end

RETRY_DELAYS = (300, 600, 900)


def merge(base, overrides, path=()):
    result = deepcopy(base)
    for name, value in overrides.items():
        key = (*path, name)
        if key == ("infrast", "file"):
            result.pop("plans", None)
        if key == ("infrast", "plans") and value:
            result.pop("file", None)
        replace = key in {
            ("inventory", "chips"),
            ("fight", "direct"),
            ("infrast", "plans"),
            ("infrast", "processing", "strategy"),
        } or (len(key) == 3 and key[0] == "core")
        if not replace and isinstance(value, dict) and isinstance(result.get(name), dict):
            result[name] = merge(result[name], value, key)
        else:
            result[name] = deepcopy(value)
    return result


def prepare(run, atom, now, defaults, profile):
    if "policy" not in atom:
        atom["policy"] = merge(merge(defaults, profile.get("policy", {})), atom.pop("overrides"))
        # Materialize the optional workshop business exactly once, alongside the frozen policy.
        remaining = atom["remaining"]
        if run["trigger"] != "audit_repair" and "infrast" in remaining:
            processing = atom["policy"].get("infrast", {}).get("processing", {})
            if "processing" in remaining:
                if remaining.index("processing") > remaining.index("infrast"):
                    remaining.remove("processing")
                    remaining.insert(remaining.index("infrast"), "processing")
            elif processing.get("strategy") or processing.get("nine_colored_deer", {}).get(
                "padding_materials"
            ):
                remaining.insert(remaining.index("infrast"), "processing")
            atom["tasks"] = remaining.copy()
    attempt_id = uuid4().hex
    atom.update(attempt_id=attempt_id, status="running", reason=None, stop=None)
    atom["attempts"].append(
        {"id": attempt_id, "status": "running", "started_at": now, "business_results": []}
    )
    return {
        "attempt_id": attempt_id,
        "occurrence_id": atom["occurrence_id"],
        "run_id": run["run_id"],
        "account": atom["account"],
        "device": atom["device"],
        "character_uid": atom["uid"],
        "tasks": atom["remaining"].copy(),
        "policy": deepcopy(atom["policy"]),
        "trigger": run["trigger"],
        "due_at": run["original_at"],
        "scheduled_at": run["scheduled_at"],
        "progress": deepcopy(atom["progress"]),
        "sss_combat": atom.get("sss_combat", False),
    }


def start(atom, task):
    if atom["stop"]:
        raise InterruptedError("任务已请求停止")
    if task not in atom["remaining"] or atom.get("current"):
        raise ValueError("业务已下发或不在待执行列表中")
    atom["current"] = task


def complete(atom, task, status="succeeded", reason=""):
    if task not in atom["remaining"] or (atom.get("current") and atom["current"] != task):
        raise ValueError("业务不在本次执行中")
    atom["remaining"].remove(task)
    atom.pop("current", None)
    result = {"kind": task, "status": status}
    if reason:
        result["reason"] = reason
    atom["business_results"].append(result)
    atom["attempts"][-1]["business_results"].append(result)


def finish(atom, outcome, now, reason, alert):
    if outcome not in (
        "succeeded",
        "failed",
        "retry",
        "snapshot_unavailable",
        "cancelled",
        "interrupted",
    ):
        raise ValueError("未知的执行结果")
    attempt = atom["attempts"][-1]
    stop = atom.pop("stop")
    atom.pop("attempt_id")
    if outcome == "succeeded" and atom["remaining"]:
        # A clean worker exit is not a receipt for any missing business.
        outcome, reason = "failed", "执行结束，仍有业务缺少完成回执"
    if atom.get("current") == "fight" and atom["policy"].get("fight", {}).get("direct") is not None:
        complete(atom, "fight", "failed")
        alert(
            "direct_fight_uncertain", "指定作战已放行，未确认完成。请核对结果，本次不再自动下发。"
        )
    elif atom.get("current") == "processing" and "infrast" in atom["remaining"]:
        message = "加工已放行，未确认完成。请核对材料，本次换班不再自动加工。"
        complete(atom, "processing", "failed", message)
        alert("processing_uncertain", message)
    atom.pop("current", None)
    if outcome == "succeeded":
        failure = next((r for r in attempt["business_results"] if r["status"] == "failed"), None)
        if failure:
            outcome, reason = "failed", failure.get("reason") or "部分业务失败"
    attempt.update(status=outcome, finished_at=now, reason=reason)
    if stop == "cancel" or outcome == "cancelled":
        end(atom, "cancelled", now, reason)
    elif not atom["remaining"]:
        statuses = {item["status"] for item in atom["business_results"]}
        if outcome == "failed" or "failed" in statuses:
            end(atom, "failed", now, reason or "部分业务未确认完成")
        else:
            end(atom, "skipped" if statuses == {"skipped"} else "succeeded", now, reason)
    elif outcome == "interrupted" or stop == "yield":
        atom.update(status="pending", due_at=now, reason=reason)
    elif outcome in ("retry", "snapshot_unavailable"):
        if outcome == "snapshot_unavailable":
            alert(outcome, reason or "暂时无法取得森空岛快照")
        retries = atom["retry_number"]
        if retries < len(RETRY_DELAYS):
            atom.update(
                status="retry_waiting",
                due_at=now + RETRY_DELAYS[retries],
                retry_number=retries + 1,
                reason=reason or "等待重试",
            )
        else:
            end(atom, "failed", now, reason or "自动重试次数已用尽")
            alert("retry_exhausted", reason or "自动重试次数已用尽")
    else:
        end(atom, "failed", now, reason)
        alert("execution_failed", reason or "执行失败")
