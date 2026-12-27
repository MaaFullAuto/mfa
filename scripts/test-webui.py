# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.51,<2"]
# ///
"""Run the WebUI tests with Playwright's Chromium Headless Shell on Windows.

    uv run --no-project --with "playwright>=1.51,<2" python -m playwright install --only-shell chromium
    uv run scripts/test-webui.py

Use the packaged scripts unchanged. Intercept all network requests, including
writes, so these tests can run without a daemon, game account or emulator.
"""

import json
import tomllib
import unittest
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "mfa/web"
ASSETS = {path.name: path.read_bytes() for path in WEB.iterdir() if path.is_file()}


def fixture(empty=False):
    defaults = tomllib.loads((ROOT / "mfa/example.toml").read_text("utf-8"))
    devices, profiles, schedules = [], [], []
    if not empty:
        for i, name in enumerate(("alpha", "bravo")):
            device = f"mumu-{i}"
            devices.append({"name": device, "type": "mumu"})
            config = {
                "name": name,
                "enabled": True,
                "device": device,
                "client": "Official",
                "character_uid": str(1000 + i),
            }
            profiles.append(
                {
                    "name": name,
                    "deviceName": device,
                    "enabled": True,
                    "configuration": config,
                    "savedAuthPath": f"auth/{name}.json",
                    "characterUid": config["character_uid"],
                }
            )
            schedules.append(
                {
                    "id": "AB"[i],
                    "enabled": True,
                    "times": ["08:00"],
                    "kind": "atom",
                    "account": name,
                    "tasks": ["fight", "rewards"],
                    "interruptible": False,
                }
            )
        schedules.append({"id": "R", "kind": "ref", "schedule": "A", "enabled": True})
    return {
        "revision": "r1",
        "settings": {"devices": devices, "configuration": {**defaults, "devices": devices}},
        "policyDefaults": deepcopy(defaults),
        "profiles": profiles,
        "schedules": schedules,
    }


RPC = """
window.calls = [];
window.mock = {};
window.EventSource = class {
  constructor(){window.stream=this; setTimeout(()=>this.onopen(),1)}
  addEventListener(name,fn){this[name]=fn}
};
window.fetch = async (url, options) => {
  if (url !== 'api/rpc') throw Error('Unexpected URL');
  const { method, params } = JSON.parse(options.body);
  const s = window.summary;
  calls.push({method, params});
  const handlers = {
    'daemon.status': {pid:123, config_valid:true, revision:s.revision, active_runs:[]},
    'config.summary':s, 'emulator.list':[{name:'mumu-0',running:true}], 'alert.list':[],
    'runs.list':{runs:[],recent:[],pending_audits:[],hooks:[]},
    'daily.next':{upcoming:s.schedules.filter(x=>x.times?.length).map(x=>({schedule_id:x.id,
       due_at: Math.floor(Date.now()/1000)+90,accounts:[x.account],times:x.times})),revision:s.revision},
    'daily.status':{occurrences:[]}, 'skland.checkin.status':{enabled:true},
    'arkgacha.upload.status':{enabled:false},'startup.get':{enabled:false,writable:true},
    'logs.list':{entries:[]},'schedule.run':{accepted:true, run_id:'run-id'},
    'integrations.get':{},'account.authenticate':{selected_uid:'1234',staged_auth_token:'fixture',
       characters:[{uid:'1234',nick_name:'云杉'}]}
  };
  if (window.mock[method]) await window.mock[method](params,handlers);
  if (method!=='integrations.save' && params.expected_revision && params.expected_revision !== s.revision) {
    return Response.json({ok:false,error:{code:'conflict',message:'configuration revision changed'}});
  }
  if (method.endsWith('.save') && method!=='integrations.save') {
    if (method==='settings.save') {
      Object.assign(s.settings.configuration,params.settings);
      s.settings.devices=s.settings.configuration.devices;
    }
    if (method==='planning.save') s.schedules=params.schedules;
    if (method==='profile.save') {
      const profile=params.profile;
      const p=s.profiles.find(x=>x.name===profile.name) || {};
      if(!p.name)s.profiles.push(p);
      Object.assign(p,{name:profile.name,configuration:profile,deviceName:profile.device,
        enabled:profile.enabled,characterUid:profile.character_uid});
      if(params.stagedAuthToken)p.savedAuthPath='demo.json';
    }
    s.revision='r'+(Number(s.revision.slice(1))+1);
    handlers[method]=s;
  }
  return Response.json({ok:true,result:handlers[method]??null});
};
"""


class WebUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        # Omitting channel selects Playwright's own shell. Never use a system browser.
        cls.browser = engine.chromium.launch(
            headless=True, args=["--disable-background-networking", "--no-proxy-server"]
        )
        cls.addClassCleanup(cls.browser.close)

    def start(self, view="overview", data=None, extra="", width=1366):
        page = self.browser.new_page(
            locale="zh-CN", timezone_id="UTC", viewport={"width": width, "height": 800}
        )
        self.addCleanup(page.context.close)
        page.set_default_timeout(3500)
        errors = []
        self.addCleanup(self.assertEqual, errors, [])
        page.on("pageerror", lambda error: errors.append(str(error)))

        def respond(route):
            url = urlsplit(route.request.url)
            name = url.path.split("/")[-1] or "index.html"
            if url.hostname != "mfa.test" or name not in ASSETS:
                return route.abort()
            mime = {
                "html": "text/html",
                "js": "text/javascript",
                "css": "text/css",
                "png": "image/png",
            }[name.split(".")[-1]]
            route.fulfill(
                body=ASSETS[name],
                content_type=mime + ("" if mime == "image/png" else "; charset=utf-8"),
            )

        page.route("**/*", respond)
        page.add_init_script(
            "window.summary=" + json.dumps(data or fixture()) + ";\n" + RPC + extra
        )
        page.goto("https://mfa.test/maa-fullauto/webui/#" + view)
        page.wait_for_function("calls.some(x=>x.method==='config.summary')")
        self.p = page
        return page

    def click(self, text, n=0):
        self.p.get_by_text(text, exact=True).nth(n).click()

    def calls(self, method):
        return self.p.evaluate("m=>calls.filter(x=>x.method===m).map(x=>x.params)", method)

    def test_target_account_during_refresh(self):
        p = self.start()
        p.get_by_text("临时运行", exact=True).last.wait_for()
        p.evaluate("""()=>{
          summary.revision='r2';
          summary.profiles[1].enabled=false;
          mock['daily.status']=async p=>{if(p.profile==='alpha')await new Promise(r=>window.resume=r)};
          stream.logs()
        }""")
        p.wait_for_function("!!window.resume")
        self.click("临时运行", 1)
        if p.locator(".drawer").count():
            self.assertIn("bravo", p.locator(".drawer").inner_text())
            if p.locator(".overlay-foot .primary").is_enabled():
                p.locator(".overlay-foot .primary").click()
        self.assertFalse(
            any(x.get("node", {}).get("account") == "alpha" for x in self.calls("schedule.run"))
        )
        p.evaluate("window.resume()")

    def test_schedule_editor(self):
        p = self.start("planning")
        self.click("编辑", 1)
        self.assertTrue(p.evaluate("!!document.activeElement.closest('.drawer')"))
        expect(p.get_by_label("允许日程和复核打断", exact=True)).not_to_be_checked()
        expect(p.locator(".drawer .policy-editor")).to_have_count(0)
        p.locator(".drawer select").first.select_option("seq")
        expect(p.locator(".drawer select:visible").nth(2)).to_have_value("bravo")
        p.locator(".drawer input").first.fill("A")
        self.click("应用到草稿")
        expect(p.locator(".drawer")).to_be_visible()
        p.locator(".drawer input").first.fill("C")
        self.click("应用到草稿")
        self.click("保存全部日程")
        body = self.calls("planning.save")[-1]
        self.assertEqual(body["schedule_renames"], {"B": "C"})
        self.assertEqual(body["schedules"][1]["items"][0]["tasks"], ["fight", "rewards"])
        self.assertEqual(body["schedules"][2]["schedule"], "A")

    def test_single_dispatch(self):
        p = self.start()
        expect(p.get_by_text("快速调度", exact=True)).to_have_count(1)
        self.click("临时运行", 1)
        expect(p.locator(".drawer .task-chip.selected")).to_have_text("bravo")
        expect(p.locator(".drawer .overlay-foot .primary")).to_be_disabled()
        p.get_by_label("添加 日常领奖", exact=True).click()
        p.get_by_label("允许日程和复核打断", exact=True).uncheck()
        self.click("指定时间")
        p.locator(".drawer input[type=datetime-local]").fill("2035-01-02T00:05")
        p.locator(".drawer .overlay-foot .primary").click()
        sent = self.calls("schedule.run")[-1]
        self.assertEqual(sent["node"], {"kind": "atom", "account": "bravo", "tasks": ["rewards"]})
        self.assertFalse(sent["interruptible"])
        self.assertEqual(
            sent["scheduled_at"], p.evaluate("Date.parse('2035-01-02T00:05:00+08:00')/1000")
        )
        self.assertNotIn("after_schedule_id", sent)
        self.assertEqual(sent["expected_revision"], "r1")

    def test_temporary_fight_only_sends_edited_values(self):
        p = self.start(width=360)
        self.click("快速调度")
        self.click("临时任务")
        drawer = p.locator(".drawer")
        expect(drawer.locator(".task-chip.selected")).to_have_count(0)
        expect(drawer.get_by_label("添加 加工站合成", exact=True)).to_have_count(0)
        for name in ("bravo", "alpha"):
            drawer.get_by_role("button", name=name, exact=True).click()
        p.get_by_label("添加 作战", exact=True).click()
        self.click("作战 · 本次设置")
        p.get_by_label("指定关卡（留空继承）").fill("AP-5")
        times = p.get_by_label("作战次数", exact=True)
        expect(times).to_have_value("1")
        times.fill("0")
        p.get_by_label("添加 日常领奖", exact=True).click()
        self.click("指定时间")
        self.click("确认预约")
        self.assertFalse(self.calls("schedule.run"))
        expect(times).to_have_value("0")
        times.fill("3")
        self.click("作战 · 本次设置")
        expect(drawer.locator("summary").filter(has_text="作战 · 本次设置")).to_contain_text(
            "AP-5 × 3"
        )
        self.click("日常领奖 · 本次设置")
        self.click("公招、信用与奖励")
        p.get_by_label("领取限定池每日免费单抽").select_option("false")
        self.assertTrue(drawer.evaluate("e=>e.scrollWidth<=e.clientWidth+1"))
        self.click("确认预约")
        root = self.calls("schedule.run")[-1]["node"]
        self.assertEqual(root["kind"], "queue")
        self.assertEqual([item["account"] for item in root["items"]], ["bravo", "alpha"])
        for item in root["items"]:
            self.assertEqual(item["tasks"], ["fight", "rewards"])
            self.assertEqual(
                item["policy"],
                {
                    "fight": {"direct": {"stage": "AP-5", "times": 3}},
                    "core": {"Award": {"recruit": False}},
                },
            )
        self.assertFalse(self.calls("profile.save") or self.calls("settings.save"))

    def test_hook_consent_scoped_to_account_and_theme(self):
        data = fixture()
        data["profiles"][1]["configuration"]["roguelike"] = {"theme": "Mizuki"}
        p = self.start(
            data=data,
            extra="""
            mock['daily.next']=(_,h)=>h['daily.next'].upcoming[0].due_at=2051280300;
        """,
        )
        self.click("临时运行")
        self.click("一次性衔接")
        p.get_by_label("添加 集成战略投资", exact=True).click()
        self.click("集成战略投资 · 本次设置")
        consent = p.get_by_label("允许放弃所选主题已有探索")
        expect(consent).not_to_be_checked()
        consent.check()
        p.locator(".drawer").get_by_role("button", name="bravo", exact=True).click()
        expect(consent).not_to_be_checked()
        consent.check()
        footer = p.locator(".drawer .dispatch-summary")
        expect(footer).to_contain_text("alpha · Phantom · 允许放弃已有探索")
        expect(footer).to_contain_text("bravo · Mizuki · 允许放弃已有探索")
        self.click("登记衔接")
        request = self.calls("schedule.run")[-1]
        self.assertEqual(request["after_schedule_id"], "A")
        self.assertEqual(request["expected_slot"], 2051280300)
        for atom, theme in zip(request["node"]["items"], ["Phantom", "Mizuki"], strict=True):
            self.assertEqual(atom["policy"], {"roguelike": {"theme": theme, "allow_abandon": True}})
        self.click("临时运行")
        p.get_by_label("添加 集成战略投资", exact=True).click()
        self.click("集成战略投资 · 本次设置")
        expect(consent).not_to_be_checked()
        consent.check()
        self.click("专项与核心参数")
        p.get_by_label("集成战略主题", exact=True).fill("Mizuki")
        expect(consent).not_to_be_checked()
        self.click("提交执行")
        sent = self.calls("schedule.run")[-1]["node"]
        self.assertEqual(sent["policy"], {"roguelike": {"theme": "Mizuki"}})

    def test_temporary_decline_survives_changing_accounts(self):
        data = fixture()
        data["profiles"][0]["configuration"]["roguelike"] = {"allow_abandon": True}
        p = self.start(data=data)
        self.click("临时运行")
        p.get_by_label("添加 集成战略投资", exact=True).click()
        self.click("集成战略投资 · 本次设置")
        consent = p.get_by_label("允许放弃所选主题已有探索")
        expect(consent).to_be_checked()
        consent.uncheck()
        p.locator(".drawer").get_by_role("button", name="bravo", exact=True).click()
        expect(consent).not_to_be_checked()
        expect(p.locator(".drawer .dispatch-summary")).not_to_contain_text("允许放弃")
        self.click("提交执行")
        atoms = self.calls("schedule.run")[-1]["node"]["items"]
        for atom in atoms:
            self.assertEqual(atom["policy"], {"roguelike": {"allow_abandon": False}})
        self.assertFalse(self.calls("profile.save"))

    def test_special_tasks_show_behavior_without_extra_policy(self):
        p = self.start(width=360)
        self.click("临时运行")
        for name in ("保全派驻", "卫戍协议刷分"):
            p.get_by_label("添加 " + name, exact=True).click()
            self.click(name + " · 本次设置")
        drawer = p.locator(".drawer")
        expect(drawer).to_contain_text("自动选择地图与作业")
        expect(drawer).to_contain_text("手动停止或等下一班接管")
        expect(drawer.locator(".policy-editor")).to_have_count(0)
        self.click("提交执行")
        self.assertEqual(
            self.calls("schedule.run")[-1]["node"],
            {"kind": "atom", "account": "alpha", "tasks": ["sss", "stronghold_protocol"]},
        )

    def test_named_schedule_shows_inherited_permissions_without_copying_policy(self):
        data = fixture()
        data["profiles"][0]["configuration"].update(
            roguelike={"theme": "Mizuki", "allow_abandon": True},
            fight={"direct": {"stage": "AP-5", "times": 2}},
        )
        data["schedules"][0]["tasks"] = ["fight", "roguelike"]
        p = self.start("planning", data)
        self.click("运行一次", 2)
        footer = p.locator(".drawer .dispatch-summary")
        expect(footer).to_contain_text("alpha 指定作战 AP-5 × 2")
        expect(footer).to_contain_text("alpha · Mizuki · 允许放弃已有探索")
        expect(p.locator(".drawer .policy-editor")).to_have_count(0)
        self.click("提交执行")
        sent = self.calls("schedule.run")[-1]
        self.assertEqual(sent["schedule_id"], "R")
        self.assertNotIn("node", sent)
        self.assertNotIn("policy", sent)

    def test_dispatch_removing_a_task_drops_its_overrides(self):
        p = self.start()
        self.click("临时运行")
        p.get_by_label("添加 作战", exact=True).click()
        self.click("作战 · 本次设置")
        p.get_by_label("指定关卡（留空继承）").fill("AP-5")
        p.get_by_label("移除 作战", exact=True).click()
        p.get_by_label("添加 作战", exact=True).click()
        self.click("提交执行")
        self.assertNotIn("policy", self.calls("schedule.run")[-1]["node"])

    def test_device_mode_and_manager_settings(self):
        p = self.start("settings/system")
        mode = p.get_by_label("mumu-0 的运行模式")
        expect(mode).to_have_value("resident")
        mode.select_option("on_demand")
        manager = p.get_by_label("启动模拟器后退出 MuMu 多开管理器")
        expect(manager).not_to_be_checked()
        manager.check()
        expect(p.locator('[data-section="devices"]')).to_contain_text("包括你手动打开的实例")
        self.click("保存系统配置")
        patch = self.calls("settings.save")[-1]["settings"]
        self.assertEqual(
            patch["devices"],
            [
                {"name": "mumu-0", "type": "mumu", "mode": "on_demand"},
                {"name": "mumu-1", "type": "mumu"},
            ],
        )
        self.assertTrue(patch["close_manager"])
        expect(mode).to_have_value("on_demand")

    def test_wizard_on_demand_and_automatic_shift(self):
        p = self.start(data=fixture(empty=True))
        self.click("配置向导")
        p.get_by_label("运行模式", exact=True).select_option("on_demand")
        self.click("使用此设备")
        self.assertEqual(
            self.calls("settings.save")[-1]["settings"]["devices"][0]["mode"], "on_demand"
        )
        p = self.start()
        self.click("配置向导")
        self.click("使用此设备")
        self.click("使用此账号")
        self.click("继续添加日程")
        p.get_by_label("移除 日常领奖", exact=True).click()
        p.get_by_label("添加 基建换班", exact=True).click()
        expect(p.locator(".wizard")).to_contain_text("MaaCore 自动换班")
        self.click("核对设置")
        self.click("仅保存")
        new = self.calls("planning.save")[-1]["schedules"][-1]
        self.assertEqual(new["tasks"], ["infrast"])
        self.assertNotIn("policy", new)

    def test_stop_one_pending_and_one_retry_then_stop_audit(self):
        p = self.start(
            extra="""
            const leaf=(id,status)=>({kind:'atom',account:'alpha',tasks:['rewards'],occurrence_id:id,status});
            mock['runs.list']=(_,h)=>Object.assign(h['runs.list'],{
              runs:[{run_id:'r',status:'active',trigger:'scheduled',root:{kind:'seq',items:[
                leaf('retry','retry_waiting'),leaf('later','pending'),leaf('done','succeeded')
              ]}}],
              pending_audits:[{profile:'alpha',fixed_rooms:2}]
            });
        """
        )
        expect(p.get_by_text("暂停周期", exact=True)).to_have_count(0)
        expect(p.get_by_text("取消本次", exact=True)).to_have_count(2)
        expect(p.get_by_text("立即重试", exact=True)).to_be_visible()
        expect(p.get_by_text("取消整批", exact=True)).to_be_visible()
        self.click("取消本次", 1)
        self.click("取消本次")
        self.assertEqual(
            self.calls("daily.stop"),
            [
                {"profile": "alpha", "occurrence_id": "later"},
                {"profile": "alpha", "occurrence_id": "retry"},
            ],
        )
        self.click("停止复核")
        self.click("确认停止")
        self.assertEqual(self.calls("audit.stop"), [{"profile": "alpha"}])
        self.assertFalse(self.calls("runs.cancel") or self.calls("daily.retry_now"))

    def test_invalid_input(self):
        p = self.start("accounts")
        self.click("策略覆盖")
        self.click("库存保持")
        entry = p.locator('[data-path="inventory.lmd"] input')
        for raw in ["3", "-1"]:
            entry.fill(raw)
            entry.press("Tab")
        if p.get_by_text("保存账号", exact=True).is_enabled():
            self.click("保存账号")
        self.assertFalse(self.calls("profile.save"))

    def test_wizard(self):
        p = self.start(data=fixture(empty=True))
        self.click("配置向导")
        self.click("使用此设备")
        p.get_by_label("新账号名", exact=True).fill("pioneer")
        self.click("认证并选择角色")
        p.locator("#skland-login input[type=tel]").fill("13000000000")
        p.locator("#skland-login input[type=password]").fill("test-only")
        self.click("开始认证")
        expect(p.locator(".modal")).to_contain_text("云杉")
        self.assertFalse(self.calls("profile.save"))
        self.click("确认绑定")
        self.click("保存账号并继续")
        self.click("继续添加日程")
        self.click("核对设置")
        self.assertNotIn("null", p.locator(".wizard").inner_text())
        self.click("仅保存")
        expect(p.locator(".drawer")).to_contain_text("日程已保存")
        self.assertEqual(
            self.calls("settings.save"),
            [
                {
                    "expected_revision": "r1",
                    "settings": {
                        "devices": [{"name": "mumu-0", "type": "mumu", "instance": "mumu-0"}]
                    },
                }
            ],
        )
        account = self.calls("profile.save")[-1]
        self.assertEqual(account["expected_revision"], "r2")
        self.assertEqual(account["profile"]["character_uid"], "1234")
        self.assertEqual(account["stagedAuthToken"], "fixture")
        plan = self.calls("planning.save")[-1]
        self.assertEqual(plan["expected_revision"], "r3")
        job = plan["schedules"][-1]
        self.assertEqual(job["tasks"], ["rewards"])
        self.assertEqual(job["account"], "pioneer")
        self.assertFalse(job["enabled"])
        for method in ["schedule.run", "arkgacha.upload.set", "startup.set"]:
            self.assertFalse(self.calls(method))

    def test_reservation_cancel(self):
        p = self.start(
            extra="""mock['runs.list']=(_,h)=>h['runs.list'].runs=[{
          label:'巡回',run_id:'mr',scheduled_at:Date.parse('2035-01-01T16:05Z')/1000,
          trigger:'manual',status:'active',root:{kind:'atom',account:'bravo',status:'queued',tasks:['rewards']}
        }]"""
        )
        expect(p.locator(".content")).to_contain_text("00:05")
        self.click("取消预约")
        self.click("确认取消")
        self.assertEqual(self.calls("runs.cancel"), [{"run_id": "mr"}])

    def test_layers_and_times(self):
        p = self.start("planning")
        self.click("编辑")
        self.click("添加时间")
        entries = p.locator(".clock-entry input")
        entries.last.fill("08:00")
        self.click("应用到草稿")
        expect(entries).to_have_count(2)
        self.assertTrue(entries.last.evaluate("x=>!x.validity.valid"))
        entries.last.fill("23:59")
        p.keyboard.press("Escape")
        expect(p.locator(".modal")).to_be_visible()
        p.keyboard.press("Escape")
        expect(p.locator(".drawer")).to_be_visible()
        expect(p.locator(".modal")).not_to_be_visible()
        self.click("应用到草稿")
        self.click("保存全部日程")
        self.assertEqual(
            self.calls("planning.save")[-1]["schedules"][0]["times"], ["08:00", "23:59"]
        )

    def test_mobile_and_quick_modes(self):
        p = self.start(width=360)
        self.click("额外运行一次")
        self.assertFalse(self.calls("schedule.run"))
        self.click("指定时间")
        when = p.locator(".drawer input[type=datetime-local]")
        expect(when).to_be_in_viewport(ratio=1)
        when.fill("2020-03-17T21:22")
        self.click("确认预约")
        self.assertFalse(self.calls("schedule.run"))
        self.click("一次性衔接")
        p.locator(".drawer select").first.select_option("B")
        self.click("登记衔接")
        request = self.calls("schedule.run")[-1]
        self.assertEqual(request["schedule_id"], "A")
        self.assertEqual(request["after_schedule_id"], "B")
        self.assertNotIn("scheduled_at", request)
        self.click("临时运行", 1)
        self.click("指定时间")
        expect(when).to_be_in_viewport(ratio=1)
        self.assertTrue(
            p.evaluate(
                "document.documentElement.scrollWidth<=innerWidth && ![...document.querySelectorAll('.drawer,.overlay-body,.dispatch-form,.sidebar')].some(n=>n.scrollWidth>n.clientWidth+1)"
            )
        )

    def test_wizard_existing(self):
        data = fixture()
        data["profiles"][1]["configuration"]["roguelike"] = {"allow_abandon": True}
        p = self.start(data=data)
        self.click("配置向导")
        self.click("稍后配置")
        expect(p.locator(".drawer")).not_to_be_visible()
        self.click("配置向导")
        p.locator(".wizard select").select_option("mumu-1")
        self.click("使用此设备")
        self.click("使用此账号")
        self.click("继续添加日程")
        p.get_by_label("添加 集成战略投资", exact=True).click()
        expect(p.get_by_label("允许日程和复核打断", exact=True)).to_be_checked()
        self.click("核对设置")
        expect(p.locator(".wizard")).to_contain_text("bravo · Phantom · 允许放弃已有探索")
        self.click("启用定时")
        expect(p.locator(".drawer")).to_contain_text("日程已保存")
        schedules = self.calls("planning.save")[-1]["schedules"]
        self.assertEqual(schedules[:-1], fixture()["schedules"])
        self.assertEqual(schedules[-1]["account"], "bravo")
        self.assertNotIn("policy", schedules[-1])
        self.assertTrue(schedules[-1]["enabled"])
        self.assertFalse(self.calls("schedule.run"))
        self.assertFalse(self.calls("profile.save"))

    def test_duplicate_doctors_and_trial(self):
        p = self.start(
            data=fixture(empty=True),
            extra="""mock['account.authenticate']=(params,h)=>{
          let r=h['account.authenticate']
          r.characters.push({uid:'1277',nick_name:'云杉'})
          if(params.selected_uid){r.selected_uid=params.selected_uid}
          else {delete r.selected_uid;delete r.staged_auth_token;r.pending_selection=true}
        }""",
        )
        self.click("配置向导")
        self.click("使用此设备")
        p.get_by_label("新账号名", exact=True).fill("main")
        self.click("认证并选择角色")
        p.locator("#skland-login input[type=tel]").fill("13000000000")
        p.locator("#skland-login input[type=password]").fill("test-only")
        self.click("开始认证")
        expect(p.locator(".modal")).to_contain_text("1234")
        expect(p.locator(".modal")).to_contain_text("1277")
        expect(p.get_by_text("确认绑定", exact=True)).to_be_disabled()
        p.locator(".modal input[value='1277']").check()
        self.click("确认绑定")
        self.click("保存账号并继续")
        self.click("继续添加日程")
        self.click("核对设置")
        self.click("保存并试跑一次")
        expect(p.locator(".drawer")).to_contain_text("已提交一次试跑")
        self.assertEqual(self.calls("profile.save")[-1]["profile"]["character_uid"], "1277")
        self.assertEqual(len(self.calls("planning.save")), 1)
        self.assertEqual(self.calls("schedule.run")[-1]["expected_revision"], "r4")
        self.assertFalse(self.calls("planning.save")[-1]["schedules"][-1]["enabled"])

    def test_clone_and_missing_device(self):
        data = fixture()
        native = {"medicine": 3, "stone": 1, "medicine_expire_days": 0}
        data["profiles"][0]["configuration"]["core"] = {"Fight": native}
        data["profiles"][0]["configuration"]["uploads"] = {"arkgacha": True, "endgacha": True}
        p = self.start("accounts", data)
        self.click("克隆账号")
        expect(p.locator(".content")).to_contain_text("core.Fight.stone = 1")
        expect(p.locator(".content")).to_contain_text("共用设备")
        self.click("保存账号")
        self.click("仍然保存")
        profile = self.calls("profile.save")[-1]
        self.assertEqual(profile["profile"]["core"]["Fight"], native)
        self.assertNotIn("character_uid", profile["profile"])
        self.assertNotIn("uploads", profile["profile"])
        self.assertIsNone(profile["savedAuthPath"])
        p = self.start("accounts", fixture(empty=True))
        self.click("前往设备配置")
        expect(p.locator(".content")).to_contain_text("扫描本机 MuMu 实例")
        self.assertFalse(self.calls("profile.save"))

    def test_typed_policy_and_save_lock(self):
        p = self.start("accounts")
        self.click("策略覆盖")
        self.click("作战与理智")
        expect(p.locator('[data-path="fight.annihilation"]')).to_have_count(0)
        expect(p.locator('[data-path="core.Fight.medicine_expire_days"]')).to_have_count(0)
        priority = p.locator('[data-path="fight.priority"]')
        priority.get_by_label("下移 芯片").click()
        self.click("专项与核心参数")
        p.get_by_label("集成战略主题", exact=True).fill("Mizuki")
        p.get_by_label("存满后停止投资", exact=True).select_option("false")
        for field in (
            "core.StrongholdProtocol.mode",
            "sss.file",
            "sss.tool_men",
            "core.Award.mail",
            "roguelike.allow_abandon",
            "fight.direct",
        ):
            expect(p.locator(f'[data-path="{field}"]')).to_have_count(0)
        self.click("公招、信用与奖励")
        priority_list = p.locator('[data-path="recruit.priority"]')
        expect(priority_list.locator(".order-item")).to_have_count(1)
        expect(priority_list).to_contain_text("本槽可招的 1 星都已满潜，跳过 1 星")
        priority_list.get_by_label("移除 5 星").click()
        p.evaluate("""()=>{mock['profile.save']=async()=>await new Promise(r=>window.done=r)}""")
        self.click("保存账号")
        p.wait_for_function("!!window.done")
        self.assertTrue(priority.evaluate("e=>!!e.closest('[inert]')"))
        request = self.calls("profile.save")[-1]["profile"]
        self.assertEqual(request["fight"]["priority"][:2], ["purchase_certificates", "chips"])
        self.assertEqual(request["roguelike"], {"theme": "Mizuki"})
        self.assertEqual(request["core"]["Roguelike"], {"stop_when_investment_full": False})
        self.assertEqual(request["recruit"]["priority"], [])
        self.assertNotIn("Recruit", request["core"])
        self.assertNotIn("Fight", request["core"])
        p.evaluate("done()")

    def test_simplified_policy_keeps_handwritten_settings(self):
        data = fixture()
        cfg = data["settings"]["configuration"]
        cfg["fight"]["annihilation"] = False
        cfg["infrast"]["facility_order"] = ["Power", "Trade"]
        core = cfg["core"]
        core["Fight"].update(series=3, medicine_expire_days=0)
        core["StartUp"]["start_game_enabled"] = False
        core["Infrast"]["continue_training"] = False
        core["Recruit"].update(times=2, refresh=False, level3_recruitment_permit_reserve=70)
        p = self.start("settings", data)
        for field in [
            "fight.material_stages",
            "core.StartUp.start_game_enabled",
            "core.Infrast.continue_training",
            "infrast.facility_order",
            "core.Fight.series",
            "core.Recruit.times",
            "core.Recruit.refresh",
            "core.Recruit.select",
            "core.Recruit.confirm",
            "core.Recruit.preserve_tags",
            "core.Recruit.level3_recruitment_permit_reserve",
        ]:
            expect(p.locator(f'[data-path="{field}"]')).to_have_count(0)
        for field in ["inventory.materials", "sidestory.shop_blacklist", "core.Mall.blacklist"]:
            expect(p.locator(f'[data-path="{field}"]')).to_have_count(1)
        expect(p.locator('[data-path^="core.Award."]')).to_have_count(1)
        expect(p.locator('[data-path="core.Mall.force_shopping_if_credit_full"]')).to_contain_text(
            "黑名单"
        )
        expect(p.locator('[data-path="inventory.materials"]')).to_contain_text("无限补库")
        expect(p.locator('[data-path="fight.priority"]')).not_to_contain_text("materials")
        self.click("作战与理智")
        p.locator('[data-path="fight.priority"]').get_by_label("下移 芯片").click()
        self.click("基建与加工")
        p.locator('[data-path="infrast.inventory.lmd_min"] input').fill("200000")
        self.click("公招、信用与奖励")
        p.locator('[data-path="core.Award.recruit"] select').select_option("false")
        self.click("保存全局策略")
        saved = self.calls("settings.save")[-1]["settings"]
        self.assertFalse(saved["fight"]["annihilation"])
        self.assertEqual(saved["infrast"]["facility_order"], ["Power", "Trade"])
        self.assertEqual(saved["core"], {**core, "Award": {**core["Award"], "recruit": False}})

    def test_recruit_priority_override_and_reset(self):
        data = fixture()
        data["profiles"][0]["configuration"]["recruit"] = {"priority": [6, 5]}
        p = self.start(data=data)
        self.click("临时运行")
        p.get_by_label("添加 公开招募", exact=True).click()
        self.click("公开招募 · 本次设置")
        self.click("公招、信用与奖励")
        box = p.locator('[data-path="recruit.priority"]')
        expect(box).to_contain_text("继承账号 · 6 星 → 5 星")
        box.get_by_label("移除 5 星").click()
        box.get_by_text("还原继承", exact=True).click()
        expect(box.locator(".order-item")).to_have_count(2)
        box.get_by_label("添加 1 星").click()
        box.get_by_label("上移 1 星").click()
        expect(box).to_contain_text("6 星 → 1 星 → 5 星")
        self.click("提交执行")
        policy = self.calls("schedule.run")[-1]["node"]["policy"]
        self.assertFalse(self.calls("planning.save"))
        self.assertEqual(policy, {"recruit": {"priority": [6, 1, 5]}})

    def test_recruit_target_consent_is_separate_and_inherited(self):
        p = self.start("accounts")
        self.click("策略覆盖")
        self.click("公招、信用与奖励")
        parent = p.get_by_label("优先满潜因陀罗和火神", exact=True)
        consent = p.get_by_label("允许放弃可能的 NEW", exact=True)
        expect(parent.locator("option:checked")).to_contain_text("启用")
        parent.select_option("false")
        expect(consent).to_be_hidden()
        parent.select_option("true")
        expect(consent).to_be_visible()
        expect(consent.locator("option:checked")).to_contain_text("关闭")
        expect(p.locator('[data-path="recruit.indra_vulcan.allow_skip_new"]')).to_contain_text(
            "1/56"
        )
        consent.select_option("true")
        self.click("保存账号")
        saved = self.calls("profile.save")[-1]["profile"]
        self.assertEqual(
            saved["recruit"], {"indra_vulcan": {"enabled": True, "allow_skip_new": True}}
        )
        self.assertNotIn("core", saved)

        data = fixture()
        data["profiles"][0]["configuration"]["recruit"] = saved["recruit"]
        p = self.start(data=data)
        self.click("临时运行")
        p.get_by_label("添加 公开招募", exact=True).click()
        self.click("公开招募 · 本次设置")
        self.click("公招、信用与奖励")
        consent = p.get_by_label("允许放弃可能的 NEW", exact=True)
        expect(consent.locator("option:checked")).to_contain_text("继承账号 · 启用")
        consent.select_option("false")
        self.click("提交执行")
        policy = self.calls("schedule.run")[-1]["node"]["policy"]
        self.assertFalse(self.calls("planning.save"))
        self.assertEqual(policy, {"recruit": {"indra_vulcan": {"allow_skip_new": False}}})

    def test_recruit_global_restore_only_changes_priority(self):
        data = fixture()
        cfg = data["settings"]["configuration"]["recruit"]
        cfg.update(priority=[1, 6], indra_vulcan={"enabled": True, "allow_skip_new": True})
        p = self.start("settings", data)
        self.click("公招、信用与奖励")
        box = p.locator('[data-path="recruit.priority"]')
        expect(box).to_contain_text("1 星 → 6 星")
        box.get_by_text("恢复安装模板", exact=True).click()
        expect(box.locator(".order-item")).to_have_count(1)
        expect(box.locator(".order-item")).to_contain_text("5 星")
        self.click("保存全局策略")
        saved = self.calls("settings.save")[-1]["settings"]
        self.assertEqual(saved, {"recruit": {**cfg, "priority": [5]}})

    def test_recruit_default_ignores_native_permissions_and_keeps_reserved_tags(self):
        data = fixture()
        del data["settings"]["configuration"]["recruit"]
        native = {
            "select": [4, 6],
            "confirm": [3, 4, 6],
            "preserve_tags": ["支援机械", "高级资深干员"],
            "recruitment_time": {"5": 530},
        }
        data["profiles"][0]["configuration"]["core"] = {"Recruit": native}
        p = self.start("accounts", data, width=360)
        self.click("策略覆盖")
        box = p.locator('[data-path="recruit.priority"]')
        if not box.is_visible():
            self.click("公招、信用与奖励")
        expect(box.locator(".order-item")).to_contain_text("5 星")
        expect(p.locator('[data-path="core.Recruit.times"]')).to_have_count(0)
        expect(box).to_contain_text("推送选词和候选")
        expect(box).to_contain_text("支援机械")
        box.get_by_label("添加 1 星").click()
        self.assertTrue(box.evaluate("e=>e.scrollWidth<=e.clientWidth+1"))
        self.click("保存账号")
        saved = self.calls("profile.save")[-1]["profile"]
        self.assertEqual(saved["core"]["Recruit"], native)
        self.assertEqual(saved["recruit"]["priority"], [5, 1])

    def test_wizard_account_policy(self):
        p = self.start()
        self.click("配置向导")
        self.click("使用此设备")
        self.click("使用此账号")
        self.click("公招、信用与奖励")
        box = p.locator('[data-path="recruit.priority"]')
        expect(box.locator(".order-item")).to_have_count(1)
        expect(box.locator(".order-item")).to_contain_text("5 星")
        expect(box).to_contain_text("保留整槽")
        expect(box.get_by_label("添加 1 星")).to_be_visible()
        expect(box.get_by_label("添加 6 星")).to_be_visible()
        self.click("库存保持")
        p.locator('.wizard [data-path="inventory.purchase_certificates"] input').fill("600")
        self.click("保存账号策略并继续")
        self.click("核对设置")
        self.click("仅保存")
        expect(p.locator(".drawer")).to_contain_text("日程已保存")
        self.assertFalse(self.calls("settings.save"))
        request = self.calls("profile.save")[-1]
        self.assertEqual(request["originalName"], "alpha")
        self.assertEqual(request["profile"]["character_uid"], "1000")
        self.assertEqual(request["profile"]["inventory"], {"purchase_certificates": 600})
        self.assertNotIn("core", request["profile"])
        self.assertEqual(self.calls("planning.save")[-1]["expected_revision"], "r2")

    def test_wizard_global_policy(self):
        p = self.start()
        self.click("配置向导")
        self.click("使用此设备")
        self.click("使用此账号")
        self.click("全局默认")
        self.click("库存保持")
        field = p.locator('.wizard [data-path="inventory.lmd"] input')
        field.fill("250000")
        self.click("保存全局策略并继续")
        expect(p.locator(".modal")).to_contain_text("bravo")
        self.assertFalse(self.calls("settings.save"))
        self.click("确认保存全局策略")
        self.click("核对设置")
        self.click("仅保存")
        expect(p.locator(".drawer")).to_contain_text("日程已保存")
        self.assertFalse(self.calls("profile.save"))
        patch = self.calls("settings.save")[-1]["settings"]
        original = fixture()["settings"]["configuration"]["inventory"]
        self.assertEqual(patch, {"inventory": {**original, "lmd": 250000}})
        self.assertEqual(self.calls("planning.save")[-1]["expected_revision"], "r2")

    def test_postpone(self):
        p = self.start()
        self.click("推迟")
        target = p.locator(".modal input[type=datetime-local]")
        stamp = p.evaluate(
            """()=>{const day=PlannerSchema.shanghaiDateTime(Date.now()/1000+86400);return day.slice(0,10)+'T00:02'}"""
        )
        target.fill(stamp)
        self.click("确认推迟")
        request = self.calls("daily.postpone")[-1]
        self.assertEqual(
            request["until_at"], p.evaluate("raw=>Date.parse(raw+':00+08:00')/1000", stamp)
        )
        self.assertEqual(request["schedule_id"], "A")
        self.assertNotIn("scheduled_at", request)
        self.assertFalse(self.calls("schedule.run"))

    def test_materials_fill_down_columns(self):
        data = fixture()
        materials = {"T1": 50, "T2": 100, "固源岩": "+inf", "装置": "+inf", "T3": 100}
        data["settings"]["configuration"]["inventory"]["materials"] = materials
        p = self.start("settings", data=data, width=1200)
        field = p.locator('[data-path="inventory.materials"]')
        keys = field.locator(".kv-key")

        def columns():
            positions = keys.evaluate_all(
                "els => els.map(e => [e.offsetLeft, e.offsetTop, e.value])"
            )
            groups = {}
            for left, _, name in sorted(positions):
                groups.setdefault(left, []).append(name)
            return list(groups.values())

        expect(keys).to_have_count(5)
        self.assertEqual(columns(), [["T1", "T2", "固源岩"], ["装置", "T3"]])
        field.locator(".kv-del button").nth(2).press("Tab")
        expect(keys.nth(3)).to_be_focused()
        p.set_viewport_size({"width": 360, "height": 800})
        self.assertEqual(columns(), [list(materials)])
        field.get_by_role("button", name="JSON", exact=True).click()
        self.assertEqual(json.loads(field.locator("textarea").input_value()), materials)

    def test_logs_and_settings_navigation(self):
        p = self.start(
            extra="""mock['alert.list']=(_,h)=>h['alert.list']=Array.from({length:5},
                     (_,i)=>({active:true,message:'测试告警'+i}));"""
        )
        nav = p.locator(".nav")
        expect(nav.locator(".nav-badge.alert")).to_have_text("5")
        self.click("查看全部 5 条告警")
        expect(nav.locator(".active")).to_contain_text("日志")
        expect(p.locator(".active-alerts")).to_contain_text("测试告警4")
        query = p.get_by_label("筛选已加载的日志")
        query.fill("后台")
        self.assertEqual(len(self.calls("logs.list")), 1)
        self.assertFalse(self.calls("integrations.get"))
        self.click("设置")
        expect(p.locator(".page-title")).to_have_text("设置")
        expect(query).to_have_count(0)
        expect(p.locator(".policy-editor")).to_be_visible()
        expect(p.get_by_text("扫描本机 MuMu 实例")).to_have_count(0)
        self.assertFalse(self.calls("startup.get"))
        self.click("系统配置")
        expect(p.get_by_label("新增 SendKey")).to_be_visible()
        expect(p.locator(".policy-editor")).to_have_count(0)
        for title in ["登录自启动", "数据保留与自动清理", "MAA Full Auto 更新", "设备配置"]:
            expect(p.get_by_role("heading", name=title)).to_be_visible()
        self.assertEqual(len(self.calls("integrations.get")), 1)
        self.click("日志")
        expect(query).to_have_value("后台")
        p.go_back()
        expect(p.get_by_label("新增 SendKey")).to_be_visible()

    def test_settings_drafts_are_independent(self):
        p = self.start("settings")
        lmd = p.locator('[data-path="inventory.lmd"] input')
        lmd.fill("250000")
        self.click("系统配置")
        timeout = p.get_by_label("整轮执行超时（秒）")
        timeout.fill("900")
        self.click("全局策略")
        expect(lmd).to_have_value("250000")
        self.click("保存全局策略")
        original = fixture()["settings"]["configuration"]["inventory"]
        self.assertEqual(
            self.calls("settings.save"),
            [{"expected_revision": "r1", "settings": {"inventory": {**original, "lmd": 250000}}}],
        )
        self.click("系统配置")
        expect(timeout).to_have_value("900")
        self.click("保存系统配置")
        self.assertEqual(
            self.calls("settings.save")[-1],
            {"expected_revision": "r2", "settings": {"execution_timeout": 900}},
        )
        self.assertFalse(self.calls("integrations.save"))

    def test_direct_device_navigation(self):
        p = self.start(data=fixture(empty=True), width=360)
        self.click("手动配置设备")
        expect(p.get_by_text("扫描本机 MuMu 实例", exact=True)).to_be_visible()
        expect(p.locator(".nav .active")).to_contain_text("设置")
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertTrue(p.locator(".nav").evaluate("el=>el.scrollWidth <= el.clientWidth"))
        self.click("账号配置")
        self.click("前往设备配置")
        expect(p.get_by_text("扫描本机 MuMu 实例", exact=True)).to_be_visible()

    def test_settings_preserve_invalid_edits(self):
        data = fixture()
        data["settings"]["configuration"]["execution_timeout"] = 600
        p = self.start("settings/system", data=data)
        timeout = p.get_by_label("整轮执行超时（秒）", exact=True)
        timeout.fill("-1")
        self.click("同步")
        self.click("全局策略")
        self.click("账号配置")
        expect(timeout).to_have_value("-1")
        self.click("保存系统配置")
        self.assertFalse(self.calls("settings.save"))
        timeout.fill("0")
        self.click("保存系统配置")
        expect(p.locator(".dirty-bar")).not_to_be_visible()
        self.assertEqual(self.calls("settings.save")[-1]["settings"], {"execution_timeout": 0})

    def test_late_reads_do_not_reset_settings(self):
        p = self.start(
            extra="""
            mock['logs.list']=()=>new Promise(resolve=>window.finishLogs=resolve);
            mock['integrations.get']=()=>new Promise(resolve=>window.finishExtras=resolve);
            """
        )
        self.click("日志")
        p.wait_for_function("!!window.finishLogs")
        self.click("设置")
        self.click("系统配置")
        p.wait_for_function("!!window.finishExtras")
        timeout = p.get_by_label("整轮执行超时（秒）")
        timeout.fill("-2")
        p.evaluate("()=>{finishLogs();finishExtras()}")
        expect(p.get_by_label("新增 SendKey")).to_be_visible()
        expect(timeout).to_have_value("-2")
        expect(timeout).to_be_focused()
        self.assertFalse(self.calls("settings.save"))

    def test_external_settings_conflict_keeps_draft(self):
        p = self.start("settings")
        lmd = p.locator('[data-path="inventory.lmd"] input')
        lmd.fill("333333")
        p.evaluate("summary.revision='outside'")
        self.click("同步")
        self.click("保存全局策略")
        expect(p.locator(".modal")).to_contain_text("保存冲突，草稿已保留")
        self.click("返回编辑")
        self.assertEqual(self.calls("settings.save")[-1]["expected_revision"], "r1")
        expect(lmd).to_have_value("333333")
        expect(p.locator(".dirty-bar")).to_be_visible()
        self.click("放弃改动")
        expect(lmd).not_to_have_value("333333")

    def test_settings_index_and_notification_draft(self):
        p = self.start("settings/system", width=320)
        jump = p.get_by_label("快速定位系统配置")
        send_key = p.get_by_label("新增 SendKey")
        jump.select_option("notifications")
        expect(send_key).to_be_in_viewport()
        send_key.fill("fixture")
        self.click("全局策略")
        expect(p.locator(".settings-head .has-draft")).to_have_text("系统配置")
        self.click("系统配置")
        expect(send_key).to_have_value("fixture")
        jump.select_option("retention")
        expect(p.get_by_role("heading", name="数据保留与自动清理")).to_be_in_viewport()
        p.get_by_label("运行日志与事件保留天数（log_days）").fill("14")
        p.get_by_label("自动检查正式版更新（app_update.enabled）").uncheck()
        self.click("保存系统配置")
        self.assertEqual(
            self.calls("settings.save")[-1]["settings"],
            {
                "retention": {
                    "enabled": True,
                    "log_days": 14,
                    "success_days": 3,
                    "diagnostics_days": 7,
                },
                "app_update": {"enabled": False},
            },
        )
        expect(send_key).to_have_value("fixture")
        self.assertFalse(self.calls("integrations.save"))

    def test_legacy_logs_link_and_stream(self):
        p = self.start(
            "system",
            extra="""mock['logs.list']=({after},h)=>{
                const sequence=after ? 2 : 1;
                h['logs.list']={nextAfter:sequence,entries:[{sequence,level:'info',
                  channel:'daemon',message:'测试消息'+sequence}]};
            }""",
        )
        expect(p.locator(".log-stream-host")).to_contain_text("测试消息1")
        self.assertEqual(p.evaluate("location.hash"), "#logs")
        p.evaluate("stream.logs()")
        expect(p.locator(".log-stream-host")).to_contain_text("测试消息2")
        self.assertEqual(self.calls("logs.list")[-1]["after"], 1)

    def test_wizard_scope_cancellation(self):
        p = self.start(width=360)
        self.click("配置向导")
        self.click("使用此设备")
        self.click("使用此账号")
        self.click("库存保持")
        field = p.locator('.wizard [data-path="inventory.lmd"] input')
        field.fill("123456")
        self.click("全局默认")
        self.click("取消")
        expect(field).to_have_value("123456")
        self.click("全局默认")
        self.click("放弃修改")
        self.click("继续添加日程")
        self.click("核对设置")
        self.click("仅保存")
        expect(p.locator(".drawer")).to_contain_text("日程已保存")
        self.assertFalse(self.calls("settings.save"))
        self.assertFalse(self.calls("profile.save"))

    def test_retry_and_due_status(self):
        p = self.start(
            extra="""mock['runs.list']=(_,h)=>h['runs.list'].runs=[{
          label:'等待实例',run_id:'q',trigger:'manual',status:'active',
          root:{kind:'atom',account:'alpha',status:'pending',tasks:['rewards']}}]"""
        )
        expect(p.locator(".tree-node-card").first).to_contain_text("排队中")
        p.evaluate("()=>{mock['runs.list']=()=>{throw Error('断开')}}")
        self.click("同步")
        expect(p.locator(".content")).to_contain_text("保留上次结果")
        expect(p.locator(".content")).to_contain_text("等待实例")
        p.evaluate("delete mock['runs.list']")
        self.click("重新读取")
        expect(p.locator(".content")).not_to_contain_text("保留上次结果")
        expect(p.locator(".content")).to_contain_text("当前空闲")

    def test_schedule_collapse_preserves_selected_child(self):
        data = fixture()
        first, second = data["schedules"][:2]
        second["tasks"] = ["credit", "rewards"]
        data["schedules"].append(
            {
                "kind": "seq",
                "id": "round",
                "enabled": True,
                "items": [
                    {
                        k: v
                        for k, v in atom.items()
                        if k not in ["id", "enabled", "times", "interruptible"]
                    }
                    for atom in [first, second]
                ],
            }
        )
        p = self.start("planning", data)
        self.click("编辑", 3)
        p.locator(".drawer select").first.select_option("atom")
        p.locator(".modal").get_by_text("取消", exact=True).click()
        expect(p.locator(".drawer select").first).to_have_value("seq")
        p.locator(".drawer select").first.select_option("atom")
        p.get_by_label("要保留的任务").select_option("1")
        self.click("保留所选任务")
        self.click("应用到草稿")
        self.click("保存全部日程")
        result = self.calls("planning.save")[-1]["schedules"][-1]
        self.assertEqual(result["account"], "bravo")
        self.assertEqual(result["tasks"], second["tasks"])
        self.assertNotIn("policy", result)

    def test_wizard_visible_new_account_on_shared_device(self):
        p = self.start()
        self.click("配置向导")
        self.click("使用此设备")
        p.get_by_role("button", name="新建账号", exact=True).click()
        expect(p.get_by_label("新账号名", exact=True)).to_be_visible()
        expect(p.locator(".wizard")).to_contain_text("alpha")
        self.assertFalse(self.calls("profile.save"))

    def test_daily_account_receipts(self):
        p = self.start(
            width=360,
            extra="""
            window.day='2026-12-27';
            window.checkins = [
              {profile:'bravo',status:'failed',checked_at:1798358400},
              {profile:'alpha',status:'already_checked_in',checked_at:1798358400}
            ];
            window.uploads = [
              {profile:'alpha',status:'failed',uploaded_at:1798358400},
              {profile:'bravo',status:'uploaded',uploaded_at:1798358400}
            ];
            for (const [method,rows] of [['skland.checkin.status', checkins], ['arkgacha.upload.status', uploads]]) {
              mock[method]=(_,h)=>Object.assign(h[method],{day,accounts:rows.map(r=>({day,...r}))});
            }""",
        )
        first, second = [
            p.locator(".card").filter(has=p.get_by_role("heading", name=name, exact=True))
            for name in ["alpha", "bravo"]
        ]
        signed = "今日森空岛已签到"
        uploaded = "今日抽卡记录已上传"
        expect(first.get_by_role("img", name=signed)).to_be_visible()
        expect(first.get_by_role("img", name=uploaded)).to_have_count(0)
        expect(second.get_by_role("img", name=uploaded)).to_be_visible()
        expect(second.get_by_role("img", name=signed)).to_have_count(0)
        p.evaluate("""()=>{
          checkins[0].status='checked_in';
          uploads[0].status='uploaded';
        }""")
        self.click("同步")
        expect(first.locator(".badge.ok svg")).to_have_count(2)
        expect(second.locator(".badge.ok svg")).to_have_count(2)
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        p.evaluate("""()=>{
          checkins[0].day=uploads[0].day=window.day;
          window.day='2026-12-28';
          checkins[1].status='pending';
          uploads[1].status='no_auth';
        }""")
        self.click("同步")
        for label in (signed, uploaded):
            expect(p.get_by_role("img", name=label)).to_have_count(0)
        self.assertFalse(self.calls("skland.checkin.run"))
        self.assertFalse(self.calls("arkgacha.upload.run"))

    def test_partial_failure(self):
        p = self.start()
        p.wait_for_function("calls.some(x=>x.method==='daily.status')")
        p.evaluate("""()=>{for (const m of ['alert.list','runs.list','daily.next']) {
           mock[m]=()=>{throw Error('接收超时')}
        }}""")
        self.click("同步")
        expect(p.locator(".content")).to_contain_text("读取失败")
        self.assertNotIn("当前空闲", p.locator(".content").inner_text())
        self.assertNotIn("无告警", p.locator(".content").inner_text())

    def test_upload_permissions_per_account_and_site(self):
        p = self.start(
            width=360,
            extra="""
            mock['endgacha.upload.run']=(params,h)=>h['endgacha.upload.run']={completed:[params.profile]};
            mock['arkgacha.upload.run']=(params,h)=>h['arkgacha.upload.run']={completed:['alpha']};
            mock['skland.checkin.run']=(_,h)=>h['skland.checkin.run']={completed:['bravo']};
            mock['skland.checkin.status']=(_,h)=>h['skland.checkin.status']={day:5,accounts:[
              {day:5,profile:'alpha',status:'partial',arknights:'checked_in',endfield:'failed'}
            ]};
            mock['endgacha.upload.status']=(_,h)=>h['endgacha.upload.status']={day:5,accounts:[
              {day:5,profile:'bravo',status:'uploaded'}
            ]};
            """,
        )
        ark = p.get_by_label("alpha · ArkGacha 每日自动上传")
        end = p.get_by_label("alpha · EndGacha 每日自动上传")
        expect(ark).not_to_be_checked()
        expect(end).not_to_be_checked()
        expect(p.get_by_title("明日方舟已签到 · 终末地签到失败")).to_have_class("badge warn")
        expect(p.get_by_title("今日抽卡记录已上传 · EndGacha")).to_have_class("badge ok")
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        manual = p.get_by_role("button", name="alpha · EndGacha 立即上传")
        manual.click()
        expect(p.locator(".modal")).to_contain_text("endgacha.kwer.top")
        expect(p.locator(".modal")).to_contain_text("鹰角账号 Token")
        p.locator(".modal").get_by_text("取消").click()
        self.assertFalse(self.calls("endgacha.upload.run"))
        manual.click()
        self.click("确认本次上传")
        self.assertEqual(
            self.calls("endgacha.upload.run"), [{"profile": "alpha", "confirmed": True}]
        )
        self.assertFalse(self.calls("arkgacha.upload.run"))
        self.assertFalse(self.calls("profile.save"))
        expect(end).not_to_be_checked()
        ark.click()
        expect(p.locator(".modal")).to_contain_text("arkgacha.kwer.top")
        p.locator(".modal").get_by_text("取消").click()
        self.assertFalse(self.calls("profile.save"))
        ark.click()
        self.click("确认开启")
        expect(ark).to_be_checked()
        expect(end).not_to_be_checked()
        expect(p.get_by_label("bravo · ArkGacha 每日自动上传")).not_to_be_checked()
        self.assertEqual(
            self.calls("profile.save")[-1],
            {
                "expected_revision": "r1",
                "originalName": "alpha",
                "profile": {
                    **fixture()["profiles"][0]["configuration"],
                    "uploads": {"arkgacha": True},
                },
            },
        )
        self.click("批量上传")
        p.get_by_role("button", name="alpha · ArkGacha 立即上传").click()
        self.assertEqual(
            self.calls("arkgacha.upload.run"), [{}, {"profile": "alpha", "confirmed": True}]
        )
        self.assertEqual(len(self.calls("endgacha.upload.run")), 1)
        self.click("森空岛签到")
        self.assertEqual(self.calls("skland.checkin.run"), [{}])
        ark.click()
        expect(ark).not_to_be_checked()
        self.assertEqual(self.calls("profile.save")[-1]["profile"]["uploads"], {"arkgacha": False})
        self.assertFalse(self.calls("arkgacha.upload.set"))

    def test_notifications_are_one_way_with_independent_drafts(self):
        p = self.start(
            "settings/system",
            width=360,
            extra="""
            let integrations = {
              revision:'notify1', serverchan:{enabled:true,send_keys:['****1234']},
              wecom:{enabled:true,bots:[{bot_id:'first',users:['alpha'],has_secret:true}]},
            };
            mock['integrations.get']=(_,h)=>h['integrations.get']=integrations;
            mock['integrations.save']=(params,h)=>{
              if (params.serverchan) {
                integrations.serverchan.send_keys=['****5678','****9012'];
                integrations.revision='notify2';
              }
              if (params.wecom) {
                integrations.wecom.bots=params.wecom.bots.map(({bot_id,users})=>({bot_id,users,has_secret:true}));
                integrations.revision='notify3';
              }
              h['integrations.save']=integrations;
            };
            """,
        )
        section = p.locator('[data-section="notifications"]')
        expect(section).to_contain_text("****1234")
        self.assertNotIn("管理员", section.inner_text())
        self.assertNotIn("路由", section.inner_text())
        self.assertFalse(p.locator('[data-section="upload"]').count())
        keys = section.get_by_label("新增 SendKey")
        expect(keys).to_have_attribute("type", "password")
        keys.fill("SCTsample5678，sctp10tsample9012 SCTsample5678")
        self.click("移除")
        self.click("撤销移除")
        self.click("移除")
        users = section.get_by_label("收件人 UserID")
        users.first.fill("alpha, beta，alpha")
        self.click("添加机器人")
        ids = section.get_by_label("Bot ID", exact=True)
        expect(ids.last).to_be_focused()
        ids.last.fill("second")
        secrets = section.get_by_label("Secret", exact=True)
        expect(secrets.first).to_have_value("")
        expect(secrets.last).to_have_attribute("type", "password")
        secrets.last.fill("new-secret")
        users.last.fill("alpha")
        self.click("保存 Server酱")
        expect(keys).to_have_value("")
        expect(section).to_contain_text("****9012")
        expect(secrets.last).to_have_value("new-secret")
        self.click("保存企业微信")
        expect(secrets.last).to_have_value("")
        self.assertEqual(
            self.calls("integrations.save"),
            [
                {
                    "expected_revision": "notify1",
                    "serverchan": {
                        "enabled": True,
                        "add_send_keys": ["SCTsample5678", "sctp10tsample9012"],
                        "remove_send_keys": [0],
                    },
                },
                {
                    "expected_revision": "notify2",
                    "wecom": {
                        "enabled": True,
                        "bots": [
                            {"bot_id": "first", "users": ["alpha", "beta"]},
                            {"bot_id": "second", "secret": "new-secret", "users": ["alpha"]},
                        ],
                    },
                },
            ],
        )
        self.click("移除机器人", 1)
        expect(ids).to_have_count(1)
        section.get_by_role("button", name="放弃修改").click()
        expect(ids).to_have_count(2)
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertFalse(self.calls("settings.save"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
