"""Guard the player's saved sessions before starting the repeating MaaCore tasks."""

from .graphs import custom, graph
from .jobs import extras, native, nodes

THEMES = ("Phantom", "Mizuki", "Sami", "Sarkaz", "JieGarden", "BlackFlow")


def _observed(events, prefix, name):
    # Core shortens "task" to the leaf. Only the patched full_task identifies our probe.
    return any(
        event["payload"]["details"].get("full_task") == f"{prefix}@{name}"
        for event in nodes(events, name)
    )


def stronghold_protocol(d, job, snapshot, root):
    prefix = "Planner@Stronghold"
    navigation = graph("home", prefix) | graph("stronghold", prefix)
    events = yield custom(f"{prefix}@Navigate", graph=navigation)
    for node, reason in (
        ("Saved", "已有模拟存档，请先在游戏内处理"),
        ("Locked", "尚未解锁个人模拟，请先完成入门协议"),
        ("Tutorial", "请先完成入门协议"),
    ):
        if _observed(events, prefix, node):
            d.state.alert(f"已跳过卫戍协议，{reason}", job["account"], "stronghold_protocol")
            return "skipped"
    if not _observed(events, prefix, "Ready"):
        raise RuntimeError("未确认卫戍协议极速模拟入口")

    # Score mode loops until interrupted. Neither runs nor attempts limits it.
    events = yield native("StrongholdProtocol", {"mode": "score"})
    if not _observed(events, "MiniGame@SPA", "ReturnHome"):
        raise RuntimeError("卫戍协议刷分已结束，未确认模拟结算")


def _investment_entrance(prefix, theme):
    """Reuse Core's navigation and recognition, never its auto-resume/abandon edges."""
    navigation = graph("home", prefix)
    navigation[f"{prefix}@Home"].update(
        action="DoNothing", sub=["Terminal-Entry"], next=[f"{prefix}@Tab"]
    )

    def add(name, base, following=(), **options):
        navigation[f"{prefix}@{name}"] = {
            "baseTask": base,
            "next": [f"{prefix}@{step}" for step in following],
            "sub": [],
            "onErrorNext": [],
            "exceededNext": [],
            "reduceOtherTimes": [],
            **options,
        }

    add(
        "Tab",
        "Roguelike@IntegratedStrategies",
        ["Tab", "OpenThemes"],
        template="Roguelike@IntegratedStrategies.png",
    )
    add("OpenThemes", "Roguelike@PreSelectTheme", ["OpenThemes", "SelectTheme", "SwipeRight"])
    add("SwipeRight", "Roguelike@PreSelectThemeSwipeToTheRight", ["SelectTheme", "SwipeLeft"])
    add("SwipeLeft", "Roguelike@PreSelectThemeSwipeToLeft", ["SelectTheme", "SwipeLeft"])
    lobby = ["Abandon", "Continue", "StartExplore", "Cooldown"]
    add("SelectTheme", f"{theme}@Roguelike@SelectTheme", ["SelectTheme", *lobby])
    add("Cooldown", "Roguelike@StartExploreCD", lobby)

    # With explicit baseTask, MatchTemplate defaults to the new node's filename.
    for name in ("Abandon", "Continue", "StartExplore"):
        base = f"{theme}@Roguelike@{name}"
        templates = [f"{base}.png"]
        if name == "Abandon" and theme in ("Sami", "JieGarden"):
            templates.append(base + ("PushDoor.png" if theme == "Sami" else "2.png"))
        add(name, base, action="DoNothing", template=templates)
    return navigation


def roguelike(d, job, snapshot, root):
    policy = job["policy"]
    options = policy.get("roguelike", {})
    theme = options.get("theme", "Phantom")
    allowed = options.get("allow_abandon", False)
    if theme not in THEMES or type(allowed) is not bool:
        raise ValueError("集成战略主题或放弃已有探索的授权无效")
    params = {"stop_when_investment_full": True} | policy.get("core", {}).get("Roguelike", {})
    if params.get("theme", theme) != theme:
        raise ValueError("集成战略主题冲突，请用 roguelike.theme 指定投资主题")
    if type(params["stop_when_investment_full"]) is not bool:
        raise ValueError("存满后停止投资需要布尔值")
    for key in ("starts_count", "investments_count"):
        if key in params and (type(params[key]) is not int or not 1 <= params[key] <= 2**31 - 1):
            raise ValueError(f"core.Roguelike.{key} 需要正整数")
    params.pop("allow_abandon", None)
    params.update(mode=1, theme=theme, investment_enabled=True)

    prefix = f"Planner@Roguelike@{theme}"
    events = yield custom(f"{prefix}@ToHome", graph=_investment_entrance(prefix, theme))
    if not _observed(events, prefix, "SelectTheme"):
        raise RuntimeError(f"未确认进入集成战略主题 {theme}")
    states = [
        name for name in ("Continue", "Abandon", "StartExplore") if _observed(events, prefix, name)
    ]
    if len(states) != 1:
        raise RuntimeError(f"未能确认 {theme} 探索存档状态")
    if states[0] != "StartExplore" and not allowed:
        d.state.alert(f"{theme} 已有探索，未授权放弃，已跳过投资", job["account"], "roguelike")
        return "skipped"

    events = yield native("Roguelike", params)
    if params["stop_when_investment_full"] and extras(events, "RoguelikeInvestmentReachFull"):
        return
    limit = params.get("investments_count")
    if limit and any(
        r.get("limit") == limit for r in extras(events, "RoguelikeInvestmentReachLimit")
    ):
        return
    if starts := params.get("starts_count"):
        for result in extras(events, "ExceededLimit"):
            if (
                result.get("full_task") == f"{theme}@Roguelike@StartExplore"
                and result.get("exec_times") == result.get("max_times") == starts
            ):
                return
    raise RuntimeError("集成战略投资提前结束，未确认存满或达到指定上限")
