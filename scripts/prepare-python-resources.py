"""Download and validate public release inputs in a dedicated native build directory."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from mfa.assets.navigation import prepare_navigation
from mfa.assets.source import current, refresh_game, refresh_hot

MAPPING = Path(__file__).resolve().parents[1] / "packaging/navigation.json"


def prepare(core, client, mapping):
    core.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(mapping.read_bytes())
    with TemporaryDirectory(dir=core) as tmp:
        root = Path(tmp)
        for key, refresh in (("game", refresh_game), ("hot", refresh_hot)):
            refresh(client, root / key)
            folder = current(root / key, None)
            shutil.copytree(folder, core / key, dirs_exist_ok=True)
            print(f"{key}  {folder.name}")
        errors = prepare_navigation(client, root / "navigation", manifest, manifest)
        if errors:
            raise ValueError("，".join(errors))
        if manifest:
            shutil.copytree(root / "navigation", core / "navigation", dirs_exist_ok=True)
        shutil.copyfile(mapping, core / "navigation.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="准备配套 Core 的游戏表、热更与活动导航")
    parser.add_argument("core", type=Path, help="专用的 Core 打包输入目录")
    parser.add_argument("--mapping", type=Path, default=MAPPING)
    args = parser.parse_args()
    with httpx.Client(trust_env=False, timeout=60) as http:
        prepare(args.core, http, args.mapping)
