"""Operate the workshop in the same authenticated session as the following shift."""

from PIL import Image

from ..config import write_json
from ..graphs import custom, graph
from ..jobs import extras, native, nodes
from ..planning.observations import inventory
from ..planning.processing import DEER, TABS, batches, workshop_orders
from .causality import read_causality

PREFIX = "Planner@Processing0"


def _step(name, *following, check_lock=False, **options):
    """Core strips prefixes from task but preserves them in full_task."""
    candidates = ("Locked", name) if check_lock else (name,)
    events = yield custom(*(f"{PREFIX}@{n}" for n in candidates), **options)
    observed = []
    matched = []
    for event in events:
        if event["message"] == -1:
            matched.append(event)
            continue
        if (
            event["message"] != 20002
            or event["payload"].get("taskchain") != "Custom"
            or event["payload"].get("subtask") != "ProcessTask"
        ):
            continue
        details = event["payload"].get("details", {})
        task = details.get("full_task") or details.get("task", "")
        if task.startswith(PREFIX + "@"):
            leaf = task.removeprefix(PREFIX + "@")
            if details.get("task") not in (task, leaf):
                raise RuntimeError(f"加工站 {name} 回执节点名称不一致")
            observed.append(leaf)
            matched.append(event)
    if check_lock and observed == ["Locked"]:
        return []
    expected = (name, *following)
    if len(observed) != len(expected) or any(
        actual not in (allowed if isinstance(allowed, tuple) else (allowed,))
        for actual, allowed in zip(observed, expected)
    ):
        raise RuntimeError(f"加工站 {name} 回执不完整或顺序异常，收到 {observed}")
    return matched


def _station(root, index, operator):
    filename = root / f"workshop-{index}.json"
    room = {"operators": [operator], "autofill": False, "sort": False}
    write_json(filename, {"plans": [{"name": operator, "rooms": {"processing": [room]}}]})
    events = yield native(
        "Infrast", {"mode": 10000, "facility": ["Processing"], "filename": str(filename)}
    )
    events = [
        e for e in events if e["message"] == 20003 and e["payload"].get("taskchain") == "Infrast"
    ]
    if extras(events, "CustomInfrastRoomKeptUnchanged") or extras(
        events, "CustomInfrastRoomGroupsMatchFailed"
    ):
        return False
    # Core may click Confirm even after operator selection ran out of retries.
    # A repeated or out-of-order selection cannot prove who is stationed.
    expected = ["CustomInfrastRoomOperators", "InfrastConfirmButton"]
    observed = [e["payload"]["what"] for e in events if e["payload"].get("what") in expected]
    confirms = extras(events, "InfrastConfirmButton")
    requested = extras(events, "CustomInfrastRoomOperators")
    if (
        observed != expected
        or requested[0].get("names") != [operator]
        or any(
            r.get("facility") != "Processing" or r.get("index") != 0 for r in confirms + requested
        )
    ):
        raise RuntimeError(f"未确认加工站干员「{operator}」进驻")
    return True


def _recipe(core, root, row, index):
    key = row["item_id"]
    path = root / f"custom-maa-planner-processing-material-{key}.png"
    # Same icon scale as MaterialSynthesisImageAnalyzer.
    with Image.open(core / "resource/template/items" / f"{key}.png", formats=["PNG"]) as image:
        size = tuple(round(x * 1.2) for x in image.size)
        image.convert("RGB").resize(size, Image.Resampling.BILINEAR).save(path)
    template = f"custom-maa-planner/{path.name}"
    prefix = "Pad" if row["kind"] == "padding" else ""
    names = {
        part: f"{prefix}{part}{index}"
        for part in ("Material", "MaterialName", "Recipe", "FindRecipe")
    }
    tasks = graph("processing-recipe", PREFIX, {"name": row["name"], "template": template}, names)
    return names, {"graph": tasks, "templates": {template: path}}


def _select(row, names, overlay):
    tab = TABS[row["tab"]]
    if tab == "EliteMaterials":
        yield from _step("RecipeList", tab, **overlay)
    else:
        yield from _step("OpenRecipeList", **overlay)
        yield from _step(tab)
    for attempt in range(21):
        events = yield from _step(names["FindRecipe"], (names["Recipe"], "Scroll"))
        if nodes(events, names["Recipe"]):
            return
        if attempt == 0:
            for _ in range(10):
                yield from _step("Top")
    raise RuntimeError(f"加工站找不到配方「{row['name']}」")


def _quantity():
    events = yield from _step("Quantity")
    value = nodes(events, "Quantity")[0]["payload"]["details"].get("result", {}).get("text")
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 2:
        raise RuntimeError("加工数量识别不明")
    return int(value)


def _adjust(limit):
    """Return None to retire the operator, 0 to skip this recipe."""
    count = yield from _quantity()
    while True:
        events = yield from _step("Probe", ("LowMood", "NoOperator", "Unavailable", "Workshop"))
        if nodes(events, "NoOperator"):
            return None
        if nodes(events, "LowMood"):
            if count <= 1:
                return None
            limit = min(limit, count - 1)
        if not count or nodes(events, "Unavailable"):
            return 0
        if count == limit:
            return count
        delta = 1 if count < limit else -1
        yield from _step("Increase" if delta > 0 else "Decrease")
        new = yield from _quantity()
        if delta == 1 and new == count:
            limit = count  # The game caps this batch below the inventory estimate.
        elif new != count + delta:
            raise RuntimeError("加工数量变化与操作不符")
        count = new


def _causality():
    for _ in range(3):
        events = yield from _step("Workshop", capture=True)
        images = [e["png"] for e in events if e["message"] == -1]
        if len(images) == 1 and (points := read_causality(images[0])) is not None:
            return points
    raise RuntimeError("未能确认九色鹿因果值，停止加工")


def processing(d, job, snapshot, root):
    """Refresh choices after each confirmed output, without changing the shared snapshot."""
    config = job["policy"].get("infrast", {}).get("processing", {})
    if not config.get("strategy") and not config.get("nine_colored_deer", {}).get(
        "padding_materials"
    ):
        return
    orders = workshop_orders(job["policy"], snapshot, d.catalog.recipes())
    stock = inventory(snapshot)
    blocked = set()
    loaded = {}
    navigation = graph("processing", PREFIX)

    def pick(operator, points):
        return next(batches({operator: orders[operator]}, stock, points, blocked), None)

    for index, operator in enumerate(orders):
        # Check both possible deer paths without spending anything or moving a worker.
        if not pick(operator, 0) and not (operator == DEER and pick(operator, 36)):
            continue
        if not (yield from _station(root, index, operator)):
            continue
        yield from _step("EnterBase", graph=navigation)
        navigation = None
        yield from _step("Open", ("Facility", "FacilityMini"), "RoomWorkbench")
        yield from _step("Workshop")
        current = None
        used_guarantee = False
        while True:
            points = (yield from _causality()) if operator == DEER else None
            row = pick(operator, points)
            if not row:
                break
            if used_guarantee and row["kind"] == "crit":
                raise RuntimeError("九色鹿保底后因果值未刷新，停止加工")
            key = row["item_id"]
            overlay = {}
            if key not in loaded:
                loaded[key], overlay = _recipe(d.core, root, row, len(loaded))
            names = loaded[key]
            if current != key:
                yield from _select(row, names, overlay)
                current = key
            verified = yield from _step(names["Material"], names["MaterialName"], check_lock=True)
            quantity = (yield from _adjust(row["count"])) if verified else 0
            if quantity is None:
                break
            if not quantity:
                blocked.add(key)
                continue
            if (yield from _quantity()) != quantity:
                raise RuntimeError("加工前复核数量不一致")
            events = yield from _step("Start", "Obtain", "Workshop")
            receipt = nodes(events, "Obtain")[0]
            if (
                not receipt.get("log")
                or type(receipt.get("line")) is not int
                or receipt["line"] < 1
            ):
                raise RuntimeError("加工领取回执缺少日志位置")
            used_guarantee |= row["kind"] == "crit"
            for item, unit in row["costs"].items():
                stock[item] -= quantity * unit
            output = row["output"] * quantity
            stock[key] = stock.get(key, 0) + output
            d.state.log(
                f"「{operator}」制作了 {output} 个「{row['name']}」"
                f"（{receipt['log']} 第 {receipt['line']} 行）",
                job["account"],
                "processing",
            )
