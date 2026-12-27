"""MFA account bindings, credential storage and explicit third-party upload consent."""

import json
import re
import secrets
import threading
import time
from collections import defaultdict
from dataclasses import asdict

from skland_api import AuthInfo, cached_device_id, request_json
from skland_api import SklandApiException as ServiceError

from .config import name_of, write_json

UPLOAD = {"arkgacha": "https://arkgacha.kwer.top", "endgacha": "https://endgacha.kwer.top"}


class _UploadTokenExpired(ServiceError):
    pass


class Accounts:
    def __init__(self, workspace, http):
        self.workspace = workspace
        self.http = http
        self._locks = defaultdict(threading.Lock)
        # Workspace.save takes this same short lock for a manual re-authentication.
        self.write_lock = threading.RLock()
        self._pending = {}

    def device_id(self):
        return cached_device_id(self.http)

    def authenticate(self, params):
        name = name_of(params.get("profile"))
        auth = AuthInfo(phone=params.get("phone"), password=params.get("password"))
        pinned = self.workspace.profiles.get(name, {}).get("character_uid")
        uid = params.get("selected_uid", pinned)
        if pinned and uid != pinned:
            raise ValueError("重新认证只能选择原绑定角色")
        with auth.full_auth(self.http, device_id=self.device_id) as client:
            games = client.bindings()
        roles = [asdict(role) for role in games.official]
        if uid is None and len(roles) > 1:
            return {"characters": roles, "pending_selection": True}
        selected = games.select_official(uid)
        if not re.fullmatch("[0-9]+", selected.uid):
            raise ServiceError("官服角色编号无效")
        now = time.monotonic()
        ticket = secrets.token_urlsafe()
        with self.write_lock:
            self._pending = {k: v for k, v in self._pending.items() if v[0] > now}
            data = auth.to_dict() | {"character_uid": selected.uid, "profile": name}
            self._pending[ticket] = (now + 900, data)
        return {"characters": roles, "selected_uid": selected.uid, "staged_auth_token": ticket}

    def staged(self, params):
        key = params.get("stagedAuthToken")
        if key:
            with self.write_lock:
                expires, auth = self._pending.pop(key, (0, None))
            if expires <= time.monotonic() or not auth:
                raise ValueError("认证已过期，请重新登录")
            return auth

    def local(self, name):
        path = self.workspace.auth(name)
        if not path.is_file() or path.is_symlink() or name not in self.workspace.profiles:
            raise ValueError(f"{name} 尚未认证")
        try:
            data = json.loads(path.read_bytes())
        except (ValueError, RecursionError):
            raise ValueError(f"{name} 认证文件不可读") from None
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("phone"), str)
            or not re.fullmatch(r"[0-9]{11}", data["phone"])
        ):
            raise ValueError(f"{name} 缺少可用于切号的手机号")
        uid = self.workspace.profiles[name].get("character_uid")
        if not uid or data.get("character_uid") != uid:
            raise ValueError(f"{name} 角色未绑定，请认证")
        return data

    def _check_permission(self, name, operation, confirmed):
        profile = self.workspace.profiles.get(name)
        if not profile or not profile.get("enabled", True):
            raise ServiceError("账号不存在或已停用")
        if (
            operation in UPLOAD
            and confirmed is not True
            and profile.get("uploads", {}).get(operation) is not True
        ):
            raise ServiceError("未授权向该站点上传")

    def _session(self, name, operation, confirmed, renew):
        with self._locks[name]:
            self._check_permission(name, operation, confirmed)
            original = self.local(name)
            # The account token itself must belong to the bound role before sharing it.
            auth = AuthInfo(
                phone=original["phone"],
                password=original.get("password"),
                cred=None if operation in UPLOAD else original.get("cred"),
                token=None if renew else original.get("token"),
            )
            session = auth.full_auth(self.http, device_id=self.device_id)
            games = session.bindings()
            games.select_official(original["character_uid"])
            refreshed = original | auth.to_dict()
            with self.write_lock:
                if self.local(name) != original:
                    raise ServiceError("账号凭据已变更，请重试")
                if refreshed != original:
                    write_json(self.workspace.auth(name), refreshed)
                self._check_permission(name, operation, confirmed)
            if operation == "endgacha" and not games.endfield:
                raise ServiceError("账号没有终末地角色")
            return session, refreshed, games.endfield

    def perform(self, name, operation, *, confirmed=False):
        if operation not in ("snapshot", "checkin", "endfield", *UPLOAD):
            raise ValueError("无效操作")
        try:
            session, auth, endfield = self._session(name, operation, confirmed, False)
            if operation == "snapshot":
                return session.snapshot(auth["character_uid"])
            if operation == "checkin":
                session.checkin(auth["character_uid"])
                return "checked_in"
            if operation == "endfield":
                failed = False
                for role in endfield:
                    try:
                        session.endfield_checkin(role)
                    except ServiceError:
                        failed = True
                if failed:
                    raise ServiceError("部分终末地角色签到失败")
                return "checked_in" if endfield else "no_role"
            try:
                self.upload(operation, auth["token"])
            except _UploadTokenExpired:
                _, auth, _ = self._session(name, operation, confirmed, True)
                self.upload(operation, auth["token"])
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            raise ServiceError("在线服务暂不可用或响应不完整") from None

    def upload(self, site, token):
        if not isinstance(token, str) or len(token.encode()) != 24:
            raise ServiceError("请重新认证后再上传")
        url = UPLOAD[site] + "/backend/analyze/"

        def post(route, body):
            status, obj = request_json(
                self.http, "POST", url + route, 256 * 1024, json=body, timeout=20
            )
            if not 200 <= status < 300 or obj.get("code") != 200:
                message = obj.get("msg")
                if (
                    status in (200, 400, 401)
                    and isinstance(message, str)
                    and ("token" in message.lower() or "失效" in message)
                ):
                    raise _UploadTokenExpired("鹰角账号 Token 已过期")
                raise ServiceError(f"{site} 提交失败")
            return obj["data"]

        queue = post("submit", {"token": token, "autoLogout": False, "fixRecord": False})["queueId"]
        if not isinstance(queue, str) or not queue.strip():
            raise ServiceError(f"{site} 未返回有效的排队编号")
        for _ in range(30):
            time.sleep(2)
            status = post("query", {"queueId": queue}).get("status")
            if status in ("done", "finished", "success"):
                return
            if status not in ("waiting", "processing", "pending", "queued", "running", None):
                break
        raise ServiceError(f"{site} 未确认上传成功")
