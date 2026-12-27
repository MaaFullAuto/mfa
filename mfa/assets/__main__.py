"""Validate one navigation mapping against a local ArknightsAssets2 checkout."""

import argparse
import json
import re
from pathlib import Path

from .navigation import ACTIVITY, PREFAB, ROLES, _png, _variants


def check(record, prefabs):
    if not re.fullmatch(r"[a-f0-9]{40}", record.get("commit", "")):
        raise ValueError("commit 需要 40 位小写十六进制提交号")
    for role in ROLES:
        paths = record.get(role)
        if role == "shop_banner" and isinstance(paths, str):
            paths = [paths]
        if not isinstance(paths, list) or not paths:
            raise ValueError(f"{role} 缺少入口或横幅")
        for path in paths:
            if not PREFAB.fullmatch(path):
                raise ValueError(f"{role} 路径无效")
            data = (prefabs / path).read_bytes()
            if len(data) > 8 << 20:
                raise ValueError(f"{path} 超过 8 MiB")
            count = sum(1 for _ in _variants(_png(data), role, path))
            if not count:
                raise ValueError(f"{path} 无法生成有效模板")
            print(f"{role}  {path}  {count} 张模板")


def main():
    parser = argparse.ArgumentParser(description="离线校验活动导航映射和本地 PNG")
    parser.add_argument("manifest", type=Path, help="navigation.json 文件")
    parser.add_argument("activity", help="活动实例 ID")
    parser.add_argument("prefabs", type=Path, help="该活动的 prefabs 目录")
    args = parser.parse_args()
    if not ACTIVITY.fullmatch(args.activity):
        parser.error("活动实例 ID 无效")
    try:
        check(json.loads(args.manifest.read_bytes())[args.activity], args.prefabs)
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
