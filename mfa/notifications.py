"""One-way delivery to the owner's SendKeys and WeCom bots."""

import json
import re
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from httpx import HTTPError, TimeoutException
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .config import Conflict, revision, write_json


def chunks(text, maximum):
    """Prefer whole lines, splitting long ones only at UTF-8 character boundaries."""
    if maximum <= 0:
        raise ValueError("通知分段长度不足")
    data = text.encode()
    start = 0
    while start < len(data):
        end = start + maximum
        if end < len(data):
            end = data.rfind(b"\n", start, end) + 1 or end
        part = data[start:end].decode(errors="ignore")
        if not part:
            raise ValueError("通知分段长度不足")
        yield part
        start += len(part.encode())


def endpoint(key):
    if isinstance(key, str) and len(key) <= 250:
        if re.fullmatch(r"SCT[A-Za-z0-9_-]+", key):
            return f"https://sctapi.ftqq.com/{key}.send"
        match = re.fullmatch(r"sctp([0-9]{1,20})t[A-Za-z0-9_-]+", key)
        if match:
            return f"https://{match[1]}.push.ft07.com/send/{key}.send"
    raise ValueError("请填写有效的 Server酱 Turbo 或 Server酱³ SendKey")


def _serverchan(edit, previous):
    if edit.keys() - {"enabled", "add_send_keys", "remove_send_keys"}:
        raise ValueError("Server酱通知设置包含未知字段")
    remove = edit.get("remove_send_keys", [])
    add = edit.get("add_send_keys", [])
    if not isinstance(remove, list) or any(
        type(i) is not int or not 0 <= i < len(previous) for i in remove
    ):
        raise ValueError("要删除的 SendKey 不存在")
    if not isinstance(add, list) or any(not isinstance(key, str) for key in add):
        raise ValueError("请提供 SendKey 列表")
    keys = [key for i, key in enumerate(previous) if i not in remove]
    for key in add:
        endpoint(key)
        if key not in keys:
            keys.append(key)
    if edit["enabled"] and not keys:
        raise ValueError("启用 Server酱前请添加 SendKey")
    if len(keys) > 16:
        raise ValueError("Server酱最多可保存 16 个 SendKey")
    return {"enabled": edit["enabled"], "send_keys": keys}


def _token(value):
    value = value.strip() if isinstance(value, str) else ""
    if not value or not value.isprintable() or " " in value:
        raise ValueError("企业微信 Bot ID、Secret 和 UserID 不能为空或包含空白字符")
    return value


def _wecom(edit, previous):
    if edit.keys() != {"enabled", "bots"} or not isinstance(edit["bots"], list):
        raise ValueError("请提供企业微信机器人列表")
    old = {bot["bot_id"]: bot["secret"] for bot in previous}
    bots = {}
    for item in edit["bots"]:
        if not isinstance(item, dict) or item.keys() - {"bot_id", "secret", "users"}:
            raise ValueError("企业微信机器人设置无效")
        key = _token(item.get("bot_id"))
        if key in bots:
            raise ValueError("企业微信 Bot ID 不能重复")
        secret = item.get("secret", "")
        if secret == "":
            if key not in old:
                raise ValueError("新增机器人或更改 Bot ID 后请填写 Secret")
            secret = old[key]
        if not isinstance(item.get("users"), list) or not item["users"]:
            raise ValueError("每个机器人至少需要一名收件人")
        users = list(dict.fromkeys(_token(user) for user in item["users"]))
        if any("," in user or "，" in user for user in users):
            raise ValueError("请将多个收件人分开填写")
        bots[key] = {"bot_id": key, "secret": _token(secret), "users": users}
    if edit["enabled"] and not bots:
        raise ValueError("启用企业微信前请添加机器人")
    return {"enabled": edit["enabled"], "bots": list(bots.values())}


def _channel(name, edit, previous=None):
    if not isinstance(edit, dict) or type(edit.get("enabled")) is not bool:
        raise ValueError("请明确选择是否启用通知渠道")
    if name == "serverchan":
        # Stored keys are write-only. The editor removes by index and adds new keys.
        if previous is None:
            if edit.keys() != {"enabled", "send_keys"}:
                raise ValueError("Server酱配置无效")
            edit = {"enabled": edit["enabled"], "add_send_keys": edit["send_keys"]}
        return _serverchan(edit, (previous or {}).get("send_keys", []))
    if name == "wecom":
        return _wecom(edit, (previous or {}).get("bots", []))
    raise ValueError("不支持的通知渠道")


class DeliveryError(Exception):
    """Only fixed local messages may be shown in the log."""


def wecom(bot, title, message):
    def send(cmd, body):
        request = uuid.uuid4().hex
        ws.send(
            json.dumps(
                {"cmd": cmd, "headers": {"req_id": request}, "body": body}, ensure_ascii=False
            )
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            event = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
            if event.get("cmd") == "aibot_event_callback":
                if event.get("body", {}).get("event", {}).get("eventtype") == "disconnected_event":
                    raise DeliveryError("机器人连接被其他客户端接管")
                continue
            if event.get("cmd") == "aibot_msg_callback":
                continue
            if event.get("headers", {}).get("req_id") == request:
                code = event.get("errcode")
                return type(code) is int and code == 0
        raise TimeoutError

    heading = f"**{title}**\n\n"
    parts = [heading + part for part in chunks(message, 3800 - len(heading.encode()))]
    with connect(
        "wss://openws.work.weixin.qq.com", open_timeout=10, close_timeout=3, proxy=None
    ) as ws:
        if not send("aibot_subscribe", {k: bot[k] for k in ("bot_id", "secret")}):
            raise DeliveryError("机器人认证失败")
        failures = 0
        for user in bot["users"]:
            for part in parts:
                body = {"chatid": user, "msgtype": "markdown", "markdown": {"content": part}}
                try:
                    accepted = send("aibot_send_msg", body)
                except TimeoutError:
                    accepted = False
                if not accepted:
                    failures += 1
                    break
        if failures:
            raise DeliveryError(f"{failures} 名收件人没有成功回执")


class Notifications:
    def __init__(self, root, http, state):
        # auth/<account>.json is reserved for game credentials, even for an account
        # named "notifications".
        self.path = root / "auth" / "notifications" / "channels.json"
        self.http, self.state = http, state
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="notifications")
        self.bot_locks = defaultdict(Lock)
        self.data = {}
        self.error = None
        try:
            self.version = self._revision()
            if self.path.exists():
                stored = json.loads(self.path.read_bytes())
                if not isinstance(stored, dict):
                    raise ValueError
                for channel, edit in stored.items():
                    try:
                        self.data[channel] = _channel(channel, edit)
                    except ValueError:
                        self.error = "部分通知渠道配置无效，请检查 auth/notifications/channels.json 后重启后台"
        except (OSError, ValueError):
            self.version = None
            self.error = "无法读取通知配置，请检查 auth/notifications/channels.json 后重启后台"
        if self.error:
            state.log(self.error, channel="notification", level="warn")

    def _revision(self):
        return revision([self.path] if self.path.exists() else [])

    def close(self):
        self.pool.shutdown(wait=True)

    def summary(self):
        if self.error:
            return {"revision": self.version, "error": self.error}
        sc = self.data.get("serverchan", {})
        we = self.data.get("wecom", {})
        return {
            "revision": self.version,
            "serverchan": {
                "enabled": sc.get("enabled", False),
                "send_keys": [
                    "****" + (k[-4:] if len(k) >= 14 else "") for k in sc.get("send_keys", [])
                ],
            },
            "wecom": {
                "enabled": we.get("enabled", False),
                "bots": [
                    {"bot_id": b["bot_id"], "users": b["users"].copy(), "has_secret": True}
                    for b in we.get("bots", [])
                ],
            },
        }

    def save(self, params):
        if self.error:
            raise Conflict(self.error)
        patch = params.copy()
        if patch.pop("expected_revision", None) != self.version:
            raise Conflict("通知配置已变化，请刷新后重试")
        if self.version != self._revision():
            raise Conflict("通知配置文件已被外部修改，请重启后台后重试")
        if not patch:
            raise ValueError("请选择通知渠道")
        data = self.data.copy()
        for name, edit in patch.items():
            data[name] = _channel(name, edit, self.data.get(name, {}))
        write_json(self.path, data)
        self.data = data
        self.version = self._revision()
        return self.summary()

    def notify(self, message, profile):
        title = "MAA Full Auto" + (" · " + profile if profile else "")
        data = self.data
        sc = data.get("serverchan", {})
        if sc.get("enabled"):
            for i, key in enumerate(sc["send_keys"], 1):
                self.pool.submit(
                    self._deliver, f"Server酱 #{i}", self.serverchan, key, title, message
                )
        we = data.get("wecom", {})
        if we.get("enabled"):
            for i, bot in enumerate(we["bots"], 1):
                self.pool.submit(
                    self._deliver, f"企业微信机器人 #{i}", self._bot, bot, title, message
                )

    def _deliver(self, channel, deliver, *args):
        try:
            deliver(*args)
            return
        except DeliveryError as exc:
            reason = str(exc)
        except (TimeoutError, TimeoutException):
            reason = "等待回执超时"
        except (HTTPError, WebSocketException, OSError, ValueError, AttributeError):
            # HTTP errors include the complete SendKey URL.
            reason = "请检查网络和通知配置"
        self.state.log(f"{channel} 通知投递失败，{reason}", channel="notification", level="warn")

    def _bot(self, bot, title, message):
        # Concurrent subscriptions to the same Bot ID would disconnect each other.
        with self.bot_locks[bot["bot_id"]]:
            # A queued message must not start after removing a recipient.
            current = self.data.get("wecom", {})
            if current.get("enabled") and bot in current["bots"]:
                wecom(bot, title, message)

    def serverchan(self, key, title, message):
        for part in chunks(message, 24000):
            current = self.data.get("serverchan", {})
            if not current.get("enabled") or key not in current["send_keys"]:
                return
            res = self.http.post(
                endpoint(key),
                json={"title": title, "desp": part},
                timeout=15,
                follow_redirects=False,
            )
            code = res.json().get("code") if res.is_success else None
            if type(code) is not int or code != 0:
                raise DeliveryError("平台拒绝消息")
