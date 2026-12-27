"""Public PRTS jobs selected by game-table ID or exact SSS map name."""

import hashlib
import json
import time
from collections import defaultdict

from ..config import write_json
from .source import SOURCE_ERRORS, fetch

API = "https://prts.maa.plus/copilot"
AUTHOR = "7661"


def _valid(doc, tower):
    if not isinstance(doc, dict) or not isinstance(doc.get("stage_name"), str):
        return False
    if not tower:
        return (
            doc.get("type") != "SSS"
            and isinstance(doc.get("actions"), list)
            and doc.get("difficulty", 0) in (0, 1, 2, 3)
        )
    equipment, stages = doc.get("equipment"), doc.get("stages")
    return (
        doc.get("type") == "SSS"
        and isinstance(doc.get("buff"), str)
        and doc["buff"].strip()
        and doc.get("strategy") in ("优选策略", "自由策略")
        and isinstance(equipment, list)
        and len(equipment) == 8
        and all(item in ("A", "B", "a", "b") for item in equipment)
        and isinstance(stages, list)
        and stages
        and all(isinstance(s, dict) for s in stages)
    )


def _download(http, key, tower):
    def get(path, **kwargs):
        result = json.loads(fetch(http, f"{API}/{path}", timeout=15, limit=8 << 20, **kwargs))
        if result["status_code"] != 200:
            raise ValueError("作业站返回错误")
        return result["data"]

    params = {"limit": 20, "page": 1, "desc": "true"}
    if tower:
        params["document"] = key
    else:
        params.update(levelKeyword=key, uploaderId=AUTHOR, limit=50)
    candidates = []
    for row in get("query", params=params)["data"]:
        preferred = str(row.get("uploader_id")) == AUTHOR
        if not tower and not preferred or not row.get("available", tower):
            continue
        identity = row.get("id")
        if type(identity) is not int or identity <= 0:
            continue
        try:
            doc = json.loads(row["content"])
        except (ValueError, TypeError, KeyError):
            continue
        if not isinstance(doc, dict) or doc.get("stage_name") != key:
            continue
        if not tower:
            # Regular previews can omit actions. Check the downloaded job again.
            full = get(f"get/{identity}")
            if (
                full.get("id") != identity
                or not full.get("available")
                or str(full.get("uploader_id")) != AUTHOR
            ):
                continue
            doc = json.loads(full["content"])
        if _valid(doc, tower) and doc["stage_name"] == key:
            candidates.append((preferred, int(row.get("views") or 0), identity, doc))
    candidates.sort(key=lambda item: item[:3], reverse=True)
    return [{"id": identity, "document": doc} for _, _, identity, doc in candidates]


class Jobs:
    def __init__(self, root, core, http):
        self.http = http
        self.cache = root / "cache/copilot"
        self.local = (root / "copilot", core / "copilot")

    def _file(self, key):
        return self.cache / (hashlib.sha256(key.encode()).hexdigest() + ".json")

    def read(self, keys, *, tower=False):
        result = defaultdict(list)
        for folder in self.local:
            for path in sorted(folder.glob("*.json")):
                try:
                    doc = json.loads(path.read_bytes())
                except (OSError, ValueError):
                    continue
                if _valid(doc, tower) and doc["stage_name"] in keys:
                    result[doc["stage_name"]].append({"filename": str(path), "document": doc})
        for key in keys:
            try:
                cached = json.loads(self._file(key).read_bytes())
                result[key].extend(
                    item
                    for item in cached
                    if _valid(item.get("document"), tower) and item["document"]["stage_name"] == key
                )
            except SOURCE_ERRORS:
                continue
        return result

    def update(self, key, *, tower=False):
        path = self._file(key)
        if path.is_file() and time.time() - path.stat().st_mtime < 6 * 3600:
            return
        jobs = _download(self.http, key, tower)
        if jobs:
            write_json(path, jobs)
