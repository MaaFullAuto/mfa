"""Exercise whole SQLite transitions against an injected clock. No account or emulator needed."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mfa.scheduler import Scheduler, merge, validate_config


def atom(account, *tasks, **options):
    return {"kind": "atom", "account": account, "tasks": list(tasks), **options}


def seq(*items):
    return {"kind": "seq", "items": list(items)}


def queue(*items):
    return {"kind": "queue", "items": list(items)}


# Unix 0 is 08:00 Shanghai. A and B share one emulator, C has its own.
SHIFT = {**atom("A", "infrast"), "id": "shift", "times": ["08:00", "16:00"]}
PROFILES = {"A": {"device": "shared"}, "B": {"device": "SHARED"}, "C": {}}


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "state.db"
        self.open()

    def open(self, now=0, schedules=(), profiles=PROFILES, policy=None):
        self.s = Scheduler(self.path)
        self.addCleanup(self.s.close)
        self.s.configure(profiles, schedules, now, policy)

    def submit(self, node, now=0, **options):
        return self.s.submit({"node": node, **options}, now)

    def one(self, now=0):
        jobs = self.s.tick(now)
        self.assertEqual(len(jobs), 1)
        return jobs[0]

    def finish(self, job, outcome="succeeded", now=0):
        if outcome == "succeeded":
            for task in self.s.get(job["occurrence_id"])["remaining"]:
                self.s.complete_task(job["attempt_id"], task)
        self.s.finish(job["attempt_id"], outcome, now)

    def test_waiting_queue_peer_releases_device_but_seq_waits_until_exhaustion(self):
        self.submit(seq(queue(atom("A", "infrast"), atom("B", "infrast")), atom("C", "rewards")))
        first = self.one()
        self.finish(first, "snapshot_unavailable")
        self.assertEqual(self.s.alerts()[0]["at"], 0)
        second = self.one()
        self.assertEqual(second["account"], "B")
        self.finish(second)
        self.s.close()
        self.open(200)
        for due in (300, 900, 1800):
            self.assertEqual(self.s.tick(due - 1), [])
            retry = self.one(due)
            self.assertEqual(retry["occurrence_id"], first["occurrence_id"])
            self.finish(retry, "snapshot_unavailable", due)
        self.assertEqual(self.one(1800)["account"], "C")
        failed = self.s.get(first["occurrence_id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(len(failed["attempts"]), 4)
        self.assertEqual(
            [a["kind"] for a in self.s.alerts()], ["retry_exhausted", "snapshot_unavailable"]
        )

    def test_cancel_a_future_leaf_then_a_waiting_retry_preserves_other_accounts(self):
        plan = seq(*(queue(*(atom(a, t) for a in "ABC")) for t in ("infrast", "rewards")))
        run = self.submit(plan)["run"]
        a, c = self.s.tick(0)
        self.finish(a, "snapshot_unavailable")
        self.finish(c)
        self.finish(self.one())
        late = run["root"]["items"][1]["items"][0]
        self.s.stop(late["occurrence_id"], 10)
        self.assertEqual(self.s.tick(10), [])
        self.s.stop(a["occurrence_id"], 11)
        self.assertEqual([j["account"] for j in self.s.tick(11)], ["B", "C"])
        self.assertEqual(self.s.status("A")["occurrences"], [])

    def test_queue_of_sequences_progresses_independently_and_batch_stop_wins(self):
        plan = queue(
            seq(atom("A", "infrast"), atom("A", "fight")),
            seq(atom("C", "infrast"), atom("C", "fight")),
        )
        run = self.submit(plan)["run_id"]
        a, c = self.s.tick(0)
        self.finish(c)
        c2 = self.one()
        self.assertEqual(c2["tasks"], ["fight"])
        self.s.cancel_run(run, 1)
        self.assertCountEqual(self.s.stop_requests(), [a["attempt_id"], c2["attempt_id"]])
        for j in (a, c2):
            with self.assertRaises(InterruptedError):
                self.s.start_task(j["attempt_id"], j["tasks"][0])
            self.finish(j, "interrupted", 2)
        self.assertEqual(self.s.tick(3), [])
        self.assertEqual(self.s.detail(run)["run"]["status"], "cancelled")

    def test_repair_preempts_only_after_release_then_resumes_original_progress(self):
        self.submit(atom("A", "credit", "roguelike"), interruptible=True)
        a = self.one()
        self.s.complete_task(a["attempt_id"], "credit")
        self.submit(atom("B", "fight"), 1, preempt=False)
        self.assertEqual(self.s.tick(1), [])
        self.assertEqual(self.s.stop_requests(), [])
        decision = {"plan_index": 3}
        self.s.enqueue_repair("B", decision, 2)
        self.assertEqual(self.s.tick(2), [])
        self.assertEqual(self.s.stop_requests(), [a["attempt_id"]])
        self.assertEqual(self.s.tick(3), [])
        self.finish(a, "interrupted", 4)
        b = self.one(4)
        self.assertEqual(b["trigger"], "audit_repair")
        self.assertEqual(b["progress"]["infrast"], decision)
        self.finish(b, now=5)
        resumed = self.one(5)
        self.assertEqual(resumed["tasks"], ["roguelike"])
        self.assertEqual(resumed["occurrence_id"], a["occurrence_id"])
        with self.assertRaises(ValueError):
            self.finish(a, "failed", 5)

    def test_undispatched_direct_can_resume_but_uncertain_direct_never_replays(self):
        direct = {"fight": {"direct": {"stage": "AP-5", "times": 5}}}
        self.submit(atom("A", "fight", "credit", policy=direct))
        first = self.one()
        self.finish(first, "interrupted")
        attempt = self.one()
        self.assertEqual(attempt["tasks"], ["fight", "credit"])
        self.s.start_task(attempt["attempt_id"], "fight")
        self.s.close()
        self.open(6)
        self.assertEqual(self.s.tick(6), [])  # a surviving worker may still own that device
        self.s.recover(6)
        remaining = self.one(6)
        self.assertEqual(remaining["tasks"], ["credit"])
        self.finish(remaining, now=7)
        details = self.s.get(first["occurrence_id"])
        self.assertEqual(details["status"], "failed")
        self.assertEqual(details["business_results"][0], {"kind": "fight", "status": "failed"})
        self.assertEqual(self.s.alerts()[0]["kind"], "direct_fight_uncertain")

    def test_retry_now_retains_evidence_and_skips_completed_business(self):
        self.submit(atom("C", "fight", "recruit", "credit", "rewards"))
        first = self.one()
        for task in ("fight", "recruit"):
            self.s.start_task(first["attempt_id"], task)
            self.s.complete_task(first["attempt_id"], task)
        self.finish(first, "retry")
        self.s.retry_now(first["occurrence_id"], 10)
        self.assertEqual(self.one(10)["tasks"], ["credit", "rewards"])
        self.assertEqual(self.s.get(first["occurrence_id"])["retry_number"], 1)

    def test_recovery_retains_combat_authorization_and_decision(self):
        self.submit(atom("C", "infrast", "sss"))
        first = self.one()
        self.s.checkpoint(first["attempt_id"], "infrast", {"plan": ["assigned"]})
        self.s.complete_task(first["attempt_id"], "infrast")
        self.s.start_task(first["attempt_id"], "sss")
        self.s.mark_sss_combat(first["attempt_id"])
        self.s.close()
        self.open(30)
        self.s.recover(30)
        resumed = self.one(30)
        self.assertTrue(resumed["sss_combat"])
        self.assertEqual(resumed["tasks"], ["sss"])
        self.assertEqual(resumed["progress"]["infrast"], {"plan": ["assigned"]})

    def test_latest_due_shift_per_account_preserves_other_business_and_period(self):
        lunch = {
            **queue(atom("A", "infrast", "credit"), atom("C", "infrast")),
            "id": "lunch",
            "times": ["12:10"],
        }
        afternoon = {**SHIFT, "times": ["15:40", "19:40"]}
        self.s.configure(PROFILES, [lunch, afternoon], 0)
        self.s.close()
        self.open(8 * 3600 + 600, [lunch, afternoon])  # 16:10
        jobs = {j["account"]: j for j in self.s.tick(8 * 3600 + 600)}
        self.assertEqual(jobs["A"]["due_at"], 7 * 3600 + 2400)
        self.assertEqual(jobs["C"]["due_at"], 4 * 3600 + 600)
        self.finish(jobs["A"], now=30000)
        self.assertEqual(self.one(30000)["tasks"], ["credit"])
        self.assertEqual(self.s.upcoming()[0]["due_at"], 11 * 3600 + 2400)

    def test_same_schedule_offline_does_not_lend_old_approval_to_later_cycle(self):
        self.s.configure(PROFILES, [SHIFT], -1)
        self.submit(atom("B", "roguelike"), -1, after_schedule_id="shift")
        late = self.one(30000)
        self.assertEqual(late["due_at"], 28800)
        self.finish(late, now=30000)
        self.assertEqual(self.s.tick(30000), [])
        self.assertEqual(self.s.runs()["hooks"], [])

    def test_skip_removes_hooks_and_postpone_preserves_hook_through_restart(self):
        self.s.configure(PROFILES, [SHIFT], -1)
        for a in ("A", "B"):
            self.submit(atom(a, "roguelike"), -1, after_schedule_id="shift", expected_slot=0)
        with self.assertRaises(ValueError):
            self.s.skip("shift", -1, 99)
        self.s.skip("shift", -1, 0)
        self.assertEqual(self.s.runs()["hooks"], [])
        self.submit(atom("C", "credit"), 1, after_schedule_id="shift")
        self.s.postpone("shift", 29000, 1, 28800)
        self.s.close()
        self.open(28800, [SHIFT])
        self.assertEqual(self.s.upcoming()[0]["hooks"][0]["due_at"], 29000)
        self.assertEqual(self.s.tick(28999), [])
        shifted = self.one(29000)
        self.assertEqual(shifted["due_at"], 28800)
        self.finish(shifted, now=29000)
        self.assertEqual(self.one(29001)["tasks"], ["credit"])
        self.assertEqual(self.s.runs()["hooks"], [])

    def test_policy_resolved_at_first_dispatch_then_pinned(self):
        self.submit(
            atom("A", "roguelike", policy={"roguelike": {"allow_abandon": True}}), scheduled_at=500
        )
        self.s.configure(
            {"A": {"device": "shared", "policy": {"roguelike": {"theme": "A"}}}},
            [],
            5,
            policy={"roguelike": {"allow_abandon": False, "theme": "global"}},
        )
        self.assertEqual(self.s.tick(499), [])
        job = self.one(500)
        self.assertEqual(job["policy"]["roguelike"], {"allow_abandon": True, "theme": "A"})
        self.finish(job, "retry", 500)
        self.s.configure(PROFILES, [], 510, policy={"roguelike": {"theme": "new"}})
        self.assertEqual(self.one(800)["policy"], job["policy"])
        self.assertNotIn("policy", self.s.runs()["runs"][0]["root"])

    def test_idempotency_and_changed_binding(self):
        options = {"scheduled_at": 20, "idempotency_key": "daily-rewards"}
        first = self.submit(atom("A", "rewards"), **options)
        self.s.close()
        self.open(10, profiles={"A": {"device": "shared", "character_uid": "changed"}})
        self.assertEqual(self.submit(atom("A", "rewards"), **options), first)
        with self.assertRaises(ValueError):
            self.submit(atom("A", "recruit"), **options)
        self.assertEqual(self.s.tick(20), [])
        self.assertEqual(self.s.alerts()[0]["kind"], "binding_changed")

    def test_one_device_owner_across_threads(self):
        self.submit(atom("A", "credit"))
        self.submit(atom("B", "credit"))
        with ThreadPoolExecutor(max_workers=8) as pool:
            batches = list(pool.map(self.s.tick, [0] * 16))
        self.assertEqual(sum(map(len, batches)), 1)

    def test_validation_and_refs(self):
        self.s.configure(PROFILES, [{**SHIFT, "times": [], "interruptible": True}], 0)
        run = self.submit({"kind": "ref", "schedule": "shift"})["run"]
        self.assertTrue(run["root"]["interruptible"])
        for bad in (
            {"kind": "ref", "id": "x", "schedule": "x"},
            {**SHIFT, "times": ["24:00"]},
            {**SHIFT, "policy": {}},
            {**SHIFT, "tasks": ["unknown"]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_config(PROFILES, [bad])
        for direct in ({"stage": ""}, {"stage": "AP-5", "times": False}):
            with self.assertRaises(ValueError):
                self.submit(atom("A", "fight", policy={"fight": {"direct": direct}}))
        self.assertEqual(
            merge(
                {"infrast": {"file": "a"}, "recruit": {"priority": [5, 6]}},
                {"infrast": {"plans": {"x": "y"}}, "recruit": {"priority": [1]}},
            ),
            {"infrast": {"plans": {"x": "y"}}, "recruit": {"priority": [1]}},
        )

    def test_clean_worker_exit_does_not_cover_missing_receipts(self):
        self.submit(atom("A", "credit", "rewards"))
        first = self.one()
        self.s.complete_task(first["attempt_id"], "credit", status="skipped")
        self.s.finish(first["attempt_id"], "succeeded", 10)
        result = self.s.get(first["occurrence_id"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["attempts"][0]["status"], "failed")
        self.assertEqual(result["remaining"], ["rewards"])
        self.assertEqual(result["business_results"], [{"kind": "credit", "status": "skipped"}])

    def test_workshop_is_frozen_once_and_failure_does_not_cancel_the_shift(self):
        policy = {"infrast": {"processing": {"strategy": {"年": ["T5"]}}}}
        self.s.configure(PROFILES, [SHIFT], 0, policy)
        job = self.one()
        self.assertEqual(job["tasks"], ["processing", "infrast"])
        aid = job["attempt_id"]
        self.s.start_task(aid, "processing")
        self.s.fail_task(aid, "processing", "无法确认加工")
        self.s.start_task(aid, "infrast")
        self.s.checkpoint(aid, "infrast", {"chosen": 2})
        self.finish(job, "retry", 10)
        self.s.close()
        self.open(310, [SHIFT], policy=policy)
        retry = self.one(310)
        self.assertEqual(retry["tasks"], ["infrast"])
        self.assertEqual(retry["progress"]["infrast"], {"chosen": 2})
        self.finish(retry, now=311)
        result = self.s.get(job["occurrence_id"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["attempts"][0]["business_results"][0]["reason"], "无法确认加工")
        self.assertEqual(result["business_results"][-1]["status"], "succeeded")
        self.s.enqueue_repair("A", {"original": 2}, 312)
        self.assertEqual(self.one(312)["tasks"], ["infrast"])

    def test_interrupted_workshop_never_spends_twice(self):
        self.submit(atom("A", "infrast", "processing"))
        first = self.one()
        self.assertEqual(first["tasks"], ["processing", "infrast"])
        self.s.start_task(first["attempt_id"], "processing")
        self.s.recover(1)
        self.assertEqual(self.one(1)["tasks"], ["infrast"])
        self.assertEqual(self.s.alerts()[0]["kind"], "processing_uncertain")

    def test_queue_retry_moves_nested_branch_to_back_even_if_retried_immediately(self):
        self.submit(queue(seq(atom("A", "credit"), atom("A", "fight")), atom("B", "recruit")))
        first = self.one()
        self.finish(first, "retry")
        self.s.retry_now(first["occurrence_id"], 10)
        self.s.close()
        self.open(11)
        peer = self.one(11)
        self.assertEqual(peer["account"], "B")
        self.finish(peer, now=12)
        self.assertEqual(self.one(12)["occurrence_id"], first["occurrence_id"])

    def test_explicit_tail_keeps_its_place_among_later_interruptible_runs(self):
        self.submit(atom("B", "fight"), 1, preempt=False)
        self.submit(atom("A", "roguelike"), 2, interruptible=True)
        self.assertEqual(self.one(2)["account"], "B")

    def test_cancel_wins_over_preemption_after_restart(self):
        self.submit(atom("A", "roguelike"), interruptible=True)
        first = self.one()
        self.submit(atom("B", "rewards"), 1, scheduled_at=10, preempt=True)
        self.assertEqual(self.s.tick(9), [])
        self.assertFalse(self.s.stop_requests())
        self.assertEqual(self.s.tick(10), [])
        self.assertEqual(self.s.stop_requests(), [first["attempt_id"]])
        self.s.stop(first["occurrence_id"], 11)
        self.s.close()
        self.open(12)
        self.s.recover(12)
        self.finish(self.one(12), now=13)
        self.assertFalse(self.s.tick(13))
        self.assertEqual(self.s.get(first["occurrence_id"])["status"], "cancelled")

    def test_daily_clock_catches_up_to_latest_midnight_after_multiple_days(self):
        rule = {**SHIFT, "times": ["23:59", "00:02"]}
        self.s.configure(PROFILES, [rule], 57539)
        self.assertEqual(self.s.upcoming()[0]["due_at"], 57540)
        self.s.close()
        now = 2 * 86400 + 57720
        self.open(now, [rule])
        job = self.one(now)
        self.assertEqual(job["due_at"], now)
        self.finish(job, now=now)
        self.s.configure(PROFILES, [{**rule, "times": ["23:59", "00:02", "23:58"]}], now)
        self.assertEqual(self.s.tick(now), [])
        self.assertEqual(self.s.upcoming()[0]["due_at"], 3 * 86400 + 57480)

    def test_late_postponement_cannot_replace_a_completed_newer_shift(self):
        early = {**atom("A", "processing", "infrast", "credit"), "id": "am", "times": ["08:00"]}
        late = {**SHIFT, "times": ["16:00"]}
        self.s.configure(PROFILES, [early, late], -1)
        self.s.postpone("am", 36000, -1, 0)
        self.finish(self.one(28800), now=30000)
        self.s.close()
        self.open(36000, [early, late])
        old = self.one(36000)
        self.assertEqual(old["tasks"], ["credit"])
        self.assertEqual(
            [r["kind"] for r in self.s.get(old["occurrence_id"])["business_results"]],
            ["processing", "infrast"],
        )

    def test_new_cycle_stops_investment_then_preserves_other_old_business(self):
        rule = {
            "id": "invest",
            "times": ["08:00", "09:00"],
            **atom("A", "roguelike", "credit", interruptible=True),
        }
        self.s.configure(PROFILES, [rule], 0)
        job = self.one()
        self.s.start_task(job["attempt_id"], "roguelike")
        self.assertEqual(self.s.tick(3600), [])
        self.assertEqual(self.s.stop_requests(), [job["attempt_id"]])
        self.finish(job, "interrupted", 3601)
        newer = self.one(3601)
        self.assertEqual(newer["due_at"], 3600)
        self.finish(newer, now=3602)
        self.assertEqual(self.one(3602)["tasks"], ["credit"])

    def test_new_shift_retires_queued_repair_before_dispatch(self):
        self.s.configure(PROFILES, [SHIFT], -1)
        repair = self.s.enqueue_repair("A", {"original": 1}, -1)
        self.assertEqual(self.one()["trigger"], "scheduled")
        self.assertEqual(self.s.detail(repair["run_id"])["run"]["status"], "cancelled")

    def test_changed_instance_blocks_even_the_last_admission_step(self):
        self.submit(atom("A", "credit"))
        job = self.one()
        self.s.configure({"A": {"device": "shared", "instance": "other"}}, [], 1)
        with self.assertRaises(InterruptedError):
            self.s.start_task(job["attempt_id"], "credit")
        self.s.tick(1)
        self.assertEqual(self.s.stop_requests(), [job["attempt_id"]])
        self.finish(job, "interrupted", 2)
        self.assertEqual(self.s.tick(2), [])

    def test_hook_and_reservation_replays_are_idempotent_even_after_cancellation(self):
        self.s.configure(PROFILES, [SHIFT], -1)
        args = {"after_schedule_id": "shift", "expected_slot": 0, "idempotency_key": "one"}
        receipt = self.submit(atom("A", "credit"), -1, **args)
        self.s.skip("shift", -1)
        self.assertEqual(self.submit(atom("A", "credit"), 10, **args), receipt)
        self.assertEqual(self.s.runs()["hooks"], [])
        manual = {"idempotency_key": "two", "scheduled_at": 100}
        receipt = self.submit(atom("B", "rewards"), **manual)
        self.s.cancel_run(receipt["run_id"], 1)
        self.assertEqual(self.submit(atom("B", "rewards"), 110, **manual), receipt)
        self.assertEqual(self.s.tick(110), [])
        for options in (
            {"scheduled_at": True},
            {"scheduled_at": None},
            {"scheduled_at": 0},
            {"scheduled_at": 10**50},
            {"scheduled_at": 1, "after_schedule_id": "shift"},
            {"idempotency_key": " "},
            {"idempotency_key": "日" * 67},
            {"scheduled_At": 100},
            {"after_schedule_id": None},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.submit(atom("A", "rewards"), **options)

    def test_history_pages_by_completion_time_and_discards_frozen_inputs(self):
        options = {"scheduled_at": 20, "idempotency_key": "one"}
        node = atom("A", "credit", policy={"inventory": {"secret_test_marker": 1}})
        reserved = self.submit(node, **options)
        self.submit(atom("B", "rewards"))
        b = self.one()
        self.finish(b, now=2)
        self.submit(atom("A", "rewards"), 2)
        a = self.one(2)
        self.finish(a, now=2)
        job = self.one(20)
        self.s.checkpoint(job["attempt_id"], "data", "secret_test_marker")
        self.finish(job, now=21)
        self.assertEqual(self.submit(node, 30, **options), reserved)
        history = self.s.history(1)
        self.assertEqual(history[0]["run_id"], job["run_id"])
        other = self.s.history(before=job["run_id"])
        self.assertEqual([r["run_id"] for r in other], [a["run_id"], b["run_id"]])
        self.assertEqual(self.s.history(profile="B"), other[1:])
        self.assertEqual(self.s.history(profile="A", before=job["run_id"]), other[:1])
        self.assertNotIn("secret_test_marker", "\n".join(self.s._db.iterdump()))

    def test_attempt_cleanup_ignores_live_workers_and_retains_retry_records(self):
        self.submit(atom("A", "credit"))
        first = self.one()
        self.finish(first, "retry", 5)
        self.one(305)
        self.assertEqual(
            list(self.s.finished_attempts()),
            [{"id": first["attempt_id"], "status": "retry", "finished_at": 5}],
        )

    def test_forget_profile_refuses_active_work_and_prunes_only_its_history(self):
        self.s.configure(PROFILES, [{**SHIFT, "times": ["16:00"]}], 0)
        hook = {"after_schedule_id": "shift", "idempotency_key": "hook"}
        self.submit(atom("A", "credit"), **hook)
        self.submit(queue(atom("A", "credit"), atom("B", "credit")), idempotency_key="one")
        first = self.one()
        self.finish(first, "failed")
        second = self.one()
        with self.assertRaises(ValueError):
            self.s.forget_profile("A")
        self.finish(second, now=1)
        reservation = self.submit(atom("A", "credit"), 1, scheduled_at=100)
        with self.assertRaises(ValueError):
            self.s.check_forget_profile("A")
        self.s.cancel_run(reservation["run_id"], 2)
        self.assertEqual(self.s.forget_profile("A"), [first["attempt_id"]])
        self.assertEqual(self.s.history(profile="A"), [])
        self.assertEqual(self.s.alerts(), [])
        self.assertEqual(self.s.runs()["hooks"], [])
        self.assertEqual(self.s.history(profile="B")[0]["status"], "succeeded")
        self.assertEqual(self.s.get(second["occurrence_id"])["status"], "succeeded")
        self.submit(atom("B", "rewards"), 3, idempotency_key="one")
        self.submit(atom("B", "credit"), 3, **hook)

    def test_repeated_slot_edits_retry_and_stop_do_not_change_later_work(self):
        self.s.configure(PROFILES, [SHIFT], -1)
        postponed = self.s.postpone("shift", 60, -1, 0, "postpone")
        self.s.close()
        self.open(0, [SHIFT])
        self.assertEqual(self.s.postpone("shift", 60, 0, 0, "postpone"), postponed)
        skipped = self.s.skip("shift", 0, idempotency_key="skip")
        self.assertEqual(self.s.skip("shift", 1, idempotency_key="skip"), skipped)
        self.assertEqual(self.s.upcoming()[0]["due_at"], 28800)
        with self.assertRaises(ValueError):
            self.s.postpone("shift", 29000, 1, 28800, "skip")
        self.submit(atom("B", "rewards"), 1)
        job = self.one(1)
        occ = job["occurrence_id"]
        self.finish(job, "retry", 1)
        receipt = self.s.retry_now(occ, 2, "retry")
        self.finish(self.one(2), "retry", 2)
        self.assertEqual(self.s.retry_now(occ, 3, "retry"), receipt)
        self.assertEqual(self.s.get(occ)["due_at"], 602)
        self.assertEqual(self.s.stop(occ, 4), self.s.stop(occ, 5))
        self.assertEqual(self.s.cancel_run(job["run_id"], 6)["finished_at"], 4)

    def test_deer_workshop_is_added_once_and_skip_is_preserved(self):
        processing = {"nine_colored_deer": {"padding_materials": ["A"]}}
        self.s.configure(PROFILES, [SHIFT], 0, {"infrast": {"processing": processing}})
        job = self.one()
        self.assertEqual(job["tasks"], ["processing", "infrast"])
        self.s.complete_task(job["attempt_id"], "processing", status="skipped")
        self.finish(job, "interrupted", 1)
        self.assertEqual(self.one(1)["tasks"], ["infrast"])

    def test_failed_business_and_successful_shift_finish_same_attempt_as_failed(self):
        self.submit(atom("A", "processing", "infrast"))
        job = self.one()
        self.s.fail_task(job["attempt_id"], "processing", "材料未知")
        self.s.start_task(job["attempt_id"], "infrast")
        self.finish(job, now=3)
        result = self.s.get(job["occurrence_id"])
        self.assertEqual(result["attempts"][0]["status"], "failed")
        self.assertEqual(result["reason"], "材料未知")
        self.assertEqual(self.s.history()[0]["status"], "failed")

    def test_simultaneous_submission_and_timestamp_tie_do_not_duplicate_work(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(
                pool.map(
                    lambda _: self.submit(atom("A", "credit"), idempotency_key="once"), range(8)
                )
            )
        self.assertEqual(len({r["run_id"] for r in receipts}), 1)
        self.finish(self.one())
        self.s.configure(PROFILES, [SHIFT, {**SHIFT, "id": "other"}], 0)
        self.finish(self.one(), now=1)
        self.assertEqual(self.s.tick(1), [])
        self.assertEqual(self.s.history()[0]["status"], "succeeded")
        self.assertEqual(self.s.history()[1]["status"], "skipped")
