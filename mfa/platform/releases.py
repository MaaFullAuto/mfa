"""Poll the project's stable release metadata. Updates are installed by the user."""

import json
import random
import re
from importlib.metadata import PackageNotFoundError, version

import httpx

try:
    VERSION = version("maa-fullauto")
except PackageNotFoundError:
    VERSION = "0.1.0"

LATEST = "https://api.github.com/repos/MaaFullAuto/mfa/releases/latest"
TAGS = "https://github.com/MaaFullAuto/mfa/releases/tag/v"
INTERVAL = 6 * 3600


def _candidate(release):
    if (
        not isinstance(release, dict)
        or release.get("draft", False) is not False
        or release.get("prerelease", False) is not False
    ):
        raise ValueError("没有取得正式版信息")
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(
        r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag
    ):
        raise ValueError("正式版标签无效")
    if tuple(map(int, tag[1:].split("."))) <= tuple(map(int, VERSION.split("."))):
        return None
    assets = release.get("assets")
    if isinstance(assets, list) and any(
        isinstance(asset, dict)
        and asset.get("name") == f"maa-fullauto-{tag}-win-x64.zip"
        and asset.get("state", "uploaded") == "uploaded"
        and type(asset.get("size")) is int
        and asset["size"] > 0
        for asset in assets
    ):
        return tag[1:]
    raise ValueError("正式版缺少 Windows x64 便携包")


def _latest(http, etag, available):
    headers = {"Accept": "application/vnd.github+json"}
    if etag:
        headers["If-None-Match"] = etag
    with http.stream("GET", LATEST, headers=headers, timeout=20, follow_redirects=False) as resp:
        if resp.status_code == 304 and etag:
            return available, resp.headers.get("etag", etag)
        resp.raise_for_status()
        body = bytearray()
        for block in resp.iter_bytes():
            if len(body) + len(block) > 1024 * 1024:
                raise ValueError("正式版信息过大")
            body.extend(block)
        return _candidate(json.loads(body)), resp.headers.get("etag")


def _retry_delay(exc, now, delay):
    if isinstance(exc, httpx.HTTPStatusError):
        headers = exc.response.headers
        try:
            if "Retry-After" in headers:
                delay = int(headers["Retry-After"])
            elif headers.get("X-RateLimit-Remaining") == "0":
                delay = int(headers["X-RateLimit-Reset"]) - now
        except (ValueError, KeyError):
            pass
    return min(INTERVAL, max(60, delay))


class Releases:
    def __init__(self, daemon):
        self.d = daemon
        self.next = self.d.clock() + random.randint(120, 300)
        self.last = self.manual = self.etag = self.available = self.error = None
        self.backoff = 300

    @property
    def enabled(self):
        return self.d.workspace.settings.get("app_update", {}).get("enabled", True)

    def status(self):
        phase = "idle" if self.enabled else "disabled"
        if "app_update" in self.d.background:
            phase = "checking"
        elif self.available:
            phase = "available"
        elif self.error:
            phase = "failed"
        return {
            "enabled": self.enabled,
            "phase": phase,
            "current_version": VERSION,
            "available_version": self.available,
            "release_url": TAGS + self.available if self.available else None,
            "last_checked_at": self.last,
            "next_check_at": self.next if self.enabled and phase != "checking" else None,
            "last_error": self.error,
        }

    def start(self, now, *, manual):
        if "app_update" in self.d.background:
            return {"started": False, "reason": "already_running", "status": self.status()}
        if manual:
            if self.manual is not None and now - self.manual < 60:
                raise ValueError("检查过于频繁，请等一分钟再试")
            self.manual = now
        self.d._background("app_update", self._check, None if manual else self.etag)
        return {"started": True, "status": self.status()}

    def _check(self, etag):
        try:
            latest, etag = _latest(self.d.http, etag, self.available)
        except (OSError, httpx.HTTPError, ValueError, RecursionError) as exc:
            with self.d.lock:
                self.last = self.d.clock()
                self.next = self.last + _retry_delay(exc, self.last, self.backoff)
                self.backoff = min(self.backoff * 2, INTERVAL)
                if isinstance(exc, httpx.HTTPStatusError):
                    self.error = f"GitHub 返回 HTTP {exc.response.status_code}"
                elif isinstance(exc, (OSError, httpx.HTTPError)):
                    self.error = "无法连接 GitHub，请检查网络"
                else:
                    self.error = "正式版信息无效或缺少 Windows x64 便携包"
                self.d.state.log(f"检查更新失败，{self.error}", level="warning")
            return
        with self.d.lock:
            self.last = self.d.clock()
            self.next = self.last + INTERVAL
            self.backoff = 300
            self.error = None
            self.etag = etag
            if latest and latest != self.available:
                self.d.state.log(
                    f"发现 MAA Full Auto 新正式版 v{latest}，请安全退出后下载便携包解压覆盖，"
                    f"保留 data/ 目录。{TAGS}{latest}"
                )
            self.available = latest
