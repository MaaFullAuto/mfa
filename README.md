# MAA Full Auto

MAA Full Auto（MFA）用一份配套 MaaCore 管理多个《明日方舟》简中官服账号，运行于 Windows x64 和 MuMu 12。你安排日程和基建排班，MFA 按账号读取森空岛快照、执行任务并复核结果。

[使用说明](docs/python.md) · [构建便携包](docs/dev/python-portable.md) · [森空岛客户端](https://github.com/MaaFullAuto/skland-api) · [活动导航](https://maafullauto.github.io/)

## 日程怎么运行

例如两个账号共用一台模拟器。可以让两个账号先完成换班，再分别刷理智。临近下一班时，后台可以打断允许让位的任务，等执行进程退出后切换账号，再恢复未完成的业务。独立设备可以并行运行。

- **基建**支持 Core 自动换班、固定排班和四方案换产。复核读取班后的森空岛快照，只对需要修复的房间补班。
- **作战**依次处理活动推关、刷理智、活动领奖和商店兑换。临时指定关卡时只下发一次原生作战任务。
- **公招**结合持有情况和潜能选择标签。默认只授权自动招募 5 星，未授权的稀有组合会留给玩家。
- **控制台**提供配置向导、预约、一次性衔接、逐节点取消、执行记录和告警。第三方寻访记录上传按账号和站点分别授权。

## 从源码开始

开发版需要 [uv](https://docs.astral.sh/uv/) 和 Python 3.13 或更高版本。将两个仓库检出到同一父目录。

```powershell
git clone https://github.com/MaaFullAuto/skland-api.git
git clone https://github.com/MaaFullAuto/mfa.git
cd mfa
uv sync --locked
uv run --locked mfa validate
uv run --locked pytest -q
```

配置检查和离线测试无需真实账号或模拟器。运行游戏任务前需要先[准备配套 Core 和资源](docs/dev/python-portable.md)。完整解压便携包后可从托盘打开 WebUI，默认地址为 http://127.0.0.1:8765/maa-fullauto/webui/ 。

本项目处于重写后的试用阶段。请在独立的数据目录中试用，避免多个后台同时控制同一模拟器。数据目录含账号凭据、通知配置和控制令牌，请勿公开。

## 仓库结构

| 目录 | 内容 |
| --- | --- |
| [mfa](mfa) | 后台、执行进程、纯规划、持久化调度和 WebUI |
| [mfa/example.toml](mfa/example.toml) | 首次启动使用的配置模板 |
| [packaging/core](packaging/core) | 上游版本、MaaCore 源码补丁及构建工具 |
| [packaging/navigation.json](packaging/navigation.json) | 发行包自带的活动导航映射 |
| [tests](tests) | 模拟服务响应、回调回放和后台集成测试 |

非官方开源项目。主程序及配套补丁采用 [AGPL-3.0](LICENSE)。
