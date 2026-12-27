"""Windows integration and background housekeeping for the local daemon."""

from pathlib import Path

from ..config import keys
from . import history, windows
from .releases import VERSION, Releases


class Platform:
    def __init__(self, daemon):
        self.d = daemon
        self.releases = Releases(daemon)
        self.next_cleanup = 0

    def status(self):
        return {"app_version": VERSION, "app_update": self.releases.status()}

    def tick(self, now):
        if self.d.shutdown.is_set():
            return
        if self.releases.enabled and now >= self.releases.next:
            self.releases.start(now, manual=False)
        retention = self.d.workspace.settings.get("retention", {})
        if retention.get("enabled", True) and now >= self.next_cleanup:
            self.d._background("retention", history.cleanup, self.d, now, retention)
            self.next_cleanup = now + 3600

    def detail(self, result):
        return history.detail(self.d.workspace.root, result)

    def call(self, method, p):
        if method in ("startup.get", "startup.set"):
            keys(p, {"enabled"} if method == "startup.set" else set(), method)
            if method == "startup.set" and type(p.get("enabled")) is not bool:
                raise ValueError("登录自启开关需要布尔值")
            return windows.startup(self.d.workspace.root, self.d.core, p.get("enabled"))
        if method == "app.update.check":
            keys(p, set(), method)
            return self.releases.start(self.d.clock(), manual=True)
        if method in ("runs.artifact.resolve", "runs.reveal_artifact"):
            keys(p, {"attempt_id", "file"}, method)
            result = history.resolve(self.d, p.get("attempt_id"), p.get("file"))
            if method == "runs.artifact.resolve":
                return result
            windows.reveal(Path(result["path"]))
            return {"revealed": True}
        raise ValueError("未知或未启用的 RPC 方法")

    def tray(self, url):
        return windows.tray(self.d, url)
