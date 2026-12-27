"""Workshop planning and callback replay, without loading Core or contacting a device."""

import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from mfa.planning import plan_processing
from mfa.workshop import PREFIX, processing
from mfa.workshop.causality import read_causality


def catalog():
    items = {
        key: {"name": name, "itemType": "MATERIAL", "rarity": f"TIER_{tier}"}
        for key, name, tier in (
            ("3301", "技巧概要·卷1", 2),
            ("3302", "技巧概要·卷2", 3),
            ("3303", "技巧概要·卷3", 4),
            ("3112", "碳", 2),
            ("3113", "碳素", 3),
            ("3131", "基础加固建材", 2),
            ("30011", "源岩", 1),
            ("30012", "固源岩", 2),
            ("30013", "固源岩组", 3),
            ("30014", "提纯源岩", 4),
            ("30023", "糖组", 3),
            ("30024", "糖聚块", 4),
            ("30043", "异铁组", 3),
            ("30044", "异铁块", 4),
            ("30054", "酮阵列", 4),
            ("30083", "轻锰矿", 3),
            ("30115", "聚合剂", 5),
        )
    }
    formulas = {}
    for n, (key, tab, ingredients, gold, mood) in enumerate(
        (
            ("3302", "SKILL", {"3301": 3}, 0, 1),
            ("3303", "SKILL", {"3302": 3}, 0, 2),
            ("3131", "BUILDING", {"3112": 2}, 800, 1),
            ("3113", "BUILDING", {"3112": 3}, 0, 2),
            ("30012", "EVOLVE", {"30011": 3}, 100, 1),
            ("30013", "EVOLVE", {"30012": 5}, 200, 2),
            ("30014", "EVOLVE", {"30013": 4}, 300, 4),
            ("30024", "EVOLVE", {"30023": 2, "30043": 1, "30083": 1}, 300, 4),
            ("30115", "EVOLVE", {"30014": 1, "30044": 1, "30054": 1}, 400, 8),
        )
    ):
        formulas[key] = {
            "itemId": key,
            "formulaId": str(n),
            "sortId": n,
            "formulaType": "F_" + tab,
            "count": 1,
            "apCost": 360000 * mood,
            "costs": [{"id": k, "count": n} for k, n in ingredients.items()],
            "goldCost": gold,
        }
    return {"item_table": {"items": items}, "building_data": {"workshopFormulas": formulas}}


def policy(*tokens, **strategy):
    return {
        "infrast": {
            "processing": {
                "strategy": strategy,
                "nine_colored_deer": {"padding_materials": list(tokens)},
            }
        },
        "inventory": {
            "carbons": [50, 50, 50],
            "skill_summaries": [50, 50, 100],
            "materials": {"T1": 50, "固源岩": "+inf", "T3": "+inf", "T4": 2, "T5": 1, "糖聚块": 0},
        },
    }


def snapshot(stock, **operators):
    return {"inventory": stock, "operators": {n: {"elite": e} for n, e in operators.items()}}


def test_padding_uses_only_eligible_surplus_and_preserves_guarantee():
    stock = {"3301": 72, "3302": 106, "3112": 56, "30011": 150, "30012": 999, "4001": 9999}
    policy1 = policy("技巧概要·卷1", "技巧概要·卷2", "碳", "T1", "T2")

    def pad(points):
        snap = snapshot(stock, 九色鹿=0) | {"deer_causality": points}
        return [(x["item_id"], x["count"]) for x in plan_processing(policy1, snap, catalog())]

    assert pad(35) == [("3303", 2)]  # T4 skill book, 50 configured + 50 buffer
    stock["3302"] = 102
    assert pad(30) == [("3113", 2)]  # free carbon conversion even with affordable paid alternative
    stock["3112"] = 52
    assert pad(0) == [("30012", 24)]
    assert pad(35) == [("30012", 4)]
    stock["4001"] = 399
    assert pad(35) == [("30012", 3)]
    stock["30011"] = 52
    assert pad(20) == []  # +inf raw material remains protected and T2 never includes skill books
    stock["3301"] = 100
    assert pad(36) == []


def test_guarantee_chooses_lowest_stock_affordable_nonzero_target():
    stock = {"30013": 20, "30014": 15, "30024": 10, "30023": 2, "30043": 1, "30083": 1, "4001": 300}
    snap = snapshot(stock, 九色鹿=1) | {"deer_causality": 39}
    config = policy("T1")
    assert plan_processing(config, snap, catalog())[0]["item_id"] == "30014"
    config["inventory"]["materials"]["糖聚块"] = 1
    (row,) = plan_processing(config, snap, catalog())
    assert (row["kind"], row["item_id"], row["count"]) == ("crit", "30024", 1)
    stock["4001"] = 299
    assert not plan_processing(config, snap, catalog())


def test_regular_scope_priority_and_lmd_do_not_credit_unconfirmed_products():
    snap = snapshot(
        {"30013": 8, "30011": 9, "30044": 1, "30054": 1, "4001": 800}, 年=0, 蚀清=1, 镜匠=2
    )
    config = policy(**{"蚀清:精二": ["T4"], "镜匠:精二": ["T4"], "年": ["T2", "T5"]})
    rows = plan_processing(config, snap, catalog())
    assert [(x["operator"], x["item_id"], x["count"]) for x in rows] == [
        ("镜匠", "30014", 2),
        ("年", "30012", 2),
    ]


@pytest.mark.parametrize(
    "strategy", [{"九色鹿": ["T4"]}, {"年": ["-笔误"]}, {"年": ["T4"], "年:精二": ["T5"]}]
)
def test_invalid_operator_authorization(strategy):
    with pytest.raises(ValueError):
        plan_processing(policy(**strategy), snapshot({}, 九色鹿=1, 年=2), catalog())


def screen(value, width=1920):
    image = Image.new("L", (1920, 1080))
    if value is not None:
        with Image.open(Path(__file__).parent / "fixtures" / f"deer_causality_{value}.png") as crop:
            image.paste(crop, (95, 290))
    buf = BytesIO()
    image.resize((width, width * 9 // 16), Image.Resampling.BILINEAR).save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("width", [1280, 1920])
@pytest.mark.parametrize("value", [None, 1, 37])
def test_counter_crops(width, value):
    assert read_causality(screen(value, width)) == value


def extra(what, **kwargs):
    details = {"facility": "Processing", "index": 0, **kwargs}
    return {"message": 20003, "payload": {"taskchain": "Infrast", "what": what, "details": details}}


def node(name, **result):
    details = {"task": name, "full_task": f"{PREFIX}@{name}", "result": result}
    return {
        "message": 20002,
        "log": "callbacks.jsonl",
        "line": 8,
        "payload": {"taskchain": "Custom", "subtask": "ProcessTask", "details": details},
    }


class Replay:
    def __init__(self, root):
        self.root = root
        self.logs = []
        self.starts = []
        self.actions = []
        self.graph = {}
        self.frames = []
        self.mood_limit = 99
        self.count = 1
        self.operator = None
        self.recipe = None
        self.daemon = SimpleNamespace(
            core=root,
            catalog=SimpleNamespace(recipes=catalog),
            state=SimpleNamespace(log=lambda *args: self.logs.append(args)),
        )
        icons = root / "resource/template/items"
        icons.mkdir(parents=True)
        for key in catalog()["item_table"]["items"]:
            Image.new("RGB", (10, 10), "gray").save(icons / f"{key}.png")

    def drive(self, config, snap, fault=None):
        flow = processing(
            self.daemon, {"account": "测试", "policy": config}, snap, self.root / "run"
        )
        batch = next(flow, None)
        while batch is not None:
            if isinstance(batch, list):
                (task,) = batch
                params = task["params"]
                assert task["type"] == "Infrast" and params["facility"] == ["Processing"]
                room = json.loads(Path(params["filename"]).read_text("utf-8"))["plans"][0]["rooms"][
                    "processing"
                ][0]
                assert room["autofill"] is False
                (self.operator,) = room["operators"]
                name = "Infrast"
                events = [
                    extra("CustomInfrastRoomOperators", names=[self.operator]),
                    extra("InfrastConfirmButton"),
                ]
            else:
                self.graph.update(batch.get("graph", {}))
                for template, path in batch.get("templates", {}).items():
                    with Image.open(path) as icon:
                        assert icon.size == (12, 12)
                    assert any(n.get("template") == template for n in self.graph.values())
                (task,) = batch["tasks"]
                entry = task["params"]["task_names"][-1]
                assert entry in self.graph
                name = entry.rsplit("@", 1)[1]
                events = self.respond(name)
                if batch.get("capture"):
                    events.append({"message": -1, "png": screen(self.frames.pop(0))})
            self.actions.append(name)
            if fault:
                events = fault(name, events)
            try:
                batch = flow.send(events)
            except StopIteration:
                break

    def respond(self, name):
        if name == "Quantity":
            return [node(name, text=str(self.count))]
        if name == "Increase":
            self.count += 1
        if name == "Decrease":
            self.count -= 1
        if name == "Probe":
            return [node(name), node("LowMood" if self.count > self.mood_limit else "Workshop")]
        if name == "Start":
            self.starts.append((self.operator, self.recipe, self.count))
            self.count = 1
        if "FindRecipe" in name:
            recipe = self.graph[f"{PREFIX}@{name}"]["next"][0]
            (self.recipe,) = self.graph[recipe]["text"]
        events = [node(name)]
        while nexts := self.graph[f"{PREFIX}@{name}"].get("next"):
            if not nexts[0].startswith(PREFIX + "@"):
                break
            name = nexts[0].rsplit("@", 1)[1]
            events.append(node(name))
        return events


def test_live_padding_then_one_guarantee_then_regular_uses_receipts(tmp_path):
    replay = Replay(tmp_path)
    replay.frames = [1, 37, 1]
    stock = {"3301": 79, "30013": 8, "30044": 1, "30054": 1, "4001": 1000}
    snap = snapshot(stock.copy(), 九色鹿=1, 年=2)
    replay.drive(policy("技巧概要·卷1", 年=["T4", "T5"]), snap)
    assert replay.starts == [
        ("九色鹿", "技巧概要·卷2", 3),
        ("九色鹿", "提纯源岩", 1),
        ("年", "提纯源岩", 1),
        ("年", "聚合剂", 1),
    ]
    assert len(replay.logs) == 4 and "callbacks.jsonl" in replay.logs[0][0]
    assert snap["inventory"] == stock


def test_mood_reduction_rechecks_quantity_and_never_exceeds_quota(tmp_path):
    replay = Replay(tmp_path)
    replay.mood_limit = 1
    replay.drive(policy(年=["T4"]), snapshot({"30013": 8, "4001": 600}, 年=2))
    assert replay.starts == [("年", "提纯源岩", 1)] * 2
    assert "Decrease" in replay.actions


@pytest.mark.parametrize(
    "step,events",
    [
        ("Infrast", [extra("InfrastConfirmButton")]),
        ("Material0", [node("Material0")]),
        ("Quantity", [node("Quantity", text="1O")]),
        ("Quantity", [node("Quantity", text="1")] * 2),
        ("Probe", [node("Probe"), node("Workshop"), node("LowMood")]),
        ("Start", [node("Start"), node("Workshop"), node("Obtain")]),
        ("Start", [node("Start"), node("Workshop")]),
        ("Start", [node("Start"), node("Obtain") | {"line": 0}, node("Workshop")]),
    ],
)
def test_uncertain_evidence_stops_before_more_material_spent(tmp_path, step, events):
    replay = Replay(tmp_path)
    with pytest.raises(RuntimeError):
        replay.drive(
            policy(年=["T4", "T5"]),
            snapshot({"30013": 8, "4001": 1000}, 年=2),
            lambda name, received: events if name == step else received,
        )
    assert not replay.logs
    assert len(replay.starts) == (1 if step == "Start" else 0)


def test_unreadable_live_counter_never_falls_back_to_snapshot(tmp_path):
    replay = Replay(tmp_path)
    replay.frames = [None] * 3
    with pytest.raises(RuntimeError, match="因果"):
        replay.drive(
            policy("T1"), snapshot({"30011": 200, "4001": 500}, 九色鹿=2) | {"deer_causality": 2}
        )
    assert not replay.starts


def test_selection_retry_is_not_proof_even_with_confirmation(tmp_path):
    replay = Replay(tmp_path)
    with pytest.raises(RuntimeError, match="进驻"):
        replay.drive(
            policy(年=["T4"]),
            snapshot({"30013": 8, "4001": 600}, 年=2),
            lambda name, events: [events[0], *events] if name == "Infrast" else events,
        )
    assert replay.actions == ["Infrast"]


@pytest.mark.parametrize("condition", ["Locked", "LowMood", "NoOperator", "Unavailable"])
def test_definite_blockers_spend_nothing(tmp_path, condition):
    replay = Replay(tmp_path)

    def inject(name, events):
        if name == "Material0" and condition == "Locked":
            return [node("Locked")]
        if name == "Probe":
            return [node("Probe"), node(condition)]
        return events

    replay.drive(policy(年=["T4"]), snapshot({"30013": 8, "4001": 600}, 年=2), inject)
    assert not replay.starts


def test_stale_guarantee_cannot_trigger_two_purple_crafts(tmp_path):
    replay = Replay(tmp_path)
    replay.frames = [37, 37]
    with pytest.raises(RuntimeError, match="保底"):
        replay.drive(policy("T1"), snapshot({"30013": 8, "4001": 600}, 九色鹿=1))
    assert replay.starts == [("九色鹿", "提纯源岩", 1)]


def test_no_operator_moved_without_affordable_work(tmp_path):
    replay = Replay(tmp_path)
    replay.drive(policy("T1", 年=["T4"]), snapshot({"30013": 8, "4001": 299}, 九色鹿=1, 年=2))
    assert not replay.actions


def test_inconsistent_low_mood_callback_is_never_authorization(tmp_path):
    replay = Replay(tmp_path)

    def inject(name, events):
        if name == "Probe":
            events[1]["payload"]["details"]["full_task"] = f"{PREFIX}@LowMood"
        return events

    with pytest.raises(RuntimeError, match="名称不一致"):
        replay.drive(policy(年=["T4"]), snapshot({"30013": 8, "4001": 600}, 年=2), inject)
    assert not replay.starts
