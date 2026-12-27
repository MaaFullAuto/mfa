#!/usr/bin/env python3
"""Check the public RecruitSlot API against a local build without running any game tasks."""

from __future__ import annotations

import ctypes
import json
import os
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALLBACK = (ctypes.WINFUNCTYPE if os.name == "nt" else ctypes.CFUNCTYPE)(
    None, ctypes.c_int32, ctypes.c_char_p, ctypes.c_void_p
)
ALL_TASKS_COMPLETED = 3
TASK_CHAIN_COMPLETED = 10002
SUBTASK_START = 20001
SLOT = {
    "slot": 1,
    "expected_tags": ["高级资深干员", "近战位", "爆发", "治疗", "输出"],
    "tags": ["高级资深干员", "爆发"],
    "time": 540,
}


class RecruitSlot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dist = ROOT / "dist"
        if os.name == "nt":
            cls.addClassCleanup(os.add_dll_directory(str(dist)).close)
        manifest = json.loads((dist / "manifest.json").read_text(encoding="utf-8-sig"))
        cls.core = ctypes.CDLL(str(dist / manifest["core_library"]))
        ptr, string = ctypes.c_void_p, ctypes.c_char_p
        cls.core.AsstSetUserDir.argtypes = cls.core.AsstLoadResource.argtypes = [string]
        cls.core.AsstSetUserDir.restype = cls.core.AsstLoadResource.restype = ctypes.c_uint8
        cls.core.AsstCreateEx.argtypes = [CALLBACK, ptr]
        cls.core.AsstCreateEx.restype = ptr
        cls.core.AsstStart.argtypes = [ptr]
        cls.core.AsstStart.restype = ctypes.c_uint8
        cls.core.AsstDestroy.argtypes = [ptr]
        cls.core.AsstDestroy.restype = None
        cls.core.AsstAppendTask.argtypes = [ptr, string, string]
        cls.core.AsstAppendTask.restype = ctypes.c_int32
        cls.core.AsstSetTaskParams.argtypes = [ptr, ctypes.c_int32, string]
        cls.core.AsstSetTaskParams.restype = ctypes.c_uint8
        logs = ROOT / "work" / "test-recruit-slot"
        logs.mkdir(exist_ok=True)
        if not cls.core.AsstSetUserDir(str(logs).encode()) or not cls.core.AsstLoadResource(
            str(ROOT / "work/maa").encode()
        ):
            raise RuntimeError("MaaCore resource initialization failed")

    def setUp(self):
        self.events = []
        self.done = threading.Event()

        def record(message, details, user_data):
            self.events.append(message)
            if message == ALL_TASKS_COMPLETED:
                self.done.set()

        self.callback = CALLBACK(record)
        self.handle = self.core.AsstCreateEx(self.callback, None)
        self.assertTrue(self.handle)
        self.addCleanup(self.core.AsstDestroy, self.handle)

    def append(self, params, task=b"RecruitSlot"):
        return self.core.AsstAppendTask(
            self.handle, task, json.dumps(params, ensure_ascii=False).encode()
        )

    def test_native_recruit(self):
        self.assertGreater(self.append({"select": [4], "confirm": [3, 4]}, b"Recruit"), 0)

    def test_defer_rare(self):
        self.assertGreater(
            self.append({"select": [4], "confirm": [3, 4], "defer_rare": True, "times": 4,
                         "maxed_operator_ids": ["char_4188_confes"]}, b"Recruit"), 0
        )
        self.assertEqual(
            self.append({"select": [4], "confirm": [3, 4], "defer_rare": True,
                         "maxed_operator_ids": "not-an-array"}, b"Recruit"), 0
        )

    def test_targeted_recruit(self):
        self.assertGreater(self.append(SLOT), 0)
        self.assertGreater(
            self.append(dict(SLOT, slot=4, tags=["高级资深干员", "爆发", "近战位"])), 0
        )
        self.assertGreater(
            self.append(
                {
                    "slot": 2,
                    "time": 230,
                    "tags": ["支援机械"],
                    "expected_tags": ["支援机械", "医疗干员", "治疗", "远程位", "支援"],
                }
            ),
            0,
        )

    def test_immutable_target(self):
        task = self.append(dict(SLOT, enable=False))
        self.assertGreater(task, 0)
        self.assertFalse(
            self.core.AsstSetTaskParams(self.handle, task, json.dumps(dict(SLOT, slot=4)).encode())
        )

        # Rejected updates must not apply the implicit enable=true from AsstSetTaskParams.
        # The only task in this instance is disabled. It must finish without starting a subtask.
        self.assertTrue(self.core.AsstStart(self.handle))
        self.assertTrue(self.done.wait(5))
        self.assertIn(TASK_CHAIN_COMPLETED, self.events)
        self.assertNotIn(SUBTASK_START, self.events)

    def test_slot_rejects_unrelated_parameters(self):
        for extra in ({"confirm": [-1]}, {"enable": "false"}, {"refresh": True}):
            with self.subTest(extra=extra):
                self.assertEqual(self.append({**SLOT, **extra}), 0)

    def test_invalid_slot(self):
        for key in SLOT:
            with self.subTest(missing=key):
                self.assertEqual(self.append({k: v for k, v in SLOT.items() if k != key}), 0)
        invalid = {
            "slot": [0, 5, -1, 1.5, "1", True, 2**60],
            "time": [0, 50, 550, 235, 230.5, "540", None, 2**60],
            "expected_tags": [
                SLOT["expected_tags"][:-1],
                SLOT["expected_tags"] + ["支援"],
                ["爆发"] * 5,
                SLOT["expected_tags"][:4] + ["未知标签"],
                None,
            ],
            "tags": [
                [],
                ["治疗", "治疗"],
                ["近战位", "支援"],
                SLOT["expected_tags"][:4],
                [3],
                "爆发",
            ],
        }
        for key, values in invalid.items():
            for value in values:
                with self.subTest(field=key, value=value):
                    self.assertEqual(self.append({**SLOT, key: value}), 0)


if __name__ == "__main__":
    unittest.main()
