# MAA Full Auto 私有任务图

后台按业务绑定活动文字、素材和私有命名空间，生成由 MaaCore 执行的任务图。生成逻辑见 [__init__.py](__init__.py)，活动素材见[导航说明](../../docs/dev/navigation.md)。

| 文件 | 内容 |
| --- | --- |
| `home.json` | 主界面判断、返回与结算恢复 |
| `entry.json`、`page.json`、`terminal.json` | SideStory 入口、返回活动页、终端就绪 |
| `shop.json`、`shop-entry.json` | 商店入口导航、入口图标识别、商店就绪 |
| `rewards.json`、`reward-navigation.json` | 活动任务页、领取与收据关闭，及领奖专用的导航字段 |
| `clearance.json`、`reopen.json`、`story.json` | 活动分区、复刻代理观察及剧情 |
| `processing.json`、`processing-recipe.json` | 加工站导航、配方和材料定位 |
| `rescue.json` | 剿灭代理与补救核验 |
| `sss.json` | 保全派驻导航、装备配置、全权委托与周期任务 |
| `stronghold.json` | 卫戍协议导航 |
| `task-templates.json` | 原生节点到 PNG 模板的显式映射 |

节点文件使用 UTF-8 JSON 对象，各键是片段内的节点名。对同片段节点的引用使用 `"@Received"` 等写法，实例化后会变为 `"Planner@Rewards0@Received"`。相互配套的片段保留已有的跨片段引用，已有的原生 MaaCore 引用保留原名。

`"$inherit"` 总是先于节点显式字段展开为原生 `baseTask`，并在映射有定义时补入 `template`；节点自身的 `template`（及其他显式字段）始终优先，与 JSON 字段顺序无关。`"${mission_texts}"` 等值接收规划器的参数，例如完整的 OCR 候选数组。可将参数替换为相同类型的 JSON 常量。绝对矩形用 `[x,y,width,height]`，以 1280×720 为坐标系。点击的 `rectMove` 是相对识别框的偏移，滑动的 `rectMove` 是绝对终点矩形。
