# 双客户端接入

两个客户端各自启动独立的 stdio 子进程。模板指向同一份虚拟环境，两端应以同一 Windows 用户运行，并使用相同的 LocalAppData。服务器以启动参数标记记录来源；该标签便于对账，不能作为身份认证。无需本地端口或常驻网络服务。

## Google Antigravity

1. 在设置的 MCP Servers 管理界面打开自定义 MCP 配置。使用应用版本提供的管理入口可以避免猜测配置文件位置。
2. 参考 [Antigravity 模板](../examples/antigravity.json)，把 `openai-images` 一项合并到自己的 `mcpServers`。将 `command` 换成本机虚拟环境可执行文件绝对路径。保留 `args` 中的 `--client antigravity`。
3. 模板设置 `timeoutSeconds: 360`。Google 文档的默认单次工具调用为 180 秒，连接与发现为 300 秒。SDK 的 300 秒是 HTTP 超时参数，无法保证整次请求和落盘在 300 秒内结束。
4. 刷新工具后先运行 `get_budget_status`。Google 文档说明未单独配置的 MCP 工具默认使用 Ask 权限，可以保留生图与编辑的询问模式。[Google 官方配置与权限](https://antigravity.google/docs/cli/mcp/)

## Amazon Quick Desktop

1. 在桌面应用进入 **Customize → Connectors → Create → Local connector**。可粘贴标准 MCP JSON；在支持 Import 的版本，也可以导入独立模板。
2. 使用 [Amazon Quick 模板](../examples/amazon-quick.json)，填写相同的可执行文件绝对路径，传入 `--client amazon-quick`。手动表单中选择本机 Command，Arguments 填这两个参数。JSON 显式标注 `transport: "stdio"`。
3. AWS 文档给出的 5–300 秒、默认 30 秒设置控制服务**启动**。未找到适用于 Quick Desktop 本地连接器所有版本的单次工具调用超时或可修改该超时的官方保证。模板不填写这一未知值。AWS 文档也说明子进程只继承选定的环境变量，Windows 凭据管理器可以避免依赖客户端传递 Key。
4. 使用 `get_budget_status` 和 `get_usage` 检查两端是否看到相同状态。长请求若在界面超时，先查原 UUID 的状态和输出目录，再决定是否发起新的请求。[AWS 官方本地连接器说明](https://docs.aws.amazon.com/quick/latest/userguide/integrations-connectors.html)

## 人工授权与验证范围

MCP Python SDK 2.3.0 提供 elicitation 能力；客户端是否在人机界面展示、是否支持当前协商的协议，需要实际客户端证明。两个客户端的官方本地配置说明没有共同保证这项能力。因此更改预算、扩大目录和人工结算只开放给本机所有者。客户端设置的 Ask 可以作为额外提示。[MCP elicitation](https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation)

测试启动实际安装入口，验证初始化、工具发现和只读查询，并用同版本 SDK 客户端和内存 HTTP 传输模拟付费请求、并发与超时。模板中的安装路径为可替换占位符；两个桌面应用的实际 UI、预览布局与长耗时行为需要分别实测。[测试记录](VERIFICATION.md)
