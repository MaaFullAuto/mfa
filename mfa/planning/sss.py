"""Season clears and short-cycle rewards are independent evidence."""

from copy import deepcopy

from .copilot import _usable, formation
from .observations import player, roster, unsigned

# In order of preference when operator training levels tie.
TOOL_MEN = {
    "先锋": "德克萨斯2 推进之王1 嵯峨2 忍冬3 焰尾3 凛冬2 讯使2 清道夫2 青枳2 红隼2 贾维2 芬1 香草1",
    "近卫": "塔露拉3 赤刃明霄陈3 拉普兰德2 乌尔比安2 玛恩纳3 棘刺3 煌2 怒潮凛冬2 司霆惊蛰2 山3 史尔特尔2 龙舌兰2 羽毛笔2 斯卡蒂3 幽灵鲨2 克莱门莎2 仇白3",
    "重装": "塞雷娅1 黍1 古米1 瑕光1 临光1 机械师3 斩业星熊3 余2 星熊2 蛇屠箱2 号角3 年2 珊比3 涤火杰西卡2 角峰2 斑点1",
    "狙击": "能天使3 娜仁图亚3 寒芒克洛丝2 空弦3 蓝毒1 灰烬2 梅2 白金2 流星1 杰西卡2 四月2 红云2 灰喉2 隐现2 安德切尔1 克洛丝1",
    "术师": "阿米娅2 圣聆初雪2 逻各斯3 艾雅法拉3 荒芜拉普兰德3 澄闪3 刻俄柏2 莫菲丝3 林3 烛煌2 真言3 妮芙3 死芒2 卡达2 霍尔海雅3 卡涅利安3 史都华德1",
    "医疗": "凯尔希·思衡托3 白面鸮2 焰影苇草3 流明3 夜莺3 华法琳1 纯烬艾雅法拉1 闪灵3 蜜莓1 调香师2 赫默2 苏苏洛2 清流2 絮雨2 桑葚1 乌啾1 褐果2",
    "辅助": "遥2 冻河3 酒神2 铃兰3 浊心斯卡蒂2 塑心3 但书2 三角初华2 灵知3 魔王2 安洁莉娜3 淬羽赫默2 波登可2 初雪2 真理2 梓兰1",
    "特种": "结城理3 予愿安洁莉娜2 歌蕾蒂娅1 麒麟R夜刀2 阿斯卡纶1 伊桑2 缄默德克萨斯3 温蒂2 砾2 若叶睦2 水月2 归溟幽灵鲨2 傀影2 红2 狮蝎1",
}
ROLES = {
    "pioneer": "先锋",
    "vanguard": "先锋",
    "warrior": "近卫",
    "guard": "近卫",
    "tank": "重装",
    "defender": "重装",
    "sniper": "狙击",
    "caster": "术师",
    "术士": "术师",
    "medic": "医疗",
    "support": "辅助",
    "supporter": "辅助",
    "special": "特种",
    "specialist": "特种",
}


def _team(document, owned):
    team = list(document.get("opers", [])) + [g["opers"][0] for g in document.get("groups", [])]
    used = {op["name"] for op in team}

    def training(op):
        stats = owned[op["name"]]
        mastery = stats.get("mastery", [])
        skill = op["skill"]
        return (
            stats["elite"],
            stats.get("level", 0),
            stats.get("skill_level", 0),
            mastery[skill - 1] if skill <= len(mastery) else 0,
        )

    seen = set()
    for role, count in document.get("tool_men", {}).items():
        role = ROLES.get(role.lower(), role)
        if role in seen or type(count) is not int or not 0 <= count <= 20:
            raise ValueError(f"保全{role}工具人人数重复或无效")
        seen.add(role)
        pool = [{"name": token[:-1], "skill": int(token[-1])} for token in TOOL_MEN[role].split()]
        available = [op for op in pool if op["name"] not in used and _usable(op, owned)]
        if len(available) < count:
            raise ValueError(f"保全{role}工具人不足")
        extra = sorted(available, key=training, reverse=True)[:count]
        team.extend(extra)
        used.update(op["name"] for op in extra)
    if len(team) != 20 or len(used) != 20:
        raise ValueError("保全编队需要 20 名干员")
    return [{"name": op["name"], "skill": op.get("skill", 0)} for op in team]


def _job(snapshot, tower):
    for job in tower.get("jobs", []):
        try:
            doc = job.get("document", job)
            if doc.get("type") != "SSS" or doc.get("stage_name") != tower["name"]:
                continue
            equipment, stages = doc["equipment"], doc["stages"]
            if (
                not isinstance(equipment, list)
                or len(equipment) != 8
                or not all(choice in ("A", "B", "a", "b") for choice in equipment)
            ):
                continue
            if (
                not isinstance(stages, list)
                or not stages
                or not all(isinstance(stage, dict) for stage in stages)
            ):
                continue
            owned = roster(snapshot)
            fixed = formation({"opers": []} | doc, owned)
            fixed["equipment"] = [choice.upper() for choice in equipment]
            return fixed, _team(fixed, owned)
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
    return None


def active_maps(table, now):
    seasons = [
        (key, s) for key, s in table["seasonInfos"].items() if s["startTs"] <= now <= s["endTs"]
    ]
    if not seasons:
        return []
    season, data = max(seasons, key=lambda pair: pair[1]["startTs"])
    return [
        {
            "season_id": season,
            "id": key,
            "name": table["towers"][key]["name"].strip(),
            "jobs": table["towers"][key].get("jobs", []),
        }
        for key in data["towers"]
    ]


def _proxy_runs(snapshot):
    rewards = player(snapshot)["tower"]["reward"]
    runs = 0
    for key in ("higherItem", "lowerItem"):
        total, current = unsigned(rewards[key]["total"]), unsigned(rewards[key]["current"])
        if total <= 0:
            raise ValueError("保全周期奖励数据无效")
        per_run = max(1, total // 2)
        runs = max(runs, (total - current + per_run - 1) // per_run)
    return min(2, runs)


def plan_sss(snapshot, maps, *, cleared=(), fought=False, now=None):
    """Never mix battles and proxy. Re-plan after proof of a live 6/6 check."""
    if isinstance(maps, dict):
        maps = active_maps(maps, now)
    if not maps:
        raise ValueError("没有当前赛季保全地图")
    if len({t["season_id"] for t in maps}) != 1 or len({t["id"] for t in maps}) != len(maps):
        raise ValueError("保全赛季不一致或地图重复")
    result = []
    for tower in maps:
        base = {"season_id": tower["season_id"], "tower_id": tower["id"], "name": tower["name"]}
        selected = None
        for emergency in (False, True):
            mode = "emergency" if emergency else "standard"
            key = f"{tower['season_id']}:{tower['id']}:{mode}"
            if key in cleared:
                continue
            selected = selected or _job(snapshot, tower)
            action = base | {"emergency": emergency, "key": key}
            if selected is None:
                result.append(action | {"action": "check", "reason": "没有符合持有名单的保全作业"})
                continue
            doc, team = deepcopy(selected)
            if not emergency:
                for stage in doc["stages"]:
                    stage["retry_times"] = 0
            params = {
                "auto_restart": False,
                "loop_times": 1,
                "formation": True,
                "ignore_requirements": True,
                "formation_opers": team,
            }
            result.append(action | {"action": "combat", "document": doc, "params": params})
    if result or fought or snapshot.get("sss_proxy_shortage_today"):
        return result
    runs = _proxy_runs(snapshot)
    if not runs:
        return []
    return [
        {
            "action": "proxy",
            "runs": runs,
            "emergency": True,
            "season_id": maps[0]["season_id"],
            "tower_id": maps[0]["id"],
            "name": maps[0]["name"],
        }
    ]
