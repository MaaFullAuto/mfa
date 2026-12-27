"""Exercise the actual Python daemon and browser on Windows, without a game or account.

uv run --no-project --with "playwright>=1.51,<2" python -m playwright install --only-shell chromium
uv run --isolated --locked --with "playwright>=1.51,<2" scripts/test-python-webui.py
"""

import json
import sqlite3
import tomllib
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import httpx
from playwright.sync_api import expect, sync_playwright

from mfa.daemon import Daemon
from mfa.transport import listening


def external_service(request):
    """Keep the real account selection and staged binding, replacing remote HTTP only."""
    roles = [
        {"channelMasterId": "1", "uid": "101", "nickName": "白杨"},
        {"channelMasterId": "1", "uid": "202", "nickName": "云杉"},
    ]
    data = {
        "/user/auth/v1/token_by_phone_password": {"token": "x" * 24},
        "/user/oauth2/v2/grant": {"code": "test"},
        "/api/v1/user/auth/generate_cred_by_code": {"cred": "x" * 32, "token": "test"},
        "/api/v1/user/check": {},
        "/api/v1/game/player/binding": {"list": [{"appCode": "arknights", "bindingList": roles}]},
    }
    return httpx.Response(200, json={"code": 0, "data": data[request.url.path]})


def persisted_run(root):
    # A separate connection must see exactly one committed batch.
    with closing(sqlite3.connect(root / "schedule.db")) as db:
        ((status, payload),) = db.execute("SELECT status, payload FROM scheduler_runs")
        return status, json.loads(payload)


class PythonWebUI(unittest.TestCase):
    def test_wizard_then_one_time_fight(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="mfa-webui-")))
        adapter = self.enterContext(patch("mfa.execution.devices.MuMu12", autospec=True))
        adapter.return_value.list_instances.return_value = [{"name": "test-mumu", "running": False}]
        remote = httpx.Client(transport=httpx.MockTransport(external_service), trust_env=False)
        session = Mock(side_effect=AssertionError("不应启动实机任务"))
        daemon = self.enterContext(
            closing(Daemon(root, root / "core", http=remote, session=session))
        )
        daemon.accounts.device_id = lambda: "Btest-device"
        # Only start the loopback servers. There is no background scheduler or daily service.
        url = self.enterContext(listening(daemon, port=0))
        config = root / "config.toml"
        initial = tomllib.loads(config.read_text("utf-8"))
        engine = self.enterContext(sync_playwright())
        browser = self.enterContext(
            closing(
                engine.chromium.launch(
                    headless=True, args=["--disable-background-networking", "--no-proxy-server"]
                )
            )
        )
        page = browser.new_page(locale="zh-CN", timezone_id="UTC")
        self.addCleanup(page.context.close)
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def check_rpc(response):
            if response.url.endswith("/api/rpc") and not response.ok:
                errors.append((response.request.post_data_json["method"], response.status))

        page.on("response", check_rpc)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        def submit(label, method):
            def matches(response):
                return (
                    response.url == url + "api/rpc"
                    and response.request.post_data_json["method"] == method
                )

            with page.expect_response(matches) as response:
                button(label).click()
            body = response.value.json()
            self.assertTrue(body["ok"], body.get("error"))
            return body["result"]

        page.goto(url)
        button("配置向导").click()
        expect(page.get_by_label("MuMu 实例", exact=True)).to_have_value("test-mumu")
        submit("使用此设备", "settings.save")
        page.get_by_label("新账号名", exact=True).fill("pioneer")
        button("认证并选择角色").click()
        page.get_by_label("手机号", exact=True).fill("13000000000")
        page.get_by_label("密码", exact=True).fill("test-only")
        button("开始认证").click()
        expect(button("确认绑定")).to_be_disabled()
        page.get_by_role("radio", name="云杉 · UID 202").check()
        button("确认绑定").click()
        submit("保存账号并继续", "profile.save")
        page.get_by_text("库存保持", exact=True).click()
        page.get_by_label("龙门币目标库存", exact=True).fill("234567")
        submit("保存账号策略并继续", "profile.save")
        page.get_by_label("日程名称", exact=True).fill("日常领取")
        page.get_by_label("每日触发时间 1（上海时间）").fill("08:15")
        button("核对设置").click()
        submit("仅保存", "planning.save")
        expect(page.get_by_text("日程已保存", exact=True)).to_be_visible()
        button("完成").click()

        profile = root / "profiles" / "pioneer.toml"
        saved = tomllib.loads(profile.read_text("utf-8"))
        self.assertTrue(saved.keys().isdisjoint({"phone", "password", "token", "cred"}))
        self.assertEqual(saved["device"], "test-mumu")
        self.assertEqual(saved["character_uid"], "202")
        self.assertEqual(daemon.accounts.local("pioneer")["character_uid"], "202")
        self.assertEqual(saved["inventory"], {"lmd": 234567})
        settings = tomllib.loads(config.read_text("utf-8"))
        (device,) = settings.pop("devices")
        self.assertEqual(device["name"], "test-mumu")
        (schedule,) = settings.pop("schedules")
        self.assertEqual(settings, initial)
        self.assertEqual(schedule["account"], "pioneer")
        self.assertEqual(schedule["id"], "日常领取")
        self.assertEqual(schedule["times"], ["08:15"])
        self.assertEqual(schedule["tasks"], ["rewards"])
        self.assertFalse(schedule["enabled"])
        before = (config.read_bytes(), profile.read_bytes())

        page.reload()
        button("临时运行").click()
        expect(button("pioneer")).to_have_attribute("aria-pressed", "true")
        button("指定时间").click()
        due = (datetime.now(timezone(timedelta(hours=8))) + timedelta(hours=2)).replace(
            second=0, microsecond=0
        )
        page.get_by_label("预约时间（上海时间，只执行一次）").fill(due.strftime("%Y-%m-%dT%H:%M"))
        button("添加 作战").click()
        page.get_by_text("作战 · 本次设置", exact=True).click()
        page.get_by_label("指定关卡（留空继承）").fill("AP-5")
        page.get_by_label("作战次数", exact=True).fill("3")
        expect(page.locator(".dispatch-summary")).to_contain_text("pioneer 指定作战 AP-5 × 3")
        receipt = submit("确认预约", "schedule.run")
        self.assertTrue(receipt["accepted"])
        expect(button("取消预约")).to_be_visible()
        status, run = persisted_run(root)
        self.assertEqual(status, "active")
        self.assertEqual(run["run_id"], receipt["run_id"])
        self.assertEqual(run["scheduled_at"], int(due.timestamp()))
        self.assertEqual(run["trigger"], "manual")
        self.assertIsNone(run["schedule_id"])
        atom = run["root"]
        self.assertEqual((atom["account"], atom["uid"]), ("pioneer", "202"))
        self.assertEqual(atom["tasks"], ["fight"])
        self.assertEqual(atom["overrides"], {"fight": {"direct": {"stage": "AP-5", "times": 3}}})
        self.assertEqual((config.read_bytes(), profile.read_bytes()), before)

        page.reload()
        button("取消预约").click()
        cancelled_receipt = submit("确认取消", "runs.cancel")
        self.assertEqual(cancelled_receipt["run_id"], run["run_id"])
        expect(button("取消预约")).to_have_count(0)
        status, cancelled = persisted_run(root)
        self.assertEqual(status, "cancelled")
        self.assertEqual(cancelled["run_id"], run["run_id"])
        self.assertEqual(cancelled["root"]["attempts"], [])
        self.assertNotIn("overrides", cancelled["root"])
        self.assertEqual((config.read_bytes(), profile.read_bytes()), before)
        session.assert_not_called()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
