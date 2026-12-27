# 配套 MaaCore

这里维护上游版本、薄补丁和独立构建工具。补丁顺序与用途见 [补丁清单](patches/README.md)。Python 执行层读取构建生成的 manifest.json，检查版本、平台和任务所需的补丁。调整回调、任务参数或能力时，一并更新执行层、打包校验与回放测试。

在主仓库根目录执行补丁检查。

```powershell
uv run --no-project python packaging/core/scripts/validate_patches.py --check-readme
```

Windows 编译和离线验收见[便携包构建说明](../../docs/dev/python-portable.md)。上游源码、构建目录、基础资源与 DLL 由构建流程准备。请勿将它们加入补丁目录。
