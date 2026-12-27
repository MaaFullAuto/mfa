"""Exercise real RPC authorization, SQLite receipts and the background service queue offline."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, call

import pytest

from mfa.config import write_json
from mfa.daemon import Daemon
from mfa.skland import ServiceError


@pytest.fixture
def daemon(tmp_path):
    (tmp_path / "config.toml").write_text('[[devices]]\nname="shared"\ntype="mumu"')
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    for uid, (name, site) in enumerate(
        [("alpha", "arkgacha"), ("bravo", "endgacha"), ("off", "arkgacha"), ("empty", "endgacha")],
        1,
    ):
        (profiles / f"{name}.toml").write_text(
            f'name="{name}"\ndevice="shared"\ncharacter_uid="{uid}"\n'
            f"enabled={str(name != 'off').lower()}\n[uploads]\n{site}=true"
        )
        if name != "empty":
            write_json(tmp_path / "auth" / f"{name}.json", {"character_uid": str(uid)})
    d = Daemon(
        tmp_path, tmp_path, devices=Mock(), catalog=Mock(), http=Mock(), clock=lambda: 1700000000
    )
    d.accounts.perform = Mock(return_value="checked_in")
    try:
        yield d
    finally:
        d.close()


def receipts(report):
    return {row["profile"]: row for row in report["accounts"]}


def drain(d):
    for future in list(d.background.values()):
        future.result(timeout=3)
    d._reap(d.clock())


def test_manual_once_never_enables_upload_or_widens_batch(daemon):
    d = daemon
    for params in (
        {"profile": "bravo"},
        {"profile": "bravo", "confirmed": "true"},
        {"profile": None, "confirmed": True},
        {"profile": "off"},
        {"profile": "empty"},
    ):
        with pytest.raises(ValueError):
            d.call("arkgacha.upload.run", params)
    d.accounts.perform.assert_not_called()
    once = d.call("arkgacha.upload.run", {"profile": "bravo", "confirmed": True})
    assert once["completed"] == ["bravo"]
    d.accounts.perform.assert_called_once_with("bravo", "arkgacha", confirmed=True)
    assert d.workspace.profiles["bravo"]["uploads"] == {"endgacha": True}
    assert d.call("arkgacha.upload.run", {"confirmed": True})["completed"] == ["alpha"]
    assert d.call("endgacha.upload.run", {})["completed"] == ["bravo"]
    assert d.accounts.perform.call_args_list[1:] == [
        call("alpha", "arkgacha"),
        call("bravo", "endgacha"),
    ]


def test_partial_checkin_does_not_retry_successful_game_or_leak_errors(daemon):
    d = daemon

    def checkin(name, operation):
        if (name, operation) in (("alpha", "endfield"), ("bravo", "checkin")):
            raise ServiceError("private")
        return "checked_in"

    d.accounts.perform.side_effect = checkin
    report = d.call("skland.checkin.run", {})
    results = receipts(report)
    assert results.keys() == {"alpha", "bravo"}
    assert all(row["status"] == "partial" for row in results.values())
    assert results["alpha"]["arknights"] == results["bravo"]["endfield"] == "checked_in"
    assert "private" not in str(report) + str(d.call("alert.list", {}))
    drain(d)
    d._daily(d.clock())
    drain(d)
    d.accounts.perform.reset_mock()
    d._daily(d.clock() + 1799)
    d.accounts.perform.assert_not_called()
    d.accounts.perform.side_effect = None
    d._daily(d.clock() + 1800)
    drain(d)
    d.accounts.perform.assert_has_calls(
        [call("alpha", "endfield"), call("bravo", "checkin")], any_order=True
    )
    assert d.accounts.perform.call_count == 2
    assert all(
        row["status"] == "checked_in"
        for row in receipts(d.call("skland.checkin.status", {})).values()
    )


def test_background_and_manual_call_join_one_submission_then_roll_over_at_midnight(daemon):
    d = daemon
    started, release = Event(), Event()

    def perform(name, operation):
        if operation == "arkgacha":
            started.set()
            assert release.wait(3)
        return "no_role" if operation == "endfield" else "checked_in"

    d.accounts.perform.side_effect = perform
    with ThreadPoolExecutor(max_workers=1) as pool:
        manual = pool.submit(d.call, "arkgacha.upload.run", {"profile": "alpha"})
        try:
            assert started.wait(3)
            with d.lock:
                d._daily(d.clock())
        finally:
            release.set()
        assert manual.result(timeout=3)["completed"] == ["alpha"]
    drain(d)
    assert d.accounts.perform.call_count == 6
    d.accounts.perform.assert_has_calls(
        [
            call("alpha", "arkgacha"),
            call("bravo", "endgacha"),
            call("alpha", "checkin"),
            call("bravo", "checkin"),
            call("alpha", "endfield"),
            call("bravo", "endfield"),
        ],
        any_order=True,
    )
    assert receipts(d.call("skland.checkin.status", {}))["alpha"]["endfield"] == "no_role"
    for site, account in (("arkgacha", "alpha"), ("endgacha", "bravo")):
        states = receipts(d.call(site + ".upload.status", {}))
        assert {name for name, row in states.items() if row["status"] == "uploaded"} == {account}
    midnight = ((d.clock() + 28800) // 86400 + 1) * 86400 - 28800
    d.clock = lambda: midnight
    for method in ("skland.checkin.status", "arkgacha.upload.status", "endgacha.upload.status"):
        assert all(row["status"] == "pending" for row in receipts(d.call(method, {})).values())
    d._daily(midnight)
    drain(d)
    assert d.accounts.perform.call_count == 12


def test_profile_save_only_updates_one_account_and_never_copies_consent(daemon):
    d = daemon
    ws = d.workspace
    grants = {"arkgacha": True, "endgacha": True}
    original = ws.profiles["alpha"] | {"uploads": grants}
    d.call(
        "profile.save",
        {
            "originalName": "alpha",
            "expected_revision": ws.version_id,
            "profile": original,
        },
    )
    assert ws.profiles["alpha"]["uploads"] == grants
    assert ws.profiles["bravo"]["uploads"] == {"endgacha": True}
    for name, source in (("new", None), ("clone", "alpha")):
        profile = {"name": name, "device": "shared", "uploads": grants}
        if source:
            profile["character_uid"] = original["character_uid"]
        d.call(
            "profile.save",
            {
                "copyFrom": source,
                "expected_revision": ws.version_id,
                "profile": profile,
            },
        )
        assert not ws.profiles[name].get("uploads")
        assert "character_uid" not in ws.profiles[name]
        assert not ws.auth(name).exists()
    d.accounts.perform.assert_not_called()
