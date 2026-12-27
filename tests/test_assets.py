"""All data sources use an in-process HTTP transport, including the offline fallback."""

import json
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from PIL import Image, ImageDraw

from mfa.assets import Catalog
from mfa.assets.activities import stage_rows
from mfa.assets.navigation import NAVIGATION_URL, refresh_navigation
from mfa.assets.source import HOT, HOT_FILES
from mfa.config import write_json
from mfa.planning import plan_clearance, plan_fight, plan_shop

AID = "act55side"
COMMIT = "7" * 40
NOW = 1767225600
WINDOW = {
    "TimeZone": 8,
    "UtcStartTime": "2026/01/01 08:00:00",
    "UtcExpireTime": "2026/01/02 08:00:00",
}
HOT_DATA = {
    "Official": {
        "resourceCollection": {**WINDOW, "IsResourceCollection": True},
        "sideStoryStage": {
            "SS": {
                "Activity": {**WINDOW, "StageName": "时间啊，向前！"},
                "Stages": [
                    {"Value": "TL-6", "Drop": "30013"},
                    {"Value": "TL-6", "Drop": "搓玉效率 0.87"},
                ],
            }
        },
    }
}
PROFILE = {
    "player_info": {
        "activity": [
            {
                "actId": AID,
                "zones": [
                    {"zoneId": "z1", "clearedStage": 2, "totalStage": 3},
                ],
            }
        ]
    }
}
MAPPING = {
    AID: {
        "commit": COMMIT,
        "missions": ["panel/bg_mission.png", "panel/bg_mission_02.png"],
        "shop": ["panel/bg_shop.png", "panel/bg_shop_02.png"],
        "shop_banner": "shop/title/img_bkg.png",
    }
}


def game_tables():
    def stage(key, zone, code, parent=None, raid=None):
        return {
            "stageId": key,
            "zoneId": zone,
            "code": code,
            "difficulty": "NORMAL",
            "hardStagedId": raid,
            "isStoryOnly": "-ST-" in code,
            "unlockCondition": [{"stageId": parent, "completeState": "PASS"}] if parent else [],
        }

    return {
        "activity_table": {
            "zoneToActivity": {"z1": AID, "z2": AID},
            "basicInfo": {
                AID: {
                    "id": AID,
                    "name": "时间啊，向前！",
                    "startTime": NOW,
                    "endTime": NOW + 999,
                    "rewardEndTime": NOW + 1999,
                }
            },
            "missionData": [
                {"id": "m1", "missionGroup": AID, "description": "累计消耗<@color>100</>理智"}
            ],
            "activityTemplateMissionStyles": {
                AID: {"titleType": "COMMON", "bigRewardParamList": ["", "<@color>奖励</>"]}
            },
        },
        "stage_table": {
            "stages": {
                "plot": stage("plot", "z1", "TL-ST-1"),
                "battle": stage("battle", "z1", "TL-6", "plot"),
                "tail": stage("tail", "z1", "TL-ST-2", "battle"),
                "ex": stage("ex", "z2", "TL-EX-8", "battle", "raid"),
                "raid": stage("raid", "z2", "TL-EX-8", "ex") | {"difficulty": "FOUR_STAR"},
                "camp_r_1": {"name": "试验场"},
            }
        },
        "zone_table": {
            "zones": {"z1": {"zoneNameSecond": "“第一章”"}, "z2": {"zoneNameSecond": "第二章"}},
            "zoneValidInfo": {
                "z1": {"startTs": NOW, "endTs": NOW + 999},
                "z2": {"startTs": NOW + 600, "endTs": NOW + 999},
            },
        },
        "building_data": {"workshopFormulas": {}},
        "item_table": {"items": {"30013": {"name": "固源岩组", "rarity": "TIER_3"}}},
        "campaign_table": {
            "campaignRotateStageOpenTimes": [
                {"stageId": "camp_r_1", "startTs": NOW, "endTs": NOW + 999}
            ]
        },
        "climb_tower_table": {
            "seasonInfos": {"s1": {"towers": ["t1"], "startTs": NOW, "endTs": NOW + 999}},
            "towers": {"t1": {"name": "园区"}},
        },
    }


def sprite(light=False):
    image = Image.new("RGBA", (128, 64), "white" if light else "navy")
    draw = ImageDraw.Draw(image)
    draw.rectangle((16, 16, 111, 47), fill="black" if light else "white")
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def copilot(stage_id):
    return {"stage_name": stage_id, "opers": [], "actions": [], "difficulty": 3}


def tower_job():
    return {
        "stage_name": "园区",
        "type": "SSS",
        "equipment": ["A"] * 8,
        "strategy": "优选策略",
        "buff": "战地援护无人机",
        "stages": [{"retry_times": 1}],
    }


@pytest.fixture
def api():
    calls = []
    data = game_tables()

    def respond(request):
        url = request.url
        calls.append(url)
        if url.host == "api.maa.plus":
            if url.path.endswith("StageActivityV2.json"):
                return httpx.Response(200, json=HOT_DATA)
            if url.path.endswith("/resource/tasks.json"):
                return httpx.Response(200, json={"SS": {"next": []}})
        if url.host == "api.github.com":
            return httpx.Response(200, json={"object": {"type": "commit", "sha": COMMIT}})
        if str(url) == NAVIGATION_URL:
            return httpx.Response(200, json=MAPPING)
        if url.host == "raw.githubusercontent.com":
            assert f"/{COMMIT}/" in url.path
            if url.path.endswith(".png"):
                assert f"/assets/dyn/activity/[uc]{AID}/prefabs/" in url.path
                return httpx.Response(200, content=sprite("_02" in url.path))
            return httpx.Response(200, json=data[Path(url.path).stem])
        if url.host == "prts.maa.plus":

            def row(doc, id, owner="7661"):
                return {
                    "id": id,
                    "uploader_id": owner,
                    "content": json.dumps(doc),
                    "available": True,
                }

            if url.path == "/copilot/query":
                if url.params.get("document") == "园区":
                    candidates = [
                        row(tower_job(), 7, "other"),
                        row(tower_job(), 8),
                        row(tower_job() | {"strategy": ""}, 9),
                    ]
                else:
                    assert url.params["uploaderId"] == "7661"
                    stage_id = url.params["levelKeyword"]
                    assert stage_id in ("battle", "camp_r_1", "ex")
                    candidates = [
                        row(copilot(stage_id), 1 if stage_id == "battle" else 2),
                        row(copilot(stage_id), 3, "other"),
                        row(copilot("wrong"), 4),
                    ]
                payload = {"data": candidates}
            else:
                assert url.path in ("/copilot/get/1", "/copilot/get/2")
                identity = int(url.path[-1])
                payload = row(copilot("battle" if identity == 1 else "camp_r_1"), identity)
            return httpx.Response(200, json={"status_code": 200, "data": payload})
        raise AssertionError(f"Unexpected public source {url}")

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        yield client, calls, data


def test_refresh_publishes_game_and_official_hot_files(tmp_path, api):
    http, calls, _ = api
    catalog = Catalog(tmp_path, tmp_path / "core", http)
    assert not catalog.refresh(NOW)
    (hot,) = catalog.resources()
    assert (hot / HOT_FILES[0]).is_file() and (hot / HOT_FILES[1]).is_file()
    assert [str(u) for u in calls if u.host == "api.maa.plus"] == [f"{HOT}/{n}" for n in HOT_FILES]
    assert catalog.all_resources_open(NOW)
    assert not catalog.all_resources_open(NOW + 86400)
    assert catalog.recipes()["building_data"]["workshopFormulas"] == {}
    assert [j["id"] for j in catalog.maps(NOW)[0]["jobs"]] == [8, 7]
    assert catalog.maps(NOW + 1000) == []
    assert catalog.campaigns(NOW)[0]["stage_id"] == "camp_r_1"
    assert not catalog.campaigns(NOW + 1000)
    assert not any("camp_r_1" in str(url) for url in calls)
    assert catalog.rescue("camp_r_1")[0]["document"] == copilot("camp_r_1")
    rows = {r["stage_id"]: r for r in catalog.stages(PROFILE, NOW)}
    assert rows["battle"]["jobs"][0]["document"] == copilot("battle")
    assert rows["battle"]["unlocked"] and not rows["ex"]["unlocked"]
    assert rows["battle"]["mission_texts"] == ["累计消耗100理智"]
    assert rows["battle"]["mission_page_hints"] == ["奖励"]
    assert rows["battle"]["activity_labels"] == ["时间啊，向前！", "第一章", "第二章"]
    assert rows["ex"]["start_ts"] == NOW + 600
    assert rows["battle"]["efficiency"] == "0.87"
    assert not rows["plot"]["shop_required"] and rows["tail"]["shop_required"]
    assert rows["ex"]["raid_required"] and not rows["battle"]["recovery"]
    assert all(r["recovery"] for r in catalog.stages(PROFILE, NOW + 600))
    assert catalog.stages(PROFILE, NOW + 1000) and not catalog.stages(PROFILE, NOW + 2000)
    policy = {"inventory": {"materials": {"固源岩组": "+inf"}}, "fight": {"annihilation": False}}
    plan = plan_fight(policy, {"inventory": {}}, rows.values(), now=NOW)
    assert plan[0]["stage"] == "TL-6" and plan[0]["medicine"] == 2**31 - 1
    sources = catalog.navigation(AID)
    assert len(sources["missions"]) == len(sources["shop"]) == 8
    assert len(sources["shop_banner"]) == 4
    for name in sources["missions"]:
        assert name.startswith("custom-maa-planner/nav-")
        path = tmp_path / "cache/navigation/resource/template" / name
        assert Path(sources["templates"][name]) == path
        x, y, w, h = sources["rect_move"][name]
        with Image.open(path) as image:
            assert (w, h) == (1, 1) and max(image.getpixel((x, y))) >= 8
    calls.clear()
    assert not catalog.refresh(NOW)
    assert not any(u.host in ("prts.maa.plus", "raw.githubusercontent.com") for u in calls)


def test_partial_refresh_keeps_whole_previous_revision(tmp_path, api):
    http, _, _ = api
    catalog = Catalog(tmp_path, tmp_path / "core", http)
    assert not catalog.refresh(NOW)
    old_hot = catalog.resources()[0]

    def broken(request):
        url = request.url
        if url.host == "api.github.com":
            return httpx.Response(200, json={"object": {"type": "commit", "sha": "a" * 40}})
        if url.path.endswith("StageActivityV2.json"):
            return httpx.Response(200, json={"Official": {"sideStoryStage": {}}})
        if url.path.endswith("stage_table.json"):
            return httpx.Response(200, json={"stages": {}})
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(broken)) as failed:
        restarted = Catalog(tmp_path, tmp_path / "core", failed)
        messages = " ".join(restarted.refresh(NOW))
        assert (
            "活动热更失败" in messages
            and "游戏表失败" in messages
            and "导航映射更新失败" in messages
        )
        assert restarted.resources()[0] == old_hot
        assert restarted.all_resources_open(NOW)
        assert restarted.stages(PROFILE, NOW)[1]["stage"] == "TL-6"
        assert restarted.navigation(AID)["shop_banner"]
        assert not restarted.navigation("act1side")["missions"]


def test_navigation_role_failure_is_independent(tmp_path, api):
    http, _, _ = api
    directory = tmp_path / "cache/navigation"
    catalog = Catalog(tmp_path, tmp_path / "core", http)

    def incomplete(request):
        if str(request.url) == NAVIGATION_URL:
            return httpx.Response(200, json={AID: MAPPING[AID] | {"shop_banner": "../wrong.png"}})
        assert ".." not in request.url.path and "shop/title" not in request.url.path
        return httpx.Response(200, content=sprite("_02" in request.url.path))

    with httpx.Client(transport=httpx.MockTransport(incomplete)) as client:
        warnings = refresh_navigation(client, directory, catalog.core, NAVIGATION_URL, {AID})
        assert len(warnings) == 1 and "shop_banner" in warnings[0]
        report = catalog.navigation(AID)
        assert report["missions"] and report["shop"] and not report["shop_banner"]
        assert not refresh_navigation(http, directory, catalog.core, NAVIGATION_URL, {AID})
        previous = catalog.navigation(AID)
        refresh_navigation(client, directory, catalog.core, NAVIGATION_URL, {AID})
        assert catalog.navigation(AID) == previous


def test_rerun_requires_ex_8_and_uses_separate_progress():
    tables = game_tables()
    tables["activity_table"]["basicInfo"][AID]["isReplicate"] = True
    rows = stage_rows(tables, HOT_DATA["Official"], PROFILE, NOW)
    assert all(row["catalog_complete"] for row in rows)
    assert [row["stage"] for row in rows if row["shop_required"]] == ["TL-6"]
    assert [row["stage"] for row in rows if row["raid_required"]] == ["TL-EX-8"]
    assert rows[1]["unlocked"] and not rows[1]["cleared"]
    tables["stage_table"]["stages"]["ex"]["hardStagedId"] = None
    assert not any(
        r["catalog_complete"] for r in stage_rows(tables, HOT_DATA["Official"], PROFILE, NOW)
    )


def test_redemption_period_keeps_the_shop_but_cannot_start_an_event_battle():
    # Use a target that would otherwise cause unlimited medicine and a shop that still needs tokens.
    policy = {
        "inventory": {"materials": {"固源岩组": "+inf"}},
        "fight": {"annihilation": False, "priority": [], "fallback_stages": ["1-7"]},
    }
    now = NOW + 1000
    rows = stage_rows(game_tables(), HOT_DATA["Official"], PROFILE, now)
    assert rows and all(r["end_ts"] <= now < r["shop_end_ts"] for r in rows)
    assert not any(r["unlocked"] or r["recovery"] for r in rows)
    assert not plan_clearance(PROFILE, rows, now=now)
    stock = {"inventory": {}}
    assert plan_fight(policy, stock, rows, now=now, shop_needed=True) == [
        {"stage": "1-7", "medicine_expire_days": 2}
    ]
    assert (
        plan_shop({}, stock, rows, now=now, insufficient=True, claimed=True, farmed=True)["refill"]
        is None
    )
    assert not stage_rows(game_tables(), HOT_DATA["Official"], PROFILE, NOW + 2000)


def test_bundled_navigation_without_a_cache_is_bound_to_one_activity(tmp_path, api):
    from mfa.assets.navigation import prepare_navigation

    client, _, _ = api
    core = tmp_path / "core"
    assert not prepare_navigation(client, core / "navigation", MAPPING, {AID})
    catalog = Catalog(tmp_path, core, None)
    assert catalog.navigation(AID)["missions"]
    assert catalog.navigation(AID)["shop_banner"]
    assert not catalog.navigation("act55sre")["templates"]


def test_offline_package_fallback(tmp_path):
    core = tmp_path / "core"
    write_json(core / "hot" / HOT_FILES[0], HOT_DATA)
    write_json(core / "hot" / HOT_FILES[1], {})
    for name, doc in game_tables().items():
        write_json(core / "game" / (name + ".json"), doc)
    write_json(core / "copilot" / "manual.json", copilot("battle"))
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as client:
        catalog = Catalog(tmp_path, core, client)
        assert catalog.refresh(NOW)
        assert catalog.resources() == [core / "hot"]
        assert catalog.stages(PROFILE, NOW)[1]["jobs"][0]["document"] == copilot("battle")


def test_local_mapping_validator(tmp_path, capsys):
    from mfa.assets.__main__ import check

    mapping = MAPPING[AID]
    for key in [*mapping["shop"], *mapping["missions"], mapping["shop_banner"]]:
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(sprite("_02" in key))
    check(mapping, tmp_path)
    assert len(capsys.readouterr().out.splitlines()) == 5
    with pytest.raises(ValueError, match="commit"):
        check(mapping | {"commit": "cn"}, tmp_path)
    with pytest.raises(ValueError, match="路径无效"):
        check(mapping | {"missions": ["../image.png"]}, tmp_path)
    (tmp_path / mapping["shop_banner"]).write_bytes(b"not an image")
    with pytest.raises(OSError):
        check(mapping, tmp_path)


def test_corrupt_anchor_cannot_be_sent_to_core(tmp_path, api):
    http, _, _ = api
    catalog = Catalog(tmp_path, tmp_path / "core", http)
    assert not catalog.refresh(NOW)
    index = tmp_path / "cache/navigation" / f"{AID}.json"
    data = json.loads(index.read_bytes())
    first = next(iter(data["missions"]))
    for anchor in ([-1, 0, 1, 1], [0, 0, 9, 9], [True, 0, 1, 1], [0, 10000, 1, 1], None):
        data["missions"][first] = anchor
        write_json(index, data)
        nav = catalog.navigation(AID)
        assert first not in nav["missions"]
        assert len(nav["missions"]) == 7
        assert nav["shop"] and nav["shop_banner"]
