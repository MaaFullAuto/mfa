"""One-way notification delivery. Only in-memory HTTP and WebSocket transports."""

import json
from collections import Counter
from threading import Event
from unittest.mock import Mock

import httpx
import pytest

from mfa import notifications
from mfa.config import Conflict

TURBO = "SCTfixturePrivate1234"
V3 = "sctp123tfixturePrivate5678"
BOT = {"bot_id": "one", "secret": "fixture-secret", "users": ["first", " second ", "first"]}


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(notifications, "connect", Mock(side_effect=AssertionError("unexpected WS")))
    instance = notifications.Notifications(tmp_path, Mock(), Mock())
    try:
        yield instance
    finally:
        instance.close()


def save(service, **patch):
    return service.save({"expected_revision": service.summary()["revision"], **patch})


def test_save_redacted_secrets_by_bot_id_and_revision(service, tmp_path):
    before = service.summary()
    first = save(
        service,
        serverchan={"enabled": True, "add_send_keys": [TURBO, V3, TURBO]},
        wecom={"enabled": True, "bots": [BOT]},
    )
    assert first["serverchan"]["send_keys"] == ["****1234", "****5678"]
    assert first["wecom"]["bots"] == [
        {"bot_id": "one", "users": ["first", "second"], "has_secret": True}
    ]
    with pytest.raises(Conflict):
        service.save({"expected_revision": before["revision"], "wecom": {"enabled": False}})
    save(service, serverchan={"enabled": True, "remove_send_keys": [0]})
    second = save(service, wecom={"enabled": False, "bots": [{"bot_id": "one", "users": ["abc"]}]})
    assert not any(secret in repr(second) for secret in [V3, TURBO, BOT["secret"]])
    assert second["serverchan"]["send_keys"] == ["****5678"]
    stored = json.loads(service.path.read_bytes())
    assert stored["wecom"]["bots"][0]["secret"] == BOT["secret"]
    restarted = notifications.Notifications(tmp_path, Mock(), Mock())
    try:
        assert restarted.summary() == second
    finally:
        restarted.close()


@pytest.mark.parametrize(
    "patch",
    [
        {"wecom": {"enabled": True, "bots": [BOT, BOT]}},
        {"wecom": {"enabled": True, "bots": [{"bot_id": "other", "users": ["first"]}]}},
        {"wecom": {"enabled": True, "bots": [{**BOT, "users": "first"}]}},
        {"wecom": {"enabled": True, "bots": [{**BOT, "users": []}]}},
        {"wecom": {"enabled": True, "bots": [BOT], "routes": {"甲": ["first"]}}},
        {"wecom": {"enabled": True, "bots": [BOT], "admins": ["first"]}},
        {"serverchan": {"enabled": True, "add_send_keys": ["sctpBADtfixture"]}},
        {"serverchan": {"enabled": True, "remove_send_keys": [1]}},
        {"serverchan": {"enabled": True, "remove_send_keys": [0]}},
        {"serverchan": {"enabled": "false", "add_send_keys": []}},
    ],
)
def test_invalid_changes_do_not_erase_credentials(service, patch):
    before = save(
        service,
        serverchan={"enabled": True, "add_send_keys": [TURBO]},
        wecom={"enabled": True, "bots": [BOT]},
    )
    original = service.path.read_bytes()
    with pytest.raises(ValueError) as error:
        save(service, **patch)
    assert BOT["secret"] not in str(error.value) and "sctpBADtfixture" not in str(error.value)
    assert service.path.read_bytes() == original and service.summary() == before


def test_never_overwrite_account_or_an_external_edit(tmp_path):
    account = tmp_path / "auth" / "notifications.json"
    account.parent.mkdir()
    account.write_text('{"character_uid":"123"}')
    service = notifications.Notifications(tmp_path, Mock(), Mock())
    try:
        save(service, serverchan={"enabled": True, "add_send_keys": [TURBO]})
        assert json.loads(account.read_bytes()) == {"character_uid": "123"}
        service.path.write_text("{}")
        with pytest.raises(Conflict):
            save(service, wecom={"enabled": True, "bots": [BOT]})
        assert service.path.read_bytes() == b"{}"
    finally:
        service.close()


def test_corrupt_file_does_not_block_startup_or_get_overwritten(tmp_path, service):
    save(service, wecom={"enabled": True, "bots": [BOT]})
    service.path.write_text('{"secret":"fixture-secret"')
    restarted = notifications.Notifications(tmp_path, Mock(), Mock())
    try:
        assert restarted.summary()["error"]
        with pytest.raises(Conflict):
            save(restarted, serverchan={"enabled": True, "add_send_keys": [TURBO]})
        assert service.path.read_text() == '{"secret":"fixture-secret"'
        assert "fixture-secret" not in repr(restarted.state.log.call_args_list)
    finally:
        restarted.close()


def test_multibyte_pages_preserve_order_and_line_breaks():
    text = "前文\n" + "长行😀" * 5000 + "\n末尾"
    parts = list(notifications.chunks(text, 3800))
    assert "".join(parts) == text
    assert all(0 < len(part.encode()) <= 3800 for part in parts)


class Socket:
    def __init__(self, sent):
        self.sent = sent
        self.bot = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def send(self, raw):
        msg = json.loads(raw)
        if msg["cmd"] == "aibot_subscribe":
            self.bot = msg["body"]["bot_id"]
        self.sent.append((self.bot, msg["cmd"], msg["body"]))
        self.frames = iter(
            [
                {"cmd": "aibot_msg_callback", "body": {"text": {"content": "/run 甲 / A"}}},
                {"headers": {"req_id": "unrelated"}, "errcode": -1},
                {
                    "cmd": "aibot_event_callback",
                    "body": {"event": {"eventtype": "disconnected_event"}},
                }
                if self.bot == "lost"
                else {
                    "headers": msg["headers"],
                    "errcode": int(msg["body"].get("chatid") == "first"),
                },
            ]
        )

    def recv(self, timeout):
        return json.dumps(next(self.frames))


def test_broadcast_is_independent_and_never_processes_commands(service, monkeypatch):
    sent = []
    monkeypatch.setattr(notifications, "connect", lambda *a, **kw: Socket(sent))
    bots = [BOT, {**BOT, "bot_id": "lost"}, {**BOT, "bot_id": "two", "users": ["second"]}]
    save(service, wecom={"enabled": True, "bots": bots})
    service.notify("公招保留", "甲")
    service.notify("维护", "")
    service.close()
    assert Counter((b, cmd) for b, cmd, _ in sent) == {
        ("one", "aibot_subscribe"): 2,
        ("one", "aibot_send_msg"): 4,
        ("two", "aibot_subscribe"): 2,
        ("two", "aibot_send_msg"): 2,
        ("lost", "aibot_subscribe"): 2,
    }
    for bot in ["one", "two"]:
        texts = [
            body["markdown"]["content"]
            for b, _, body in sent
            if b == bot and body.get("chatid") == "second"
        ]
        assert len(texts) == 2 and any("甲" in text and "公招保留" in text for text in texts)
        assert any("维护" in text for text in texts)
    assert service.state.log.call_count == 4
    assert BOT["secret"] not in repr(service.state.log.call_args_list)


def test_slow_or_failed_send_key_does_not_block_other_keys(service):
    save(service, serverchan={"enabled": True, "add_send_keys": [TURBO, V3]})
    arrived = Event()
    resume = Event()

    def post(url, **kwargs):
        if TURBO in url:
            resume.wait(timeout=4)
            raise OSError(url)
        arrived.set()
        return httpx.Response(200, json={"code": 1})

    service.http.post.side_effect = post
    service.notify("告警", "乙")
    try:
        assert arrived.wait(timeout=2)
    finally:
        resume.set()
        service.close()
    assert {call.args[0] for call in service.http.post.call_args_list} == {
        f"https://sctapi.ftqq.com/{TURBO}.send",
        f"https://123.push.ft07.com/send/{V3}.send",
    }
    warnings = repr(service.state.log.call_args_list)
    assert service.state.log.call_count == 2 and TURBO not in warnings and V3 not in warnings


def test_no_delivery_while_disabled(service):
    save(
        service,
        serverchan={"enabled": False, "add_send_keys": [TURBO]},
        wecom={"enabled": False, "bots": [BOT]},
    )
    service.notify("告警", "")
    service.close()
    service.http.post.assert_not_called()
    notifications.connect.assert_not_called()


def test_only_one_active_connection_per_bot(service, monkeypatch):
    save(service, wecom={"enabled": True, "bots": [BOT, {**BOT, "bot_id": "two"}]})
    first, other, resume = Event(), Event(), Event()
    blocked = []

    def deliver(bot, title, message):
        if bot["bot_id"] == "two":
            if message == "续报":
                other.set()
        elif message == "首次":
            first.set()
            resume.wait(timeout=4)
        else:
            blocked.append(resume.is_set())

    monkeypatch.setattr(notifications, "wecom", deliver)
    service.notify("首次", "")
    try:
        assert first.wait(timeout=2)
        service.notify("续报", "")
        assert other.wait(timeout=2)
    finally:
        resume.set()
        service.close()
    assert blocked == [True]


def test_timeout_does_not_skip_next_recipient_or_split_characters(service, monkeypatch):
    sent = []

    class TimedOut(Socket):
        def recv(self, timeout):
            if self.sent[-1][2].get("chatid") == "first":
                raise TimeoutError
            return super().recv(timeout)

    monkeypatch.setattr(notifications, "connect", lambda *a, **kw: TimedOut(sent))
    save(service, wecom={"enabled": True, "bots": [BOT]})
    text = "甲😀" * 2000
    service.notify(text, "账号")
    service.close()
    heading = "**MAA Full Auto · 账号**\n\n"
    pages = [b["markdown"]["content"] for _, _, b in sent if b.get("chatid") == "second"]
    assert all(page.startswith(heading) and len(page.encode()) <= 3800 for page in pages)
    assert "".join(page.removeprefix(heading) for page in pages) == text
    assert service.state.log.call_count == 1


def test_invalid_bot_config_does_not_disable_valid_send_keys(service, tmp_path):
    save(service, serverchan={"enabled": True, "add_send_keys": [TURBO]})
    stored = json.loads(service.path.read_bytes())
    stored["wecom"] = {"enabled": True, "bots": [BOT, BOT]}
    service.path.write_text(json.dumps(stored))
    http = Mock()
    http.post.return_value = httpx.Response(200, json={"code": 0})
    restarted = notifications.Notifications(tmp_path, http, Mock())
    try:
        assert restarted.summary()["error"]
        restarted.notify("告警", "")
    finally:
        restarted.close()
    http.post.assert_called_once()
    notifications.connect.assert_not_called()
    assert json.loads(service.path.read_bytes()) == stored


def test_removing_destination_cancels_queued_delivery(service, monkeypatch):
    save(service, wecom={"enabled": True, "bots": [BOT]})
    first, resume = Event(), Event()
    sent = []

    def deliver(bot, title, message):
        sent.append(message)
        first.set()
        resume.wait(timeout=4)

    monkeypatch.setattr(notifications, "wecom", deliver)
    service.notify("发送中", "")
    try:
        assert first.wait(timeout=2)
        service.notify("排队中", "")
        save(service, wecom={"enabled": False, "bots": []})
    finally:
        resume.set()
        service.close()
    assert sent == ["发送中"]
