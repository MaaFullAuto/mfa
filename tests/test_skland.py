"""Skland wire contracts and account boundaries. Every HTTP request is local to MockTransport."""

import json
from collections import deque
from types import SimpleNamespace

import httpx
import pytest

from mfa import skland
from mfa.config import Workspace, write_json
from mfa.skland import Accounts, ServiceError

NAME = "notifications"
TOKEN = "t" * 24
CRED = "c" * 32
LOGIN = {"phone": "12345678901", "password": "private-password"}
AUTH = {**LOGIN, "token": TOKEN, "cred": CRED, "character_uid": "123"}
ROLE = {"uid": "123", "nickName": "博士", "channelMasterId": 1}
END_ROLE = {"roleId": 88, "serverId": "1"}
NOW = 1700000000


def bindings(*roles, endfield=()):
    return {
        "list": [
            {"appCode": "other"},
            {
                "appCode": "arknights",
                "bindingList": [
                    {"uid": "404", "channelMasterId": "2", "channelName": "官服"},
                    *(roles or (ROLE,)),
                ],
            },
            {"appCode": "endfield", "bindingList": [{"roles": endfield}]},
        ]
    }


def grant(cred=CRED):
    return [{"code": "auth-code"}, {"cred": cred, "token": "signing-key"}, {}]


def gacha(**data):
    return httpx.Response(200, json={"code": 200, "data": data})


@pytest.fixture
def api(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text('[[devices]]\nname="emu"\ntype="mumu"')
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / f"{NAME}.toml").write_text(
        f'name="{NAME}"\ndevice="emu"\ncharacter_uid="123"'
    )
    ws = Workspace(tmp_path)
    write_json(ws.auth(NAME), AUTH)
    requests, replies, delays = [], deque(), []

    def handle(request):
        requests.append(request)
        item = replies.popleft()
        if callable(item):
            item = item()
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json={"code": 0, "data": item})

    clock = SimpleNamespace(time=lambda: NOW, monotonic=lambda: 100, sleep=delays.append)
    monkeypatch.setattr(skland, "time", clock)
    with httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=True) as http:
        accounts = Accounts(ws, http)
        accounts.device_id = lambda: "Btest-device"
        yield SimpleNamespace(
            accounts=accounts,
            requests=requests,
            replies=replies,
            delays=delays,
            ws=ws,
            auth=ws.auth(NAME),
            profile=ws.profiles[NAME],
        )
    assert not replies


def test_auth_stages_only_official_roles_and_pins_selected_uid(api):
    credentials = {**LOGIN, "profile": "new"}
    roles = bindings(ROLE, {"uid": "456", "channelName": "官服", "name": "同名"})
    for selection in ({}, {"selected_uid": "456"}):
        api.replies.extend([{"token": TOKEN}, *grant(), roles])
        result = api.accounts.authenticate(credentials | selection)
        for secret in (*LOGIN.values(), TOKEN, CRED, "signing-key"):
            assert secret not in str(result)
        assert not api.ws.auth("new").exists()
        if not selection:
            assert result["pending_selection"] and "staged_auth_token" not in result
            assert result["characters"] == [
                {"uid": "123", "nick_name": "博士"},
                {"uid": "456", "nick_name": "同名"},
            ]
    params = {
        "stagedAuthToken": result["staged_auth_token"],
        "profile": {"name": "new", "device": "emu"},
        "expected_revision": api.ws.version_id,
    }
    staged = api.accounts.staged(params)
    summary = api.ws.save("profile.save", params, lambda *_: None, staged)
    assert api.accounts.local("new") == AUTH | {"character_uid": "456"}
    assert TOKEN not in str(summary) and LOGIN["password"] not in str(summary)
    with pytest.raises(ValueError, match="已过期"):
        api.accounts.staged(params)
    with pytest.raises(ValueError, match="原绑定角色"):
        api.accounts.authenticate(credentials | {"selected_uid": "123"})


def test_refresh_validates_identity_and_persists_even_if_snapshot_fails(api):
    api.replies.extend(
        [
            httpx.Response(200, json={"code": 10002}),
            httpx.Response(401, json={"status": 3}),
            {"token": "p" * 24},
            *grant("n" * 32),
            bindings(),
            {"items": [], "characters": []},
            {"status": {"uid": "123", "storeTs": 0}},
        ]
    )
    with pytest.raises(ServiceError, match="观测时间"):
        api.accounts.perform(NAME, "snapshot")
    assert api.accounts.local(NAME) == AUTH | {"token": "p" * 24, "cred": "n" * 32}
    assert [q.url.path for q in api.requests] == [
        "/api/v1/auth/refresh",
        "/user/oauth2/v2/grant",
        "/user/auth/v1/token_by_phone_password",
        "/user/oauth2/v2/grant",
        "/api/v1/user/auth/generate_cred_by_code",
        "/api/v1/user/check",
        "/api/v1/game/player/binding",
        "/api/v1/game/cultivate/player",
        "/api/v1/game/player/info",
    ]
    assert "sign" not in api.requests[0].headers
    assert all("cred" not in q.headers and "sign" not in q.headers for q in api.requests[1:5])
    assert json.loads(api.requests[2].content) == LOGIN
    assert all(q.headers["cred"] == "n" * 32 and q.headers["sign"] for q in api.requests[5:])
    assert all(q.url.query == b"uid=123" for q in api.requests[-2:])


@pytest.mark.parametrize("roles", [bindings(ROLE, ROLE), bindings({**ROLE, "uid": "222"})])
def test_failed_binding_never_persists_or_shares_new_credentials(api, roles):
    api.replies.extend([*grant("r" * 32), roles])
    with pytest.raises(ServiceError, match="官服角色"):
        api.accounts.perform(NAME, "arkgacha", confirmed=True)
    assert api.accounts.local(NAME) == AUTH
    assert all(q.url.host in {"as.hypergryph.com", "zonai.skland.com"} for q in api.requests)


def test_background_refresh_cannot_overwrite_newer_credentials(api):
    manual = AUTH | {"cred": "m" * 32}

    def concurrent_reauth():
        write_json(api.auth, manual)
        return bindings()

    api.replies.extend([*grant("r" * 32), concurrent_reauth])
    with pytest.raises(ServiceError, match="凭据已变更"):
        api.accounts.perform(NAME, "arkgacha", confirmed=True)
    assert api.accounts.local(NAME) == manual


def test_endfield_checks_every_role_and_validates_receipt(api):
    api.replies.extend([{"token": "key"}, {}, bindings()])
    assert api.accounts.perform(NAME, "endfield") == "no_role"
    roles = bindings(endfield=[END_ROLE, {"roleId": "9", "serverId": 2}])
    api.replies.extend([{"token": "key"}, {}, roles, {"hasToday": True}, {"hasToday": False}, {}])
    assert api.accounts.perform(NAME, "endfield") == "checked_in"
    assert [request.headers["sk-game-role"] for request in api.requests[-3:]] == [
        "3_88_1",
        "3_9_2",
        "3_9_2",
    ]


def test_daily_and_once_only_upload_never_cross_sites(api):
    api.profile["uploads"] = {"arkgacha": True}
    for confirmed in (False, "true", 1):
        with pytest.raises(ServiceError, match="未授权"):
            api.accounts.perform(NAME, "endgacha", confirmed=confirmed)
    assert not api.requests
    for site in ("arkgacha", "endgacha"):
        api.replies.extend(
            [
                *grant(),
                bindings(endfield=[END_ROLE]),
                gacha(queueId="q"),
                gacha(status="processing"),
                gacha(status="done"),
            ]
        )
        api.accounts.perform(NAME, site, confirmed=site == "endgacha")
        submit, first, last = api.requests[-3:]
        assert submit.url.path == "/backend/analyze/submit"
        assert json.loads(submit.content) == {
            "token": TOKEN,
            "autoLogout": False,
            "fixRecord": False,
        }
        for request in (submit, first, last):
            assert request.url.host == f"{site}.kwer.top"
            assert request.method == "POST"
            assert "cred" not in request.headers and "sign" not in request.headers
            assert LOGIN["phone"].encode() not in request.content
            assert LOGIN["password"].encode() not in request.content
        for request in (first, last):
            assert request.url.path == "/backend/analyze/query"
            assert json.loads(request.content) == {"queueId": "q"}
    assert api.profile["uploads"] == {"arkgacha": True}
    assert api.delays == [2] * 4


def test_endgacha_rejects_empty_or_invalid_roles(api):
    api.replies.extend(
        [
            *grant(),
            bindings(
                endfield=[{"serverId": "1"}, {"roleId": "2"}, {"roleId": "", "serverId": "1"}]
            ),
        ]
    )
    with pytest.raises(ServiceError, match="没有终末地角色"):
        api.accounts.perform(NAME, "endgacha", confirmed=True)
    assert not any(request.url.host.endswith("kwer.top") for request in api.requests)


def test_revocation_while_waiting_for_login_blocks_submit(api):
    api.profile["uploads"] = {"arkgacha": True}

    def revoke():
        api.profile["uploads"]["arkgacha"] = False
        return bindings()

    api.replies.extend([*grant(), revoke])
    with pytest.raises(ServiceError, match="未授权"):
        api.accounts.perform(NAME, "arkgacha")
    assert not any(request.url.host.endswith("kwer.top") for request in api.requests)


def test_expired_upload_token_is_replaced_once_and_revalidated(api):
    expired = httpx.Response(200, json={"code": 400, "msg": f"Token 失效 {TOKEN}"})
    api.replies.extend(
        [
            *grant(),
            bindings(),
            gacha(queueId="q"),
            expired,
            {"token": "p" * 24},
            *grant("n" * 32),
            bindings(),
            expired,
        ]
    )
    with pytest.raises(ServiceError) as err:
        api.accounts.perform(NAME, "arkgacha", confirmed=True)
    assert TOKEN not in str(err.value)
    assert api.accounts.local(NAME) == AUTH | {"cred": "n" * 32, "token": "p" * 24}
    submits = [q for q in api.requests if q.url.path.endswith("/submit")]
    assert [json.loads(q.content)["token"] for q in submits] == [TOKEN, "p" * 24]


@pytest.mark.parametrize(
    "responses",
    [
        [gacha(queueId="")],
        [gacha(queueId="q"), gacha(status="unknown")],
        [gacha(queueId="q"), *(gacha(status="queued") for _ in range(30))],
        [httpx.Response(503, json={"code": 503, "msg": TOKEN})],
    ],
)
def test_ambiguous_upload_is_not_a_success_or_login_retry(api, responses):
    api.replies.extend([*grant(), bindings(), *responses])
    with pytest.raises(ServiceError) as err:
        api.accounts.perform(NAME, "arkgacha", confirmed=True)
    assert TOKEN not in str(err.value)
    assert not any(q.url.path.endswith("phone_password") for q in api.requests)


def test_failed_endfield_role_does_not_block_other_roles(api):
    roles = bindings(endfield=[END_ROLE, {"roleId": "9", "serverId": 2}])
    api.replies.extend([{"token": "key"}, {}, roles, {"hasToday": None}, {"hasToday": True}])
    with pytest.raises(ServiceError, match="终末地角色签到失败"):
        api.accounts.perform(NAME, "endfield")
    assert api.requests[-1].headers["sk-game-role"] == "3_9_2"
