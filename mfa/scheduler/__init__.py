"""Durable, synchronous scheduler. The daemon owns workers and calls finish after exit."""

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from . import history, progress, timetable, tree
from .progress import merge

__all__ = ["Scheduler", "merge", "validate_config"]

BINDING_CHANGED = "账号绑定已变化"


def validate_config(profiles, schedules, policy=None):
    """Validate the graph without opening a database or reading any external resources."""
    tree.validate_policy({} if policy is None else policy)
    for name, profile in profiles.items():
        device = profile.get("device", name)
        if (
            not isinstance(device, str)
            or not device.strip()
            or type(profile.get("enabled", True)) is not bool
        ):
            raise ValueError(f"账号 {name} 的设备或开关无效")
        tree.validate_policy(profile.get("policy", {}))
    rules = {}
    for schedule in schedules:
        name = schedule.get("id") if isinstance(schedule, dict) else None
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 60
            or name != name.strip()
            or name in rules
        ):
            raise ValueError("日程 ID 无效或重复")
        values = schedule.get("times", [])
        if not isinstance(values, list) or type(schedule.get("enabled", True)) is not bool:
            raise ValueError(f"日程 {name} 的时间或开关无效")
        for value in values:
            timetable.clock(value)
        if len(set(values)) != len(values):
            raise ValueError(f"日程 {name} 时间重复")
        rules[name] = schedule
    return {name: tree.expand(node, profiles, rules, path=(name,)) for name, node in rules.items()}


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class Scheduler:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS scheduler_runs(
                run_id TEXT PRIMARY KEY, status TEXT NOT NULL, payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS scheduler_status ON scheduler_runs(status);
            CREATE INDEX IF NOT EXISTS scheduler_finished
                ON scheduler_runs(json_extract(payload,'$.finished_at')) WHERE status<>'active';
            CREATE TABLE IF NOT EXISTS scheduler_alerts(
                occurrence_id TEXT, kind TEXT, profile TEXT, at INTEGER, message TEXT,
                PRIMARY KEY(occurrence_id,kind)
            );
            CREATE TABLE IF NOT EXISTS scheduler_receipts(
                key TEXT PRIMARY KEY, request TEXT NOT NULL, response TEXT NOT NULL
            );
        """
            + timetable.SCHEMA
        )
        self._profiles = None
        self._schedules = {}
        self._templates = {}
        self._policy = {}

    def close(self):
        with self._lock:
            self._db.close()

    def _load(self, sql, params=()):
        return [json.loads(row["payload"]) for row in self._db.execute(sql, params)]

    @contextmanager
    def _edit(self, now=None):
        """A slot change, attached hooks, worker ownership and progress commit together."""
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            old = dict(
                self._db.execute(
                    "SELECT run_id,payload FROM scheduler_runs WHERE status='active' ORDER BY rowid"
                )
            )
            runs = [json.loads(doc) for doc in old.values()]
            yield runs
            for run in runs:
                tree.settle(run, int(time.time()) if now is None else now)
                doc = _json(run)
                if doc != old.get(run["run_id"]):
                    self._db.execute(
                        """
                        INSERT INTO scheduler_runs VALUES(?,?,?) ON CONFLICT(run_id)
                        DO UPDATE SET status=excluded.status,payload=excluded.payload""",
                        (run["run_id"], run["status"], doc),
                    )

    def configure(self, profiles, schedules, now, policy=None):
        """Re-reading configuration must preserve overdue slots and explicit postponements."""
        profiles = deepcopy(profiles)
        templates = validate_config(profiles, schedules, policy)
        rules = {s["id"]: deepcopy(s) for s in schedules}
        with self._lock:
            with self._db:
                self._db.execute("BEGIN IMMEDIATE")
                timetable.sync(self._db, rules, now)
            self._profiles, self._schedules = profiles, rules
            self._policy, self._templates = deepcopy(policy or {}), templates

    def _once(self, key, params, execute):
        """Called inside the transaction that changes the slot or run."""
        if key is None:
            return execute()[0]
        if not isinstance(key, str) or not key.strip() or len(key.encode()) > 200:
            raise ValueError("幂等键不能为空或超过 200 字节")
        request = json.dumps(params, sort_keys=True, allow_nan=False)
        digest = hashlib.sha256(request.encode()).hexdigest()
        row = self._db.execute("SELECT * FROM scheduler_receipts WHERE key=?", (key,)).fetchone()
        if row:
            if request != row["request"] and digest != json.loads(row["request"]).get("digest"):
                raise ValueError("幂等键已用于其他请求")
            return json.loads(row["response"])
        response, node = execute()
        # Store no duplicate of the temporary policy, even for a one-shot authorization.
        profiles = sorted({a["account"] for a in tree.atoms(node)})
        self._db.execute(
            "INSERT INTO scheduler_receipts VALUES (?,?,?)",
            (key, _json({"digest": digest, "profiles": profiles}), _json(response)),
        )
        return response

    def _slot(self, name, now, expected, until, key):
        def edit():
            result = timetable.edit(self._db, name, now, expected, until)
            return result, self._templates[name]

        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            return self._once(key, ["slot", name, expected, until], edit)

    def skip(self, schedule_id, now, expected_slot=None, idempotency_key=None):
        return self._slot(schedule_id, now, expected_slot, None, idempotency_key)

    def postpone(self, schedule_id, until, now, expected_slot=None, idempotency_key=None):
        if type(until) is not int:
            raise ValueError("推迟时间必须是整数")
        return self._slot(schedule_id, now, expected_slot, until, idempotency_key)

    def cancel_hook(self, hook_id):
        with self._lock, self._db:
            if not self._db.execute(
                "DELETE FROM scheduler_hooks WHERE hook_id=?", (hook_id,)
            ).rowcount:
                raise ValueError("一次性衔接不存在")
            return {"hook_id": hook_id, "cancelled": True}

    def upcoming(self):
        with self._lock:
            hooks = timetable.hooks(self._db)
            result = {}
            for slot in timetable.slots(self._db):
                name, original = slot["schedule_id"], slot["original_at"]
                if name in result or name not in self._schedules:
                    continue
                schedule = self._schedules[name]
                result[name] = {
                    "schedule_id": name,
                    "due_at": slot["due_at"],
                    "original_at": original,
                    "postponed": slot["due_at"] != original,
                    "times": schedule["times"].copy(),
                    "interruptible": schedule.get("interruptible", False),
                    "accounts": sorted({a["account"] for a in tree.atoms(self._templates[name])}),
                    "hooks": [
                        h
                        for h in hooks
                        if h["after_schedule_id"] == name and h["original_at"] == original
                    ],
                }
            return list(result.values())

    @staticmethod
    def _create(runs, node, now, due, label, trigger, *, name=None, preempt=None, original=None):
        run_id = "run-" + uuid4().hex
        for i, atom in enumerate(tree.atoms(node)):
            atom.update(
                occurrence_id=f"{run_id}.{i}",
                status="pending",
                due_at=due,
                retry_number=0,
                remaining=atom["tasks"].copy(),
                business_results=[],
                attempts=[],
                progress={},
            )
        run = {
            "run_id": run_id,
            "schedule_id": name,
            "label": label,
            "trigger": trigger,
            "preempt": preempt,
            "scheduled_at": due,
            "original_at": due if original is None else original,
            "created_at": now,
            "finished_at": None,
            "status": "active",
            "root": node,
        }
        runs.append(run)
        return run

    def submit(self, params, now):
        with self._edit(now) as runs:
            return self._once(
                params.get("idempotency_key"), params, lambda: self._submit(runs, params, now)
            )

    def _submit(self, runs, params, now):
        allowed = {
            "node",
            "schedule_id",
            "after_schedule_id",
            "expected_slot",
            "scheduled_at",
            "preempt",
            "interruptible",
            "label",
            "expected_revision",
            "idempotency_key",
        }
        if extra := params.keys() - allowed:
            raise ValueError(f"未知调度参数 {sorted(extra)}")
        name, after = params.get("schedule_id"), params.get("after_schedule_id")
        if ("schedule_id" in params) == ("node" in params):
            raise ValueError("schedule_id 和 node 必须二选一")
        if "schedule_id" in params and (not isinstance(name, str) or name not in self._schedules):
            raise ValueError("日程不存在")
        if "after_schedule_id" in params and not isinstance(after, str):
            raise ValueError("衔接需要指定定时日程")
        if "expected_slot" in params and after is None:
            raise ValueError("只有衔接可以指定班次")
        due = params.get("scheduled_at", now)
        if "scheduled_at" in params and (
            type(due) is not int or not now < due <= timetable.MAX_TIME or after is not None
        ):
            raise ValueError("预约时间必须是未来的 Unix 整秒，且不能同时指定衔接")
        for key in ("preempt", "interruptible"):
            if key in params and type(params[key]) is not bool:
                raise ValueError(f"{key} 必须是布尔值")
        label = params.get("label", "")
        if "label" in params and not isinstance(label, str):
            raise ValueError("任务标签必须是字符串")
        label = label.strip() or name or "临时任务"
        force = params.get("interruptible")
        if after is not None:
            slot = timetable.selected(self._db, after, params.get("expected_slot"))
            if force is None:
                force = self._schedules[after].get("interruptible", False)
        node = tree.expand(
            self._schedules[name] if name else params["node"],
            self._profiles,
            self._schedules,
            temporary=name is None,
            force=force,
        )
        if after is not None:
            token = "hook-" + uuid4().hex
            self._db.execute(
                "INSERT INTO scheduler_hooks VALUES (?,?,?,?,?)",
                (token, after, slot["original_at"], label, _json(node)),
            )
            return {"hook_id": token, "after_schedule_id": after, "due_at": slot["due_at"]}, node
        run = self._create(
            runs, node, now, due, label, "manual", name=name, preempt=params.get("preempt")
        )
        return {"run_id": run["run_id"], "run": tree.view(run)}, node

    def enqueue_repair(self, account, decision, now):
        if not isinstance(decision, dict) or not decision:
            raise ValueError("补班需要原班次的修复方案")
        with self._edit(now) as runs:
            node = tree.expand(
                {"kind": "atom", "account": account, "tasks": ["infrast"]},
                self._profiles,
                self._schedules,
            )
            run = self._create(runs, node, now, now, "基建补班", "audit_repair", preempt=True)
            node["progress"]["infrast"] = decision
            return {"run_id": run["run_id"], "run": tree.view(run)}

    def _advance(self, runs, now):
        for name, original, due, hooks in timetable.consume(self._db, now):
            node = deepcopy(self._templates[name])
            if hooks:
                node = {
                    "kind": "seq",
                    "items": [node, *hooks],
                    "interruptible": node["interruptible"],
                }
            run = self._create(
                runs, node, now, due, name, "scheduled", name=name, original=original
            )
            # A postponed morning shift must not take over after the afternoon run has ended.
            for atom in tree.atoms(node):
                if "infrast" in atom["tasks"] and not self._binding_error(atom):
                    self._db.execute(
                        """INSERT INTO scheduler_shifts VALUES(?,?,?) ON CONFLICT(profile)
                           DO UPDATE SET original_at=excluded.original_at,run_id=excluded.run_id
                           WHERE excluded.original_at > original_at""",
                        (atom["account"], original, run["run_id"]),
                    )
        if all(run["trigger"] == "manual" for run in runs):
            return
        latest = {
            account: (at, run_id)
            for account, at, run_id in self._db.execute("SELECT * FROM scheduler_shifts")
        }
        cycles = dict(self._db.execute("SELECT * FROM scheduler_cycles"))
        for run in runs:
            if run["trigger"] != "scheduled":
                continue
            slot = run["original_at"]
            for atom in tree.atoms(run["root"]):
                if atom["status"] in tree.TERMINAL:
                    continue
                last, owner = latest.get(atom["account"], (slot, run["run_id"]))
                stale = slot <= last and run["run_id"] != owner
                obsolete = set()
                if stale and "infrast" in atom["remaining"]:
                    obsolete.update(("infrast", "processing"))
                if slot < cycles.get(run["schedule_id"], slot):
                    obsolete.update(("roguelike", "stronghold_protocol"))
                if obsolete:
                    tree.expire(atom, obsolete, now)
        # A late audit result can arrive while the next shift is queued for a busy device.
        repairs = [r for r in runs if r["trigger"] == "audit_repair"]
        if repairs:
            incoming = {
                a["account"]
                for r in runs
                if r["trigger"] != "audit_repair" and r["scheduled_at"] <= now
                for a in tree.atoms(r["root"])
                if a["status"] not in tree.TERMINAL
                and "infrast" in a["remaining"]
                and not self._binding_error(a)
            }
            for repair in repairs:
                atom = repair["root"]
                if atom["account"] in incoming:
                    tree.cancel(atom, now)

    def _alert(self, atom, now, kind, message):
        self._db.execute(
            "INSERT OR IGNORE INTO scheduler_alerts VALUES (?,?,?,?,?)",
            (atom["occurrence_id"], kind, atom["account"], now, message),
        )

    def _binding_error(self, atom):
        profile = self._profiles.get(atom["account"])
        if profile is None or tree.binding(profile, atom["account"]) != (
            atom["device"],
            atom["uid"],
            atom["instance"],
        ):
            return BINDING_CHANGED
        if not profile.get("enabled", True):
            return "账号未启用"
        return None

    def tick(self, now, *, dispatch=True):
        """Reserve each device before returning jobs. Stopping workers retain their devices."""
        if self._profiles is None:
            raise RuntimeError("请先调用 configure")
        jobs = []
        with self._edit(now) as runs:
            self._advance(runs, now)
            if not dispatch:
                return jobs
            busy, candidates = {}, {}
            for run in runs:
                for atom in tree.atoms(run["root"]):
                    if atom["status"] in tree.TERMINAL:
                        continue
                    device = atom["device"].casefold()
                    error = self._binding_error(atom)
                    if atom["status"] == "running":
                        busy[device] = (run, atom)
                        if error:
                            tree.cancel(atom, now)
                    elif error:
                        tree.end(
                            atom, "failed" if error == BINDING_CHANGED else "skipped", now, error
                        )
                    if error == BINDING_CHANGED:
                        self._alert(atom, now, "binding_changed", error)
                seen = set()
                for atom in tree.ready(run["root"], now):
                    device = atom["device"].casefold()
                    if device in seen:
                        continue
                    seen.add(device)
                    key = tree.priority(run, atom)
                    if device not in candidates or key < candidates[device][0]:
                        candidates[device] = (key, run, atom)
            for device, (key, run, atom) in candidates.items():
                if device in busy:
                    owner, holder = busy[device]
                    if (
                        owner is not run
                        and holder["interruptible"]
                        and not holder["stop"]
                        and run["preempt"] is not False
                        and key < tree.priority(owner, holder)
                    ):
                        holder["stop"] = "yield"
                    continue
                jobs.append(
                    progress.prepare(run, atom, now, self._policy, self._profiles[atom["account"]])
                )
        return jobs

    def stop_requests(self):
        with self._lock:
            return [
                a["attempt_id"]
                for r in self._active()
                for a in tree.atoms(r["root"])
                if a.get("stop")
            ]

    @staticmethod
    def _find(runs, key, value):
        for run in runs:
            for atom in tree.atoms(run["root"]):
                if atom.get(key) == value and value:
                    return atom
        raise ValueError("任务不存在或已结束")

    @contextmanager
    def _attempt(self, attempt_id, now=None):
        with self._edit(now) as runs:
            yield self._find(runs, "attempt_id", attempt_id)

    def start_task(self, attempt_id, task):
        """Call after verified login, immediately before authorizing dispatch."""
        with self._attempt(attempt_id) as atom:
            if error := self._binding_error(atom):
                raise InterruptedError(error)
            progress.start(atom, task)

    def complete_task(self, attempt_id, task, status="succeeded"):
        if status not in ("succeeded", "skipped"):
            raise ValueError("未知的业务完成状态")
        with self._attempt(attempt_id) as atom:
            progress.complete(atom, task, status)

    def fail_task(self, attempt_id, task, reason):
        """Record an isolated failure while leaving unrelated businesses on the same worker."""
        with self._attempt(attempt_id) as atom:
            progress.complete(atom, task, "failed", reason)

    def checkpoint(self, attempt_id, key, value):
        with self._attempt(attempt_id) as atom:
            atom["progress"][key] = value

    def mark_sss_combat(self, attempt_id):
        with self._attempt(attempt_id) as atom:
            if atom["stop"] or self._binding_error(atom):
                raise InterruptedError("任务已请求停止")
            if atom.get("current") != "sss":
                raise ValueError("当前任务不是保全")
            atom["sss_combat"] = True

    def _finish(self, atom, outcome, now, reason):
        progress.finish(
            atom, outcome, now, reason, lambda kind, msg: self._alert(atom, now, kind, msg)
        )

    def finish(self, attempt_id, outcome, now, reason=""):
        with self._edit(now) as runs:
            atom = self._find(runs, "attempt_id", attempt_id)
            self._finish(atom, outcome, now, reason)
            if atom["status"] == "retry_waiting":
                for run in runs:
                    if tree.defer(run["root"], atom):
                        break

    def recover(self, now):
        """Call only after verifying previous workers have exited."""
        with self._edit(now) as runs:
            for run in runs:
                for atom in tree.atoms(run["root"]):
                    if atom["status"] == "running":
                        self._finish(atom, "interrupted", now, "上次执行中断")

    def stop(self, occurrence_id, now=None):
        now = int(time.time()) if now is None else now
        with self._edit(now) as runs:
            try:
                atom = self._find(runs, "occurrence_id", occurrence_id)
            except ValueError:
                atom = self.get(occurrence_id)
            else:
                tree.cancel(atom, now)
            return {"occurrence_id": occurrence_id, "status": atom["status"]}

    def cancel_run(self, run_id, now=None):
        now = int(time.time()) if now is None else now
        with self._edit(now) as runs:
            for run in runs:
                if run["run_id"] == run_id:
                    for atom in tree.atoms(run["root"]):
                        tree.cancel(atom, now)
                    tree.settle(run, now)
                    return tree.view(run)
            return self.detail(run_id)["run"]

    def retry_now(self, occurrence_id, now=None, idempotency_key=None):
        now = int(time.time()) if now is None else now

        def retry():
            atom = self._find(runs, "occurrence_id", occurrence_id)
            if atom["status"] != "retry_waiting":
                raise ValueError("该业务未在等待重试")
            atom.update(due_at=now, status="pending")
            return {"occurrence_id": occurrence_id, "due_at": now}, atom

        with self._edit(now) as runs:
            return self._once(idempotency_key, ["retry_now", occurrence_id], retry)

    def _active(self):
        return self._load("SELECT payload FROM scheduler_runs WHERE status='active' ORDER BY rowid")

    def history(self, limit=20, before=None, profile=None):
        """Newest completions first. Use the previous page's last run_id as before."""
        with self._lock:
            return history.page(self._db, limit, before, profile)

    def finished_attempts(self):
        """Iterate in bounded batches without holding the scheduler lock during file cleanup."""
        last = 2**63 - 1
        while True:
            with self._lock:
                rows = self._db.execute(
                    "SELECT rowid,payload FROM scheduler_runs WHERE rowid<? ORDER BY rowid DESC LIMIT 100",
                    (last,),
                ).fetchall()
            if not rows:
                break
            for last, payload in rows:
                for atom in tree.atoms(json.loads(payload)["root"]):
                    for attempt in atom["attempts"]:
                        if "finished_at" in attempt:
                            yield {key: attempt[key] for key in ("id", "status", "finished_at")}

    def check_forget_profile(self, name):
        with self._lock:
            if any(a["account"] == name for r in self._active() for a in tree.atoms(r["root"])):
                raise ValueError("该账号仍有运行中或已预约的批次，请先取消并等待结束")

    def forget_profile(self, name):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self.check_forget_profile(name)
            return history.forget(self._db, name, _json)

    def runs(self):
        with self._lock:
            return {
                "runs": [tree.view(r) for r in self._active()],
                "recent": self.history(),
                "hooks": timetable.hooks(self._db),
                "pending_audits": [],
            }

    def detail(self, run_id):
        with self._lock:
            rows = self._load("SELECT payload FROM scheduler_runs WHERE run_id=?", (run_id,))
            if not rows:
                raise ValueError("批次不存在")
            run = rows[0]
            return {
                "run": tree.view(run),
                "occurrences": [tree.detail(run, a) for a in tree.atoms(run["root"])],
            }

    def get(self, occurrence_id):
        for atom in self.detail(occurrence_id.partition(".")[0])["occurrences"]:
            if atom["occurrence_id"] == occurrence_id:
                return atom
        raise ValueError("任务不存在")

    def status(self, profile):
        with self._lock:
            return {
                "profile": profile,
                "occurrences": [
                    tree.detail(r, a)
                    for r in self._active()
                    for a in tree.atoms(r["root"])
                    if a["account"] == profile and a["status"] not in tree.TERMINAL
                ],
                "upcoming": [s for s in self.upcoming() if profile in s["accounts"]],
            }

    def alerts(self):
        with self._lock:
            return [
                dict(row)
                for row in self._db.execute(
                    "SELECT * FROM scheduler_alerts ORDER BY rowid DESC LIMIT 100"
                )
            ]
