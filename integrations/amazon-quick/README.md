# Amazon Quick 图像设置

## 聊天设置卡

如果 Quick 的本地连接器支持 MCP Apps，可以在聊天中输入「打开图像设置」。卡片显示共享额度、Amazon Quick 专属额度和共享图片目录。编辑模式下点击 **在本机确认更改**，Windows 会另开窗口列出差异，由当前用户确认保存。

1. 在项目根目录运行 `./integrations/amazon-quick/prepare.ps1 -Preview`。脚本输出只读连接器 JSON 的绝对路径。
2. 在 Quick 的 **Customize → Connectors → Create local connector** 中选择 **Import**，使用这个文件，只添加 `image-settings-preview`。已有的 `openai-images` 继续提供生图服务。
3. 打开设置卡。如果看见两列额度及「已读取本机设置（只读预览）」，说明该连接能呈现卡片。只读连接器没有提交更改的工具。只看到开始菜单提示时，可直接使用下面的本机窗口。
4. 要在卡内编辑，在项目根目录运行 `./integrations/amazon-quick/prepare.ps1`，按上一步导入 `image-settings.local.json`。启用 `image-settings` 后停用预览连接器，以免两个同名工具同时出现。需要撤回时，只停用对应的设置连接器即可。

导入文件仅含本机命令、参数和传输类型。两个模式共用项目的设置页面，启动参数绑定 `amazon_quick`。卡片通过应用专用的工具结果元数据读取目录。缺少界面支持的连接只会收到本机窗口使用提示。

可在项目根目录离线复验。第一条检查 stdio 协议和本机确认逻辑。第二条用临时 Chromium 配置及模拟宿主渲染两种卡片；Quick 桌面实际显示需在导入后单独确认。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_quick_settings_app.py tests/test_owner_settings.py
.\.venv\Scripts\python.exe -I -B integrations/amazon-quick/check_card.py "C:\Program Files\Google\Chrome\Application\chrome.exe"
```

## 本机窗口

在 Windows 文件资源管理器双击本目录中的 **Open Image Settings.cmd**。首次安装须先在项目根目录运行 `uv sync --locked`。窗口使用当前 Windows 用户的图像服务策略。

**额度** 页可以编辑共享上限和 Amazon Quick 自己的五项上限。Quick 一栏留空会继承共享上限。新策略的共享金额和每日次数初始为 0。

**共享路径** 页可以选择参考图获准读取的目录和图片输出目录。勾选“从所有本机盘读取参考图”会对所有客户端生效。蒙版始终限于批准目录及输出目录。输出目录留空时由图像服务按已有设置选择。

点击 **核对更改…**，逐项检查后点击 **确认保存**。设置在下一次请求时生效。如果另一窗口已保存更新，先选 **重新读取**，再填写所需改动。
