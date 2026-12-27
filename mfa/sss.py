"""Official SSS navigation and evidence. Native SSSCopilot owns formation and combat."""

from hashlib import sha256
from io import BytesIO

from PIL import Image

from .config import write_json
from .graphs import custom, graph
from .jobs import native, nodes
from .planning import plan_sss
from .planning.observations import player


def _reference(event):
    if not event.get("log") or type(event.get("line")) is not int or event["line"] < 1:
        raise RuntimeError("保全回执缺少日志行号")
    return {"log": event["log"], "line": event["line"]}


def _orange(r, g, b):
    return r > 190 and 70 <= g < 150 and b < 60


def _red(r, g, b):
    return r > 170 and g < 65 and b < 65


def _prts(r, g, b):
    return b > 140 and g > 110 and b - r > 50


class _Screen:
    """The calibration in the existing SSS graph uses a 1280 × 720 viewport."""

    def __init__(self, events):
        if not events or events[-1]["message"] != -1:
            raise RuntimeError("缺少保全截图")
        self.png = events[-1]["png"]
        with Image.open(BytesIO(self.png), formats=["PNG"]) as image:
            if image.width * 9 != image.height * 16:
                raise RuntimeError("保全需要 16:9 游戏画面")
            self.image = image.convert("RGB").resize((1280, 720), Image.Resampling.BILINEAR)

    def count(self, box, color):
        x1, y1, x2, y2 = box
        pixels = self.image.load()
        return sum(color(*pixels[x, y]) for y in range(y1, y2) for x in range(x1, x2))

    def full_clear(self, slot, event, path):
        # The PRTS banner may already be unlocked at 4/6. Only count BEST RECORD on floor 6.
        area = (930, 480, 1045, 515)
        orange, red = self.count(area, _orange), self.count(area, _red)
        if slot["emergency"]:
            count, threshold, conflict = red, 200, orange >= 150
        else:
            count, threshold, conflict = orange, 150, red >= 200
        if conflict:
            raise RuntimeError("保全 6/6 记录与当前补给模式不符")
        if count < threshold:
            return None
        ref = _reference(event)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.png)
        return ref | {
            "screenshot": str(path),
            "sha256": sha256(self.png).hexdigest(),
            "matched_pixels": count,
            "threshold": threshold,
        }

    def proxy_checked(self):
        return (
            self.count((1024, 579, 1036, 591), lambda r, g, b: min(r, g, b) > 200) >= 80
            and self.count((1045, 572, 1100, 600), _prts) >= 400
        )

    def equipment(self):
        def cyan(r, g, b):
            return b > 130 and g > 105 and b - r > 95

        choices = []
        for index in range(8):
            x, y = 140 + index % 4 * 315, 154 + index // 4 * 229
            a = self.count((x - 4, y - 3, x + 5, y + 4), cyan) > 30
            b = self.count((x + 146, y - 3, x + 155, y + 4), cyan) > 30
            if a == b:
                raise RuntimeError(f"无法确认第 {index + 1} 项保全装备")
            choices.append("B" if b else "A")
        return choices


class _Map:
    def __init__(self, slot, index):
        self.prefix = f"Planner@SSS{index}"
        doc = slot.get("document", {})
        # Check-only and proxy paths never enter the buff/strategy branches.
        bindings = {
            "stage": slot["name"],
            "buff": doc.get("buff", "战地援护无人机"),
            "strategy": doc.get("strategy", "优选策略"),
        }
        self.graph = graph("sss", self.prefix, bindings)

    def run(self, entry, capture=False):
        batch = custom(f"{self.prefix}@{entry}", graph=self.graph, capture=capture)
        self.graph = None  # The same worker keeps loaded resources for the whole session.
        return (yield batch)

    def result(self, events, *expected):
        found = {}
        for name in expected:
            for e in nodes(events, name):
                details = e["payload"]["details"]
                task = details.get("full_task") or details["task"]
                if task in (name, f"{self.prefix}@{name}"):
                    found[name] = e
        if len(found) != 1:
            raise RuntimeError(f"保全未确认 {' 或 '.join(expected)}")
        return next(iter(found.items()))

    def step(self, entry, *expected, capture=False):
        events = yield from self.run(entry, capture)
        name, event = self.result(events, *(expected or (entry,)))
        return name, event, _Screen(events) if capture else None

    def home(self, first=False):
        entry = "ReturnToSssHome"
        if first:
            todo, _, _ = yield from self.step("Navigate", "TodoAvailable", "NoTodo")
            entry = "TodoToHome" if todo == "TodoAvailable" else "OpenRegularAffairs"
        _, _, screen = yield from self.step(entry, "SssHome", capture=True)
        if screen.count((970, 148, 1032, 174), _orange) >= 300:
            _, _, page = yield from self.step("OpenMissions", "MissionPage", capture=True)
            for _ in range(8):
                if page.count((50, 520, 185, 565), _orange) < 400:
                    break
                _, _, page = yield from self.step("ClaimFirstMission", "MissionPage", capture=True)
            yield from self.step("BackToSssHome", "SssHome")

    def mode(self, emergency):
        modes = ("ModeIsStandard", "ModeIsEmergency", "ModeIsEmergencyCond")
        for attempt in range(2):
            name, event, screen = yield from self.step("DetectMode", *modes, capture=True)
            if (name != "ModeIsStandard") == emergency:
                return event, screen
            if attempt:
                raise RuntimeError("保全补给模式切换未确认")
            yield from self.step("ToggleMode")

    def open(self, emergency):
        # OpenMap settles a leftover game and must reach the start screen before any action.
        yield from self.step("OpenMap", "MapDetailReady")
        event, screen = yield from self.mode(emergency)
        if emergency:
            if screen.count((780, 625, 822, 665), _orange) < 80:
                return event, screen
            _, screen = yield from self.mode(False)
        if screen.count((1195, 4, 1235, 42), _orange) >= 80:
            yield from self.step("OpenClearRecord", "MapDetailReady")
        elif not emergency:
            return event, screen
        return (yield from self.mode(emergency))

    def equip(self, wanted):
        _, _, screen = yield from self.step("Start", "Equipment", capture=True)
        for index, (current, target) in enumerate(zip(screen.equipment(), wanted, strict=True)):
            if current != target:
                yield from self.step(f"ToggleEquipment{index}")
        _, _, screen = yield from self.step("Equipment", capture=True)
        if screen.equipment() != wanted:
            raise RuntimeError("保全战术装备与作业不符")
        yield from self.step("FinishEquipment", "Team")

    def proxy(self, screen):
        if not screen.proxy_checked():
            _, _, screen = yield from self.step("ToggleProxy", capture=True)
            if not screen.proxy_checked():
                raise RuntimeError("保全全权委托勾选状态未确认")
        events = yield from self.run("StartProxy")
        name, event = self.result(events, "ProxyInsufficient", "ProxyDone")
        if name == "ProxyInsufficient":
            return name, event
        end, _ = self.result(events, "MapDetailReady", "SssHome")
        return end, event


def _battle(ui, slot, screen, path, options):
    if slot["action"] == "check":
        raise RuntimeError(f"{slot['name']} 未通关，{slot['reason']}")
    if screen.proxy_checked():
        raise RuntimeError("已勾选全权委托，停止保全实战")
    doc = slot["document"]
    if not doc.get("buff") or doc.get("strategy") not in ("优选策略", "自由策略"):
        raise RuntimeError("保全作业缺少有效增益或调配策略")
    write_json(path, doc)
    params = options | slot["params"] | {"filename": str(path)}
    params.pop("auto_restart_times", None)
    yield from ui.equip(doc["equipment"])
    events = yield native("SSSCopilot", params)
    for event in events:
        if event["message"] == 20003 and event["payload"].get("what") == "SSSGamePass":
            return _reference(event)
    raise RuntimeError(f"{slot['name']} 缺少保全通关回执")


def _game_day(timestamp):
    return (int(timestamp) + 14400) // 86400


def _proxy(d, job, snapshot, slot, first, state):
    # A fresh Skland snapshot after interruption can still lag the previous proxy receipt.
    term = player(snapshot)["tower"]["reward"].get("termTs")
    previous = job["progress"].get("sss_proxy", {})
    runs = slot["runs"]
    if previous.get("term") == term:
        runs = min(runs, previous.get("remaining", runs))
    if not runs:
        return
    ui = _Map(slot, "Proxy")
    yield from ui.home(first)
    end = "SssHome"
    for index in range(runs):
        if end == "SssHome":
            _, screen = yield from ui.open(True)
        else:
            _, screen = yield from ui.mode(True)
        if screen.count((915, 568, 1000, 604), _prts) < 250:
            d.state.log("当前保全地图尚未解锁全权委托", job["account"], "sss")
            return "skipped" if index == 0 else None
        end, event = yield from ui.proxy(screen)
        ref = _reference(event)
        if end == "ProxyInsufficient":
            observed = event.get("received_at_ms", d.clock() * 1000) // 1000
            state["shortage"] = ref | {"day": _game_day(observed)}
            d.state.put(job["account"], "sss", state)
            d.state.log("保全委托券不足，本游戏日跳过委托", job["account"], "sss")
            yield from ui.home()
            return "skipped" if index == 0 else None
        d.scheduler.checkpoint(
            job["attempt_id"], "sss_proxy", ref | {"term": term, "remaining": runs - index - 1}
        )
    yield from ui.home()


def sss(d, job, snapshot, root):
    """Record each verified slot immediately. A combat admission only forbids proxy."""
    account, uid, now = job["account"], job["character_uid"], d.clock()
    maps = d.catalog.maps(now)
    if not maps:
        raise RuntimeError("没有当前赛季保全地图")
    state = d.state.get(account, "sss", {})
    if state.get("uid") != uid or state.get("season_id") != maps[0]["season_id"]:
        state = {"uid": uid, "season_id": maps[0]["season_id"], "cleared": {}}
    if state.get("shortage", {}).get("day") == _game_day(now):
        snapshot = snapshot | {"sss_proxy_shortage_today": True}
    cleared = state["cleared"]
    fought = job.get("sss_combat", False)
    actions = plan_sss(snapshot, maps, cleared=cleared, fought=fought)
    if not actions:
        return "skipped"
    if actions[0]["action"] == "proxy":
        return (yield from _proxy(d, job, snapshot, actions[0], True, state))

    at_home = False
    for index, slot in enumerate(actions):
        ui = _Map(slot, index)
        if not at_home:
            yield from ui.home(first=index == 0)
        mode, screen = yield from ui.open(slot["emergency"])
        ref = screen.full_clear(slot, mode, root / f"sss-{index}-detail.png")
        played = ref is None
        if played:
            options = job["policy"].get("core", {}).get("SSSCopilot", {})
            fought = True  # jobs.before_task persists admission for retries of this same Atom.
            ref = yield from _battle(ui, slot, screen, root / f"sss-{index}.json", options)
        cleared[slot["key"]] = ref
        d.state.put(account, "sss", state)
        at_home = False
        if played:
            yield from ui.home()
            at_home = True
            if not slot["emergency"] and (
                index + 1 == len(actions) or actions[index + 1]["tower_id"] != slot["tower_id"]
            ):
                yield from ui.open(False)
                at_home = False

    if not fought:
        # Every pending difficulty was verified from a screenshot, without starting combat.
        remaining = plan_sss(snapshot, maps, cleared=cleared)
        if remaining and remaining[0]["action"] == "proxy":
            return (yield from _proxy(d, job, snapshot, remaining[0], False, state))
