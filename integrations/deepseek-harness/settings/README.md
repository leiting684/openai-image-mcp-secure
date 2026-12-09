# DeepSeek Harness 图片设置卡

在 Windows 版 DeepSeek Harness 0.2.2-rc.5 的「插件」页，找到「内置插件配置」，打开「OpenAI 图片设置」。卡内可编辑所有客户端的共享上限、Harness 专属上限、参考图访问范围和输出目录。专属值留空时继承共享值。点击「核对并保存」后，在 Windows 确认窗口核对改动并决定是否保存。若提示策略已更新，请重新读取再编辑。

## 接入现有图片 MCP

先安装项目的 Windows 虚拟环境，使 `.venv\Scripts\python.exe` 可以从隔离模式导入 `openai_image_mcp.owner_settings`。从项目根目录运行以下命令。对于自定义 Harness 配置，`-ProfilePatch` 指向当前启用的 Cordis overlay，`-LocalRoot` 与已有图片 MCP 的 `LOCALAPPDATA` 使用相同目录。

```powershell
.\integrations\deepseek-harness\settings\install.ps1
```

脚本向现有 overlay 追加一项，输出原文件的备份路径。下次启动 Harness 时加载该项。若要移除设置卡，只需从 overlay 删除 ID 为 `openai-image-mcp-owner-settings` 的新增条目。设置路由使用 Harness 的所有者认证，Python 命令、模块和客户端标识均由主机固定。

## 离线验证

下面的命令加载已安装的 Harness 模块注册表和 Connection 服务，使用临时目录测试设置读取、访问控制、过期版本、非法字段和无改动的审核。请将示例路径换成实际安装的 CLI 包清单。

```powershell
node .\integrations\deepseek-harness\settings\verify.mjs 'D:\deepseek-harness\node_modules\@deepseek-ai\dsh\package.json'
```
