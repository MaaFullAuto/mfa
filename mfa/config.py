"""The on-disk TOML files are the source of truth. Credentials live separately."""

import hashlib
import json
import os
import re
import tempfile
import tomllib
from copy import deepcopy
from pathlib import Path

import tomlkit

from . import EXAMPLE
from .scheduler import merge

DEFAULTS = tomllib.loads(EXAMPLE.read_text("utf-8"))
POLICIES = {
    "inventory",
    "fight",
    "sidestory",
    "credit",
    "recruit",
    "infrast",
    "core",
    "roguelike",
}
SYSTEM = {
    "devices",
    "schedules",
    "maintenance",
    "maintenance_time",
    "execution_timeout",
    "app_update",
    "retention",
    "touch_mode",
    "ocr",
    "advanced",
    "close_manager",
    "web_host",
    "web_port",
}
PROFILE = {"name", "enabled", "device", "client", "character_uid", "themes", "uploads"}
DEVICE = {"name", "type", "instance", "mode", "path", "adb"}
SCHEMAS = {
    "inventory": set(DEFAULTS["inventory"]),
    "fight": {*DEFAULTS["fight"], "direct"},
    "sidestory": {"shop_blacklist"},
    "credit": {"support_battle"},
    "recruit": {"priority", "indra_vulcan"},
    "recruit.indra_vulcan": {"enabled", "allow_skip_new"},
    "infrast": {*DEFAULTS["infrast"], "file", "plans", "mode"},
    "infrast.plans": {"normal", "three_gold", "orundum", "sell_only"},
    "infrast.inventory": set(DEFAULTS["infrast"]["inventory"]),
    "infrast.processing": {"strategy", "nine_colored_deer"},
    "infrast.processing.nine_colored_deer": {"padding_materials"},
    "roguelike": {"allow_abandon", "theme"},
    "uploads": {"arkgacha", "endgacha"},
    "app_update": {"enabled"},
    "retention": {"enabled", "log_days", "success_days", "diagnostics_days"},
    "ocr": {"backend", "description", "instance_path"},
    "advanced": {"resource_directory", "adb"},
}


class Conflict(ValueError):
    pass


def write_file(path: Path, content: str):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_json(path, obj):
    write_file(path, json.dumps(obj, ensure_ascii=False, indent=2))


def name_of(name):
    if (
        not isinstance(name, str)
        or not name
        or name != name.strip()
        or name.endswith(".")
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name)
    ):
        raise ValueError("无效的账号名或设备名")
    return name


def keys(obj, allowed, where):
    if not isinstance(obj, dict):
        raise TypeError(f"{where} 需要一张表")
    unknown = obj.keys() - allowed
    if unknown:
        raise ValueError(f"{where} 存在未知字段 {', '.join(sorted(unknown))}")


def validate_policy(obj, allowed=POLICIES):
    keys(obj, allowed, "配置")
    for path, fields in SCHEMAS.items():
        value = obj
        for part in path.split("."):
            if part not in value:
                break
            value = value[part]
        else:
            keys(value, fields, path)
    if not isinstance(obj.get("core", {}), dict):
        raise TypeError("core 需要一张表")
    for key, options in obj.get("core", {}).items():
        if not isinstance(options, dict):
            raise TypeError(f"core.{key} 需要一张表")
    for section in (
        "uploads",
        "recruit.indra_vulcan",
        "credit",
        "roguelike",
        "fight",
        "app_update",
    ):
        table = obj
        for part in section.split("."):
            table = table.get(part, {})
        for k in (
            "arkgacha",
            "endgacha",
            "enabled",
            "allow_skip_new",
            "support_battle",
            "allow_abandon",
            "annihilation",
        ):
            if k in table and type(table[k]) is not bool:
                raise ValueError(f"{section}.{k} 需要布尔值")
    for label, values in [
        ("sidestory.shop_blacklist", obj.get("sidestory", {}).get("shop_blacklist", [])),
        ("infrast.facility_order", obj.get("infrast", {}).get("facility_order", [])),
        ("fight.fallback_stages", obj.get("fight", {}).get("fallback_stages", [])),
        ("fight.priority", obj.get("fight", {}).get("priority", [])),
        ("themes", obj.get("themes", [])),
    ]:
        if not isinstance(values, list) or any(
            not isinstance(x, str) or not x.strip() for x in values
        ):
            raise ValueError(f"{label} 必须为非空字符串组成的数组")
    inventory = obj.get("inventory", {})
    for key in ("purchase_certificates", "lmd", "chips", "materials", "skill_summaries", "carbons"):
        if key not in inventory:
            continue
        value = inventory[key]
        if key in ("skill_summaries", "carbons"):
            if not isinstance(value, list) or len(value) != 3:
                raise ValueError(f"inventory.{key} 需要三个目标库存")
            quantities = value
        elif key == "materials" or (key == "chips" and isinstance(value, dict)):
            if not isinstance(value, dict):
                raise ValueError(f"inventory.{key} 需要键值表")
            quantities = value.values()
        else:
            quantities = [value]
        for n in quantities:
            if key == "materials" and n == "+inf":
                continue
            if type(n) is not int or n < 0:
                raise ValueError(f"inventory.{key} 目标库存无效")
    infrast = obj.get("infrast", {})
    if infrast.get("file") and infrast.get("plans"):
        raise ValueError("固定排班和四方案不能同时配置")
    if infrast.get("plans") and infrast["plans"].keys() != SCHEMAS["infrast.plans"]:
        raise ValueError("四方案需要完整的四份排班文件")
    if "strategy" in infrast.get("processing", {}) and not isinstance(
        infrast["processing"]["strategy"], dict
    ):
        raise ValueError("加工策略需要干员与材料的映射")
    if "roguelike" in obj:
        from .modes import THEMES

        if obj["roguelike"].get("theme", "Phantom") not in THEMES:
            raise ValueError("不支持的集成战略主题")
    order = obj.get("fight", {}).get("priority", [])
    for stage in obj.get("fight", {}).get("fallback_stages", []):
        if not re.fullmatch(
            r"PR-[A-D]-[12]|(?:AP|CA|SK)-[1-5]|(?:CE|LS)-[1-6]|(?:JT|[SRM])?[0-9]+-[1-9][0-9]*",
            stage,
        ):
            raise ValueError("后备关卡只接受常驻主线、资源和芯片关卡")
    if len(order) != len(set(order)) or set(order) - {
        "chips",
        "purchase_certificates",
        "lmd",
        "skill_summaries",
    }:
        raise ValueError("作战优先级包含未知或重复类型")
    priority = obj.get("recruit", {}).get("priority", [])
    if (
        not isinstance(priority, list)
        or any(type(i) is not int or i not in (1, 5, 6) for i in priority)
        or len(priority) != len(set(priority))
    ):
        raise ValueError("自动公招优先级仅支持不重复的 1、5、6 星")
    if "direct" in obj.get("fight", {}):
        direct = obj["fight"]["direct"]
        if (
            not isinstance(direct, dict)
            or not isinstance(direct.get("stage"), str)
            or not direct["stage"].strip()
        ):
            raise ValueError("指定作战需要关卡")
        times = direct.get("times", 1)
        if type(times) is not int or times < 1:
            raise ValueError("指定作战次数必须为正整数")


def policy(obj, directory):
    values = {k: deepcopy(v) for k, v in obj.items() if k in POLICIES}
    base = values.get("infrast", {})
    if "file" in base:
        base["file"] = str(directory / base["file"])
    if "plans" in base:
        base["plans"] = {k: str(directory / v) for k, v in base["plans"].items()}
    return values


def read_toml(path):
    try:
        return tomllib.loads(path.read_text("utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path.name} 语法错误，检查 TOML 格式") from exc


def revision(paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.name.encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def without_profile(schedules, name):
    """Drop only empty branches and references to roots emptied by the deletion."""
    removed = set()

    def prune(node):
        kind = node["kind"]
        if kind == "atom" and node["account"] == name:
            return None
        if kind == "ref" and node["schedule"] in removed:
            return None
        if kind in ("seq", "queue"):
            children = [item for child in node["items"] if (item := prune(child))]
            if not children:
                return None
            return dict(node, items=children)
        return node

    while True:
        keep = [item for row in schedules if (item := prune(row))]
        if len(keep) == len(schedules):
            return keep
        removed.update({s["id"] for s in schedules} - {s["id"] for s in keep})
        schedules = keep


def replace_toml(target, data):
    doc = tomlkit.parse(target.read_text("utf-8-sig")) if target.exists() else tomlkit.document()
    for k in set(doc) - data.keys():
        del doc[k]
    for k, v in data.items():
        if k not in doc or doc[k] != v:
            doc[k] = v
    content = tomlkit.dumps(doc)
    if tomllib.loads(content) != data:
        raise ValueError("无法保存配置，请检查格式")
    write_file(target, content)


class Workspace:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.config_path = self.root / "config.toml"
        self.profiles_dir = self.root / "profiles"
        self.auth_dir = self.root / "auth"
        for d in (self.root, self.profiles_dir, self.auth_dir):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.config_path.exists():
            write_file(
                self.config_path,
                EXAMPLE.read_text("utf-8"),
            )
        self.load()

    def auth(self, name):
        return self.auth_dir / (name_of(name) + ".json")

    def version(self):
        return revision([self.config_path, *self.profiles_dir.glob("*.toml")])

    def load(self, validate_schedule=None):
        version = self.version()
        config = read_toml(self.config_path)
        profiles = {p.stem: read_toml(p) for p in self.profiles_dir.glob("*.toml")}
        self.validate(config, profiles)
        if validate_schedule:
            validate_schedule(*self.compiled(config, profiles))
        if version != self.version():
            raise Conflict("读取配置时文件发生变化，请刷新")
        self.version_id = version
        self.config = config
        self.profiles = profiles
        self.settings = merge(DEFAULTS, config)
        self.devices = config.get("devices", [])
        self.schedules = config.get("schedules", [])

    def validate(self, config, profiles):
        validate_policy(config, POLICIES | SYSTEM)
        if config.get("web_host", "127.0.0.1") != "127.0.0.1":
            raise ValueError("控制端点只接受本机回环地址 127.0.0.1")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", config.get("maintenance_time", "11:00")):
            raise ValueError("维护时间应为 HH:mm")
        if not isinstance(config.get("devices", []), list) or not isinstance(
            config.get("schedules", []), list
        ):
            raise TypeError("设备和日程必须是数组")
        for flag in ("maintenance", "close_manager"):
            if type(config.get(flag, False)) is not bool:
                raise ValueError(f"{flag} 应为布尔值")
        retention = config.get("retention", {})
        if type(retention.get("enabled", True)) is not bool:
            raise ValueError("retention.enabled 应为布尔值")
        for k in ("log_days", "success_days", "diagnostics_days"):
            if k in retention:
                n = retention[k]
                if type(n) is not int or not int(k == "log_days") <= n <= 3650:
                    raise ValueError(f"保留天数 {k} 超出范围")
        port = config.get("web_port", 8765)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("WebUI 端口无效")
        timeout = config.get("execution_timeout", 0)
        if type(timeout) is not int or timeout < 0:
            raise ValueError("执行超时需要非负整数")
        devices = set()
        instances = set()
        for d in config.get("devices", []):
            keys(d, DEVICE, "devices")
            name = name_of(d.get("name"))
            instance = name_of(d.get("instance", name)).casefold()
            if name in devices or instance in instances:
                raise ValueError("重复的设备或模拟器实例")
            devices.add(name)
            instances.add(instance)
            if d.get("type") != "mumu" or d.get("mode", "resident") not in (
                "resident",
                "on_demand",
            ):
                raise ValueError("仅支持 MuMu 常驻或按需启停模式")
        if len({k.casefold() for k in profiles}) != len(profiles):
            raise ValueError("账号名不能仅大小写不同")
        for name, p in profiles.items():
            validate_policy(p, POLICIES | PROFILE)
            if name_of(p.get("name")) != name or p.get("client", "Official") != "Official":
                raise ValueError("账号名须与文件名一致，只支持简中官服")
            if p.get("device", name) not in devices:
                raise ValueError(f"账号 {name} 未绑定已声明的设备")
            if type(p.get("enabled", True)) is not bool:
                raise ValueError("enabled 应为布尔值")
            uid = p.get("character_uid")
            if uid is not None and (not isinstance(uid, str) or not uid.isdecimal()):
                raise ValueError("角色 UID 无效")
            path = self.auth(name)
            if path.exists():
                bound = json.loads(path.read_text("utf-8")).get("character_uid")
                if bound and uid != bound:
                    raise ValueError(f"账号 {name} 已绑定其他角色，请新建账号")

    def compiled(self, config=None, profiles=None):
        if config is None:
            config, profiles = self.config, self.profiles
        base = policy(merge(DEFAULTS, config), self.root)
        instances = {
            d["name"]: json.dumps(
                [d.get("path", "").casefold(), d.get("instance", d["name"]).casefold()]
            )
            for d in config.get("devices", [])
        }
        accounts = {
            name: {
                "enabled": p.get("enabled", True),
                "device": p.get("device", name),
                "character_uid": p.get("character_uid"),
                "instance": instances[p.get("device", name)],
                "policy": policy(p, self.profiles_dir),
            }
            for name, p in profiles.items()
        }
        return accounts, config.get("schedules", []), base

    def summary(self):
        return {
            "revision": self.version_id,
            "settings": {
                "devices": self.devices,
                "configuration": {k: v for k, v in self.settings.items() if k != "schedules"},
            },
            "policyDefaults": {k: v for k, v in DEFAULTS.items() if k in POLICIES},
            "profiles": [
                {
                    "name": name,
                    "configuration": p,
                    "deviceName": p.get("device", name),
                    "enabled": p.get("enabled", True),
                    "characterUid": p.get("character_uid"),
                    "savedAuthPath": f"auth/{name}.json" if self.auth(name).exists() else None,
                }
                for name, p in sorted(self.profiles.items())
            ],
            "schedules": self.schedules,
        }

    def save(self, method, params, validate_schedule, staged=None):
        if self.version() != self.version_id or params.get("expected_revision") != self.version_id:
            raise Conflict("配置已变更，请刷新")
        config, profiles = deepcopy(self.config), deepcopy(self.profiles)
        target = self.config_path
        data = config
        if method == "profile.save":
            data = deepcopy(params["profile"])
            name = name_of(data["name"])
            original = params.get("originalName")
            if original and (original != name or name not in profiles):
                raise ValueError("不能原地修改账号名")
            if not original and name in profiles:
                raise Conflict("账号名已存在")
            old = profiles.get(name, {})
            if not original:
                data.pop("uploads", None)
                if params.get("copyFrom"):
                    data.pop("character_uid", None)
                if self.auth(name).exists():
                    raise Conflict("已有同名凭据文件，请使用新名称")
            if staged:
                if staged["profile"] != name:
                    raise ValueError("认证信息与账号不符")
                data["character_uid"] = staged["character_uid"]
            if old.get("character_uid") and old["character_uid"] != data.get("character_uid"):
                raise ValueError("已绑定角色，请新建账号")
            if not staged and data.get("character_uid") != old.get("character_uid"):
                raise ValueError("请先认证并选择角色")
            profiles[name] = data
            target = self.profiles_dir / (name + ".toml")
        elif method == "profile.delete":
            name = name_of(params["name"])
            del profiles[name]
            if "schedules" in config:
                config["schedules"] = without_profile(config["schedules"], name)
            data = None
            target = self.profiles_dir / (name + ".toml")
        elif method == "settings.save":
            settings = params["settings"]
            keys(settings, (SYSTEM - {"schedules"}) | POLICIES, "设置")
            for k, v in settings.items():
                if v is None:
                    config.pop(k, None)
                else:
                    config[k] = v
        elif method == "planning.save":
            config["schedules"] = params["schedules"]
        else:
            raise ValueError("未知的配置操作")
        self.validate(config, profiles)
        validate_schedule(*self.compiled(config, profiles))
        if data is None:
            if config != self.config:
                replace_toml(self.config_path, config)
            self.auth(name).unlink(missing_ok=True)
            target.unlink()
        else:
            old_text = target.read_text("utf-8") if staged and target.exists() else None
            replace_toml(target, data)
            if staged:
                try:
                    write_json(self.auth(name), {k: v for k, v in staged.items() if k != "profile"})
                except OSError:
                    if old_text is not None:
                        write_file(target, old_text)
                    else:
                        target.unlink(missing_ok=True)
                    raise
        self.load()
        return self.summary()
