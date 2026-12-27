"""Turn pinned prefab PNGs into independent, per-activity Core navigation templates."""

import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from ..config import write_json
from .source import SOURCE_ERRORS, fetch

NAVIGATION_URL = "https://maafullauto.github.io/navigation.json"
SPRITES = "https://raw.githubusercontent.com/ArknightsAssets/ArknightsAssets2"
ROLES = ("missions", "shop", "shop_banner")
ACTIVITY = re.compile(r"act[0-9]+(?:side|sre)")
PREFAB = re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.png")
TEMPLATE = re.compile(r"custom-maa-planner/nav-[a-f0-9]{24}\.png")
SCALES = (1, 3 / 4, 2 / 3, 1 / 2)


def _scales(image):
    for scale in SCALES:
        w, h = round(image.width * scale), round(image.height * scale)
        if 8 <= w <= 1280 and 8 <= h <= 720:
            yield image.resize((w, h), Image.Resampling.LANCZOS)


def _entries(image, alpha_min):
    for resized in _scales(image):
        mask = resized.getchannel("A").point(lambda a: 255 if a >= alpha_min else 0)
        bounds = mask.getbbox()
        if not bounds:
            continue
        rgb = resized.convert("RGB")
        rgb.paste((0, 0, 0), mask=ImageChops.invert(mask))
        rgb = rgb.crop(bounds)
        if max(ImageStat.Stat(rgb).var) < 1:
            continue
        red, green, blue = rgb.split()
        visible = ImageChops.lighter(red, ImageChops.lighter(green, blue))
        if sum(visible.histogram()[8:]) < 16:
            continue
        # A tight bounding box may put its centre over a transparent hole.
        w, h = rgb.size
        points = (divmod(i, w) for i, value in enumerate(visible.tobytes()) if value >= 8)
        y, x = min(points, key=lambda p: (2 * p[0] - h) ** 2 + (2 * p[1] - w) ** 2)
        yield rgb, [x, y, 1, 1]


def _banners(image):
    candidates = []
    for y in range(0, image.height - 63, 32):
        for x in range(0, image.width - 127, 32):
            patch = image.crop((x, y, x + 128, y + 64))
            if patch.getchannel("A").getextrema()[0] != 255:
                continue
            variance = sum(ImageStat.Stat(patch).var[:3])
            if variance >= 500:
                candidates.append((variance, x, y))
    selected = []
    for _, x, y in sorted(candidates, reverse=True):
        if any(max(0, 128 - abs(x - u)) * max(0, 64 - abs(y - v)) > 2048 for u, v in selected):
            continue
        selected.append((x, y))
        for rgb in _scales(image.crop((x, y, x + 128, y + 64)).convert("RGB")):
            yield rgb, None
        if len(selected) == 3:
            break


def _png(data):
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        if max(image.size) > 4096:
            raise ValueError("活动原图尺寸过大")
        return image.convert("RGBA")


def _variants(image, role, path):
    if role == "shop_banner":
        return _banners(image)
    return _entries(image, 153 if Path(path).name.startswith("btn_") else 255)


def _templates(folder, http, aid, commit, role, path):
    if not PREFAB.fullmatch(path):
        raise ValueError("活动素材路径无效")
    url = f"{SPRITES}/{commit}/assets/dyn/activity/%5Buc%5D{aid}/prefabs/{path}"
    source = folder / "source" / (hashlib.sha256(url.encode()).hexdigest() + ".png")
    try:
        image = _png(source.read_bytes())
    except (OSError, ValueError, Image.DecompressionBombError):
        data = fetch(http, url, limit=8 << 20)
        image = _png(data)
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(data)
    entries = {}
    for variant, anchor in _variants(image, role, path):
        out = BytesIO()
        variant.save(out, "PNG")
        content = out.getvalue()
        name = "custom-maa-planner/nav-" + hashlib.sha256(content).hexdigest()[:24] + ".png"
        file = folder / "resource/template" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        if not file.exists() or file.stat().st_size != len(content):
            file.write_bytes(content)
        entries[name] = anchor
    if not entries:
        raise ValueError("原图不能生成有效的活动模板")
    return entries


def navigation(folder, aid):
    result = {role: [] for role in ROLES}
    result["rect_move"] = {}
    result["templates"] = {}
    if not ACTIVITY.fullmatch(aid):
        return result
    try:
        index = json.loads((folder / f"{aid}.json").read_bytes())
    except (OSError, ValueError):
        return result
    for role in ROLES:
        entries = index.get(role) if isinstance(index, dict) else None
        if not isinstance(entries, dict):
            continue
        for name, anchor in entries.items():
            if not TEMPLATE.fullmatch(name):
                continue
            path = folder / "resource/template" / name
            try:
                with Image.open(path, formats=["PNG"]) as image:
                    if role != "shop_banner" and not (
                        isinstance(anchor, list)
                        and len(anchor) == 4
                        and all(type(i) is int for i in anchor)
                        and anchor[2:] == [1, 1]
                        and 0 <= anchor[0] < image.width
                        and 0 <= anchor[1] < image.height
                    ):
                        continue
                    image.verify()
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                continue
            if role != "shop_banner":
                result["rect_move"][name] = anchor
            result["templates"][name] = str(path)
            result[role].append(name)
    return result


def refresh_navigation(http, folder, core, url, active):
    active = {aid for aid in active if ACTIVITY.fullmatch(aid)}
    if not active:
        return []
    warnings = []
    cached = folder / "navigation.json"
    try:
        manifest = json.loads(fetch(http, url, limit=1 << 20))
        if not isinstance(manifest, dict) or not all(ACTIVITY.fullmatch(k) for k in manifest):
            raise ValueError("导航映射无效")
        write_json(cached, manifest)
    except SOURCE_ERRORS:
        warnings.append("活动导航映射更新失败，使用本地可用的同一期缓存")
        manifest = {}
        for path in (cached, core / "navigation.json"):
            try:
                manifest = json.loads(path.read_bytes())
                break
            except SOURCE_ERRORS:
                continue
    return warnings + prepare_navigation(http, folder, manifest, active)


def prepare_navigation(http, folder, manifest, active):
    """Build the same templates for the portable package and the local cache."""
    warnings = []
    for aid in sorted(active):
        if not ACTIVITY.fullmatch(aid):
            raise ValueError("无效的活动编号")
        record = manifest.get(aid, {})
        commit = record.get("commit", "") if isinstance(record, dict) else ""
        if not isinstance(commit, str) or not re.fullmatch("[a-f0-9]{40}", commit):
            warnings.append(f"{aid} 的活动导航尚无有效映射，仅使用同一期缓存")
            continue
        previous = navigation(folder, aid)
        index = {}
        for role in ROLES:
            paths = record.get(role) or []
            if role == "shop_banner" and isinstance(paths, str):
                paths = [paths]
            entries = {}
            failed = not paths or not isinstance(paths, list)
            for path in paths if isinstance(paths, list) else ():
                try:
                    entries.update(_templates(folder, http, aid, commit, role, path))
                except (*SOURCE_ERRORS, Image.DecompressionBombError):
                    failed = True
            if failed:
                warnings.append(f"{aid} 的 {role} 素材不全，保留同一期可用模板")
                for name in previous[role]:
                    entries.setdefault(name, previous["rect_move"].get(name))
            index[role] = entries
        write_json(folder / f"{aid}.json", index)
    return warnings
