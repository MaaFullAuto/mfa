import io
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from mfa.execution import maintain
from mfa.execution._apk import OfficialAPK, parse_manifest
from mfa.execution.devices import PACKAGE
from mfa.execution.maintenance import READY, _ready

TARGET = {"package": PACKAGE, "version_name": "3.2.0", "version_code": 10}
OLD = {**TARGET, "version_name": "3.1.9", "version_code": 9}


def manifest(package=PACKAGE):
    names = ["manifest", "versionName", "versionCode", "package", package, "3.2.0"]
    pool = b""
    offsets = b""
    for name in names:
        offsets += struct.pack("<I", len(pool))
        pool += bytes([len(name), len(name)]) + name.encode() + b"\0"
    header = 28 + len(offsets)
    strings = (
        struct.pack("<HHIIIIII", 1, 28, header + len(pool), len(names), 0, 0x100, header, 0)
        + offsets
        + pool
    )
    attrs = b"".join(
        struct.pack("<IIIHBBI", 0xFFFFFFFF, key, 0xFFFFFFFF, 8, 0, kind, value)
        for key, kind, value in [(1, 3, 5), (2, 16, 10), (3, 3, 4)]
    )
    root = (
        struct.pack("<HHI4I6H", 0x102, 16, 36 + len(attrs), 0, 0, 0, 0, 20, 20, 3, 0, 0, 0) + attrs
    )
    return struct.pack("<HHI", 3, 8, 8 + len(strings + root)) + strings + root


class MaintenanceTests(unittest.TestCase):
    def test_binary_manifest_rejects_wrong_package(self):
        self.assertEqual(parse_manifest(manifest()), TARGET)
        with self.assertRaises(ValueError):
            parse_manifest(manifest("other.app"))

    def test_range_probe_does_not_download_unrelated_files(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("AndroidManifest.xml", manifest())
            archive.writestr("other.bin", b"data" * 20000)
        full = data.getvalue()
        reads = []

        def open_url(request, **_):
            span = request.get_header("Range")
            headers = {}
            if span:
                lo, hi = map(int, span[6:].split("-"))
                body = full[lo : hi + 1]
                headers["Content-Range"] = f"bytes {lo}-{hi}/{len(full)}"
            else:
                body = full
            reads.append(len(body))
            response = io.BytesIO(body)
            response.headers = headers
            response.url = "https://ak.hycdn.cn/arknights.apk"
            response.status = 206 if span else 200
            return response

        with patch("urllib.request.urlopen", open_url), tempfile.TemporaryDirectory() as work:
            release = OfficialAPK()
            self.assertEqual(release.target, TARGET)
            self.assertLess(sum(reads), 4096)
            apk = Path(work, "test.apk")
            release.download(apk)
            self.assertEqual(apk.read_bytes(), full)

    def test_requires_scoped_yellow_start_node(self):
        def event(msg, task_id, node=None):
            return {
                "message": msg,
                "line": 1,
                "log": "callbacks.jsonl",
                "payload": {
                    "taskid": task_id,
                    "taskchain": "Custom",
                    "subtask": "ProcessTask",
                    "details": {"full_task": node},
                },
            }

        proof = [event(10001, 1), event(20002, 1, READY), event(10002, 1)]
        self.assertEqual(_ready(proof)["line"], 1)
        for wrong in (event(20002, 2, READY), event(20002, 1, "Ready"), event(20001, 1, READY)):
            with self.assertRaises(RuntimeError):
                _ready([proof[0], wrong, proof[2]])

    def test_deduplicates_devices_and_retains_uncertain_install(self):
        devices = MagicMock()
        devices.ensure.side_effect = [{"index": 1}, {"index": 2}, RuntimeError("launch failed")]
        notices = []
        with (
            tempfile.TemporaryDirectory() as work,
            patch("mfa.execution.maintenance.OfficialAPK") as release,
            patch("mfa.execution.maintenance.MuMu12"),
            patch("mfa.execution.maintenance.close_client"),
            patch("mfa.execution.maintenance._installed", side_effect=[OLD, OLD, TARGET, OLD, OLD]),
            patch(
                "mfa.execution.maintenance._resources", return_value={"log": "a", "line": 3}
            ) as resources,
            patch("mfa.execution.maintenance._adb", side_effect=["Success", RuntimeError("lost")]),
        ):
            release.return_value.target = TARGET
            result = maintain(
                devices=devices,
                names=["a", "a", "b", "c"],
                core=None,
                resources=[],
                work_dir=work,
                before_install=lambda n, _: notices.append(n),
            )
            self.assertEqual(result["a"]["status"], "ready")
            self.assertEqual(result["b"]["status"], "recovery_required")
            self.assertFalse(result["b"]["ok"])
            self.assertEqual(result["c"]["status"], "failed")
            self.assertEqual(notices, ["a", "b"])
            self.assertEqual(devices.release.call_count, 2)
            release.return_value.download.assert_called_once()
            resources.assert_called_once()

    def test_no_first_install(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch("mfa.execution.maintenance.OfficialAPK") as release,
            patch("mfa.execution.maintenance._adb", return_value="") as adb,
        ):
            release.return_value.target = TARGET
            result = maintain(
                devices=MagicMock(), names=["new"], core=None, resources=[], work_dir=work
            )
            self.assertFalse(result["new"]["ok"])
            self.assertEqual(adb.call_count, 1)
            release.return_value.download.assert_not_called()

    def test_offline_only_reconciles_installed_pending_targets(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch("mfa.execution.maintenance.OfficialAPK", side_effect=OSError("offline")),
            patch("mfa.execution.maintenance._installed", side_effect=[TARGET, OLD]),
            patch("mfa.execution.maintenance._resources", return_value={}) as resources,
            patch("mfa.execution.maintenance._adb") as adb,
        ):
            devices = MagicMock()
            reports = maintain(
                devices=devices,
                names=["installed", "old", "other"],
                core=None,
                resources=[],
                work_dir=work,
                pending={"installed": TARGET, "old": TARGET},
            )
            self.assertEqual(reports["installed"]["status"], "ready")
            self.assertEqual(reports["old"]["status"], "recovery_required")
            self.assertEqual(reports["other"]["status"], "failed")
            self.assertEqual(devices.ensure.call_count, 2)
            resources.assert_called_once()
            adb.assert_not_called()
