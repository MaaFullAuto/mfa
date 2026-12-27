"""Use temporary evidence and in-memory fakes for all network and desktop calls."""

import os
import stat
import sys
import threading
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import httpx
import pytest

from mfa.platform import Platform, history, releases, windows

NOW = 1_800_000_000
A, B, C = ("a" * 32, "b" * 32, "c" * 32)


@pytest.fixture
def daemon(tmp_path):
    background = {}
    responses = []
    requests = []

    def handle(request):
        requests.append(request)
        return responses.pop(0)

    def submit(name, fn, *args):
        background.setdefault(name, partial(fn, *args))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        d = SimpleNamespace(
            lock=threading.RLock(),
            shutdown=threading.Event(),
            wake=threading.Event(),
            clock=Mock(return_value=NOW),
            state=Mock(),
            scheduler=Mock(),
            devices=Mock(),
            instances={"shared"},
            workspace=SimpleNamespace(root=tmp_path.resolve(), settings={}),
            core=tmp_path / "core",
            http=client,
            requests=requests,
            responses=responses,
            background=background,
            _background=submit,
        )
        d.platform = Platform(d)
        yield d


def release(**overrides):
    portable = {
        "name": "maa-fullauto-v9.10.0-win-x64.zip",
        "state": "uploaded",
        "size": 500_000_000,
    }
    return {
        "tag_name": "v9.10.0",
        "html_url": "https://example.org/",
        "assets": [portable],
        **overrides,
    }


def test_stable_metadata_only_and_conditional_recheck(daemon):
    d = daemon
    d.responses.extend(
        [
            httpx.Response(200, json=release(), headers={"ETag": '"build"'}),
            httpx.Response(304),
            httpx.Response(200, json={"tag_name": "v0.0.1"}),
        ]
    )
    platform = d.platform
    platform.tick(NOW)
    assert "app_update" not in d.background
    started = platform.call("app.update.check", {})
    assert started["started"] and started["status"]["phase"] == "checking"
    assert not platform.call("app.update.check", {})["started"]
    d.background.pop("app_update")()
    status = platform.status()["app_update"]
    assert status["phase"] == "available" and status["available_version"] == "9.10.0"
    assert status["release_url"] == releases.TAGS + "9.10.0"
    assert status["last_checked_at"] == NOW and status["next_check_at"] == NOW + 21600
    with pytest.raises(ValueError, match="频繁"):
        platform.call("app.update.check", {})
    d.clock.return_value = status["next_check_at"]
    platform.tick(d.clock())
    d.background.pop("app_update")()
    assert d.requests[1].headers["If-None-Match"] == '"build"'
    assert platform.status()["app_update"]["phase"] == "available"
    d.state.log.assert_called_once()
    platform.call("app.update.check", {})
    d.background.pop("app_update")()
    assert platform.status()["app_update"]["phase"] == "idle"
    assert "If-None-Match" not in d.requests[-1].headers
    assert [(r.method, str(r.url)) for r in d.requests] == [("GET", releases.LATEST)] * 3


@pytest.mark.parametrize(
    "overrides",
    [
        {"draft": True},
        {"prerelease": True},
        {"tag_name": "v9.10.0-rc1"},
        {"tag_name": "v09.10.0"},
        {"assets": []},
        {"assets": [{"name": "maa-fullauto-v9.10.0-win-x64.zip", "state": "new", "size": 200}]},
    ],
)
def test_only_stable_uploaded_windows_package_is_eligible(overrides):
    with pytest.raises(ValueError):
        releases._candidate(release(**overrides))


def test_disabled_manual_check_and_bounded_backoff(daemon):
    d = daemon
    d.responses.extend(
        [
            httpx.Response(429, headers={"Retry-After": "700"}),
            httpx.Response(500),
            httpx.Response(200, content=b" " * (1024 * 1024 + 1)),
        ]
    )
    d.workspace.settings["app_update"] = {"enabled": False}
    d.platform.tick(NOW + 3600)
    assert "app_update" not in d.background
    assert d.platform.status()["app_update"]["phase"] == "disabled"
    d.platform.call("app.update.check", {})
    d.background.pop("app_update")()
    assert d.platform.status()["app_update"]["next_check_at"] is None
    d.workspace.settings["app_update"]["enabled"] = True
    for delay in (700, 600, 1200):
        status = d.platform.status()["app_update"]
        assert status["phase"] == "failed" and status["last_error"]
        assert status["next_check_at"] == d.clock() + delay
        if d.responses:
            d.clock.return_value = status["next_check_at"]
            d.platform.tick(d.clock())
            d.background.pop("app_update")()


def evidence(d, attempt_id):
    folder = d.workspace.root / "runs" / attempt_id
    (folder / "session-test").mkdir(parents=True)
    (folder / "session-test/callbacks.jsonl").write_bytes(b"{}\n")
    return folder


def attempt(aid, status, age):
    return {"id": aid, "status": status, "finished_at": NOW - age * history.DAY}


def test_history_and_cleanup_keep_running_and_unrelated_folders(daemon):
    d = daemon
    ok, failed, running, other = [evidence(d, aid) for aid in (A, B, C, "notes")]
    done = [attempt(A, "succeeded", 4), attempt(B, "retry", 4)]
    d.scheduler.finished_attempts.return_value = done
    items = [*done, {"id": C, "status": "running"}]
    result = d.platform.detail({"occurrences": [{"attempts": items}]})
    assert [i["artifact"] for i in result["occurrences"][0]["attempts"]] == [
        {"available": True, "kind": "runs", "total_bytes": 3},
        {"available": True, "kind": "diagnostics", "total_bytes": 3},
        {"available": False},
    ]
    with pytest.raises(ValueError):
        d.platform.call("runs.artifact.resolve", {"attempt_id": C})
    d.workspace.settings["retention"] = {"enabled": False}
    d.platform.tick(NOW)
    assert not d.background
    d.workspace.settings["retention"]["enabled"] = True
    d.platform.tick(NOW)
    d.background.pop("retention")()
    d.state.prune_logs.assert_called_once_with(NOW - 7 * history.DAY)
    assert not ok.exists() and failed.exists() and running.exists() and other.exists()
    d.platform.tick(NOW + 1)
    assert not d.background
    history.cleanup(d, NOW, {"diagnostics_days": 0})
    assert not failed.exists() and running.exists() and other.exists()


def test_resolve_relative_evidence_and_reveal_only_in_explorer(daemon, monkeypatch):
    d = daemon
    folder = evidence(d, B)
    path = folder / "session-test/callbacks.jsonl"
    d.scheduler.finished_attempts.return_value = [attempt(B, "interrupted", 1)]
    request = {"attempt_id": B, "file": r"session-test\callbacks.jsonl"}
    assert d.platform.call("runs.artifact.resolve", request) == {
        "kind": "diagnostics",
        "relative_path": f"runs/{B}",
        "path": str(path),
    }
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("SystemRoot", str(d.workspace.root))
    launch = Mock()
    monkeypatch.setattr(windows.subprocess, "Popen", launch)
    assert d.platform.call("runs.reveal_artifact", request) == {"revealed": True}
    launch.assert_called_once_with([d.workspace.root / "explorer.exe", "/select,", path])
    launch.reset_mock()
    for file in (
        "",
        "..",
        "../outside",
        "/absolute",
        r"C:\temp\file",
        "stream:part",
        r"..\auth\abc.json",
        "session-test",
        "session-test/../missing",
    ):
        with pytest.raises(ValueError):
            d.platform.call("runs.reveal_artifact", {**request, "file": file})
    with pytest.raises(ValueError):
        d.platform.call("runs.reveal_artifact", {"attempt_id": "../outside"})
    launch.assert_not_called()


@pytest.mark.parametrize("parent", ["runs", A])
def test_reparse_directory_never_revealed_or_removed(daemon, monkeypatch, parent):
    d = daemon
    folder = evidence(d, A)
    d.scheduler.finished_attempts.return_value = [attempt(A, "succeeded", 30)]
    original = Path.lstat

    def reparse(path):
        if path.name == parent:
            return SimpleNamespace(
                st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        return original(path)

    monkeypatch.setattr(Path, "lstat", reparse)
    with pytest.raises(ValueError, match="链接"):
        d.platform.call("runs.artifact.resolve", {"attempt_id": A})
    history.cleanup(d, NOW, {})
    assert folder.is_dir()
    d.state.log.assert_called_once()


def test_windows_startup_command_uses_windowless_sibling_and_absolute_paths(tmp_path, monkeypatch):
    executable = tmp_path / "Python 环境" / "python.exe"
    executable.parent.mkdir()
    windowless = executable.with_name("pythonw.exe")
    windowless.touch()
    monkeypatch.setattr(windows, "sys", SimpleNamespace(executable=str(executable)))
    root, core = tmp_path / "临时 数据", tmp_path / "Core Files"
    assert (
        windows._command(root, core)
        == f'"{windowless}" -m mfa --data-dir "{root}" --core "{core}" serve'
    )


def test_hkcu_owner_and_length_guards(daemon, monkeypatch):
    p = daemon.platform
    reg = MagicMock(KEY_QUERY_VALUE=1, KEY_SET_VALUE=2, REG_SZ=1)
    key = reg.OpenKey.return_value = reg.CreateKeyEx.return_value
    monkeypatch.setitem(sys.modules, "winreg", reg)
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    command = Mock(return_value="local")
    monkeypatch.setattr(windows, "_command", command)
    reg.QueryValueEx.return_value = ("other", 1)
    assert p.call("startup.get", {}) == {"enabled": False, "writable": False}
    with pytest.raises(ValueError, match="工作区"):
        p.call("startup.set", {"enabled": True})
    p.call("startup.set", {"enabled": False})
    reg.SetValueEx.assert_not_called()
    reg.DeleteValue.assert_not_called()
    reg.QueryValueEx.side_effect = FileNotFoundError
    assert p.call("startup.set", {"enabled": True})["enabled"]
    reg.SetValueEx.assert_called_once_with(key, "MAA Full Auto", 0, 1, "local")
    reg.QueryValueEx.side_effect = None
    reg.QueryValueEx.return_value = ("local", 1)
    assert p.call("startup.get", {}) == {"enabled": True, "writable": True}
    p.call("startup.set", {"enabled": False})
    reg.DeleteValue.assert_called_once_with(key, "MAA Full Auto")
    command.return_value = "a" * 259 + "📁"
    assert not p.call("startup.get", {})["writable"]
    with pytest.raises(ValueError, match="260"):
        p.call("startup.set", {"enabled": True})
    with pytest.raises(ValueError, match="布尔"):
        p.call("startup.set", {"enabled": 1})


def test_tray_actions_are_explicit_and_only_target_bound_instances(daemon, monkeypatch):
    menu = {}
    icon = Mock()
    tray = SimpleNamespace(
        Icon=Mock(return_value=icon),
        Menu=MagicMock(),
        MenuItem=lambda title, callback, **_: menu.setdefault(title, callback),
    )
    opened = Mock()
    monkeypatch.setitem(sys.modules, "pystray", tray)
    monkeypatch.setitem(sys.modules, "PIL", MagicMock())
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(os, "startfile", opened, raising=False)
    url = "http://127.0.0.1:8765/maa-fullauto/webui/"
    with daemon.platform.tray(url):
        icon.run_detached.assert_called_once()
        opened.assert_not_called()
        menu["打开 WebUI"]()
        opened.assert_called_once_with(url)
        menu["隐藏模拟器"]()
        daemon.background.pop("tray")()
        menu["显示模拟器"]()
        daemon.background.pop("tray")()
        assert daemon.devices.set_window_visible.call_args_list == [
            call("shared", False),
            call("shared", True),
        ]
        menu["安全退出"]()
        assert daemon.shutdown.is_set() and daemon.wake.is_set()
    icon.stop.assert_called_once()


def test_account_removal_is_limited_to_the_selected_attempt(daemon):
    root = daemon.workspace.root
    removed, other = evidence(daemon, A), evidence(daemon, B)
    unrelated = root / "auth"
    unrelated.mkdir()
    history.remove_attempt(root, A)
    history.remove_attempt(root, A)
    for invalid in ("", ".", "..", "../auth", "/auth", str(other), ["bad"]):
        with pytest.raises(ValueError):
            history.remove_attempt(root, invalid)
    assert not removed.exists() and other.exists() and unrelated.exists()
