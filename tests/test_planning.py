from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from mfa.planning import (
    cleared_stages,
    formation,
    inventory,
    plan_clearance,
    plan_fight,
    plan_processing,
    plan_recruit,
    plan_shop,
    plan_sss,
    recruit_params,
)

MON = int(datetime(2026, 12, 28, 4, tzinfo=timezone(timedelta(hours=8))).timestamp())


class FightTests(TestCase):
    def setUp(self):
        self.policy = {
            "inventory": {"materials": {"甲": 100, "乙": 150, "丙": "+inf"}},
            "fight": {"annihilation": False},
        }
        self.stages = [
            {"stage": f"EV-{i}", "item_id": str(i), "name": name, "unlocked": True}
            for i, name in enumerate("甲乙丙", 6)
        ]
        self.snapshot = {"inventory": {"6": 80, "7": 120, "8": 10}}

    def test_inventory_rejects_unobserved_and_malformed_counts(self):
        for data in (
            {},
            {"inventory": {"6": True}},
            {"inventory": {"6": -1}},
            {"inventory": {"6": 1.0}},
            {"inventory": {"6": "2.0"}},
            {"cultivate": {"items": [{"id": "x", "count": 2}] * 2}},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                inventory(data)

    def test_unlimited_medicine_bound_to_chosen_stage(self):
        params = plan_fight(self.policy, self.snapshot, self.stages, now=MON)[0]
        self.assertEqual(
            params, {"stage": "EV-8", "medicine": 2147483647, "medicine_expire_days": 2}
        )
        self.stages[2]["unlocked"] = False
        alternate = plan_fight(self.policy, self.snapshot, self.stages, now=MON)[0]
        self.assertEqual(
            alternate, {"stage": "EV-6", "drops": {"6": 20}, "medicine_expire_days": 2}
        )
        self.snapshot["inventory"]["6"] = 101
        self.snapshot["inventory"]["7"] = 150
        self.assertEqual(
            plan_fight(self.policy, self.snapshot, self.stages, now=MON)[0]["stage"], "1-7"
        )

    def test_direct_ignores_automatic_policy(self):
        direct = {"stage": "AP-5", "times": 1}
        policy = {"core": {"Fight": {"series": 3}}, "fight": {"direct": direct}}
        self.assertEqual(
            plan_fight(policy, None), [direct | {"series": 3, "medicine_expire_days": 2}]
        )

    def test_calendar_and_weekly_boundary(self):
        policy = {"inventory": {"purchase_certificates": 2}}
        snapshot = {
            "inventory": {},
            "player_info": {
                "status": {"storeTs": MON - 1},
                "campaign": {"reward": {"current": 1800, "total": 1800}},
            },
        }
        self.assertEqual([r["stage"] for r in plan_fight(policy, snapshot, now=MON - 1)], ["AP-5"])
        self.assertEqual(
            [r["stage"] for r in plan_fight(policy, snapshot, now=MON)], ["Annihilation", "AP-5"]
        )
        self.assertEqual(plan_fight(policy, snapshot, now=MON + 86400)[-1]["stage"], "1-7")

    def test_refill_requires_current_session_evidence(self):
        args = {"now": MON, "farmed": True, "claimed": True, "insufficient": True}
        self.assertIsNone(plan_shop(self.policy, self.snapshot, self.stages, **args)["refill"])
        self.policy["inventory"]["materials"] = {"T3": 0}
        for key in ("farmed", "claimed", "insufficient"):
            self.assertIsNone(
                plan_shop(self.policy, self.snapshot, self.stages, **(args | {key: False}))[
                    "refill"
                ]
            )
        refill = plan_shop(self.policy, self.snapshot, self.stages, **args)["refill"]
        self.assertEqual(refill["medicine"], 1)
        self.assertEqual(refill["stone"], 0)

    def test_processing_reserves_only_for_padding(self):
        snapshots = {
            "inventory": {"a": 8, "4001": 5},
            "operators": {"九色鹿": {"elite": 2}, "年": {"elite": 0}},
            "deer_causality": 30,
        }
        recipes = [
            {
                "item_id": "b",
                "name": "乙",
                "tier": "T2",
                "costs": {"a": 2, "4001": 1},
                "mood_cost": 1,
            }
        ]
        config = {
            "infrast": {
                "processing": {
                    "strategy": {"年": ["T2"]},
                    "nine_colored_deer": {"padding_materials": ["a"]},
                }
            },
            "inventory": {"materials": {"a": "+inf", "T2": "+inf"}},
        }
        planned = plan_processing(config, snapshots, recipes)
        self.assertEqual([(r["kind"], r["count"]) for r in planned], [("normal", 4)])
        config["inventory"]["materials"]["a"] = 5
        planned = plan_processing(config, snapshots, recipes)
        self.assertEqual(
            [(r["kind"], r["count"]) for r in planned], [("padding", 1), ("normal", 3)]
        )


class RecruitTests(TestCase):
    def setUp(self):
        self.snapshot = {
            "player_info": {
                "chars": [
                    {"charId": "robot", "potentialRank": 4},
                    {"charId": "char_155_tiger", "potentialRank": 1},
                ]
            },
            "cultivate": {"characters": [{"id": "robot"}]},
        }
        self.slot = {
            "slot": 1,
            "tags": ["先锋干员", "控场", "资深干员", "治疗", "召唤"],
            "can_submit": True,
            "options": [
                {
                    "level": 1,
                    "tags": ["先锋干员", "控场"],
                    "opers": [{"id": "robot", "name": "机械"}],
                },
                {
                    "level": 5,
                    "tags": ["资深干员"],
                    "opers": [{"id": "char_155_tiger", "name": "因陀罗"}],
                },
                {"level": 5, "tags": ["召唤"], "opers": [{"id": "new", "name": "梅尔"}]},
            ],
        }

    def test_authorization_before_priority_and_new(self):
        result = plan_recruit({}, self.snapshot, self.slot)
        self.assertEqual(result["unauthorized"], self.slot["options"][:1])
        self.snapshot["player_info"]["chars"][0]["potentialRank"] = 5
        result = plan_recruit({}, self.snapshot, self.slot)
        self.assertEqual(result["params"]["tags"], ["召唤"])
        policy = {"recruit": {"indra_vulcan": {"allow_skip_new": True}}}
        result = plan_recruit(policy, self.snapshot, self.slot)
        self.assertEqual(result["params"]["tags"], ["资深干员"])
        params = recruit_params(policy, self.snapshot)
        self.assertTrue(params["defer_rare"])
        self.assertEqual(params["maxed_operator_ids"], ["robot"])
        self.assertNotIn("recruitment_time", params)

    def test_preserve_precedence_and_slot_timing(self):
        policy = {"recruit": {"priority": [1, 5]}}
        self.assertEqual(plan_recruit(policy, self.snapshot, self.slot)["params"]["time"], 230)
        policy["core"] = {"Recruit": {"preserve_tags": ["治疗"]}}
        self.assertEqual(plan_recruit(policy, self.snapshot, self.slot)["action"], "preserve")
        self.snapshot["cultivate"]["characters"].append({"id": "missing"})
        with self.assertRaises(ValueError):
            recruit_params(policy, self.snapshot)


class CopilotTests(TestCase):
    def test_progress_and_actual_raid_id(self):
        rows = [
            {
                "stage_id": key,
                "stage": "EV-" + key,
                "activity_id": "act",
                "zone_id": "zone",
                "unlockCondition": [{"stageId": "one", "completeState": "PASS"}] if i else [],
            }
            for i, key in enumerate(["one", "two"])
        ]
        rows[1]["hardStagedId"] = "hard"
        snapshot = {
            "player_info": {
                "activity": [
                    {
                        "actId": "act",
                        "zones": [{"zoneId": "zone", "clearedStage": 1, "totalStage": 2}],
                    }
                ]
            }
        }
        self.assertEqual(cleared_stages(snapshot, rows), {"one"})
        self.assertEqual([r["stage_id"] for r in plan_clearance(snapshot, rows)], ["two", "hard"])
        rows[1]["unlockCondition"] = []
        self.assertEqual(cleared_stages(snapshot, rows), set())

    def test_distinct_group_assignment(self):
        job = {"groups": [{"opers": [{"name": "A"}, {"name": "B"}]}, {"opers": [{"name": "A"}]}]}
        result = formation(job, {"A": {"elite": 0}, "B": {"elite": 1}})
        self.assertEqual(result["groups"][0]["opers"], [{"name": "B"}])

    def test_standard_retry_clone_and_same_round_proxy_ban(self):
        fixed = [{"name": str(i)} for i in range(19)]
        doc = {
            "stage_name": "荒废灯塔",
            "type": "SSS",
            "equipment": ["A"] * 8,
            "stages": [{"retry_times": 2}],
            "opers": fixed,
            "tool_men": {"pioneer": 1},
        }
        maps = [{"id": "tower", "season_id": "season", "name": "荒废灯塔", "jobs": [doc]}]
        snapshot = {
            "operators": {op["name"]: {"elite": 2} for op in fixed + [{"name": "芬"}]},
            "tower": {
                "reward": {
                    "higherItem": {"current": 1, "total": 4},
                    "lowerItem": {"current": 2, "total": 6},
                }
            },
        }
        original = deepcopy(maps)
        plan = plan_sss(snapshot, maps)
        self.assertEqual([t["document"]["stages"][0]["retry_times"] for t in plan], [0, 2])
        self.assertEqual(maps, original)
        cleared = [t["key"] for t in plan]
        self.assertEqual(plan_sss(snapshot, maps, cleared=cleared, fought=True), [])
        self.assertEqual(plan_sss(snapshot, maps, cleared=cleared)[0]["runs"], 2)
