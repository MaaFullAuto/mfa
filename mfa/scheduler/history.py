"""Completed runs retain the task outcomes and attempt IDs needed for diagnostics."""

import json

from . import tree


def page(db, limit, before, profile):
    if type(limit) is not int or limit <= 0:
        raise ValueError("历史记录条数必须是正整数")
    # A reservation can finish much later than a subsequently submitted immediate run.
    sql = "SELECT payload FROM scheduler_runs WHERE status<>'active'"
    args = []
    if before is not None:
        sql += """ AND (json_extract(payload,'$.finished_at'), rowid) < (
            SELECT json_extract(payload,'$.finished_at'), rowid FROM scheduler_runs WHERE run_id=?
        )"""
        args.append(before)
    if profile is not None:
        sql += """ AND EXISTS (
            SELECT 1 FROM json_tree(payload,'$.root') WHERE key='account' AND value=?
        )"""
        args.append(profile)
    sql += " ORDER BY json_extract(payload,'$.finished_at') DESC, rowid DESC LIMIT ?"
    return [tree.view(json.loads(row[0])) for row in db.execute(sql, (*args, limit))]


def remove(node, profile, attempts):
    if node["kind"] == "atom":
        if node["account"] != profile:
            return True
        attempts.extend(a["id"] for a in node.get("attempts", []))
        return False
    node["items"] = [child for child in node["items"] if remove(child, profile, attempts)]
    return bool(node["items"])


def forget(db, profile, encode):
    """Prune just this participant, preserving unrelated evidence and occurrence IDs."""
    attempts = []
    rows = db.execute(
        """SELECT run_id, payload FROM scheduler_runs WHERE status<>'active' AND EXISTS(
            SELECT 1 FROM json_tree(payload,'$.root') WHERE key='account' AND value=?
        )""",
        (profile,),
    ).fetchall()
    for run_id, payload in rows:
        run = json.loads(payload)
        if remove(run["root"], profile, attempts):
            tree.settle(run, max(a["finished_at"] for a in tree.atoms(run["root"])))
            db.execute(
                "UPDATE scheduler_runs SET status=?,payload=? WHERE run_id=?",
                (run["status"], encode(run), run_id),
            )
        else:
            db.execute("DELETE FROM scheduler_runs WHERE run_id=?", (run_id,))
    db.execute(
        """DELETE FROM scheduler_hooks WHERE EXISTS(
            SELECT 1 FROM json_tree(node) WHERE key='account' AND value=?
        )""",
        (profile,),
    )
    db.execute(
        """DELETE FROM scheduler_receipts WHERE EXISTS(
            SELECT 1 FROM json_each(request,'$.profiles') WHERE value=?
        ) OR EXISTS(
            SELECT 1 FROM json_tree(response,'$.run.root') WHERE key='account' AND value=?
        )""",
        (profile, profile),
    )
    db.execute("DELETE FROM scheduler_alerts WHERE profile=?", (profile,))
    db.execute("DELETE FROM scheduler_shifts WHERE profile=?", (profile,))
    return attempts
