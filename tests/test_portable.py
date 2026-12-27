"""Portable packaging contract. Real Windows smoke also runs on each build."""

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/build-python-portable.py"
spec = importlib.util.spec_from_file_location("portable", SCRIPT)
portable = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portable)


class PortableTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.core = self.root / "core"
        self.spec = self.root / "spec"
        (self.spec / "patches").mkdir(parents=True)
        (self.spec / "upstream-tag.txt").write_text("v6.23.5\n")
        (self.spec / "maaframework-tag.txt").write_text("v5.13.0\n")
        (self.spec / "patches/patches.toml").write_text(
            '[[patches]]\nfile="0001-first.patch"\n[[patches]]\nfile="0012-slot.patch"\n'
        )
        self.core.mkdir()
        for name in portable.DLLS:
            (self.core / name).write_bytes(name.encode())
        self.manifest = {
            "target": "win-x64",
            "upstream_tag": "v6.23.5",
            "maaframework_tag": "v5.13.0",
            "patch_revision": 2,
            "patch_count": 2,
            "version_label": "v6.23.5+patches.2",
            "applied_patches": ["0001-first.patch", "0012-slot.patch"],
            "core_library": "MaaCore.dll",
            "core_sha256": portable.digest(self.core / "MaaCore.dll"),
        }
        (self.core / "manifest.json").write_text(json.dumps(self.manifest))
        for name in ("config.json", "version.json", "tasks/base.json", "template/sample.png"):
            path = self.core / "resource" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{}")
        for name in portable.HOT:
            path = self.core / "hot" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{}")

    def test_version_patch_order_dependency_and_binary_are_required(self):
        self.assertEqual(portable.check_core(self.core, self.spec), self.manifest["version_label"])
        for fields in (
            {"upstream_tag": "v6.23.4"},
            {"version_label": "v6.23.5+patches.1"},
            {"applied_patches": self.manifest["applied_patches"][::-1]},
            {"core_sha256": "0" * 64},
        ):
            (self.core / "manifest.json").write_text(json.dumps(self.manifest | fields))
            with self.assertRaises(ValueError):
                portable.check_core(self.core, self.spec)
        (self.core / "manifest.json").write_text(json.dumps(self.manifest))
        (self.core / "MaaAdbControlUnit.dll").unlink()
        with self.assertRaises(FileNotFoundError):
            portable.check_core(self.core, self.spec)

    def test_copy_excludes_non_distribution_inputs(self):
        for name in (
            "private.dll",
            "control.json",
            "config.toml",
            "hot/private.json",
            "callbacks.jsonl",
        ):
            (self.core / name).write_bytes(b"private")
        (self.core / "LICENSE").write_bytes(b"LICENSE")
        target = self.root / "target"
        with patch.object(portable, "download") as download:
            portable.stage_core(self.core, target)
            download.assert_not_called()
        self.assertEqual((target / "LICENSE").read_bytes(), b"LICENSE")
        self.assertTrue((target / "resource/template/sample.png").exists())
        self.assertTrue(all((target / "hot" / name).exists() for name in portable.HOT))
        self.assertFalse(
            any(p.read_bytes() == b"private" for p in target.rglob("*") if p.is_file())
        )

    def test_rejects_incomplete_local_snapshots(self):
        (self.core / "game").mkdir()
        with self.assertRaises(FileNotFoundError):
            portable.stage_core(self.core, self.root / "missing-table")
        (self.core / "game").rmdir()
        (self.core / "hot/resource/tasks.json").write_bytes(b"null")
        with self.assertRaises(TypeError):
            portable.stage_core(self.core, self.root / "invalid-tasks")

    def test_embedded_interpreter_digest_and_isolated_paths(self):
        archive = self.root / "python.zip"
        dest = self.root / "python"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("python315._pth", "import site\n")
            bundle.writestr("LICENSE.txt", "PYTHON")
        with self.assertRaises(ValueError):
            portable.stage_python(archive, dest)
        self.assertFalse(dest.exists())
        with patch.object(portable, "EMBED_SHA", portable.digest(archive)):
            portable.stage_python(archive, dest)
        self.assertEqual(
            (dest / "python315._pth").read_text().splitlines(),
            ["python315.zip", ".", "Lib\\site-packages"],
        )
        self.assertTrue((dest / "LICENSE.txt").exists())
        self.assertIn(
            '--data-dir "%~dp0data-python" --core "%~dp0app\\core" serve', portable.COMMAND
        )

    def test_local_editable_sources_become_wheels_without_host_scripts(self):
        root, dependency = self.root / "mfa", self.root / "skland-api"
        root.mkdir()
        dependency.mkdir()
        (dependency / "pyproject.toml").write_text('[project]\nname="skland-api"\n')
        project = {
            "tool": {"uv": {"sources": {"skland-api": {"path": "../skland-api", "editable": True}}}}
        }
        paths = portable.local_projects(root, project)
        self.assertEqual(paths, [root, dependency.resolve()])
        site = self.root / "site"

        def run(cmd, *, cwd, check):
            self.assertTrue(check)
            if cmd[1] == "export":
                self.assertIn("--locked", cmd)
                self.assertIn("--no-emit-local", cmd)
            elif cmd[1] == "pip":
                self.assertIn("--require-hashes", cmd)
                self.assertIn("x86_64-pc-windows-msvc", cmd)
                (site / "bin").mkdir(parents=True)
                (site / "bin/httpx").write_text("#!/host/python")
            elif cmd[1] == "build":
                dest = cmd[-1]
                dest.mkdir()
                with zipfile.ZipFile(dest / "pkg-py3-none-any.whl", "w") as wheel:
                    wheel.writestr(cwd.name.replace("-", "_") + "/__init__.py", "")

        with patch.object(portable.subprocess, "run", side_effect=run):
            portable.install(root, paths, self.root, site)
        self.assertTrue((site / "skland_api/__init__.py").is_file())
        self.assertTrue((site / "mfa/__init__.py").is_file())
        self.assertFalse((site / "bin").exists())
