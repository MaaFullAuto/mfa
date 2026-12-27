"""Small account facts and operational logs, separate from scheduler ownership."""

import json
import sqlite3
import threading
import time


class State:
    def __init__(self, root):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(root / "facts.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS facts(
                profile TEXT, field TEXT, value TEXT, PRIMARY KEY(profile,field)
            );
            CREATE TABLE IF NOT EXISTS logs(
                sequence INTEGER PRIMARY KEY, timestamp INTEGER, level TEXT, channel TEXT,
                profile TEXT, message TEXT
            );
        """)
        self.notify = None

    def close(self):
        with self.lock:
            self.db.close()

    def prune_logs(self, before):
        with self.lock, self.db:
            self.db.execute("DELETE FROM logs WHERE timestamp < ?", (before,))

    def forget(self, name):
        with self.lock, self.db:
            self.db.execute("DELETE FROM facts WHERE profile=?", (name,))
            self.db.execute("DELETE FROM logs WHERE profile=?", (name,))

    def get(self, name, field, default=None):
        with self.lock:
            row = self.db.execute(
                "SELECT value FROM facts WHERE profile=? AND field=?", (name, field)
            ).fetchone()
            return json.loads(row[0]) if row else default

    def put(self, name, field, value):
        with self.lock, self.db:
            if value is None:
                self.db.execute("DELETE FROM facts WHERE profile=? AND field=?", (name, field))
            else:
                self.db.execute(
                    "INSERT OR REPLACE INTO facts VALUES (?,?,?)",
                    (name, field, json.dumps(value, ensure_ascii=False)),
                )

    def all(self, field):
        with self.lock:
            return {
                row[0]: json.loads(row[1])
                for row in self.db.execute(
                    "SELECT profile, value FROM facts WHERE field=?", (field,)
                )
            }

    def log(self, message, profile="", channel="daemon", level="info"):
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO logs VALUES (NULL,?,?,?,?,?)",
                (int(time.time()), level, channel, profile, message),
            )

    def alert(self, message, profile="", channel="daemon"):
        self.log(message, profile, channel, "error")
        if self.notify:
            self.notify(message, profile)

    def logs(self, *, limit=100, before=None, after=None, channel="", errors=False, **_):
        limit = min(max(1, int(limit)), 500)
        clauses, args = [], []
        for clause, value in [
            ("sequence < ?", before),
            ("sequence > ?", after),
            ("channel = ?", channel),
        ]:
            if value is not None and value != "":
                clauses.append(clause)
                args.append(value)
        if errors:
            clauses.append("level='error'")
        order = "ASC" if after is not None else "DESC"
        query = "SELECT * FROM logs WHERE " + (" AND ".join(clauses) or "1")
        with self.lock:
            rows = self.db.execute(f"{query} ORDER BY sequence {order} LIMIT ?", (*args, limit + 1))
            data = [dict(row) for row in rows]
        selected = data[:limit]
        return {
            "entries": selected,
            "has_more": len(data) > limit,
            "next_before": min((r["sequence"] for r in selected), default=None),
            "next_after": max((r["sequence"] for r in selected), default=None),
        }
