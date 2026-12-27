import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mfa.execution import DeviceManager, run_session
from mfa.execution._core import _load_error, check_version
from mfa.execution._windows import _select_adapter
from mfa.execution.devices import MuMu12, parse_instances
from mfa.execution.session import (
    REQUIRED_PATCHES,
    _library,
    _overlay,
    _roots,
    _startup,
    _supervise,
    _tasks,
)


class FakeCore:
    """Runs in a spawned Python process, with no host or game access."""

    version = "v6.23.5+patches.11"

    def __init__(self, path, sink):
        self.mode = path
        self.sink = sink
        self.id = 0
        self.name = ""

    def emit(self, msg, **values):
        event = {"taskid": self.id, "taskchain": self.name, **values}
        self.sink(msg, json.dumps(event).encode())

    def connect(self, request):
        self.emit(2, what="FastestWayToScreencap", details={"method": "MumuExtras"})

    def append(self, name, params):
        self.name = name
        self.id += 1
        if name == "Custom" and self.mode == "reload" and params["task_names"][0] not in self.graph:
            raise RuntimeError("Missing reloaded graph")
        return self.id

    def load_resource(self, root):
        self.graph = json.loads(Path(root, "resource/tasks/custom.json").read_bytes())

    def start(self):
        self.emit(10001)
        if self.name == "StartUp":
            for stage in ("account_switch", "login_navigation"):
                self.emit(20003, what="StartUpStage", details={"stage": stage})
            if self.mode != "nohome":
                self.emit(20002, subtask="ProcessTask", details={"full_task": "StartUp@Home"})
        elif self.mode == "crash":
            os._exit(42)
        elif self.mode == "disconnect":
            self.emit(2, what="Disconnect")
        elif self.mode == "error":
            self.emit(10000)
        elif self.mode == "hang":
            return
        elif self.mode == "mismatch":
            self.emit(10002, taskid=self.id + 1)
            self.emit(10000)
        elif self.mode == "delayed":
            threading.Timer(0.1, lambda: self.emit(10002)).start()
            return
        elif self.mode == "stale":
            self.emit(20003, taskid=self.id - 1, what="OldTask")
            self.emit(20003, taskchain="Other", what="OldChain")
        elif self.name == "Copilot":
            self.emit(
                20003,
                what="CopilotBattleResult",
                details={
                    "outcome": "defeat",
                    "will_restart": False,
                    "attempt": 2 if self.mode == "early" else 3,
                },
            )
            if self.mode != "no_limit":
                self.emit(
                    20003,
                    what="CopilotAutoRestart",
                    details={
                        "state": "LimitReached",
                        "times": 2,
                        "max_times": 2,
                    },
                    taskid=self.id + (self.mode == "other_id"),
                )
            self.emit(10000, details={"error": "InternalError"} if self.mode == "exception" else {})
            return
        elif self.mode.startswith("missing_proxy") and self.name == "Fight":
            if self.mode == "missing_proxy_battle":
                self.emit(20003, what="StageDrops")
            self.emit(
                20002,
                subtask="ProcessTask",
                details={"full_task": "Fight@Annihilation@UnableToAgent2"},
            )
            self.emit(10000)
            return
        self.emit(10002)

    def request_capture(self):
        self.emit(4, what="Screencap", async_call_id=6, details={"ret": True})
        self.emit(4, what="Screencap", async_call_id=7, details={"ret": self.mode != "stale_png"})
        return 7

    def capture(self):
        return b"png"

    def running(self):
        return False

    def close(self):
        if self.mode == "late_error":
            self.emit(10000)


class WorkerTests(unittest.TestCase):
    def run_worker(self, mode, *, tasks=None, capture=False, **kwargs):
        with tempfile.TemporaryDirectory() as work:
            request = {
                "core": mode,
                "work_dir": work,
                "startup": _startup("13912345678", [], {}),
                "tasks": _tasks(tasks or [{"type": "Fight", "params": {"times": 1}}]),
                "capture": capture,
            }
            result = _supervise(request, factory=FakeCore, **kwargs)
            path = Path(work, "callbacks.jsonl")
            if path.exists():
                records = [json.loads(line) for line in path.read_bytes().splitlines()]
                self.assertEqual(result["events"], records)
                self.assertEqual([e["line"] for e in records], list(range(1, len(records) + 1)))
            return result

    def test_verified_login_before_business(self):
        calls = []
        result = self.run_worker(
            "delayed",
            before_dispatch=lambda: calls.append("admit"),
            before_task=lambda task: calls.append(task["type"]),
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["logged_in"])
        self.assertGreater(result["login_at_ms"], 0)
        self.assertTrue(result["dispatched"])
        self.assertEqual(calls, ["admit", "Fight"])

    def test_followup_shares_session_and_uses_own_batch(self):
        batches, tasks = [], []

        def follow_up(events):
            batches.append({e["payload"]["taskchain"] for e in events})
            if len(batches) == 1:
                return [{"type": "RecruitSlot", "params": {"slot": 1}}]

        result = self.run_worker(
            "normal", follow_up=follow_up, before_task=lambda t: tasks.append(t["type"])
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(batches, [{"Fight"}, {"RecruitSlot"}])
        self.assertEqual(tasks, ["Fight", "RecruitSlot"])

    def test_transient_capture_never_enters_callback_log(self):
        batches = []

        def follow_up(events):
            batches.append(events)
            if len(batches) == 1:
                return {"tasks": [{"type": "Custom"}], "capture": True}

        result = self.run_worker("normal", follow_up=follow_up)
        self.assertTrue(result["ok"], result)
        self.assertEqual(batches[1][-1], {"message": -1, "png": b"png"})
        self.assertFalse(any("png" in e for e in result["events"]))

    def test_followup_cannot_replace_login(self):
        result = self.run_worker("normal", follow_up=lambda _: [{"type": "StartUp"}])
        self.assertFalse(result["ok"])

    def test_fresh_capture_required(self):
        sent = []
        result = self.run_worker("stale_png", capture=True, follow_up=sent.append)
        self.assertFalse(result["ok"])
        self.assertFalse(sent)

    def test_followup_retains_logs_and_filters_foreign_callbacks(self):
        batches = []
        result = self.run_worker("stale", follow_up=batches.append)
        self.assertTrue(result["ok"], result)
        self.assertTrue(any(e["payload"].get("what") == "OldTask" for e in result["events"]))
        self.assertEqual([e["message"] for e in batches[0]], [10001, 10002])

    def test_followup_can_load_another_graph_in_same_session(self):
        batches = []

        def follow(events):
            batches.append(events)
            if len(batches) < 3:
                node = "Planner@Probe" + str(len(batches))
                return {
                    "tasks": [{"type": "Custom", "params": {"task_names": [node]}}],
                    "graph": {node: {"algorithm": "JustReturn"}},
                }

        result = self.run_worker("reload", follow_up=follow)
        self.assertTrue(result["ok"], result)
        self.assertEqual([batch[0]["payload"]["taskid"] for batch in batches], [2, 3, 4])

    def test_copilot_exhaustion_needs_matching_result_limit_and_callback(self):
        task = {
            "type": "Copilot",
            "params": {"auto_restart": True, "auto_restart_times": 2, "wait_for_result": True},
        }
        received = []
        result = self.run_worker("exhausted", tasks=[task], follow_up=received.append)
        self.assertTrue(result["ok"], result)
        self.assertEqual(received[0][-1]["message"], 10000)
        self.assertFalse(self.run_worker("exhausted", tasks=[task])["ok"])
        for mode in ("early", "no_limit", "other_id", "exception"):
            sent = []
            self.assertFalse(self.run_worker(mode, tasks=[task], follow_up=sent.append)["ok"])
            self.assertFalse(sent)

    def test_no_proxy_is_only_recoverable_when_opted_in_before_battle(self):
        task = {"type": "Fight", "params": {"stage": "Annihilation"}, "allow_no_proxy": True}
        received = []
        result = self.run_worker("missing_proxy", tasks=[task], follow_up=received.append)
        self.assertTrue(result["ok"], result)
        self.assertEqual(received[0][-1]["message"], 10000)
        for mode, override in (
            ("missing_proxy_battle", {}),
            ("missing_proxy", {"allow_no_proxy": False}),
            ("missing_proxy", {"params": {"stage": "1-7"}}),
        ):
            sent = []
            result = self.run_worker(mode, tasks=[{**task, **override}], follow_up=sent.append)
            self.assertFalse(result["ok"])
            self.assertFalse(sent)

    def test_completion_without_home_cannot_dispatch(self):
        result = self.run_worker("nohome")
        self.assertFalse(result["logged_in"])
        self.assertFalse(result["dispatched"])
        self.assertFalse(result["ok"])

    def test_rejected_dispatch_does_not_run(self):
        result = self.run_worker("normal", before_dispatch=lambda: False)
        self.assertTrue(result["logged_in"])
        self.assertFalse(result["dispatched"])
        self.assertFalse(result["ok"])

    def test_crash_disconnect_or_late_error_never_succeed(self):
        for mode in ("error", "crash", "disconnect", "late_error", "mismatch"):
            with self.subTest(mode=mode):
                result = self.run_worker(mode)
                self.assertTrue(result["dispatched"])
                self.assertTrue(result["error"])
                self.assertFalse(result["ok"])

    def test_timeout_and_cancel(self):
        result = self.run_worker("hang", timeout=0.3)
        self.assertEqual(result["error"], "timeout")
        stop = threading.Event()

        def observe(event):
            if event["payload"]["taskchain"] == "Fight":
                stop.set()

        result = self.run_worker("hang", stop=stop, on_event=observe)
        self.assertEqual(result["error"], "cancelled")
        self.assertTrue(result["dispatched"])
        self.assertFalse(self.run_worker("normal", stop=stop)["dispatched"])

    def test_profiles_own_identity(self):
        start = _startup("13912345678", ["13812345678"], {"enable": False})
        self.assertTrue(start["enable"])
        self.assertEqual(start["account_name"], "139****5678")
        manual = _startup("13912345678", [], {"start_game_enabled": False})
        self.assertFalse(manual["start_game_enabled"])
        self.assertEqual(manual["account_name"], "139****5678")
        for phone in ("13999995678", "", None, "１３９１２３４５６７８"):
            with self.assertRaises(ValueError):
                _startup("13912345678", [phone], {})
        with self.assertRaises(ValueError):
            _startup("13912345678", [], {"account_name": "other"})
        self.assertFalse(
            run_session(device={}, phone="", work_dir="", core="", resources=[], tasks=[])["ok"]
        )

    def test_reject_unpatched_wrong_version_and_unsafe_tasks(self):
        check_version("v6.23.5+patches.11", "6.23.5+patches.11")
        for version in ("v6.23.5", "6.23.5+patches.0", "6.23.5+patches.1"):
            with self.assertRaises(RuntimeError):
                check_version(version, "v6.23.5+patches.11")
        for tasks in (
            [],
            [{"type": "StartUp"}],
            [{"type": "Fight", "params": {"enable": False}}],
            [{"type": "SSSCopilot", "params": {"auto_restart": True}}],
            [
                {"type": "SSSCopilot"},
                {"type": "Custom", "params": {"task_names": ["Planner@SSS@StartProxy"]}},
            ],
        ):
            with self.assertRaises(ValueError):
                _tasks(tasks)

    def test_only_private_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            png = work / "test.png"
            png.write_bytes(b"png")
            graph = {"Planner@Check": {"algorithm": "JustReturn"}}
            overlay = Path(_overlay(work, graph, {"custom-maa-planner/x.png": png}))
            self.assertEqual(_roots([overlay / "resource"]), [str(overlay)])
            self.assertEqual(
                json.loads((overlay / "resource/tasks/custom.json").read_text()), graph
            )
            self.assertEqual(
                (overlay / "resource/template/custom-maa-planner/x.png").read_bytes(), b"png"
            )
            with self.assertRaises(ValueError):
                _overlay(work, {"Home": {}}, {})
            with self.assertRaises(ValueError):
                _overlay(work / "unsafe", {}, {"../oops.png": png})
            only = _overlay(work / "template", {}, {"x.png": png})
            self.assertEqual(json.loads(Path(only, "resource/tasks/custom.json").read_bytes()), {})

    def test_sss_guard_only_blocks_sss_proxy(self):
        task = {"type": "Custom", "params": {"task_names": ["Planner@Fight@UseProxy"]}}
        self.assertEqual(_tasks([task], combat=True), [task])
        task["params"]["task_names"] = ["Planner@SSSProxy@Begin"]
        with self.assertRaises(ValueError):
            _tasks([task], combat=True)

    def test_manifest_enforces_capabilities_and_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {
                "target": "win-x64",
                "core_library": "MaaCore.dll",
                "version_label": FakeCore.version,
                "applied_patches": [f"{key}-sample.patch" for key in REQUIRED_PATCHES],
            }
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest))
            self.assertEqual(_library(root, None)["expected_version"], FakeCore.version)
            local = root / "dev.dll"
            with (
                patch.dict(os.environ, MAA_FULLAUTO_CORE_LIBRARY=str(local)),
                patch("mfa.execution.session.sys") as system,
            ):
                system.flags.isolated = False
                self.assertEqual(_library(root, None)["core"], str(local))
                self.assertEqual(_library(root, None)["expected_version"], FakeCore.version)
                system.flags.isolated = True
                self.assertEqual(_library(root, None)["core"], str(root / "MaaCore.dll"))
            with self.assertRaises(RuntimeError):
                _library(root, "v6.23.5+patches.3")
            manifest["applied_patches"].remove("0012-sample.patch")
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "recruit_slot"):
                _library(root, None)
            for damaged in ([], manifest | {"applied_patches": [None]}):
                path.write_text(json.dumps(damaged))
                with self.assertRaises(ValueError):
                    _library(root, None)

    def test_native_load_failure_distinguishes_missing_runtime(self):
        error = OSError("original failure")
        with patch("mfa.execution._core.c.WinDLL", create=True) as load:
            self.assertIn("重新解压", _load_error(error))
            load.side_effect = OSError("missing")
            report = _load_error(error)
            self.assertIn("original failure", report)
            self.assertIn("learn.microsoft.com", report)
            self.assertIn("VCRUNTIME140", report)

    def test_gpu_prefers_exact_identity_and_rejects_ambiguous_names(self):
        rows = [("Dev1", "Card", "a"), ("Dev2", "Card", "b"), ("Dev3", "Legacy", "c")]
        self.assertEqual(
            _select_adapter({"description": "CARD", "instance_path": "dev2"}, rows), "b"
        )
        self.assertEqual(_select_adapter({"description": "legacy"}, rows), "c")
        with self.assertRaises(RuntimeError):
            _select_adapter({"description": "Card"}, rows)


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.running = {0: False, 1: True}
        self.clock = 0
        self.adapter = MuMu12(
            self.run_command, locate=lambda path: Path("fake"), check_session=lambda *_: None
        )
        self.manager = DeviceManager(
            [{"name": "A"}, {"name": "shared", "instance": "B", "mode": "on_demand"}],
            adapter=self.adapter,
            clock=lambda: self.clock,
        )

    def run_command(self, path, *args, **kwargs):
        self.calls.append(args)
        if args[0] == "info":
            return json.dumps(
                {
                    str(i): {
                        "name": "AB"[i],
                        "is_process_started": running,
                        "adb_host_ip": "127.0.0.1",
                        "adb_port": str(16640 + i),
                    }
                    for i, running in self.running.items()
                }
            )
        if args[0] == "control" and args[-1] in ("launch", "shutdown"):
            self.running[int(args[2])] = args[-1] == "launch"
        if args[-1] == "sys.boot_completed":
            return "1"
        return "{}"

    def test_resident_starts_and_restarts_on_use(self):
        self.assertFalse(self.manager.startup())
        self.assertEqual(self.calls.count(("control", "-v", "0", "launch")), 1)
        self.assertNotIn(("main", "kill"), self.calls)
        self.running[0] = False
        self.assertEqual(self.manager.ensure("A")["address"], "127.0.0.1:16640")
        self.manager.release("A")
        self.manager.shutdown()
        self.assertTrue(self.running[0])
        self.assertTrue(self.running[1])

    def test_idle_shutdown_honors_leases_and_followups(self):
        self.manager.prewarm("shared")
        self.manager.ensure("shared")
        self.clock = 301
        self.manager.tick()
        self.assertTrue(self.running[1])
        with self.assertRaises(RuntimeError):
            self.manager.ensure("shared")
        self.manager.release("shared")
        self.clock += 302
        self.manager.tick({"shared"})
        self.clock += 299
        self.manager.tick()
        self.assertTrue(self.running[1])
        self.clock += 1
        self.assertFalse(self.manager.tick())
        self.assertFalse(self.running[1])

    def test_manager_exit_only_after_launch_and_by_opt_in(self):
        self.manager.close_manager = True
        self.manager.prewarm("shared")
        self.assertNotIn(("main", "kill"), self.calls)
        self.manager.startup()
        self.assertEqual(self.calls.count(("main", "kill")), 1)

    def test_reject_undeclared_and_ambiguous(self):
        with self.assertRaises(ValueError):
            self.manager.ensure("B")
        with self.assertRaises(ValueError):
            DeviceManager([{"name": "a"}, {"name": "b", "instance": "A"}])
        with self.assertRaises(RuntimeError):
            parse_instances('{"1":{"name":"A","is_process_started":"false"}}')
        with (
            patch.object(
                self.adapter, "list_instances", return_value=[{"name": "B"}, {"name": "b"}]
            ),
            self.assertRaises(RuntimeError),
        ):
            self.manager.ensure("shared")
