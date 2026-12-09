# Antigravity App · OpenAI 图像设置

在 Antigravity App 左侧的 **Plugins → OpenAI 图像设置** 打开全页表单。共享设置作用于所有图像客户端。Antigravity 可以指定更低的调用上限，各项留空时沿用共享值。目录设置同样由所有客户端共用。

编辑后点击 **在本机确认更改**，在独立的 Windows 窗口核对差异。选择取消会保留表单草稿。如果另一端先保存了新的设置，请重新读取并重新填写。

## 安装

需要支持 MCP Apps 的 Antigravity App 2.34.0 或更新版本、支持 `plugin validate` 的官方 `agy` CLI，以及已经用 `uv sync` 配置好的项目虚拟环境。请在项目根目录运行：

```powershell
.\integrations\antigravity-settings\install.ps1 -AgyPath 'C:\path\to\agy.exe' -ValidateOnly
.\integrations\antigravity-settings\install.ps1 -AgyPath 'C:\path\to\agy.exe'
```

安装器生成此电脑专用的 `local-package/mcp_config.json`，固定绑定当前项目的解释器与源文件。目录迁移后需要重新生成并注册。脚本在 `agy plugin list --json` 或默认插件目录发现同名插件时停止安装。安装后可在 **Customizations → Installed → OpenAI 图像设置 → MCP** 检查服务状态。

## 验证

```powershell
& 'C:\path\to\agy.exe' plugin list --json
.\.venv\Scripts\python.exe -I -B .\integrations\antigravity-settings\test_settings.py
```

独立设置服务仅在客户端声明 MCP Apps 及 Antigravity 的全页入口后提供工具。入口和两个辅助工具都标记为仅供界面调用。宿主能力声明用于判断兼容性，真正的写入授权由本机确认窗口完成。普通 CLI 不提供设置工具。服务器通过标准输入将提案交给固定的 `openai_image_mcp.owner_settings` 进程，客户端身份固定为 `antigravity`。

[Antigravity MCP Apps](https://antigravity.google/docs/mcp-apps) · [Antigravity 插件管理](https://antigravity.google/docs/plugins)
