# MAA Full Auto · Python 重写版

一个人在一台 Windows 电脑上管理多个明日方舟简中官服账号。玩家安排每天的时间、顺序和基建排班。后台复用一份配套 MaaCore 和资源，负责选择任务、调度 MuMu 12 实例并核对执行结果。日常运行无需语言模型。

这是本地试用版。离线验收覆盖打包、调度、浏览器和 Core 回调。尚未用真实账号走完换班、作战、购买或资源消耗流程。建议先用空目录试用，避免与其他后台同时管理同一模拟器。

## 使用便携包

1. 将 ZIP 完整解压到 Windows 本机可写目录。双击其中的 `MAA Full Auto.cmd`。请保留同级 `app/` 目录。
2. 从托盘菜单打开 WebUI，默认地址为 http://127.0.0.1:8765/maa-fullauto/webui/ 。若已有后台占用这个端口，可以在下方命令中给 `serve` 追加 `--port 0`，按输出的新地址访问。
3. 在配置向导中声明设备、认证账号、选择全局或账号策略，再添加日程。多个账号共用同一个模拟器时，请让它们引用同一条设备声明。常驻实例随后台启动，按需实例会在空闲约五分钟后关闭。
4. 在快速调度中选择立即执行、预约时间或接在某个班次之后。可单独取消某个节点。手工接管基建前，先在控制台停止该账号的复核。已经进入队列的补班需在任务列表中另行取消。

若后台没有启动，在解压后的目录里打开 PowerShell 执行以下命令查看错误。缺少系统组件时查看错误提示并修复对应运行库。请勿在 WSL 共享路径下存放 Windows 运行数据。

```powershell
.\app\python\python.exe -X utf8 -m mfa --data-dir .\data-python --core .\app\core serve
```

## 哪些设置会带来实际消耗

- 作战自动推关、刷理智、领取活动奖励和兑换。关卡关闭后只保留兑换期内仍可执行的收尾操作。缺少通关依据时会跳过相应商店。单瓶补药要求本次有活动作战和领奖证据、材料达标、商店明确缺币且活动关卡还开放。
- 临时指定作战只调用一次原生 Fight，按指定关卡和次数执行。放行后失联会告警，避免重新下发导致多刷。手动填写的 Core 参数可能在每次调用时生效，包括源石消耗。
- 没有指定排班文件时使用 Core 自动换班。固定排班可由玩家提供一份 Core JSON，Expert 使用四份排班。默认专职加工会读取森空岛库存。手动设定空的专职策略且未配置九色鹿垫刀时，换班前不插入加工。
- 公招默认仅自动处理 5 星。未授权的稀有组合会保留整槽并通知。候选 1 星全部满潜时忽略该星级。自动放弃已有集成战略探索默认关闭。
- 每日签到和寻访记录上传独立运行。两个第三方上传站点分别按账号授权，默认关闭。单次确认不会修改每日开关。

## 文件和恢复

后台首次启动时生成 `data-python/config.toml`。账号文件位于 `profiles/`，排班相对路径按声明它的文件所在目录解释。修改 TOML 后，后台会重新检查配置。涉及端口的变动需要重启。日程均按上海时间每天执行。全局配置、账号覆盖、本次临时设置依次合并，已开始执行的任务在恢复时沿用原策略。

请将整个 `data-python/` 视为私有数据。`auth/` 含账号凭据和通知配置，`control.json` 含临时控制令牌。请勿上传、分享或提交这些文件。`schedule.db` 记录调度进度，`facts.db` 保存回执、复核状态和日志，`runs/` 保存执行现场。升级前通过托盘安全退出并备份本目录。此版本未迁移 Rust 工作区和历史进度。

## 从源码运行

将两个项目分别检出到同一父目录的 `mfa/` 和 `skland-api/`。在主仓库目录下使用 Python 3.13 或更高版本和 uv。开发时将便携包内的 `app/core` 作为 `--core` 的参数。下列示例将其放在 `build/core`。配置检查不会启动模拟器。

```powershell
uv sync --locked
uv run --locked mfa validate
uv run --locked mfa --core .\build\core serve
```

另开终端运行 `uv run --locked mfa status` 或 `uv run --locked mfa stop`。使用自定义数据目录时，每条命令都要在子命令前加上相同的 `--data-dir` 参数。

## 离线测试

```powershell
uv run --locked pytest -q
uv run --locked ruff check mfa tests scripts/*python*.py
uv run --no-project --with "playwright>=1.51,<2" python -m playwright install --only-shell chromium
uv run scripts/test-webui.py
uv run --isolated --locked --with "playwright>=1.51,<2" scripts/test-python-webui.py
```

浏览器测试只使用 Playwright 自带的 Chromium Headless Shell。联调使用本地后台、临时 SQLite 和虚构角色，远程接口由离线响应代替。
