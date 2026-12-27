"""Daily Shanghai-time slots. A hook belongs to one original slot, even after postponement."""

import json
import re

DAY = 86_400
SHANGHAI = 8 * 3600
MAX_TIME = 253_402_300_799 - SHANGHAI  # Last second representable in Shanghai (year 9999).

SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduler_slots(
    schedule_id TEXT NOT NULL, original_at INTEGER NOT NULL, due_at INTEGER NOT NULL,
    rule TEXT NOT NULL, PRIMARY KEY(schedule_id,original_at)
);
CREATE TABLE IF NOT EXISTS scheduler_hooks(
    hook_id TEXT PRIMARY KEY, schedule_id TEXT NOT NULL, original_at INTEGER NOT NULL,
    label TEXT NOT NULL, node TEXT NOT NULL,
    FOREIGN KEY(schedule_id,original_at) REFERENCES scheduler_slots ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS scheduler_cycles(
    schedule_id TEXT PRIMARY KEY, original_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scheduler_shifts(
    profile TEXT PRIMARY KEY, original_at INTEGER NOT NULL, run_id TEXT NOT NULL
);
"""


def clock(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError(f"无效的日程时间 {value}")
    h, m = map(int, value.split(":"))
    return 3600 * h + 60 * m - SHANGHAI


def _next(db, name, rule, now):
    due = now + min((clock(t) - now) % DAY for t in rule.split(","))
    db.execute("INSERT INTO scheduler_slots VALUES (?,?,?,?)", (name, due, due, rule))
    return due


def sync(db, schedules, now):
    previous = dict(db.execute("SELECT schedule_id, rule FROM scheduler_slots"))
    cycles = dict(db.execute("SELECT schedule_id,original_at FROM scheduler_cycles"))
    for name in set(previous) | schedules.keys():
        schedule = schedules.get(name, {})
        times = schedule.get("times", [])
        rule = ",".join(sorted(set(times))) if schedule.get("enabled", True) else ""
        if previous.get(name) != rule:
            db.execute("DELETE FROM scheduler_slots WHERE schedule_id=?", (name,))
            if rule:
                _next(db, name, rule, max(now, cycles.get(name, now - 1) + 1))


def slots(db):
    return db.execute(
        "SELECT * FROM scheduler_slots ORDER BY due_at, original_at, schedule_id"
    ).fetchall()


def selected(db, name, expected):
    slot = next((row for row in slots(db) if row["schedule_id"] == name), None)
    if (
        not slot
        or expected is not None
        and (type(expected) is not int or slot["due_at"] != expected)
    ):
        raise ValueError("下一班次已变化，请刷新后重试")
    return slot


def edit(db, name, now, expected, until=None):
    slot = selected(db, name, expected)
    original, due = slot["original_at"], slot["due_at"]
    if until is not None:
        if type(until) is not int or not max(now, due) < until <= now + 7 * DAY:
            raise ValueError("推迟时间必须晚于原班次和当前时间，且在未来 7 天内")
        db.execute(
            "UPDATE scheduler_slots SET due_at=? WHERE schedule_id=? AND original_at=?",
            (until, name, original),
        )
    else:
        db.execute(
            "DELETE FROM scheduler_slots WHERE schedule_id=? AND original_at=?", (name, original)
        )
    if original == due:
        _next(db, name, slot["rule"], due + 1)
    if until is not None:
        return {"schedule_id": name, "until_at": until}
    return {"schedule_id": name, "skipped_slot": due, "next_at": selected(db, name, None)["due_at"]}


def hooks(db):
    return [
        dict(row)
        for row in db.execute("""
        SELECT hook_id, schedule_id AS after_schedule_id, original_at, due_at, label
        FROM scheduler_hooks JOIN scheduler_slots USING(schedule_id,original_at)
        ORDER BY due_at, scheduler_hooks.rowid""")
    ]


def consume(db, now):
    """Each periodic schedule contributes its latest due cycle, plus explicit postponements."""
    for row in slots(db):
        if row["due_at"] > now:
            break
        name, original, due = row["schedule_id"], row["original_at"], row["due_at"]
        attached = db.execute(
            "SELECT node FROM scheduler_hooks WHERE schedule_id=? AND original_at=? ORDER BY rowid",
            (name, original),
        ).fetchall()
        db.execute(
            "DELETE FROM scheduler_slots WHERE schedule_id=? AND original_at=?", (name, original)
        )
        if original == due:
            _next(db, name, row["rule"], now + 1)
            latest = now - min((now - clock(t)) % DAY for t in row["rule"].split(","))
            if latest > original:
                # Approval tied to a missed, superseded cycle cannot move to its successor.
                original = due = latest
                attached = []
        db.execute(
            """INSERT INTO scheduler_cycles VALUES(?,?) ON CONFLICT(schedule_id)
               DO UPDATE SET original_at=max(original_at,excluded.original_at)""",
            (name, original),
        )
        yield name, original, due, [json.loads(h["node"]) for h in attached]
