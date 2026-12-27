from copy import deepcopy
from datetime import datetime
from unittest import TestCase

from mfa.planning import audit_infrast, needs_audit, resolve_infrast, select_plan

DUE = datetime(2026, 12, 28, 12, 10)
POLICY = {
    "infrast": {"facility_order": ["Trade", "Mfg", "Dorm"]},
    "core": {"Infrast": {"continue_training": True, "replenish": True}},
}


def document(rooms, **extra):
    return {"plans": [{"rooms": rooms, **extra}]}


def snapshot(rooms, ts=120):
    return {"uid": "42", "rooms": rooms, "store_ts": ts}


def twice(decision, report, *, attempts=0):
    kwargs = {"finished_at": 115, "confirmed_at": 100.6, "attempts": attempts}
    first = audit_infrast(decision, report, now=125, **kwargs)
    return audit_infrast(decision, report, now=185, previous=first, **kwargs)


class InfrastTests(TestCase):
    def test_use_original_period_and_freeze(self):
        doc = {
            "plans": [
                {"rooms": {}, "period": [["19:40", "12:09"]]},
                {"rooms": {}, "period": [["12:10", "19:39"]]},
            ]
        }
        self.assertEqual(select_plan(doc, DUE.replace(hour=0)), 0)
        decision = resolve_infrast(POLICY, {}, DUE, doc)
        self.assertEqual(decision["params"]["plan_index"], 1)
        doc["plans"][0]["period"][0][1] = "12:10"
        with self.assertRaises(ValueError):
            select_plan(doc, DUE)
        self.assertEqual(select_plan(decision["document"], DUE), 1)
        self.assertFalse(needs_audit(resolve_infrast(POLICY, {}, DUE)))

    def test_expert_real_243_and_reserved_material(self):
        docs = dict.fromkeys(("normal", "three_gold", "sell_only"), document({}))
        docs["orundum"] = document(
            {
                "manufacture": [
                    {"product": item}
                    for item in ("Pure Gold", "Battle Record", "Pure Gold", "Originium Shard")
                ],
                "trading": [{"product": "LMD"}, {"product": "Orundum"}],
            }
        )
        report = {
            "cultivate": {
                "items": [{"id": "30012", "count": "138"}, {"id": "4001", "count": 100000}]
            },
            "player_info": {
                "building": {
                    "manufactures": [
                        {"formulaId": 1},
                        {"formulaId": 1},
                        {"formulaId": "2"},
                        {"formulaId": 3, "remain": 1},
                    ],
                    "tradings": [{"strategy": "O_GOLD"}, {"strategy": "O_DIAMOND"}],
                },
                "manufactureFormulaInfoMap": {
                    "1": {"itemId": "3003"},
                    "2": {"itemId": "2003"},
                    "3": {"itemId": "3141", "costs": [{"id": "30012"}]},
                },
            },
        }
        decision = resolve_infrast(POLICY, report, DUE, docs)
        self.assertEqual(decision["params"]["originium_shard_recipe"], "Orirock")
        report["cultivate"]["items"][0]["count"] = 137
        report["cultivate"]["items"].append({"id": "30062", "count": 121})
        decision = resolve_infrast(POLICY, report, DUE, docs)
        self.assertEqual(decision["params"]["originium_shard_recipe"], "Device")
        report["production"] = {"mode": "normal"}
        self.assertEqual(resolve_infrast(POLICY, report, DUE, docs)["production"], "three_gold")
        self.assertEqual(
            resolve_infrast(POLICY, report, DUE, docs, orundum=True)["production"], "orundum"
        )
        report["cultivate"]["items"][2]["count"] = 120
        decision = resolve_infrast(POLICY, report, DUE, docs, orundum=True)
        self.assertEqual(decision["production"], "three_gold")
        self.assertIn("材料不足", decision["reason"])

    def test_confirmation_precedes_finish_but_gap_must_persist_after_finish(self):
        decision = resolve_infrast(POLICY, {}, DUE, document({"trading": [{"operators": ["甲"]}]}))
        filled = snapshot({"trading": [["甲", "乙"]]}, 101)
        empty = snapshot({"trading": [[]]}, 108)
        kw = {"confirmed_at": 100, "finished_at": 115, "now": 130, "uid": "42"}
        self.assertEqual(audit_infrast(decision, filled, **kw)["status"], "passed")
        for report in (filled | {"store_ts": 100}, filled | {"uid": "other"}, {"uid": "42"}):
            self.assertEqual(audit_infrast(decision, report, **kw)["status"], "wait")
        old = audit_infrast(decision, empty, **kw)
        self.assertEqual(twice(decision, empty)["status"], "wait")
        self.assertEqual(audit_infrast(decision, filled, previous=old, **kw)["status"], "wait")
        new = empty | {"store_ts": 116}
        self.assertEqual(audit_infrast(decision, new, **kw, previous=old)["status"], "repair")
        early = audit_infrast(decision, new, **kw)
        self.assertEqual(
            audit_infrast(decision, new, previous=early, **(kw | {"now": 189}))["status"], "wait"
        )
        self.assertEqual(twice(decision, new)["status"], "repair")
        self.assertEqual(twice(decision, new, attempts=3)["status"], "blocked")
        self.assertEqual(
            audit_infrast(decision, empty, **(kw | {"now": 3715}))["status"], "timeout"
        )

    def test_degraded_copy_omits_side_effects_and_preserves_existing_workers(self):
        room = {
            "operators": ["甲", "乙", "丙"],
            "sort": True,
            "candidates": ["丁"],
            "product": "Pure Gold",
            "drones": True,
        }
        original = document(
            {"manufacture": [{"skip": True}, room, {"skip": True}]},
            drones={"enable": True},
            fiammetta={"enable": True},
        )
        decision = resolve_infrast(POLICY, {}, DUE, original)
        report = snapshot({"manufacture": [[], ["甲"], []]}) | {"trainee": "丙"}
        result = twice(decision, report)
        self.assertIn("训练占用", "".join(result["differences"]))
        repair = result["repair"]
        self.assertEqual(
            repair["document"],
            document(
                {
                    "manufacture": [
                        {"skip": True},
                        {"operators": ["甲", "乙"], "sort": True, "candidates": ["丁"]},
                    ]
                }
            ),
        )
        self.assertEqual(
            repair["params"],
            {
                "mode": 10000,
                "plan_index": 0,
                "facility": ["Mfg"],
                "continue_training": False,
                "replenish": False,
            },
        )
        self.assertEqual(decision["document"], original)
        report["rooms"]["manufacture"][1].append("乙")
        self.assertEqual(twice(decision, report)["status"], "blocked")
        report["trainee"] = None
        self.assertEqual(twice(decision, report)["status"], "repair")

    def test_groups_and_fixed_conflicts(self):
        groups = [
            {"name": "AB", "operators": ["甲", "乙"]},
            {"name": "CD", "operators": ["丙", "丁"]},
        ]
        doc = document(
            {
                "trading": [{"operators": ["甲", "未持有"]}, {"operators": ["甲"]}],
                "manufacture": [{"use_operator_groups": True, "operators": ["AB", "CD"]}],
            },
            groups=groups,
        )
        decision = resolve_infrast(POLICY, {}, DUE, doc)
        report = snapshot({"trading": [["甲"], []], "manufacture": [[]]})
        report["owned"] = ["甲", "乙", "丙", "丁"]
        result = twice(decision, report)
        self.assertIn("未持有", "".join(result["differences"]))
        self.assertIn("排班冲突", "".join(result["differences"]))
        self.assertEqual(result["repair"]["params"]["facility"], ["Mfg"])
        self.assertEqual(result["repair"]["document"]["plans"][0]["groups"], groups[1:])
        report["rooms"]["manufacture"] = [["丙", "丁"]]
        self.assertEqual(twice(decision, report)["status"], "blocked")

    def test_raw_observation_unordered_rooms(self):
        doc = document({"manufacture": [{"operators": ["甲"]}, {"operators": ["乙"]}]})
        decision = resolve_infrast(POLICY, {}, DUE, doc)
        report = {
            "player_info": {
                "status": {"storeTs": 120},
                "charInfoMap": {"a": {"id": "a", "name": "甲"}, "b": {"id": "b", "name": "乙"}},
                "chars": [{"charId": "a"}, {"charId": "b"}],
                "building": {"manufactures": [{"chars": []}, {"chars": [{"charId": "a"}]}]},
            }
        }
        result = twice(decision, report)
        self.assertEqual(result["repair"]["document"], doc)
        unowned = deepcopy(report)
        del unowned["player_info"]["chars"][1]
        self.assertEqual(twice(decision, unowned)["status"], "blocked")
        report["player_info"]["building"]["manufactures"][0]["chars"].append({"charId": "b"})
        self.assertEqual(twice(decision, report)["status"], "passed")
