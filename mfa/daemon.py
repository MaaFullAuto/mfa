"""Single-user controller. Workers own a device only from ensure() through release()."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from filelock import FileLock

from . import execution
from .config import Conflict, Workspace, validate_policy
from .notifications import Notifications
from .planning import audit_infrast
from .platform import Platform, history
from .scheduler import Scheduler, merge, validate_config
from .skland import UPLOAD, Accounts, ServiceError
from .state import State


def day(now):
    return (int(now) + 28800) // 86400


def temporary_policy(node):
    if "policy" in node:
        validate_policy(node["policy"])
    for child in node.get("items", []):
        temporary_policy(child)


class Daemon:
    def __init__(
        self,
        directory,
        core,
        *,
        clock=time.time,
        http=None,
        catalog=None,
        devices=None,
        session=None,
    ):
        self.clock = lambda: int(clock())
        self.core = Path(core).resolve()
        self.lock = threading.RLock()
        self.shutdown = threading.Event()
        self.wake = threading.Event()
        self.active = {}
        self.background = {}
        self.thread = None
        self.last_housekeeping = 0
        self.next_refresh = 0
        self.web_url = None
        self.maintenance_pending = False
        self.check_installation = True
        self.current_tasks = {}
        self.config_error = None
        self.core_error = None
        self._manage_devices = devices is None
        self.errors = set()
        root = Path(directory).resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.owner = FileLock(root / "python-daemon.lock", timeout=0)
        self.owner.acquire()
        try:
            self.workspace = Workspace(root)
            self.http = http or httpx.Client(follow_redirects=False, timeout=30, trust_env=False)
            self.state = State(root)
            self.accounts = Accounts(self.workspace, self.http)
            self.notifications = Notifications(root, self.http, self.state)
            self.state.notify = self.notifications.notify
            self.scheduler = Scheduler(root / "schedule.db")
            self.devices = devices
            self.session = session or execution.run_session
            self.catalog = catalog
            if not catalog:
                from .assets import Catalog

                self.catalog = Catalog(root, self.core, self.http)
            self.configure()
            self.errors = {self._alert_key(row) for row in self.scheduler.alerts()}
            self.scheduler.recover(self.clock())
            self.platform = Platform(self)
            self.work = ThreadPoolExecutor(thread_name_prefix="business")
            self.aux = ThreadPoolExecutor(max_workers=6, thread_name_prefix="service")
        except BaseException:
            self.owner.release()
            raise

    def configure(self, before=None):
        self.profiles, schedules, self.policy = self.workspace.compiled()
        self.scheduler.configure(self.profiles, schedules, self.clock(), policy=self.policy)
        self.enabled = {n: p for n, p in self.profiles.items() if p["enabled"]}
        self.instances = {p["device"] for p in self.enabled.values()}
        if self._manage_devices and before != self._device_config():
            previous = self.devices
            adb = self.workspace.settings.get("advanced", {}).get("adb")
            defaults = {"adb": adb} if adb else {}
            self.devices = execution.DeviceManager(
                [defaults | d for d in self.workspace.devices if d["name"] in self.instances],
                close_manager=self.workspace.settings.get("close_manager", False),
            )
            if self.thread and not self.core_error:
                self._background("startup", self._start_devices, previous)

    def resources(self):
        base = self.workspace.settings.get("advanced", {}).get("resource_directory")
        root = self.workspace.root / base if base else self.core
        return [root, *self.catalog.resources()]

    def _background(self, key, fn, *args):
        if key not in self.background or self.background[key].done():
            self.background[key] = self.aux.submit(fn, *args)
        return self.background[key]

    def _device_errors(self, result):
        for name, error in (result or {}).items():
            if error:
                self.state.alert(f"{name} 模拟器操作失败", channel="device")

    def _start_devices(self, previous=None):
        if previous:
            self._device_errors(previous.shutdown())
        self._device_errors(self.devices.startup(self.shutdown))

    def _hot(self):
        for message in self.catalog.refresh():
            self.state.alert(message, channel="assets")

    def _account_daily(self, name, operation, now, confirmed=False):
        try:
            result = self.accounts.perform(
                name, operation, **({"confirmed": True} if confirmed else {})
            )
        except (OSError, ValueError, ServiceError):
            self.state.put(name, operation + ":retry", now + 1800)
            self.state.alert(f"{operation} 失败，请检查登录和服务状态", name, "skland")
            return False
        if name not in self.enabled:
            return False
        self.state.put(name, operation, day(now))
        self.state.put(name, operation + ":retry", None)
        if operation == "endfield":
            self.state.put(name, "endfield:result", result)
        self.state.log(f"{operation} 已完成", name, "skland")
        return True

    def receipts(self, operation):
        today = day(self.clock())

        def status(name, op):
            if self.state.get(name, op) == today:
                if op == "endfield":
                    return self.state.get(name, "endfield:result", "checked_in")
                return "uploaded" if op in UPLOAD else "checked_in"
            retry = self.state.get(name, op + ":retry", 0)
            return "failed" if retry and day(retry - 1800) == today else "pending"

        records = []
        for name in self.enabled:
            if not self.workspace.auth(name).exists():
                continue
            row = {"profile": name, "day": today, "status": status(name, operation)}
            if operation == "checkin":
                row.update(arknights=row["status"], endfield=status(name, "endfield"))
                if (
                    row["arknights"] == "checked_in"
                    and row["endfield"] == "failed"
                    or row["arknights"] == "failed"
                    and row["endfield"] == "checked_in"
                ):
                    row["status"] = "partial"
            records.append(row)
        return {"enabled": operation == "checkin", "day": today, "accounts": records}

    def _daily(self, now):
        for name in self.enabled:
            if not self.workspace.auth(name).is_file():
                continue
            uploads = self.workspace.profiles[name].get("uploads", {})
            for op in ("checkin", "endfield", *UPLOAD):
                if op in UPLOAD and not uploads.get(op):
                    continue
                if self.state.get(name, op) != day(now) and now >= self.state.get(
                    name, op + ":retry", 0
                ):
                    self._background((op, name), self._account_daily, name, op, now)

    def _maintenance(self, now, recovery=False):
        pending = self.state.all("installation")
        names = self.instances & pending.keys() if recovery else self.instances

        def before_install(name, target):
            self.state.put(name, "installation", target)

        results = execution.maintain(
            devices=self.devices,
            names=names,
            core=self.core,
            resources=self.resources(),
            work_dir=self.workspace.root / "maintenance",
            stop=self.shutdown,
            before_install=before_install,
            pending=pending,
        )
        for name, result in results.items():
            if result["ok"]:
                self.state.put(name, "installation", None)
            else:
                self.state.alert(
                    f"{name} 客户端维护失败，{result['status']}", channel="maintenance"
                )
        if not recovery:
            self.state.put("", "maintenance", day(now))

    def _maintenance_due(self, now):
        settings = self.workspace.settings
        if (
            not self.instances
            or not settings.get("maintenance")
            or self.state.get("", "maintenance") == day(now)
        ):
            return False
        hour, minute = map(int, settings["maintenance_time"].split(":"))
        midnight = day(now) * 86400 - 28800
        if now < midnight + hour * 3600 + minute * 60:
            return False
        if self.state.get("", "login", 0) >= midnight + 21600 and not self.state.all(
            "installation"
        ):
            self.state.put("", "maintenance", day(now))
            return False
        return True

    def _audit(self, name, audit):
        try:
            snapshot = self.accounts.perform(name, "snapshot")
        except (OSError, ValueError, ServiceError):
            snapshot = {}
        now = self.clock()
        result = audit_infrast(
            audit["decision"],
            snapshot,
            finished_at=audit["finished_at"],
            confirmed_at=audit.get("confirmed_at"),
            now=now,
            previous=audit.get("previous"),
            attempts=audit["attempts"],
            uid=audit["uid"],
        )
        with self.lock:
            if self.state.get(name, "audit") != audit:
                return
            if name not in self.enabled or self.profiles[name]["character_uid"] != audit["uid"]:
                self.state.put(name, "audit", None)
                return
            status = result["status"]
            if status == "wait":
                audit.update(previous=result, next_at=result["next_at"])
                self.state.put(name, "audit", audit)
                return
            if status == "passed":
                self.state.log("基建复核通过", name, "audit")
            else:
                self.state.alert("基建复核 · " + "，".join(result["differences"]), name, "audit")
            if status == "repair":
                repair = dict(
                    result["repair"], original=audit["decision"], attempts=audit["attempts"] + 1
                )
                self.scheduler.enqueue_repair(name, repair, now)
            self.state.put(name, "audit", None)

    def audits(self):
        return [
            {
                "profile": n,
                "next_check_at": a["next_at"],
                "repair_count": a["attempts"],
                "fixed_rooms": sum(
                    len(v) if isinstance(v, list) else 1
                    for v in a["decision"]["document"]["plans"][
                        a["decision"]["params"]["plan_index"]
                    ]["rooms"].values()
                ),
                "differences": a.get("previous", {}).get("differences", []),
                "mismatch_store_ts": a.get("previous", {}).get("store_ts"),
            }
            for n, a in self.state.all("audit").items()
        ]

    @staticmethod
    def _alert_key(row):
        return (row["occurrence_id"], row["kind"])

    def _reap(self, now):
        for key, future in list(self.background.items()):
            if future.done():
                del self.background[key]
                if not future.cancelled() and future.exception():
                    if key == "maintenance":
                        self.state.put("", "maintenance", day(now))
                    self.state.alert(f"后台操作 {key} 失败，{type(future.exception()).__name__}")
        for aid, (job, _, future) in list(self.active.items()):
            if future.done():
                try:
                    outcome, reason = future.result()
                except Exception as exc:  # noqa: BLE001 - Isolate a failed job from other devices.
                    outcome, reason = "failed", f"业务执行异常，{type(exc).__name__}"
                self.scheduler.finish(aid, outcome, now, reason)
                del self.active[aid]
                self.current_tasks.pop(aid, None)
                self.state.log(
                    f"{job['account']} · {outcome} {reason}", job["account"], "execution"
                )
        rows = self.scheduler.alerts()
        for row in rows:
            if self._alert_key(row) not in self.errors:
                self.state.alert(row["message"], row["profile"], "scheduler")
        self.errors = {self._alert_key(row) for row in rows}

    def tick(self, *, services=True):
        from .jobs import run_job

        with self.lock:
            now = self.clock()
            self._reap(now)
            self._reload()
            if self.config_error or self.core_error or "startup" in self.background:
                for aid in self.scheduler.stop_requests():
                    if aid in self.active:
                        self.active[aid][1].set()
                return
            busy = {job["device"] for job, _, _ in self.active.values()}
            maintenance = "maintenance" in self.background
            if services:
                if not busy and not maintenance and self.check_installation:
                    self.check_installation = False
                    if self.instances & self.state.all("installation").keys():
                        self._background("maintenance", self._maintenance, now, True)
                        maintenance = True
                self.maintenance_pending = not maintenance and self._maintenance_due(now)
                if not busy and self.maintenance_pending:
                    self._background("maintenance", self._maintenance, now)
                    self.maintenance_pending = False
                    maintenance = True
                if now >= self.last_housekeeping + 15:
                    self.last_housekeeping = now
                    self.platform.tick(now)
                    if self.enabled and now >= self.next_refresh:
                        self._background("assets", self._hot)
                        self.next_refresh = now + 6 * 3600
                    self._daily(now)
                    for name, audit in self.state.all("audit").items():
                        if now >= audit["next_at"] and name in self.enabled:
                            self._background(("audit", name), self._audit, name, audit)
                    if not maintenance:
                        for slot in self.scheduler.upcoming():
                            if now <= slot["due_at"] <= now + 300:
                                for name in slot["accounts"]:
                                    if name in self.enabled:
                                        device = self.enabled[name]["device"]
                                        busy.add(device)
                                        self._background(
                                            ("prewarm", device),
                                            self.devices.prewarm,
                                            device,
                                            self.shutdown,
                                        )
                        self._background("idle", self._idle, busy)
            jobs = self.scheduler.tick(now, dispatch=not maintenance)
            for aid in self.scheduler.stop_requests():
                if aid in self.active:
                    self.active[aid][1].set()
            for job in jobs:
                aid = job["attempt_id"]
                stop = threading.Event()
                self.active[aid] = (job, stop, self.work.submit(run_job, self, job, stop))

    def _idle(self, busy):
        self._device_errors(self.devices.tick(busy))

    def run(self):
        with self.lock:
            if not self.core_error:
                self._background("startup", self._start_devices)
        while not self.shutdown.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - Isolate a failed job from other devices.
                self.state.alert(f"调度失败，{type(exc).__name__}")
            self.wake.wait(1)
            self.wake.clear()

    def start(self):
        if os.name == "nt" and self.session is execution.run_session:
            report = execution.probe_core(self.core)
            if not report["ok"]:
                self.core_error = report["error"]
                self.state.alert(f"配套 MaaCore 未就绪，{self.core_error}", channel="core")
        self.state.log("调度服务已启动")
        self.thread = threading.Thread(target=self.run, name="scheduler")
        self.thread.start()

    def close(self):
        self.shutdown.set()
        self.wake.set()
        if self.thread:
            self.thread.join()
        for _, stop, _ in self.active.values():
            stop.set()
        self.work.shutdown()
        self.aux.shutdown(cancel_futures=True)
        self._reap(self.clock())
        if self.thread:
            self._device_errors(self.devices.shutdown())
        self.notifications.close()
        self.http.close()
        self.scheduler.close()
        self.state.close()
        self.owner.release()

    def _device_config(self):
        ws = self.workspace
        return (
            ws.devices,
            ws.settings.get("close_manager"),
            ws.settings.get("advanced"),
            self.instances,
        )

    def _device_busy(self):
        return bool(self.active) or any(
            k in ("startup", "maintenance", "idle") or isinstance(k, tuple) and k[0] == "prewarm"
            for k, future in self.background.items()
            if not future.done()
        )

    def _reload(self):
        """Manual TOML edits must take effect before another job is allowed to start."""
        ws = self.workspace
        try:
            if ws.version() == ws.version_id:
                self.config_error = None
                return
            if self._device_busy():
                self.config_error = "有配置变动，等待设备空闲后重新加载"
                return
            before = self._device_config()
            with self.accounts.write_lock:
                ws.load(validate_config)
            self.configure(before)
            self.config_error = None
            self.state.log("已重新加载本地配置", channel="config")
        except (ValueError, TypeError, OSError, KeyError, AttributeError) as exc:
            error = str(exc) if isinstance(exc, ValueError) else "请核对本地配置文件"
            if self.config_error != error:
                self.state.alert(f"配置无效，暂缓调度。{error}", channel="config")
            self.config_error = error

    def _save(self, method, p):
        before = self._device_config()
        ws = self.workspace
        if p.get("expected_revision") != ws.version_id or ws.version() != ws.version_id:
            raise Conflict("配置已变更，请刷新")
        profile = p.get("profile", {})
        old = ws.profiles.get(p.get("originalName"), {})
        rebinding = (
            method == "profile.delete"
            or method == "profile.save"
            and (
                not old
                or p.get("stagedAuthToken")
                or any(old.get(k) != profile.get(k) for k in ("device", "enabled", "character_uid"))
            )
            or any(
                k in ("devices", "close_manager", "advanced") and v != ws.settings.get(k)
                for k, v in p.get("settings", {}).items()
            )
        )
        if rebinding and self._device_busy():
            raise Conflict("设备忙，请等待当前任务结束再修改账号或设备")
        if method == "profile.delete":
            name = p["name"]
            self.scheduler.check_forget_profile(name)
        with self.accounts.write_lock:
            staged = self.accounts.staged(p) if method == "profile.save" else None
            summary = self.workspace.save(method, p, validate_config, staged)
        self.configure(before)
        if method == "profile.delete":
            self.state.forget(name)
            for attempt in self.scheduler.forget_profile(name):
                try:
                    history.remove_attempt(self.workspace.root, attempt)
                except (OSError, ValueError):
                    self.state.log(f"清理执行现场失败，{attempt}", level="warn")
        return summary

    def call(self, method, p):
        if method == "account.authenticate":
            return self.accounts.authenticate(p)
        if method == "emulator.list":
            try:
                return self.devices.list_instances(p.get("path"))
            except (OSError, RuntimeError, ValueError):
                return []
        if method in ("skland.checkin.run", "arkgacha.upload.run", "endgacha.upload.run"):
            op = "checkin" if method.startswith("skland.") else method.split(".")[0]
            if "profile" in p and (
                p["profile"] not in self.enabled or not self.workspace.auth(p["profile"]).is_file()
            ):
                raise ValueError("请选择已启用且已认证的账号")
            names = [p["profile"]] if "profile" in p else list(self.enabled)
            completed = []
            for name in names:
                if not self.workspace.auth(name).is_file():
                    continue
                confirmed = op in UPLOAD and "profile" in p and p.get("confirmed") is True
                if op in UPLOAD and not self.workspace.profiles[name].get("uploads", {}).get(op):
                    if "profile" not in p:
                        continue
                    if not confirmed:
                        raise ValueError("本次上传需要明确确认")
                with self.lock:
                    futures = [
                        self._background(
                            (op, name), self._account_daily, name, op, self.clock(), confirmed
                        )
                    ]
                    if op == "checkin":
                        futures.append(
                            self._background(
                                ("endfield", name),
                                self._account_daily,
                                name,
                                "endfield",
                                self.clock(),
                            )
                        )
                ok = futures[0].result()
                for future in futures[1:]:
                    future.result()
                if ok:
                    completed.append(name)
            return {**self.receipts(op), "succeeded": len(completed), "completed": completed}
        with self.lock:
            result = self._rpc(method, p)
            self.wake.set()
            return result

    def _rpc(self, method, p):
        ws, s, now = self.workspace, self.scheduler, self.clock()
        if method in ("daemon.status", "config.summary", "schedule.run") or method.endswith(
            ".save"
        ):
            self._reload()
            if self.config_error and method not in (
                "daemon.status",
                "config.summary",
                "integrations.save",
            ):
                raise Conflict(self.config_error)
        if method == "daemon.status":
            active = [
                {
                    "profile": j["account"],
                    "device": j["device"],
                    "run_id": j["run_id"],
                    "scheme": "日程",
                    "startedAt": j["scheduled_at"],
                    "currentTask": self.current_tasks.get(j["attempt_id"], "准备中"),
                }
                for j, _, _ in self.active.values()
            ]
            return dict(
                pid=os.getpid(),
                config_valid=self.config_error is None,
                config_error=self.config_error,
                core_error=self.core_error,
                emulator_startup_pending="startup" in self.background,
                web_url=self.web_url,
                maintenance_pending=self.maintenance_pending,
                **self.platform.status(),
                revision=ws.version_id,
                active_runs=active,
                maintenance_running="maintenance" in self.background,
            )
        if method == "config.summary":
            return ws.summary()
        if method == "integrations.get":
            return self.notifications.summary()
        if method == "integrations.save":
            return self.notifications.save(p)
        if method in ("profile.save", "profile.delete", "settings.save", "planning.save"):
            return self._save(method, p)
        if method == "alert.list":
            return self.state.logs(errors=True, limit=40)["entries"]
        if method == "logs.list":
            return self.state.logs(**p)
        if method == "runs.list":
            return s.runs() | {"pending_audits": self.audits()}
        if method == "runs.history":
            limit = max(1, min(100, int(p.get("limit", 20))))
            rows = s.history(limit + 1, p.get("before_id"), p.get("profile"))
            cursor = None
            if len(rows) > limit:
                cursor = {
                    "before_finished_at": rows[limit - 1]["finished_at"],
                    "before_id": rows[limit - 1]["run_id"],
                }
            return {"runs": rows[:limit], "next_cursor": cursor}
        if method == "runs.detail":
            return self.platform.detail(s.detail(p["run_id"]))
        if method == "runs.cancel":
            return s.cancel_run(p["run_id"], now)
        if method == "schedule.run":
            if self.core_error:
                raise ValueError(self.core_error)
            if p.get("expected_revision", ws.version_id) != ws.version_id:
                raise Conflict("配置已变更，请刷新")
            temporary_policy(p.get("node", {}))
            return {"accepted": True, **s.submit(p, now)}
        if method == "schedule.hook.cancel":
            return s.cancel_hook(p["hook_id"])
        if method == "daily.skip":
            return s.skip(p["schedule_id"], now, p.get("expected_slot"), p.get("idempotency_key"))
        if method == "daily.postpone":
            return s.postpone(
                p["schedule_id"],
                p["until_at"],
                now,
                p.get("expected_slot"),
                p.get("idempotency_key"),
            )
        if method == "daily.next":
            return {"upcoming": s.upcoming(), "revision": ws.version_id}
        if method == "daily.stop":
            if p.get("profile") and s.get(p["occurrence_id"])["profile"] != p["profile"]:
                raise ValueError("节点与账号不符")
            return s.stop(p["occurrence_id"], now)
        if method == "daily.retry_now":
            return s.retry_now(p["occurrence_id"], now, p.get("idempotency_key"))
        if method in ("daily.status", "infrast.orundum.request", "audit.stop"):
            name = p["profile"]
            profile = self.profiles[name]
            expert = bool(merge(self.policy, profile["policy"]).get("infrast", {}).get("plans"))
            if method == "infrast.orundum.request":
                if not expert:
                    raise ValueError("请先配置四套基建排班")
                self.state.put(name, "orundum", {"status": "pending", "at": now})
            if method == "audit.stop":
                self.state.put(name, "audit", None)
            return s.status(name) | {
                "expert": expert,
                "orundum_intent": self.state.get(name, "orundum"),
                "infrast_mode": self.state.get(name, "mode"),
            }
        if method in ("skland.checkin.status", "arkgacha.upload.status", "endgacha.upload.status"):
            return self.receipts(
                "checkin" if method.startswith("skland.") else method.split(".")[0]
            )
        return self.platform.call(method, p)
