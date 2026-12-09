# 客户端接入

官方配置核验于 2026-11-28。两个客户端各自启动独立的 stdio 子进程。模板指向同一份虚拟环境，两端应以同一 Windows 用户运行，并使用相同的 LocalAppData。启动参数记录客户端标签，仅用于对账。两份模板都省略密钥和环境回退开关，子进程按当前 Windows 用户读取同一凭据。无需本地端口或常驻网络服务。

## Google Antigravity

1. 在设置的 MCP Servers 管理界面打开自定义 MCP 配置。使用应用版本提供的管理入口可以避免猜测配置文件位置。
2. 参考 [Antigravity 模板](../examples/antigravity.json)，把 `openai-images` 一项合并到自己的 `mcpServers`。将 `command` 换成本机虚拟环境可执行文件绝对路径。保留 `args` 中的 `--client antigravity`。
3. 模板设置 `timeoutSeconds: 360`。Google 文档的默认单次工具调用为 180 秒，连接与发现为 300 秒。SDK 的 300 秒是 HTTP 超时参数，无法保证整次请求和落盘在 300 秒内结束。
4. 刷新工具后先运行 `get_budget_status`。Google 文档说明未单独配置的 MCP 工具默认使用 Ask 权限，可以保留生图与编辑的询问模式。[Google 官方 MCP 配置](https://antigravity.google/docs/ide/mcp) · [工具审批](https://antigravity.google/docs/ide-mcp)

## Amazon Quick Desktop

1. 在桌面应用进入 **Customize → Connectors → Create → Local connector**。可粘贴标准 MCP JSON；在支持 Import 的版本，也可以导入独立模板。
2. 使用 [Amazon Quick 模板](../examples/amazon-quick.json)，填写相同的可执行文件绝对路径，传入 `--client amazon-quick`。手动表单中选择本机 Command，Arguments 填这两个参数。JSON 沿用 AWS Builder 示例，显式标注 `transport: "stdio"`。官方 Local 表单仅要求 Name 和 Command，本地命令使用 stdio。AWS 未明确保证各桌面版本是否接受省略 `transport` 的 JSON。[AWS Builder 的 Paste JSON 示例](https://builder.aws.com/content/3J8ghCKbi6pFCGbHWqmFe5Md6Ej/build-natural-language-contact-center-analytics-with-amazon-quick-desktop-and-connect-wiz-skill)
3. AWS 文档给出的 5–300 秒、默认 30 秒设置控制服务**启动**。未找到适用于 Quick Desktop 本地连接器所有版本的单次工具调用超时或可修改该超时的官方保证。模板不填写这一未知值。AWS 文档也说明子进程只继承选定的环境变量，Windows 凭据管理器可以避免依赖客户端传递 Key。
4. 在连接器工具权限中核对生成和编辑的 Ask each time。AWS 按 `readOnlyHint` 区分读写，重新同步后发现的新工具可能需要所有者启用。使用 `get_budget_status` 和 `get_usage` 检查两端是否看到相同状态。长请求若在界面超时，先查原 UUID 的状态和输出目录，再决定是否发起新的请求。[AWS 官方本地连接器说明](https://docs.aws.amazon.com/quick/latest/userguide/integrations-connectors.html)

## DeepSeek Harness

官方 DeepSeek Harness 0.2.2-rc.5 使用 stdio MCP Client。先在仓库根目录运行 `uv sync --locked`，并确保正式数据目录中已有自己的 `policy.json`。审批钩子启动时会读取该策略做本地报价自检。[Harness 配置模板](../examples/deepseek-harness.patch.yml)

1. 将模板中的 `C:\Tools\openai-image-mcp-secure` 替换为仓库绝对路径，包括钩子的 `file:///` URI。将 `localRoot` 和 `LOCALAPPDATA` 都填为同一个 Windows 用户的本地应用数据目录。
2. 把钩子和 MCP 条目合并到 `DSH_HOME/cordis.patch.yml`。已有 `openai_images` 时更新原条目，保留其他插件。服务名须保持 `openai_images`，两个付费工具的审批规则按这个名字匹配。共用一个 DSH_HOME 的入口都会加载这份配置。
3. 重启 Harness，先调用 `get_budget_status` 验证接入。生图需明确模型、尺寸、质量和数量，审批面板会显示本次报价。批准一次只放行当前调用。默认拒绝输入成本未知的参考图编辑。所有者在本地策略中开启 `allow_unpriced_inputs` 后，审批面板会列出参考图数量、文字和输出的估算费用、本次预留金额，并提示实际费用可能超过预留。钩子或审批服务缺失时，这个 MCP 条目不会注册。

## 腾讯 WorkBuddy

WorkBuddy 5.12.3 的自定义连接器支持本地 stdio。在项目根目录用 PowerShell 7.4 或更新版本运行 `pwsh -File .\integrations\workbuddy\install.ps1`。安装器添加图像服务和设置服务，保留其他条目。如已有同名但不同配置，会停止并提示冲突。

1. 打开 **专家·技能·连接器 → 连接器 → 自定义连接器**。如果列表还没有更新，在 **添加 MCP** 的配置编辑器中核对两个服务已存在，在 JSON 末尾加一个空格后保存，再返回 MCP 列表。
2. 首次使用时核对并信任 `openai-images` 和 `openai-image-settings`。图像服务以 `--client workbuddy` 启动。可以用只访问本机的 `get_budget_status` 查看共享额度和 WorkBuddy 专属额度。
3. 在支持 MCP Apps 的会话中调用 `open_image_settings` 打开设置卡，也可以直接从 Windows 开始菜单打开 **WorkBuddy 图像设置**。专属额度留空表示继承共享值。参考图和输出目录由所有客户端共用，保存前会弹出本机核对窗口。
4. 默认逐次审批生图和编辑。要省去纯文字生图的服务端弹窗，在 WorkBuddy 图像设置的 **额度 → 预算内自动生图** 勾选后，在本机确认开启。开关单独保存，立即作用于后续请求，两层预算、估价和记账照常执行。取消勾选并确认即可恢复逐次询问。编辑继续展示模型、估价及参考图路径，每次须选择 **仅允许这一次**。首次升级后可在自定义连接器中刷新两个服务，重新打开设置卡或本机窗口。

## 人工授权与验证范围

Windows 所有者可以在 [Harness 设置卡](../integrations/deepseek-harness/settings/)、[Antigravity 插件页](../integrations/antigravity-settings/) 或 [Quick 设置卡与本机窗口](../integrations/amazon-quick/) 同时调整共享和当前客户端的额度。Quick 提供独立的只读卡片连接器，用于检查当前桌面版本能否内嵌表单。挂在已有桌面进程中的旧版图像服务需要先重新连接以加载新代码。完成升级后，保存策略对下一笔请求生效。如果另一窗口已先行保存，重新读取后再编辑。

MCP Python SDK 2.3.0 提供 elicitation 能力；客户端是否在人机界面展示、是否支持当前协商的协议，需要实际客户端证明。两个客户端的官方本地配置说明没有共同保证这项能力。因此更改预算、扩大目录和人工结算只开放给本机所有者。客户端设置的 Ask 可以作为额外提示。[MCP elicitation](https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation)

测试启动实际安装入口，验证初始化、工具发现和只读查询，并用同版本 SDK 客户端和内存 HTTP 传输模拟付费请求、并发与超时。模板中的安装路径为可替换占位符；两个桌面应用的实际 UI、预览布局与长耗时行为需要分别实测。[Round 2 测试记录](ROUND2.md)

首次实机接入保持付费预算为 0。先在两端分别刷新工具并确认七项，再调用 `get_budget_status`、`get_usage`，比对预算、已授权目录及已有记录。需要确认本机保存的凭据来源时，可在项目虚拟环境中运行以下只读命令，只打印来源类别。桌面子进程的实际来源以该进程首次获准联网后账本的 `key_source` 为准。`manage.py check` 和 `list_image_models` 都会联网，应留待允许联网后再用。

```powershell
.\.venv\Scripts\python.exe -c "from openai_image_mcp.key import resolve_api_key; print(resolve_api_key().source)"
```
