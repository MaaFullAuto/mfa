"""Real controller, SQLite, planner and fake native boundary. No network or emulator."""

import json
from unittest.mock import Mock

import pytest

from mfa.daemon import Daemon
from mfa.skland import ServiceError


@pytest.fixture
def controller(tmp_path):
    (tmp_path / "config.toml").write_text('[[devices]]\nname = "shared"\ntype = "mumu"\n')
    (tmp_path / "profiles").mkdir()
    (tmp_path / "auth").mkdir()
    for index, name in enumerate(("A", "B"), 1):
        (tmp_path / "profiles" / f"{name}.toml").write_text(
            f'name = "{name}"\ndevice = "shared"\ncharacter_uid = "{index}"\n'
        )
        (tmp_path / "auth" / f"{name}.json").write_text(
            json.dumps({"character_uid": str(index), "phone": str(index) * 11})
        )
    catalog = Mock()
    catalog.resources.return_value = []
    d = Daemon(
        tmp_path,
        tmp_path,
        clock=lambda: 1700000000,
        devices=Mock(),
        catalog=catalog,
        session=Mock(),
        http=Mock(),
    )
    d.accounts.perform = Mock(side_effect=ServiceError("暂不可用"))
    try:
        yield d
    finally:
        d.close()


def run(d, tasks, policy=None):
    node = {"kind": "atom", "account": "A", "tasks": tasks, "policy": policy or {}}
    run = d.call("schedule.run", {"node": node})
    d.tick(services=False)
    for _, _, future in list(d.active.values()):
        future.result(timeout=2)
    d.tick(services=False)
    return d.call("runs.detail", {"run_id": run["run_id"]})["occurrences"][0]


def test_one_login_drives_multiple_businesses(controller):
    def session(**k):
        assert k["phone"] == "1" * 11 and k["peer_phones"] == ["2" * 11]
        tasks = k["tasks"]
        for name in ["Fight", "Mall", "Award"]:
            (task,) = tasks
            assert task["type"] == name
            k["before_task"](task)
            events = []
            if name == "Fight":
                assert task["params"]["stage"] == "AP-5" and task["params"]["times"] == 1
                events = [drops("AP-5")]
            tasks = k["follow_up"](events)
        assert not tasks
        return {"ok": True}

    controller.session.side_effect = session
    policy = {"fight": {"direct": {"stage": "AP-5", "times": 1}}}
    result = run(controller, ["fight", "credit", "rewards"], policy)
    assert result["status"] == "succeeded" and not result["remaining"]
    controller.accounts.perform.assert_not_called()
    controller.session.assert_called_once()
    controller.devices.release.assert_called_once_with("shared")


def drops(stage):
    return {
        "message": 20003,
        "log": "events.jsonl",
        "line": 3,
        "received_at_ms": 1700000000123,
        "payload": {
            "what": "StageDrops",
            "subtask": "StageDropsTask",
            "details": {
                "stage": {"stageCode": stage, "stageId": "wk_toxic_5"},
                "stars": 3,
                "drops": [],
            },
        },
    }


def test_snapshot_failure_blocks_the_whole_atom(controller):
    result = run(controller, ["rewards", "recruit"])
    assert result["status"] == "retry_waiting" and result["due_at"] == controller.clock() + 300
    controller.devices.ensure.assert_not_called()
    controller.session.assert_not_called()
    assert controller.scheduler.alerts()[0]["kind"] == "snapshot_unavailable"


def test_unknown_direct_result_is_not_replayed(controller):
    def session(**k):
        k["before_task"](k["tasks"][0])
        return {"ok": False, "error": "worker lost"}

    controller.session.side_effect = session
    result = run(
        controller, ["fight", "rewards"], {"fight": {"direct": {"stage": "AP-5", "times": 1}}}
    )
    assert result["remaining"] == ["rewards"]
    assert result["business_results"] == [{"kind": "fight", "status": "failed"}]


def test_wrong_stage_cannot_retire_a_direct_fight_as_success(controller):
    def wrong_stage(**kwargs):
        kwargs["before_task"](kwargs["tasks"][0])
        kwargs["follow_up"]([drops("EV-7")])
        pytest.fail("错误关卡不应被确认")

    controller.session.side_effect = wrong_stage
    detail = run(controller, ["fight"], {"fight": {"direct": {"stage": "AP-5", "times": 1}}})
    assert detail["status"] == "failed"
    assert not detail["remaining"]
    assert any(a["kind"] == "direct_fight_uncertain" for a in controller.scheduler.alerts())


def test_unknown_processing_never_replays_before_shift_or_repair(controller, monkeypatch):
    from mfa import workshop

    d = controller
    calls = []
    d.accounts.perform.side_effect = None
    d.accounts.perform.return_value = {"uid": "1"}
    shift = d.workspace.root / "shift.json"
    shift.write_text(json.dumps({"plans": [{"rooms": {"trading": [{"operators": ["甲"]}]}}]}))

    def process(*_):
        yield [{"type": "Custom", "params": {}}]
        pytest.fail("不应将丢失的回执视为成功")

    def session(**kw):
        (task,) = kw["tasks"]
        kw["before_task"](task)
        calls.append(task["type"])
        if task["type"] == "Custom":
            return {"ok": False, "error": "进程失联"}
        assert task["type"] == "Infrast" and task["params"]["mode"] == 10000
        assert (
            kw["follow_up"](
                [
                    {
                        "message": 20003,
                        "received_at_ms": d.clock() * 1000 - 1500,
                        "payload": {
                            "what": "InfrastConfirmButton",
                            "subtask": "InfrastTradeTask",
                            "details": {"index": 0, "facility": "Trade"},
                        },
                    }
                ]
            )
            is None
        )
        return {"ok": True}

    monkeypatch.setattr(workshop, "processing", process)
    d.session.side_effect = session
    detail = run(d, ["infrast"], {"infrast": {"file": "shift.json"}})
    assert detail["status"] == "failed" and not detail["remaining"]
    assert [r["status"] for r in detail["business_results"]] == ["failed", "succeeded"]
    audit = d.state.get("A", "audit")
    assert audit["confirmed_at"] == d.clock() - 1.5
    # The original roster was frozen before the first shift. No file or extra workshop is needed.
    shift.unlink()
    start = d.clock()
    d.accounts.perform.return_value = {
        "uid": "1",
        "store_ts": start + 1,
        "rooms": {"trading": [[]]},
    }
    for seconds in (60, 120):
        d.clock = lambda seconds=seconds: start + seconds
        d._audit("A", d.state.get("A", "audit"))
    d.tick(services=False)
    assert len(d.active) == 1
    job, _, future = next(iter(d.active.values()))
    assert job["tasks"] == ["infrast"] and job["trigger"] == "audit_repair"
    assert future.result(timeout=3) == ("succeeded", "")
    d.tick(services=False)
    assert calls == ["Custom", "Infrast", "Infrast"]
    assert d.state.get("A", "audit")["attempts"] == 1
    assert d.accounts.perform.call_count == 3


def test_stop_audit_ignores_an_already_requested_reply(controller):
    from mfa.planning import resolve_infrast

    d = controller
    decision = resolve_infrast(
        {}, {}, d.clock(), {"plans": [{"rooms": {"trading": [{"operators": ["甲"]}]}}]}
    )
    audit = {
        "decision": decision,
        "attempts": 0,
        "uid": "1",
        "finished_at": d.clock() - 120,
        "next_at": d.clock(),
    }
    d.state.put("A", "audit", audit)

    def late(*_):
        d.call("audit.stop", {"profile": "A"})
        return {"uid": "1", "store_ts": d.clock(), "rooms": {"trading": [[]]}}

    d.accounts.perform.side_effect = late
    d._audit("A", audit)
    assert not d.state.get("A", "audit")
    assert not d.scheduler.tick(d.clock())


def test_reload_edits_and_hold_dispatch_while_configuration_is_invalid(controller):
    from mfa.config import Conflict

    d = controller
    path = d.workspace.config_path
    first = d.call("config.summary", {})["revision"]
    initial = path.read_text()
    path.write_text(initial + '\n[fight]\nfallback_stages=["EV-7"]\n')
    assert not d.call("daemon.status", {})["config_valid"]
    with pytest.raises(Conflict):
        d.call("schedule.run", {"node": {"kind": "atom", "account": "A", "tasks": ["rewards"]}})
    path.write_text(initial + '\n[fight]\nfallback_stages=["AP-5"]\n')
    latest = d.call("config.summary", {})
    assert latest["revision"] != first
    assert d.policy["fight"]["fallback_stages"] == ["AP-5"]
    with pytest.raises(Conflict):
        d.call("settings.save", {"expected_revision": first, "settings": {"maintenance": True}})
    assert d.call("daemon.status", {})["config_valid"]
    assert not d.workspace.settings["maintenance"]


def test_delete_prunes_empty_branches_and_refs_without_losing_other_accounts(controller):
    d = controller
    a, b = ({"kind": "atom", "account": n, "tasks": ["credit"]} for n in ("A", "B"))
    schedules = [
        dict(a, id="a"),
        {"kind": "seq", "items": [{"kind": "ref", "schedule": "a"}, b], "id": "both"},
    ]
    for retired in ({"weekdays": [1]}, {"policy": {"recruit": {"priority": []}}}):
        with pytest.raises(ValueError):
            d.call(
                "planning.save",
                {
                    "expected_revision": d.workspace.version_id,
                    "schedules": [dict(a, id="a", **retired)],
                },
            )
    d.call("planning.save", {"expected_revision": d.workspace.version_id, "schedules": schedules})
    result = d.call("profile.delete", {"name": "A", "expected_revision": d.workspace.version_id})
    assert result["schedules"] == [{"kind": "seq", "items": [b], "id": "both"}]
    assert not d.workspace.auth("A").exists() and d.workspace.auth("B").exists()


def test_loopback_control_and_web_have_separate_permissions(controller):
    import httpx

    from mfa.transport import listening

    path = controller.workspace.root / "control.json"
    with listening(controller, port=0) as url, httpx.Client(trust_env=False) as http:
        info = json.loads(path.read_bytes())
        private = "http://" + info["address"] + "/rpc"
        public = url + "api/rpc"
        status = {"method": "daemon.status"}
        assert http.get(url).status_code == 200
        assert http.post(private, json=status).status_code == 403
        headers = {"Authorization": "Bearer " + info["token"]}
        assert http.post(private, json=status, headers=headers).json()["result"]["web_url"] == url
        assert (
            http.post(public, json=status, headers={"Origin": "https://example.org"}).status_code
            == 403
        )
        assert http.post(public, json={"method": "daemon.stop"}).status_code == 403
        summary = http.post(public, json={"method": "config.summary"})
        assert (
            summary.json()["ok"]
            and info["token"] not in summary.text
            and "1" * 11 not in summary.text
        )
    assert not path.exists() and not controller.shutdown.is_set()


def test_shared_device_waits_for_worker_exit_before_preemption_and_resume(controller):
    from threading import Event

    d = controller
    started, release = Event(), Event()
    trace = []

    def session(**kw):
        (task,) = kw["tasks"]
        kw["before_task"](task)
        trace.append((kw["phone"][0], task["type"]))
        if len(trace) == 1:
            started.set()
            assert kw["stop"].wait(4)
            assert release.wait(4)
            return {"ok": False, "error": "cancelled"}
        assert kw["follow_up"]([]) is None
        return {"ok": True}

    d.session.side_effect = session
    d.call(
        "schedule.run",
        {"node": {"kind": "atom", "account": "B", "tasks": ["rewards"], "interruptible": True}},
    )
    d.tick(services=False)
    assert started.wait(4)
    _, stop, blocked = next(iter(d.active.values()))
    d.call(
        "schedule.run",
        {
            "preempt": True,
            "node": {
                "kind": "atom",
                "account": "A",
                "tasks": ["infrast"],
                "policy": {"infrast": {"processing": {"strategy": {}}}},
            },
        },
    )
    d.tick(services=False)
    try:
        assert stop.is_set() and len(d.active) == 1 and d.devices.ensure.call_count == 1
        d.devices.release.assert_not_called()
    finally:
        release.set()
    assert blocked.result(timeout=4)[0] == "interrupted"
    for account in ("A", "B"):
        d.tick(services=False)
        job, _, future = next(iter(d.active.values()))
        assert job["account"] == account and future.result(timeout=4)[0] == "succeeded"
    d.tick(services=False)
    assert not d.active
    assert trace == [("2", "Award"), ("1", "Infrast"), ("2", "Award")]
    assert d.devices.release.call_count == 3
    d.accounts.perform.assert_not_called()
