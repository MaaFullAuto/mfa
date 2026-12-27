"""Build or recheck an offline Windows x64 distribution from trusted build inputs."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "MAA Full Auto"
PYTHON = "3.15.3"
EMBED = f"python-{PYTHON}-embed-amd64.zip"
EMBED_SHA = "7a81e95e5d28752c0a22b3eb6511738ce22749c78d58785bcd41678477b1be50"
HOT = ("gui/StageActivityV2.json", "resource/tasks.json")
GAME = (
    "stage_table",
    "zone_table",
    "activity_table",
    "campaign_table",
    "item_table",
    "building_data",
    "climb_tower_table",
)
DLLS = (
    "MaaCore.dll",
    "MaaUtils.dll",
    "MaaAdbControlUnit.dll",
    "MaaWin32ControlUnit.dll",
    "DirectML.dll",
    "dxcompiler.dll",
    "dxil.dll",
    "fastdeploy_ppocr_maa.dll",
    "onnxruntime_maa.dll",
    "opencv_world4_maa.dll",
    "webgpu_dawn_maa.dll",
)
COMMAND = (
    "@echo off\r\nsetlocal DisableDelayedExpansion\r\n"
    'start "" "%~dp0app\\python\\pythonw.exe" -X utf8 -m mfa '
    '--data-dir "%~dp0data-python" --core "%~dp0app\\core" serve\r\n'
)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download(url, path, limit=32 << 20):
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"下载文件过大，{url}")
    path.write_bytes(data)


def check_core(core, spec):
    manifest = json.loads((core / "manifest.json").read_bytes())
    tag = (spec / "upstream-tag.txt").read_text("utf-8").strip()
    framework = (spec / "maaframework-tag.txt").read_text("utf-8").strip()
    patches = tomllib.loads((spec / "patches/patches.toml").read_text("utf-8"))["patches"]
    if (
        manifest["target"] != "win-x64"
        or manifest["core_library"] != "MaaCore.dll"
        or manifest["upstream_tag"] != tag
        or manifest["maaframework_tag"] != framework
        or manifest["version_label"] != f"{tag}+patches.{manifest['patch_revision']}"
        or manifest["patch_count"] != len(patches)
        or manifest["applied_patches"] != [p["file"] for p in patches]
    ):
        raise ValueError("MaaCore 构建清单与本项目的版本或补丁顺序不符")
    for name in DLLS:
        if not (core / name).is_file():
            raise FileNotFoundError(core / name)
    if digest(core / "MaaCore.dll") != manifest["core_sha256"]:
        raise ValueError("MaaCore.dll 与构建清单中的 SHA-256 不符")
    return manifest["version_label"]


def stage_core(core, dest, resources=None, hot=None, game=None):
    # Copy only distribution inputs. A workspace can also contain logs or user data.
    dest.mkdir(parents=True)
    for name in (*DLLS, "manifest.json"):
        shutil.copyfile(core / name, dest / name)
    base = resources or core / "resource"
    if (base / "resource").is_dir():
        base /= "resource"
    for name in ("config.json", "version.json", "tasks", "template"):
        if not (base / name).exists():
            raise FileNotFoundError(base / name)
    shutil.copytree(base, dest / "resource")
    for name in HOT:
        target = dest / "hot" / name
        target.parent.mkdir(parents=True)
        if hot or (core / "hot").is_dir():
            shutil.copyfile((hot or core / "hot") / name, target)
        else:
            download(f"https://api.maa.plus/MaaAssistantArknights/api/{name}", target, 16 << 20)
        if not isinstance(json.loads(target.read_bytes()), dict):
            raise TypeError(f"无效的热更文件 {name}")
    if game or (core / "game").is_dir():
        (dest / "game").mkdir()
        for key in GAME:
            name = key + ".json"
            shutil.copyfile((game or core / "game") / name, dest / "game" / name)
    mapping = core / "navigation.json"
    if not mapping.is_file():
        mapping = ROOT / "packaging/navigation.json"
    shutil.copyfile(mapping, dest / "navigation.json")
    for aid in json.loads(mapping.read_bytes()):
        if not re.fullmatch(r"act[0-9]+(?:side|sre)", aid):
            raise ValueError("活动导航映射的活动编号无效")
        index = core / "navigation" / f"{aid}.json"
        if not index.is_file():
            continue
        target = dest / "navigation"
        target.mkdir(exist_ok=True)
        shutil.copyfile(index, target / index.name)
        for entries in json.loads(index.read_bytes()).values():
            for name in entries:
                if not re.fullmatch(r"custom-maa-planner/nav-[a-f0-9]{24}\.png", name):
                    raise ValueError("活动模板路径无效")
                image = Path("resource/template") / name
                (target / image).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(index.parent / image, target / image)
    for name in ("LICENSE", "NOTICE"):
        for src in (core / name, base.parent / name):
            if src.is_file():
                shutil.copyfile(src, dest / name)
                break
    if (core / "licenses").is_dir():
        shutil.copytree(core / "licenses", dest / "licenses")


def stage_python(archive, dest):
    if digest(archive) != EMBED_SHA:
        raise ValueError("CPython 嵌入包的 SHA-256 不符")
    with zipfile.ZipFile(archive) as file:
        file.extractall(dest)
    # Do not inherit the working directory, PYTHONPATH or user site-packages.
    stem = "python" + "".join(PYTHON.split(".")[:2])
    pth = dest / f"{stem}._pth"
    if not pth.is_file():
        raise ValueError("嵌入包内的解释器版本与预期不符")
    pth.write_bytes(f"{stem}.zip\r\n.\r\nLib\\site-packages\r\n".encode("ascii"))


def local_projects(root, project):
    projects = [root]
    for name, source in project.get("tool", {}).get("uv", {}).get("sources", {}).items():
        if not isinstance(source, dict) or "path" not in source:
            continue
        path = (root / source["path"]).resolve()
        config = tomllib.loads((path / "pyproject.toml").read_text("utf-8"))
        if config["project"]["name"].replace("_", "-") != name.replace("_", "-"):
            raise ValueError(f"本地依赖目录与 {name} 不符")
        projects.append(path)
    return projects


def install(root, projects, work, site):
    requirements = work / "requirements.txt"
    subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--quiet",
            "--no-dev",
            "--no-emit-local",
            "--no-header",
            "--output-file",
            requirements,
        ],
        cwd=root,
        check=True,
    )
    subprocess.run(
        [
            "uv",
            "pip",
            "sync",
            requirements,
            "--target",
            site,
            "--require-hashes",
            "--only-binary",
            ":all:",
            "--link-mode",
            "copy",
            "--python-version",
            PYTHON,
            "--python-platform",
            "x86_64-pc-windows-msvc",
        ],
        cwd=root,
        check=True,
    )
    # Console wrappers refer to the build interpreter (possibly a Linux path).
    for directory in (site / "bin", site / "Scripts"):
        if directory.is_dir():
            shutil.rmtree(directory)
    for index, path in enumerate(projects):
        wheels = work / f"wheels-{index}"
        subprocess.run(["uv", "build", "--wheel", "--out-dir", wheels], cwd=path, check=True)
        (wheel,) = wheels.glob("*-none-any.whl")
        with zipfile.ZipFile(wheel) as file:
            for member in file.namelist():
                if ".data/" in member or (site / member).is_file():
                    raise ValueError(f"本地 wheel 内容冲突或需要特殊安装，{member}")
            file.extractall(site)


# Run inside the embedded interpreter. Nothing in the source checkout is importable.
PROBE = """
import json, sys, subprocess, tempfile, time
import httpx
from pathlib import Path
from importlib.metadata import version
import pystray, skland_api
from mfa import PACKAGE, WEB, EXAMPLE
from mfa.assets.activities import official
from mfa.assets.navigation import navigation, ROLES
from mfa.assets.source import FIELDS, table
from mfa.execution import probe_core
from mfa.graphs import GRAPHS
app = Path(sys.executable).parents[1]
core = app / 'core'
work = Path.cwd()
build = json.loads((app / 'build-info.json').read_bytes())
cli = [sys.executable, '-B', '-X', 'utf8', '-m', 'mfa', '--data-dir', work / 'empty', '--core', core]
subprocess.run([*cli, 'validate'], check=True)
subprocess.run([*cli, 'serve', '--help'], check=True)
if (version('maa-fullauto') != build['version'] or not sys.flags.isolated
        or '.'.join(map(str, sys.version_info[:3])) != build['python']):
    raise SystemExit('应用版本或解释器隔离状态异常')
for path in (WEB / 'index.html', EXAMPLE, GRAPHS, PACKAGE / "resources"):
    if not path.exists():
        raise SystemExit(f'缺少分发文件 {path}')
hot = core / 'hot'
official(json.loads((hot / 'gui/StageActivityV2.json').read_bytes()))
for key in FIELDS:
    table(core / 'game', key)
for index in (core / 'navigation').glob('act*.json'):
    templates = navigation(index.parent, index.stem)
    if not all(templates[role] for role in ROLES):
        raise SystemExit(f'随包导航不完整 {index.stem}')
    print(index.stem, len(templates['templates']), '张导航模板校验通过')
probe = probe_core(core, resources=[core, hot], work_dir=work / 'probe', timeout=180)
if not probe['ok']:
    raise SystemExit(probe['error'])
print(probe['version'], 'Core 离线回调验证通过')

# Win32 file locks require a Windows-local data directory, even when the build runs on WSL.
with tempfile.TemporaryDirectory(prefix='mfa-check-') as temp:
    data = Path(temp)
    (data / 'config.toml').write_text('[app_update]\\nenabled = false\\n', 'utf-8')
    cli[cli.index('--data-dir') + 1] = data
    server = subprocess.Popen([*cli, 'serve', '--port', '0'])
    try:
        deadline = time.monotonic() + 60
        while not (data / 'control.json').is_file():
            if server.poll() is not None or time.monotonic() > deadline:
                raise SystemExit('包内后台未能启动')
            time.sleep(0.1)
        status = json.loads(subprocess.check_output([*cli, 'status'], timeout=30))
        if not status['config_valid'] or status['active_runs'] or status.get('core_error'):
            raise SystemExit('包内后台状态异常')
        with httpx.Client(trust_env=False) as client:
            url = status['web_url']
            client.get(url).raise_for_status()
            result = client.post(url + 'api/rpc', json={'method': 'config.summary'}).json()
            if not result['ok'] or result['result']['profiles']:
                raise SystemExit('包内配置接口异常')
        subprocess.run([*cli, 'stop'], check=True, timeout=15)
        if server.wait(timeout=30) or (data / 'control.json').exists():
            raise SystemExit('包内后台未能正常退出')
        print('包内后台启动、WebUI、RPC 和退出验证通过')
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
"""


def smoke(folder, work):
    app = folder / "app"
    core = app / "core"
    python = app / "python/python.exe"
    info = json.loads((app / "build-info.json").read_bytes())
    if check_core(core, ROOT / "packaging/core") != info["core"]:
        raise ValueError("便携包与 Core 清单的版本不符")
    if (
        not (app / "python/pythonw.exe").is_file()
        or (folder / f"{NAME}.cmd").read_bytes() != COMMAND.encode()
    ):
        raise ValueError("便携包的启动入口不完整")
    # Use -c so multiprocessing.spawn cannot rerun the verification in a child.
    check = "exec(open('probe.py', encoding='utf-8').read())"
    (work / "probe.py").write_text(PROBE, "utf-8")
    if sys.platform == "win32":
        cmd = [python, "-B", "-X", "utf8", "-c", check]
    else:
        invocation = (
            f"& '.\\{NAME}\\app\\python\\python.exe' -B -X utf8 -c \"{check}\"; exit $LASTEXITCODE"
        )
        cmd = ["powershell.exe", "-NonInteractive", "-Command", invocation]
    subprocess.run(cmd, check=True, cwd=work, timeout=300)


def build(args, work):
    if not args.game and not (args.core / "game").is_dir():
        raise FileNotFoundError("缺少七张游戏表，请先运行 scripts/prepare-python-resources.py")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    projects = local_projects(ROOT, project)
    version = project["project"]["version"]
    folder = work / NAME
    app = folder / "app"
    spec = ROOT / "packaging/core"
    label = check_core(args.core, spec)
    stage_core(args.core, app / "core", args.resources, args.hot, args.game)
    embed = args.embed_zip or work / EMBED
    if not args.embed_zip:
        download(f"https://www.python.org/ftp/python/{PYTHON}/{EMBED}", embed)
    stage_python(embed, app / "python")
    install(ROOT, projects, work, app / "python/Lib/site-packages")
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE")
    shutil.copyfile(ROOT / "docs/python.md", folder / "README.md")
    (app / "licenses").mkdir()
    shutil.copyfile(spec / "LICENSE", app / "licenses/Core-patches.txt")
    for path in projects:
        for name in ("THIRD-PARTY-NOTICES", "THIRD-PARTY-NOTICES.md"):
            if (path / name).is_file():
                shutil.copyfile(path / name, app / "licenses" / f"{path.name}-{name}")
    info = {
        "version": version,
        "core": label,
        "python": PYTHON,
        "uv_lock_sha256": digest(ROOT / "uv.lock"),
    }
    (app / "build-info.json").write_text(json.dumps(info, indent=2) + "\n", "utf-8")
    (folder / f"{NAME}.cmd").write_bytes(COMMAND.encode())
    smoke(folder, work)
    archive = work / f"maa-fullauto-v{version}-win-x64.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as file:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                file.write(path, path.relative_to(work))
    return archive.replace(args.out_dir / archive.name)


def main():
    parser = argparse.ArgumentParser(description="构建或复核 Windows x64 完整便携包")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--core", type=Path, help="可信的配套 Core 构建输出目录")
    mode.add_argument("--verify", type=Path, help="解压并离线执行来自可信构建的 ZIP")
    parser.add_argument("--resources", type=Path, help="同版上游 resource 目录或它的父目录")
    parser.add_argument("--hot", type=Path, help="含 gui 和 resource 的热更快照目录")
    parser.add_argument("--game", type=Path, help="覆盖默认 core/game 的同一提交七张游戏表目录")
    parser.add_argument("--embed-zip", type=Path, help=f"本地缓存的 {EMBED}")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if sys.platform != "win32" and not shutil.which("powershell.exe"):
        parser.error("请在 Windows x64 或启用 PowerShell 互操作的 WSL 中运行")
    args.out_dir = args.out_dir.resolve()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out_dir) as temp:
        work = Path(temp)
        if args.verify:
            with zipfile.ZipFile(args.verify) as file:
                file.extractall(work)
            smoke(work / NAME, work)
        else:
            archive = build(args, work)
            print(archive, digest(archive))


if __name__ == "__main__":
    main()
