# Python 版 Windows x64 便携包

构建机需要 `uv` 和 Windows 10 或 11 x64。可在启用 `powershell.exe` 互操作的 WSL 里拼包。离线检查始终由包内的 Windows CPython 3.15.3 执行。玩家不需要另外安装 Python 或 uv。

## 准备输入

把 `skland-api` 检出到主仓库的同级目录，使用与主仓库 `uv.lock` 和 `pyproject.toml` 匹配的版本。脚本沿用 `[tool.uv.sources]` 中的本地路径，为两个项目各构建一个独立的纯 Python wheel。第三方运行依赖由 `uv export --locked` 导出，按锁内哈希安装 Windows x64 wheel。

使用干净的配套 Core 构建输出。已有产物时可以跳过编译。以下示例在 PowerShell 中运行，需要 Git、CMake 和支持 x64 的 Visual Studio C++ 工具链。Core 构建脚本会重置上游工作副本并清空输出，务必使用专门的构建目录。

```powershell
uv run --no-project python packaging/core/scripts/build_core.py --target win-x64 --work-dir build/native --dist-dir build/core --cache-dir build/cache
uv run --locked python scripts/prepare-python-resources.py build/core
uv run --no-project python scripts/build-python-portable.py --core build/core --resources build/native/maa --out-dir dist
```

- `--core` 目录需要 `manifest.json`、`MaaCore.dll`、`MaaUtils.dll`、两个控制单元以及同批构建的推理、图像和图形运行库。脚本核对 `packaging/core/` 固定的两个上游标签、补丁文件顺序、版本标签、DLL 摘要和必需文件。发布者应从同一提交构建配套 Core。仅凭补丁文件名无法识别同名补丁的内容变化。
- `--resources` 可传同版上游的 `resource` 目录或其父目录。默认为 `--core` 下的 `resource`。保留上游根目录的 `LICENSE`、`NOTICE` 及 Core 输出的 `licenses/` 中适用的第三方许可。
- `--hot` 指定已下载的热更快照，根下需要 `gui/StageActivityV2.json` 和 `resource/tasks.json`。默认使用 `--core` 下的 `hot/`。该目录不存在时，构建程序从官方资源接口获取这两份文件。已有快照不完整时构建失败。
- `--game` 或 `--core` 下的 `game/` 应包含同一提交的 `stage_table`、`zone_table`、`activity_table`、`campaign_table`、`item_table`、`building_data`、`climb_tower_table` 七个 JSON 文件。准备脚本会下载并检查同一提交的七张游戏表、两份国服热更，以及 [packaging/navigation.json](../../packaging/navigation.json) 指定的导航图片。打包只收录已验证索引引用的裁剪模板，来源图留在构建机。
- `--embed-zip` 接受预先下载的 `python-3.15.3-embed-amd64.zip`。省略时从 python.org 获取。两种方式都核对脚本内固定的 SHA-256。准备好此文件、热更快照和 uv 构建缓存后，可设置 `UV_OFFLINE=1` 构建。

## 离线验收

在源码环境调试时，可将 `MAA_FULLAUTO_CORE_LIBRARY` 设为本地 DLL 的绝对路径。`--core` 仍指向配套清单和资源目录，调试 DLL 的版本必须与清单一致。便携包的隔离解释器忽略这个环境变量。

构建过程会用全新的临时工作区执行配置检查，检查 `serve` 的命令行入口、包内 WebUI、任务图和资源，再由独立子进程加载实际 DLL。它会在同一个未连接设备的 Core 实例中先后加载两张私有任务图、执行 `Custom`、核对回调节点，并验证 `RecruitSlot` 的参数解析。此外，脚本用 Windows 本机的临时空数据目录和随机端口启动包内后台，读取 WebUI、配置和控制状态，正常关停后检查控制文件已清除。检查结束后临时数据会被删除。这个过程不会登录、启动模拟器或验证真实截图。

生成文件遵循 `maa-fullauto-v<项目版本>-win-x64.zip`。可在另外的目录重新解压验收，只对可信构建执行此命令，因为它会运行 ZIP 内的程序。

```powershell
uv run --no-project python scripts/build-python-portable.py --verify dist/maa-fullauto-v0.1.0-win-x64.zip --out-dir build/verify
```

## 启动和排障

完整解压后双击 `MAA Full Auto.cmd`。程序用包内 `pythonw.exe` 启动，数据保存在同级 `data-python/`。需要查看错误时，可在解压后的 `MAA Full Auto` 目录下用控制台启动。

```powershell
.\app\python\python.exe -X utf8 -m mfa --data-dir .\data-python --core .\app\core serve
```

`app/build-info.json` 记录应用、Core、Python 版本和锁文件摘要。`app/core/manifest.json` 记录原生构建信息。加载 DLL 失败时请保留原始错误。若提示缺少 MSVCP、CONCRT 或 VCRUNTIME，安装或修复 [Microsoft Visual C++ x64 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。若清单、依赖或资源损坏，退出后台并保留 `data-python/`，再用完整发行包覆盖程序文件。
