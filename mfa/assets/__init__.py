"""Public resources shared by all accounts. Only background refresh publishes data."""

import json
import re
import time
from pathlib import Path

from ..planning import active_maps
from .activities import official, stage_rows, window
from .copilot import Jobs
from .navigation import NAVIGATION_URL, ROLES, navigation, refresh_navigation
from .source import HOT_FILES, SOURCE_ERRORS, current, refresh_game, refresh_hot, table


class Catalog:
    def __init__(self, root, core, http, *, navigation_url=NAVIGATION_URL):
        self.core = Path(core)
        self.cache = Path(root) / "cache"
        self.http = http
        self.navigation_url = navigation_url
        self.jobs = Jobs(Path(root), self.core, http)

    def _hot(self):
        return current(self.cache / "hot", self.core / "hot")

    def _official(self):
        path = self._hot() / HOT_FILES[0]
        return official(json.loads(path.read_bytes())) if path.is_file() else {}

    def _tables(self, *names):
        folder = current(self.cache / "game", self.core / "game")
        return {name: table(folder, name) for name in names}

    def resources(self):
        # Navigation images travel with the private graph that references them.
        hot = self._hot()
        return [hot] if (hot / HOT_FILES[1]).is_file() else []

    def all_resources_open(self, now):
        collection = self._official().get("resourceCollection")
        if not collection or not collection.get("IsResourceCollection"):
            return False
        start, end = window(collection)
        return start <= now < end

    def recipes(self):
        return self._tables("item_table", "building_data")

    def _rows(self, snapshot, now):
        game = self._tables("stage_table", "activity_table", "zone_table", "item_table")
        return stage_rows(game, self._official(), snapshot, now)

    def stages(self, snapshot, now):
        rows = self._rows(snapshot, now)
        jobs = self.jobs.read({r["stage_id"] for r in rows})
        return [row | {"jobs": jobs[row["stage_id"]]} for row in rows]

    def maps(self, now=None):
        game = self._tables("climb_tower_table")
        towers = active_maps(game["climb_tower_table"], time.time() if now is None else now)
        jobs = self.jobs.read({t["name"] for t in towers}, tower=True)
        return [tower | {"jobs": jobs[tower["name"]]} for tower in towers]

    def navigation(self, activity_id):
        current = navigation(self.cache / "navigation", activity_id)
        if all(current[role] for role in ROLES):
            return current
        packaged = navigation(self.core / "navigation", activity_id)
        for role in ROLES:
            if not current[role]:
                current[role] = packaged[role]
                for name in current[role]:
                    current["templates"][name] = packaged["templates"][name]
                    if name in packaged["rect_move"]:
                        current["rect_move"][name] = packaged["rect_move"][name]
        return current

    def campaigns(self, now):
        game = self._tables("campaign_table", "stage_table")
        rotations = game["campaign_table"]["campaignRotateStageOpenTimes"]
        active = [r for r in rotations if r["startTs"] <= now <= r["endTs"]]
        if len(active) != 1 or not re.fullmatch(r"camp_r_[0-9]+", active[0]["stageId"]):
            return []
        row = active[0]
        sid = row["stageId"]
        name = game["stage_table"]["stages"][sid]["name"]
        return [
            {"stage_id": sid, "name": name, "start_ts": row["startTs"], "end_ts": row["endTs"] + 1}
        ]

    def rescue(self, stage_id):
        # Called only after a matching live NoProxy/map receipt.
        if not re.fullmatch(r"camp_r_[0-9]+", stage_id):
            raise ValueError("剿灭补救需要已识别的轮换图")
        try:
            self.jobs.update(stage_id)
        except SOURCE_ERRORS:
            pass
        return self.jobs.read({stage_id})[stage_id]

    def refresh(self, now=None):
        """Refresh independently. A failed source must not discard a good local copy."""
        now = time.time() if now is None else now
        warnings = []
        for label, callback, folder in (
            ("活动热更", refresh_hot, "hot"),
            ("游戏表", refresh_game, "game"),
        ):
            try:
                callback(self.http, self.cache / folder)
            except SOURCE_ERRORS as exc:
                warnings.append(f"{label}失败，继续使用本地可用资源（{type(exc).__name__}）")
        rows = []
        try:
            rows = self._rows({}, now)
            active = {row["activity_id"] for row in rows}
            warnings.extend(
                refresh_navigation(
                    self.http, self.cache / "navigation", self.core, self.navigation_url, active
                )
            )
        except SOURCE_ERRORS:
            warnings.append("活动数据或导航准备失败，缺少素材的业务暂缓")
        try:
            for tower in self.maps(now):
                self.jobs.update(tower["name"], tower=True)
        except SOURCE_ERRORS:
            warnings.append("保全作业更新失败，使用本地可用作业")
        try:
            for row in rows:
                if not row["story"] and row["start_ts"] <= now < row["end_ts"]:
                    self.jobs.update(row["stage_id"])
        except SOURCE_ERRORS:
            warnings.append("活动作业更新失败，使用本地可用作业")
        return warnings
