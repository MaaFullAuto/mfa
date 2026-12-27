import json
from copy import deepcopy
from functools import cache
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from mfa.planning import plan_sss
from mfa.sss import sss
from mfa.state import State

ORANGE = (255, 118, 12)
CYAN = (0, 200, 255)
A = "AAAAAAAA"
B = "ABAAAAAB"


@cache
def picture(*features):
    image = Image.new("RGB", (1280, 720), (22, 22, 22))
    draw = ImageDraw.Draw(image)
    for feature in features:
        if feature in (A, B):
            for i, choice in enumerate(feature):
                x = 140 + i % 4 * 315 + (150 if choice == "B" else 0)
                y = 154 + i // 4 * 229
                draw.rectangle((x - 4, y - 3, x + 4, y + 3), fill=CYAN)
        elif feature in ("unlocked", "checked"):
            draw.rectangle((915, 568, 950, 599), fill=CYAN)
            if feature == "checked":
                draw.rectangle((1024, 579, 1035, 590), fill="white")
                draw.rectangle((1045, 572, 1099, 599), fill=CYAN)
        elif feature == "red":
            draw.rectangle((933, 490, 960, 506), fill=(240, 31, 31))
        else:
            x, y = {
                "orange": (933, 490),
                "mission": (970, 148),
                "card": (52, 520),
                "record": (1195, 4),
                "hint": (780, 625),
            }[feature]
            draw.rectangle((x, y, x + 24, y + 19), fill=ORANGE)
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


class Game:
    """Feed real graph entry names with terminal callbacks and transient device captures."""

    def __init__(self, root):
        self.root, self.state = root, State(root)
        self.now = 71999  # One second before the game-day rollover.
        self.job = {
            "account": "博士",
            "character_uid": "123",
            "policy": {},
            "attempt_id": "a",
            "progress": {},
        }
        self.line = 0
        self.maps = [{"name": "荒废灯塔", "season_id": "s1", "id": "tower", "jobs": []}]
        opers = [{"name": str(i)} for i in range(19)]
        self.doc = {
            "type": "SSS",
            "stage_name": self.maps[0]["name"],
            "opers": opers,
            "tool_men": {"pioneer": 1},
            "equipment": list(B),
            "buff": "战地援护无人机",
            "strategy": "优选策略",
            "stages": [{"retry_times": i} for i in range(6)],
        }
        self.snapshot = {
            "operators": {op["name"]: {"elite": 2} for op in opers + [{"name": "芬"}]},
            "player_info": {
                "tower": {
                    "reward": {
                        "higherItem": {"current": 0, "total": 10},
                        "lowerItem": {"current": 10, "total": 10},
                        "termTs": 100000,
                    }
                }
            },
        }

    def begin(self):
        self.flow = sss(self, self.job, self.snapshot, self.root)
        self.advance(None)

    def advance(self, events):
        try:
            self.batch = self.flow.send(events)
        except StopIteration as done:
            self.batch, self.status = None, done.value

    def clock(self):
        return self.now

    @property
    def catalog(self):
        return SimpleNamespace(maps=lambda _: self.maps)

    @property
    def scheduler(self):
        return self

    def checkpoint(self, aid, key, value):
        assert aid == self.job["attempt_id"]
        self.job["progress"][key] = value

    @property
    def facts(self):
        return self.state.get(self.job["account"], "sss", {})

    def send(self, entry, *callbacks, screen=(), logged=True):
        events = []
        if entry == "SSSCopilot":
            (task,) = self.batch
            assert task["type"] == entry
            self.job["sss_combat"] = True
        else:
            (task,) = self.batch["tasks"]
            assert task["type"] == "Custom"
            (full,) = task["params"]["task_names"]
            prefix, name = full.rsplit("@", 1)
            assert name == entry
            if "graph" in self.batch:
                graph = self.batch["graph"]
                assert full in graph
                (self.map_name,) = graph[prefix + "@MapLabel"]["text"]
                assert self.map_name in [tower["name"] for tower in self.maps]
        for callback in callbacks or [entry]:
            if entry == "SSSCopilot":
                event = {"message": 20003, "payload": {"what": callback, "details": {}}}
            else:
                details = {"task": callback, "full_task": prefix + "@" + callback}
                event = {
                    "message": 20002,
                    "payload": {"subtask": "ProcessTask", "details": details},
                }
            self.line += 1
            if logged:
                event.update(log="callbacks.jsonl", line=self.line, received_at_ms=self.now * 1000)
            events.append(event)
        if isinstance(self.batch, dict) and self.batch.get("capture"):
            events.append({"message": -1, "png": picture(*screen)})
        self.advance(events)

    def start(self, todo=True, **kwargs):
        self.begin()
        self.send("Navigate", "TodoAvailable" if todo else "NoTodo")
        self.send("TodoToHome" if todo else "OpenRegularAffairs", "SssHome", **kwargs)

    def open(self, *features, emergency=False, logged=True):
        self.send("OpenMap", "MapDetailReady")
        mode = "ModeIsEmergency" if emergency else "ModeIsStandard"
        self.send("DetectMode", mode, screen=features, logged=logged)

    def equip(self):
        self.send("Start", "Equipment", screen=(A,))
        self.send("ToggleEquipment1")
        self.send("ToggleEquipment7")
        self.send("Equipment", screen=(B,))
        self.send("FinishEquipment", "Team")
        return self.batch[0]["params"]

    def verify(self):
        self.start()
        self.open("orange")
        self.send("ReturnToSssHome", "SssHome")
        self.open("red", emergency=True)


@pytest.fixture
def game(tmp_path):
    game = Game(tmp_path)
    yield game
    game.state.close()


def test_combat_uses_separate_owned_formations_and_never_proxies(game):
    game.maps[0]["jobs"] = [{"document": game.doc}]
    game.job["policy"] = {
        "core": {
            "SSSCopilot": {
                "auto_restart": True,
                "auto_restart_times": 3,
                "loop_times": 5,
                "filename": "override",
                "formation": False,
            }
        }
    }
    original = deepcopy(game.doc)
    game.start()
    game.open("unlocked")  # An unlocked banner alone does not prove standard 6/6.
    for i in range(2):
        if i:
            game.open()
            game.send("ToggleMode")
            game.send("DetectMode", "ModeIsEmergencyCond")
        params = game.equip()
        assert params["formation"] and len(params["formation_opers"]) == 20
        assert params["formation_opers"][-1] == {"name": "芬", "skill": 1}
        assert params["loop_times"] == 1 and not params["auto_restart"]
        assert "auto_restart_times" not in params
        doc = json.loads(Path(params["filename"]).read_text("utf-8"))
        assert [stage["retry_times"] for stage in doc["stages"]] == (
            list(range(6)) if i else [0] * 6
        )
        game.send("SSSCopilot", "SSSGamePass")
        assert list(game.facts["cleared"].values())[-1]["line"] == game.line
        game.send("ReturnToSssHome", "SssHome")
    assert game.batch is None and game.doc == original
    game.begin()
    assert game.batch is None


def test_settlement_cannot_clear_and_resume_rechecks_slots_without_proxy(game):
    game.maps[0]["jobs"] = [game.doc]
    game.start()
    game.open()
    game.equip()
    with pytest.raises(RuntimeError, match="缺少保全通关回执"):
        game.send("SSSCopilot", "SSSSettlement")
    assert not game.facts
    game.verify()
    assert game.batch is None
    assert set(game.facts["cleared"]) == {"s1:tower:standard", "s1:tower:emergency"}


def test_screen_backfill_then_proxy_preserves_progress_on_interruption(game):
    game.verify()
    refs = game.facts["cleared"]
    for mode, color in (("standard", "orange"), ("emergency", "red")):
        ref = refs[f"s1:tower:{mode}"]
        assert ref["line"] > 0 and ref["matched_pixels"] >= ref["threshold"]
        assert Path(ref["screenshot"]).read_bytes() == picture(color)
    game.send("ReturnToSssHome", "SssHome")
    game.open("unlocked", emergency=True)
    game.send("ToggleProxy", screen=("checked",))
    game.send("StartProxy", "ProxyConfirm", "ProxyDone", "MapDetailReady")
    checkpoint = game.job["progress"]["sss_proxy"]
    assert checkpoint["remaining"] == 1 and checkpoint["line"] == game.line - 1
    game.flow.close()
    game.start()
    game.open("checked", emergency=True)
    game.send("StartProxy", "ProxyDone", "SssHome")
    game.send("ReturnToSssHome", "SssHome")
    assert game.job["progress"]["sss_proxy"]["remaining"] == 0
    assert game.batch is None


def test_proxy_shortage_bound_to_exact_event_expires_at_four_am(game):
    game.verify()
    game.send("ReturnToSssHome", "SssHome")
    game.open("checked", emergency=True)
    game.send("StartProxy", "ProxyInsufficient", "Other")
    assert game.facts["shortage"]["line"] == game.line - 1
    game.send("ReturnToSssHome", "SssHome")
    assert game.status == "skipped"
    game.begin()
    assert game.batch is None and game.status == "skipped"
    game.now += 1
    game.start()
    game.open("checked", emergency=True)
    with pytest.raises(RuntimeError, match="ProxyDone"):
        game.send("StartProxy", "ProxyConfirm", "MapDetailReady")
    assert "sss_proxy" not in game.job["progress"]


def test_no_todo_claim_records_and_verify_restored_mode(game):
    game.start(todo=False, screen=("mission",))
    game.send("OpenMissions", "MissionPage", screen=("card",))
    game.send("ClaimFirstMission", "MissionPage")
    game.send("BackToSssHome", "SssHome")
    game.open("orange")
    game.send("ReturnToSssHome", "SssHome")
    game.open("hint", "red", emergency=True)
    game.send("DetectMode", "ModeIsStandard", screen=("record",))
    game.send("OpenClearRecord", "MapDetailReady")
    game.send("DetectMode", "ModeIsStandard")
    game.send("ToggleMode")
    with pytest.raises(RuntimeError, match="切换未确认"):
        game.send("DetectMode", "ModeIsStandard", screen=("red",))
    assert list(game.facts["cleared"]) == ["s1:tower:standard"]


@pytest.mark.parametrize(
    "features,error",
    [
        ((), "没有符合持有名单"),
        (("orange",), "回执缺少日志行号"),
        (("red",), "与当前补给模式不符"),
    ],
)
def test_unknown_or_unproven_clear_stops_before_proxy(game, features, error):
    game.start()
    with pytest.raises(RuntimeError, match=error):
        game.open(*features, logged=False)
    assert not game.facts


def test_equipment_recheck_prevents_wrong_battle(game):
    game.maps[0]["jobs"] = [game.doc]
    game.start()
    game.open()
    game.send("Start", "Equipment", screen=(B,))
    with pytest.raises(RuntimeError, match="保全战术装备与作业不符"):
        game.send("Equipment", screen=(A,))
    assert not game.facts


def test_invalid_candidate_does_not_hide_a_usable_script(game):
    game.maps[0]["jobs"] = [
        game.doc | {"stages": ["bad"]},
        game.doc | {"tool_men": {"先锋": 1, "pioneer": 0}},
        game.doc | {"equipment": list(B.lower())},
    ]
    plan = plan_sss(game.snapshot, game.maps)
    assert all(slot["document"]["equipment"] == list(B) for slot in plan)
    assert all(slot["document"]["tool_men"] == {"pioneer": 1} for slot in plan)


def test_all_towers_must_be_verified_before_proxy(game):
    game.maps.append({"name": "阿卡胡拉丛林", "season_id": "s1", "id": "tower2"})
    game.verify()
    game.send("ReturnToSssHome", "SssHome")
    assert game.map_name == "阿卡胡拉丛林"
    with pytest.raises(RuntimeError, match="没有符合持有名单"):
        game.open("unlocked")
    assert len(game.facts["cleared"]) == 2
    game.verify()
    assert game.map_name == "阿卡胡拉丛林"
    assert len(game.facts["cleared"]) == 4
    game.send("ReturnToSssHome", "SssHome")
    assert game.map_name == "荒废灯塔"
    game.open(emergency=True)
    assert game.status == "skipped"


@pytest.mark.parametrize("change", ["uid", "season"])
def test_switching_character_or_season_invalidates_previous_proof(game, change):
    game.snapshot["player_info"]["tower"]["reward"]["higherItem"]["current"] = 10
    game.verify()
    assert game.batch is None
    game.begin()
    assert game.status == "skipped"
    if change == "uid":
        game.job["character_uid"] = "321"
    else:
        game.maps[0]["season_id"] = "s2"
    game.start()
    with pytest.raises(RuntimeError, match="没有符合持有名单"):
        game.open()


def test_incomplete_residual_settlement_cannot_start_a_battle(game):
    game.maps[0]["jobs"] = [game.doc]
    game.start()
    with pytest.raises(RuntimeError, match="MapDetailReady"):
        game.send("OpenMap", "EndResidualRun", "ConfirmEndResidual")
    assert not game.facts


def test_proxy_cannot_start_without_both_checkbox_and_button_evidence(game):
    game.verify()
    game.send("ReturnToSssHome", "SssHome")
    game.open("unlocked", emergency=True)
    with pytest.raises(RuntimeError, match="勾选状态未确认"):
        game.send("ToggleProxy", screen=("unlocked",))
    assert "sss_proxy" not in game.job["progress"]
