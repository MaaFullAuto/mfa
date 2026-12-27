"""Compare the frozen roster to one fresh report and build a staff-only retry."""

from collections import defaultdict
from copy import deepcopy
from itertools import permutations

from .observations import names_by_id, player, roster

# Core facility -> (native schedule key, Skland building field)
FACILITY_KEYS = {
    "Mfg": ("manufacture", "manufactures"),
    "Trade": ("trading", "tradings"),
    "Power": ("power", "powers"),
    "Control": ("control", "control"),
    "Office": ("hire", "hire"),
    "Reception": ("meeting", "meeting"),
    "Dorm": ("dormitory", "dormitories"),
    "Recycle": ("recycle", "recycle"),
    "Processing": ("processing", "processing"),
    "Training": ("training", "training"),
}


def _groups(plan):
    groups = plan.get("groups", [])
    if isinstance(groups, dict):
        return {key: set(value) for key, value in groups.items()}
    return {g["name"]: set(g["operators"]) for g in groups}


def _targets(decision):
    params = decision["params"]
    plan = decision["document"]["plans"][params["plan_index"]]
    groups = _groups(plan)
    rooms = {}
    for facility in params["facility"]:
        if facility not in FACILITY_KEYS:
            continue
        key = FACILITY_KEYS[facility][0]
        for index, room in enumerate(plan["rooms"].get(key, [])):
            if room.get("skip") or not room.get("operators"):
                continue
            refs = room["operators"]
            if room.get("use_operator_groups") and any(not groups.get(g) for g in refs):
                raise ValueError("排班引用了无效的干员组")
            rooms[facility, index] = room
    return plan, groups, rooms


def needs_audit(decision):
    return bool(decision.get("document") and _targets(decision)[2])


def _name(member, names):
    if isinstance(member, str):
        return member
    return member.get("name") or names[member["charId"]]


def _match_rooms(expected, observed, groups):
    """Match unordered Skland rooms one to one, without assigning operators."""
    if len(observed) < len(expected) or len(observed) > 5:
        raise ValueError("设施房间观测不完整")

    def score(teams):
        misses = []
        for room, team in zip(expected.values(), teams):
            refs = room["operators"]
            choices = [groups[g] for g in refs] if room.get("use_operator_groups") else [set(refs)]
            misses.append(min(len(required - team) for required in choices))
        return sum(bool(m) for m in misses), sum(misses)

    teams = min(permutations(observed, len(expected)), key=score)
    return dict(zip(expected, teams))


def _observed(snapshot, rooms, groups, names):
    building = player(snapshot).get("building", {})
    actual, unordered = {}, set()
    for facility in dict.fromkeys(f for f, _ in rooms):
        native, field = FACILITY_KEYS[facility]
        fixed = "rooms" in snapshot
        if fixed:
            observed = snapshot["rooms"][native]
        else:
            observed = building[field]
            if isinstance(observed, dict):
                if facility == "Training" and "trainer" in observed:
                    trainer = observed["trainer"]
                    observed = {"chars": [trainer] if trainer else []}
                observed = [observed]
        teams = []
        for room in observed:
            members = room if isinstance(room, list) else room["chars"]
            if not isinstance(members, list):
                raise TypeError("房间人员名单无效")
            teams.append({_name(m, names) for m in members})
        targets = {k: r for k, r in rooms.items() if k[0] == facility}
        if fixed or len(teams) == 1:
            actual.update({key: teams[key[1]] for key in targets})
        else:
            unordered.add(facility)
            actual.update(_match_rooms(targets, teams, groups))
    return actual, unordered


def _label(key):
    return f"{key[0]} #{key[1] + 1}"


def _compare(decision, snapshot):
    plan, groups, rooms = _targets(decision)
    names = names_by_id(snapshot)
    actual, unordered = _observed(snapshot, rooms, groups, names)
    if "owned" in snapshot:
        owned = set(snapshot["owned"])
    else:
        try:
            owned = set(roster(snapshot)) or None
        except (ValueError, TypeError):
            owned = None  # Missing ownership evidence cannot prove lack of ownership.
    trainee = player(snapshot).get("building", {}).get("training", {}).get("trainee")
    training = snapshot.get("trainee")
    if trainee and trainee.get("targetSkill", -1) >= 0:
        training = _name(trainee, names)

    fixed = defaultdict(list)
    seated = set()
    matched = set()
    for key, room in rooms.items():
        if room.get("use_operator_groups"):
            for group in room["operators"]:
                if groups[group] <= actual[key]:
                    matched.add(key)
                    seated.update(groups[group])
                    break
        else:
            for name in room["operators"]:
                fixed[name].append(key)
                if name in actual[key]:
                    seated.add(name)

    gaps, messages, repair_keys, adjusted = [], [], set(), {}
    for key, room in rooms.items():
        label = _label(key)
        refs = room["operators"]
        staff = {
            k: deepcopy(room[k])
            for k in ("operators", "sort", "candidates", "autofill", "use_operator_groups")
            if k in room
        }
        if room.get("use_operator_groups"):
            if key not in matched:
                gaps.append([label, None])
                choices = [
                    g
                    for g in refs
                    if training not in groups[g]
                    and not (groups[g] & (seated - actual[key]))
                    and (owned is None or groups[g] <= owned)
                ]
                messages.append(label + " 未匹配完整组" + ("，无可用整组" if not choices else ""))
                staff["operators"] = choices
                if choices:
                    repair_keys.add(key)
        else:
            for name in refs:
                if name in actual[key]:
                    continue
                gaps.append([label, name])
                if owned is not None and name not in owned:
                    reason = "未持有，请核对干员名"
                elif len(fixed[name]) > 1:
                    reason = "排班冲突 " + "、".join(map(_label, fixed[name]))
                elif name == training:
                    reason = "训练占用"
                else:
                    reason = "可补班"
                    repair_keys.add(key)
                messages.append(f"{label} 缺少 {name}（{reason}）")
                if reason != "可补班":
                    staff["operators"].remove(name)
        if staff["operators"]:
            adjusted[key] = staff

    if not repair_keys:
        return gaps, messages, None
    facilities = [f for f in decision["params"]["facility"] if any(k[0] == f for k in repair_keys)]
    subset = {}
    group_ids = set()
    for (facility, index), staff in adjusted.items():
        if (
            facility not in facilities
            or (facility, index) not in repair_keys
            and facility not in unordered
        ):
            continue
        target = subset.setdefault(FACILITY_KEYS[facility][0], [])
        target.extend({"skip": True} for _ in range(index - len(target)))
        target.append(staff)
        if staff.get("use_operator_groups"):
            group_ids.update(staff["operators"])
    repair_plan = {"rooms": subset}
    if group_ids:
        source = plan["groups"]
        if isinstance(source, dict):
            selected = {k: v for k, v in source.items() if k in group_ids}
        else:
            selected = [g for g in source if g["name"] in group_ids]
        repair_plan["groups"] = deepcopy(selected)
    repair = {
        "mode": "repair",
        "document": {"plans": [repair_plan]},
        "params": {
            "mode": 10000,
            "facility": facilities,
            "plan_index": 0,
            "replenish": False,
            "continue_training": False,
        },
    }
    return gaps, messages, repair


def audit_infrast(
    decision, snapshot, *, finished_at, now, confirmed_at=None, previous=None, attempts=0, uid=None
):
    """All times are epoch seconds. Persist the result only for this attempt.

    Pass the *original* decision even after a repair. A reliable confirmation
    allows an early pass. Only a post-completion observation can authorize work.
    """
    result = {"status": "wait", "differences": [], "repair": None, "finished_at": finished_at}
    if not needs_audit(decision):
        return result | {"status": "passed"}
    if now - finished_at >= 3600:
        return result | {"status": "timeout", "differences": ["基建复核超时，无法确认缺员"]}
    bound = confirmed_at if confirmed_at and confirmed_at <= finished_at else finished_at
    if previous and previous.get("finished_at") == finished_at:
        result.update(previous)
    result["next_at"] = min(finished_at + 3600, now + (60 if now - finished_at < 600 else 300))
    status = player(snapshot).get("status", {})
    observed = status.get("storeTs", snapshot.get("store_ts"))
    role = snapshot.get("uid", status.get("uid"))
    if (
        uid is not None
        and str(role) != str(uid)
        or type(observed) is not int
        or not bound < observed <= now
        or observed < result.get("store_ts", 0)
    ):
        return result
    try:
        gaps, messages, repair = _compare(decision, snapshot)
    except (KeyError, IndexError, TypeError, ValueError):
        return result | {"reason": "本次森空岛基建名单不完整，等待刷新"}
    old = result.get("gaps")
    last_ts = result.get("store_ts", 0)
    if old != gaps:
        result["since"] = now
    result.pop("reason", None)
    result.update(store_ts=observed, differences=messages, gaps=gaps)
    if not gaps:
        return result | {"status": "passed"}
    if (
        observed <= finished_at
        or gaps != old
        or (observed == last_ts and now - result["since"] < 60)
    ):
        return result
    if not repair or attempts >= 3:
        return result | {"status": "blocked"}
    return result | {"status": "repair", "repair": repair}
