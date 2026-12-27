"""Loopback-only web UI and a separate authenticated control socket."""

import json
import os
import secrets
import threading
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import WEB
from .config import Conflict, write_json
from .skland import ServiceError

PREFIX = "/maa-fullauto/webui/"
MIME = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
}
ASSETS = {p.name: p for p in WEB.iterdir() if p.is_file() and p.suffix in MIME}
MAX_BODY = 2 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *args):
        # Never put URLs, input, credentials or response bodies in an access log.
        pass

    @property
    def private(self):
        return self.server.token is not None

    def _trusted(self):
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in hosts:
            return False
        if self.private:
            supplied = self.headers.get("Authorization", "").encode("latin-1")
            expected = ("Bearer " + self.server.token).encode()
            return secrets.compare_digest(supplied, expected)
        origin = self.headers.get("Origin")
        return (origin is None or origin == "http://" + self.headers["Host"]) and (
            self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")
        )

    def _headers(self, status, mime, length=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _json(self, result, status=200):
        data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        self._headers(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def _error(self, code, message, status=400):
        self._json(
            {
                "ok": False,
                "request_id": getattr(self, "request_id", None),
                "error": {"code": code, "message": message},
            },
            status,
        )

    def do_GET(self):
        if not self._trusted():
            return self._error("unauthorized", "拒绝访问", 403)
        path = urlsplit(self.path).path
        if self.private:
            if path == "/events":
                return self._stream()
        elif path in ("/", PREFIX.rstrip("/")):
            self.send_response(302)
            self.send_header("Location", PREFIX)
            self.end_headers()
            return
        elif path in ("/api/log-events", PREFIX + "api/log-events"):
            return self._stream()
        elif path.startswith(PREFIX):
            asset = ASSETS.get(path[len(PREFIX) :] or "index.html")
            if asset:
                data = asset.read_bytes()
                self._headers(200, MIME[asset.suffix], len(data))
                self.wfile.write(data)
                return
        self._error("not_found", "页面不存在", 404)

    def _stream(self):
        self._headers(200, "text/event-stream; charset=utf-8")
        d = self.server.app
        last = None
        try:
            while not self.server.stopping.is_set() and not d.shutdown.is_set():
                sequence = d.state.logs(limit=1)["next_after"]
                if sequence != last:
                    self.wfile.write(b"event: logs\ndata: {}\n\n")
                    last = sequence
                else:
                    self.wfile.write(b": alive\n\n")
                self.wfile.flush()
                self.server.stopping.wait(2)
        except (ConnectionError, TimeoutError):
            return

    def do_POST(self):
        if not self._trusted():
            return self._error("unauthorized", "拒绝访问", 403)
        allowed = ("/rpc",) if self.private else ("/api/rpc", PREFIX + "api/rpc")
        if self.path not in allowed:
            return self._error("not_found", "接口不存在", 404)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if (
                not 0 < n <= MAX_BODY
                or self.headers.get_content_type() != "application/json"
                or "Transfer-Encoding" in self.headers
            ):
                return self._error("invalid_request", "需要有效的 JSON 请求")
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or body.keys() - {"request_id", "method", "params"}:
                raise ValueError
            method, params = body["method"], body.get("params", {})
            rid = body.get("request_id")
            if (
                not isinstance(method, str)
                or not isinstance(params, dict)
                or (rid is not None and (not isinstance(rid, str) or len(rid) > 200))
            ):
                raise ValueError
            self.request_id = rid
        except (KeyError, ValueError, RecursionError):
            return self._error("invalid_request", "请求格式错误")
        if method in ("daemon.stop", "runs.artifact.resolve") and not self.private:
            return self._error("unauthorized", "仅限本机控制端点", 403)
        daemon = self.server.app
        try:
            if method == "daemon.stop":
                daemon.shutdown.set()
                daemon.wake.set()
                result = {"accepted": True}
            else:
                result = daemon.call(method, params)
            self._json({"ok": True, "request_id": rid, "result": result})
        except Conflict as exc:
            self._error("conflict", str(exc), 409)
        except ServiceError as exc:
            self._error("unavailable", str(exc), 503)
        except (
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
            RecursionError,
            json.JSONDecodeError,
        ):
            self._error("invalid_request", "请求参数或服务响应不完整")
        except ValueError as exc:
            # Login errors must not echo user input or raw remote data.
            message = "请检查手机号和认证信息" if method == "account.authenticate" else str(exc)
            self._error("invalid_request", message or "无效请求")
        except (ConnectionError, TimeoutError):
            return
        except Exception as exc:  # noqa: BLE001 - Keep failures isolated to the current request.
            daemon.state.log(f"处理请求失败，{type(exc).__name__}", level="error")
            self._error("internal_error", "后台操作失败，请查看日志", 500)


class Server(ThreadingHTTPServer):
    daemon_threads = False
    request_queue_size = 32

    def __init__(self, app, port, token=None):
        self.app, self.token = app, token
        self.stopping = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)

    def handle_error(self, request, client_address):
        self.app.state.log("本机连接异常终止", level="warn")

    def start(self, stack):
        thread = threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        stack.callback(self.shutdown)
        stack.callback(self.stopping.set)


@contextmanager
def listening(daemon, port=None):
    if port is None:
        port = daemon.workspace.settings.get("web_port", 8765)
    token = secrets.token_hex(32)
    with ExitStack() as stack:
        web = stack.enter_context(Server(daemon, port))
        control = stack.enter_context(Server(daemon, 0, token))
        daemon.web_url = f"http://127.0.0.1:{web.server_port}{PREFIX}"
        web.start(stack)
        control.start(stack)
        path = daemon.workspace.root / "control.json"
        write_json(
            path,
            {
                "version": 1,
                "address": f"127.0.0.1:{control.server_port}",
                "token": token,
                "pid": os.getpid(),
                "started_at": datetime.now(UTC).isoformat(),
                "generation": secrets.token_hex(16),
            },
        )
        stack.callback(path.unlink, missing_ok=True)
        yield daemon.web_url
