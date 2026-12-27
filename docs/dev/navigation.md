# 活动导航映射维护

活动入口和店内横幅由维护者核图，玩家端按映射下载 PNG 并生成 MaaCore 模板。无需在玩家电脑上解包。国服活动 ID、分区开放时间和兑换截止时间来自同一提交的游戏表，图片映射只负责识别。

## 映射格式

默认从 `https://maafullauto.github.io/navigation.json` 读取。部署 GitHub Pages 时需确保该地址直接返回 UTF-8 JSON。研发环境可通过 `Catalog(..., navigation_url=...)` 覆盖地址。

顶层对象按活动实例 ID 索引。复刻使用对应的 `act数字sre`，与原活动的 `act数字side` 分开存放。下面用「时间啊，向前！」演示深浅两套大厅背景。发布前仍须按实物检查所有路径，尤其是横幅。

```json
{
  "act55side": {
    "commit": "727b9742c9f09db96e5365edfda5188752a8ab5e",
    "missions": [
      "act55side_activity_stage/bg_mission.png",
      "act55side_activity_stage/bg_mission_02.png"
    ],
    "shop": [
      "act55side_activity_stage/bg_shop.png",
      "act55side_activity_stage/bg_shop_02.png"
    ],
    "shop_banner": "shop/title_shop_act55side/img_bkg.png"
  }
}
```

- `commit` 固定 [ArknightsAssets2](https://github.com/ArknightsAssets/ArknightsAssets2) 国服资源提交的 40 位小写十六进制 SHA。无关的资源更新无需改动它。
- 路径相对该提交下的 `assets/dyn/activity/[uc]<活动 ID>/prefabs/`，区分大小写。每段仅用英文字母、数字、下划线和短横线，以 `.png` 结尾。客户端自行拼接固定的原图仓库地址。
- `missions` 和 `shop` 各保存有序的入口候选数组。应覆盖通关前后及所有已知背景。优先放辨识度高且点击位置明确的图片。注意代币图标和入口可能同名相近。
- `shop_banner` 指进店后的识别图，可以填写单一路径或有序数组。选取至少包含一块 128×64 不透明且细节充分的区域。缺少横幅时暂停兑换，仍可独立执行有入口和任务文字依据的领奖。

## 随包映射示例

[随包映射](../../packaging/navigation.json)为「未许之地」复刻（UR，`act47sre`）固定了 [ArknightsAssets2 国服资源](https://github.com/ArknightsAssets/ArknightsAssets2/tree/db5b9bb0a155d05394da305e2ee0251c46dd2423/assets/dyn/activity/%5Buc%5Dact47sre/prefabs)。按[复刻公告](https://ak.hypergryph.com/news/4912)核对图中文字后，选用 `btn_mission.png`（浮空舱检修单）、`btn_shop.png`（平流层售楼处）和店内横幅 `img_bkg.png`。与入口图同目录的 `shop.png` 只标注了代币「天空氧气瓶」。

本地试生成分别得到 4、4、12 张模板。准备发行包时可预先生成这 20 张模板。随包模板与缓存都按活动实例区分，缺少某类缓存时读取相同活动的随包模板。只提供映射时，第一次生成仍需联网。

该复刻的作战关卡在北京时间 2026 年 12 月 26 日 04:00 关闭，商店在 12 月 30 日 04:00 关闭。两者之间保留活动信息供领奖与兑换使用，禁止推关、刷该活动关卡或为缺币补药。

## 本地验证

1. 从国服游戏表确认活动实例 ID，在本地检出指定的 ArknightsAssets2 提交。核对 `git rev-parse HEAD` 与映射记录一致。
2. 在 MFA 仓库中运行离线检查。最后一个参数指向刚检出的活动目录。命令逐张解码并按照实际规则试生成模板，打印每个来源的可用模板数。无效路径、图片或缺少可用模板会以非零状态退出。该检查不访问游戏、账号、图片仓库或 Pages。

```powershell
uv run --locked python -m mfa.assets navigation.json act55side 'D:\ArknightsAssets2\assets\dyn\activity\[uc]act55side\prefabs'
uv run --locked python -m mfa.assets packaging/navigation.json act47sre 'D:\ArknightsAssets2\assets\dyn\activity\[uc]act47sre\prefabs'
uv run --locked pytest tests/test_assets.py
```

3. 分别用每套背景的 1280×720 大厅截图回放普通区、任务、商店导航。确认普通区能按上游关卡导航或分区文字进入。入口模板使用非黑像素掩码，点击点须在对应按钮内。以 0.8 为匹配阈值，核对邻近按钮不会误命中。再用店内截图验证横幅，并用大厅和其他商店截图作反例。离线生成模板只能验证图片可用性，触控和换页仍需在获得授权的测试环境中确认。

## 发布与回退

1. 等待原图仓库收录该期资源。先固定提交号、核图、生成模板并验证多背景，再把新记录合入维护方的 `navigation.json`。保留兑换期内的旧记录。
2. 将映射发布到 GitHub Pages，核对线上 JSON、固定提交的 PNG 路径及状态码。若有误，修复对应实例的路径或提交号，重新发布。发布映射无需替换 MaaCore。
3. 后台刷新时在 `cache/navigation/` 保存映射、来源图、生成的私有模板与逐期索引。下载失败会告警，并尽量沿用同一实例已有的模板。无可用图时只暂缓缺少依据的步骤。未经商店回执确认缺币，不允许为了兑换而补药。
4. 活动热更独立维护。便携包的 `core/hot/gui/StageActivityV2.json` 和 `core/hot/resource/tasks.json` 提供首次离线回退。两份文件都通过校验后才切换热更目录。游戏表独立更新，整套表必须来自同一提交。可在 `core/game/` 提供同版游戏表，在 `core/navigation.json` 放置随包导航映射。只有映射而没有可用来源图或缓存时，导航仍会等待资源。
