"""MAA Full Auto command line."""

import argparse
import json
import multiprocessing
import signal
import sys
from contextlib import closing
from pathlib import Path

import httpx
from filelock import Timeout

from .config import Workspace
from .daemon import Daemon
from .scheduler import validate_config
from .transport import listening


def control(data, command):
    info = json.loads((data / "control.json").read_bytes())
    host, port = info["address"].split(":")
    if host != "127.0.0.1" or not port.isdecimal() or not 0 < int(port) < 65536:
        raise ValueError("控制端点不是有效的回环地址")
    with httpx.Client(trust_env=False, timeout=10, follow_redirects=False) as http:
        reply = http.post(
            f"http://127.0.0.1:{port}/rpc",
            headers={"Authorization": "Bearer " + info["token"]},
            json={"method": f"daemon.{command}", "params": {}},
        ).json()
        if not reply["ok"]:
            raise ValueError(reply["error"]["message"])
        return reply["result"]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mfa", description="MAA Full Auto 本地后台")
    parser.add_argument("--data-dir", type=Path, default=Path("data-python"), help="独立数据目录")
    parser.add_argument(
        "--core", type=Path, default=Path("core"), help="配套 MaaCore.dll 与 resource 所在目录"
    )
    cmds = parser.add_subparsers(dest="command")
    cmds.add_parser("validate", help="初始化或检查本地配置，不操作模拟器")
    server = cmds.add_parser("serve", help="启动后台与本机 WebUI")
    server.add_argument("--port", type=int, help="临时指定 WebUI 端口，0 为自动选择")
    cmds.add_parser("status", help="查询运行状态")
    cmds.add_parser("stop", help="停止本数据目录所属的后台")
    args = parser.parse_args(argv)
    try:
        if args.command in ("status", "stop"):
            print(json.dumps(control(args.data_dir, args.command), ensure_ascii=False, indent=2))
            return 0
        if args.command == "validate":
            ws = Workspace(args.data_dir)
            validate_config(*ws.compiled())
            print(
                f"配置有效，{len(ws.profiles)} 个账号，{len(ws.schedules)} 条日程。{ws.config_path}"
            )
            return 0
        port = getattr(args, "port", None)
        if port is not None and not 0 <= port <= 65535:
            parser.error("端口须在 0 到 65535 之间")
        with closing(Daemon(args.data_dir, args.core)) as daemon, listening(daemon, port) as url:

            def stop(*_):
                daemon.shutdown.set()
                daemon.wake.set()

            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            with daemon.platform.tray(url):
                daemon.start()
                if sys.stdout is not None:
                    print(f"MAA Full Auto  {url}", flush=True)
                daemon.shutdown.wait()
        return 0
    except Timeout:
        reason = "该目录的后台已经运行"
    except (OSError, ValueError, TypeError, httpx.HTTPError, KeyError) as exc:
        reason = str(exc)
    if sys.stderr is not None:
        print(f"启动或控制失败，{reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
