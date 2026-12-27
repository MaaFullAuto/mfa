# MAA Full Auto

主仓库为 `MaaFullAuto/mfa`，产品展示名为 MAA Full Auto，Python 包和命令行为 `mfa`。配套的 `MaaFullAuto/skland-api` 检出在同级目录。导航映射通过 https://maafullauto.github.io/navigation.json 分发。便携包名为 `maa-fullauto-<tag>-win-x64.zip`。

## 代码边界

- `mfa/planning/` 只基于冻结的输入做决策。网络、模拟器、MaaCore 和持久化留在各自的执行层。
- 每台设备同一时刻只能有一个执行进程。旧进程退出并释放设备后才能切换账号。账号名和已绑定的角色 UID 不支持原地修改。StartUp 必须核对手机号。
- 消耗资源的操作必须核对业务回执。指定作战已经放行而结果不明时不得自动重发。触发保全实战后本轮不得再执行全权委托。
- 配置模板和 WebUI 在 `mfa/example.toml` 和 `mfa/web/`。保存的日程每天执行，策略覆盖仅用于临时调度。新增配置时核对模板、前端字段、配置校验和调度继承。
- 原生改动集中在 `packaging/core/patches/`，只修改上游 src/MaaCore。同步维护补丁、清单、契约文档和执行层能力检查。私有任务图使用 Planner@ 前缀，模板目录为 custom-maa-planner/。

## 开发与交付

用 uv 管理依赖。离线测试和浏览器验收见[使用说明](docs/python.md)。浏览器测试只使用 Playwright 自带 Chromium Headless Shell，调用 chromium.launch(headless=True)，省略 channel 和 executable_path。不要启动系统浏览器。

实机替换前先核对 daemon.status 和模拟器作业，等待空闲后再正常停服。保留数据目录，替换后核对摘要、配置状态和启动日志。不要提交真实账号数据、调试日志或本机配置。

日常开发使用 dev 分支，保留共享历史。通过 dev 到 main 的 PR 和 CI Gate 合入，使用合并提交。仅在用户要求发版时创建标签。Windows 构建和解压验收见[便携包说明](docs/dev/python-portable.md)。
