"""Public data downloads. Publish a validated set with a single pointer change."""

import hashlib
import json
import re
import tempfile
from functools import lru_cache
from pathlib import Path

import httpx

from ..config import write_file
from .activities import official

HOT = "https://api.maa.plus/MaaAssistantArknights/api"
HOT_FILES = ("gui/StageActivityV2.json", "resource/tasks.json")
REPOSITORIES = (
    ("ArknightsAssets/ArknightsGamedata", "cn/gamedata/excel"),
    ("Kengxxiao/ArknightsGameData", "zh_CN/gamedata/excel"),
)
FIELDS = {
    "stage_table": {"stages": dict},
    "zone_table": {"zones": dict, "zoneValidInfo": dict},
    "activity_table": {"basicInfo": dict, "zoneToActivity": dict},
    "campaign_table": {"campaignRotateStageOpenTimes": list},
    "item_table": {"items": dict},
    "building_data": {"workshopFormulas": dict},
    "climb_tower_table": {"seasonInfos": dict, "towers": dict},
}
SOURCE_ERRORS = (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError)


def fetch(http, url, *, limit=64 << 20, **kwargs):
    data = bytearray()
    with http.stream("GET", url, **kwargs) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes(chunk_size=65536):
            if len(data) + len(chunk) > limit:
                raise ValueError("资源文件超出大小限制")
            data.extend(chunk)
    return bytes(data)


def current(folder, default):
    pointer = folder / "current"
    if pointer.is_file():
        key = pointer.read_text("ascii")
        if re.fullmatch(r"[0-9a-f]{40,64}", key) and (folder / key).is_dir():
            return folder / key
    return default


def _publish(folder, key, files):
    # Never edit the directory another execution is reading.
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / key).exists():
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            for name, data in files.items():
                path = Path(temporary) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            Path(temporary).rename(folder / key)
    write_file(folder / "current", key)


def refresh_hot(http, folder):
    files = {name: fetch(http, f"{HOT}/{name}", limit=16 << 20) for name in HOT_FILES}
    official(json.loads(files[HOT_FILES[0]]))
    if not isinstance(json.loads(files[HOT_FILES[1]]), dict):
        raise TypeError("活动任务配置无效")
    _publish(folder, hashlib.sha256(b"\0".join(files.values())).hexdigest(), files)


def _validate(name, value):
    if not all(isinstance(value.get(k), t) for k, t in FIELDS[name].items()):
        raise ValueError(f"游戏表 {name} 缺少必需字段")
    return value


@lru_cache(maxsize=len(FIELDS))
def table(folder, name):
    return _validate(name, json.loads((folder / (name + ".json")).read_bytes()))


def refresh_game(http, folder):
    """Fallback to the mirror as a unit. Never join tables from different commits."""
    for repo, prefix in REPOSITORIES:
        try:
            ref = f"https://api.github.com/repos/{repo}/git/ref/heads/master"
            revision = json.loads(fetch(http, ref, limit=1 << 20))["object"]
            sha = revision["sha"]
            if revision["type"] != "commit" or not re.fullmatch(r"[a-f0-9]{40}", sha):
                raise ValueError("游戏表版本无效")
            if (folder / sha).is_dir():
                for key in FIELDS:
                    table(folder / sha, key)
                write_file(folder / "current", sha)
                return
            files = {}
            for key in FIELDS:
                url = f"https://raw.githubusercontent.com/{repo}/{sha}/{prefix}/{key}.json"
                data = fetch(http, url)
                _validate(key, json.loads(data))
                files[key + ".json"] = data
            _publish(folder, sha, files)
            return
        except SOURCE_ERRORS:
            if repo == REPOSITORIES[-1][0]:
                raise
