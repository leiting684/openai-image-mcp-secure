# 私有版验收记录 · 2026-11-27

此页保留第一轮结果，当前版本见 [Round 2 验收](ROUND2.md)。

## 结果

| 验证 | 环境与结果 |
| --- | --- |
| 原版基线 | 从 `upstream/main` 克隆干净工作区，固定 `c65b788410b56c2cbb27997b74eec0272a190ae9`。原版 **115/115** 通过。 |
| 改造后完整测试 | Windows，CPython 3.13.9、SQLite 3.50.4、MCP 2.3.0、OpenAI 3.51.0。**168/168** 通过，其中上游回归 115 项，新增 53 项。最终运行用时 34.07 秒，无跳过。 |
| 接口与保存 | 上游三个工具及其原有参数保留。新图、批量、不同模型/质量/尺寸、参考图、蒙版、修订编号、路径、JPEG 预览、文件独占写入均有 Mock 覆盖。另经实际 SDK 验证生成响应解析和编辑 multipart 请求。 |
| 目录与密钥 | 白名单、父目录、非法格式、超大文件、PNG 蒙版、NTFS 联接与硬链接拒绝；真实 SDK 开启调试的合成 401 测试覆盖 stderr、工具返回与账本。未访问真实 API，也未向真实凭据库写入测试数据。 |
| 文件符号链接 | Windows 临时文件符号链接创建返回 WinError 1314。真实 Windows 测试覆盖目录重解析点和硬链接；另在 WSL Ubuntu 的临时目录验证真实文件符号链接、目录符号链接及链接输出目录全部被拒绝。 |
| 成本与异常 | 独立模型费率、官方计算器示例、未知模型、不同模态、异常/缺失 usage、单次/日/月与次数上限、跨期预留、输出写入失败仍计费、超出预留后禁止新调用、重复 UUID 及人工结算。 |
| 双进程预算 | 两个真实 stdio 服务进程分别使用两个客户端标签，同时申请每日仅容纳一笔的额度。仅一个请求到达内存 Mock API，另一请求收到日预算拒绝。两个客户端均能查到同一笔 usage。合成用量的账面金额为 0.000305 USD。 |
| 超时与崩溃 | 0.15 秒测试客户端超时，模拟服务端延迟 0.8 秒。重连复用原 UUID 后只有一行记录。另一测试在已预留的子进程中直接退出，重开账本仍持有预留，`PRAGMA integrity_check` 返回 `ok`。API 超时和可能已发送的错误均保留待核验记录。 |
| 配置与协议 | 使用两份模板的参数启动已安装的生产入口，均成功发现七个工具并读取预算。另以原始 stdio JSON-RPC 分别协商 `2025-03-26`、`2025-06-18`、`2025-11-25`，三个版本均完成初始化、列工具和只读调用。 |
| 可分发性 | 使用锁文件与缓存成功构建 wheel。从 wheel 导入价格模块和服务器，核对 console script、MIT 许可证和随包 JSON，并复算 0.02471 USD 的示例。 |

## 文件与回归范围

| 相对仓库根目录 | 实际变动 |
| --- | --- |
| 根目录 | 修改 `README.md`、`.gitignore`、`pyproject.toml`、`uv.lock`。新增 `UPSTREAM.md`、`SECURITY.md`、`CHANGELOG.md`。保留原 `LICENSE`。 |
| `.github/workflows/` | 修改 `release.yml`，将自动发布条件限制在上游仓库。 |
| `src/openai_image_mcp/` | 修改 `admin.py`、`images.py`、`key.py`、`server.py`、`settings.py`。新增 `billing.py`、`files.py`、`ledger.py`、`policy.py`、`prices.json`、`pricing.py`。 |
| `tests/` | 修改 `conftest.py`、`test_server.py`。新增 `stdio_fixture.py`、`test_budget.py`、`test_clients.py`。 |
| `examples/` | 新增 `antigravity.json`、`amazon-quick.json`、`policy.json`。 |
| `docs/` | 新增 `CLIENTS.md`、`COSTS.md`、`VERIFICATION.md`。 |

测试保留原有 115 个用例。共享 fixture 只在临时策略中授权合成输入，凭据使用内存后端。旧的“三工具精确集合”断言扩为七工具；无密钥用例检查临时目录前后内容一致；展示层用例显式传入其合成模型。核心图像、模型、凭据管理与发布版本的上游测试文件保留原样。

## 复跑

```powershell
uv sync --locked
.\.venv\Scripts\python.exe -m pytest -q
uv build --wheel
git diff --check
```

Windows 测试需要可启动子进程，并能在临时目录创建 NTFS 联接和硬链接。沙箱中未能完成的检查在真实 Windows 临时目录重跑。测试包使用本地模拟传输，不要求账户密钥。

## 尚待验证

- 两个桌面应用内的真实导入、预览呈现及长耗时行为。此次只创建配置模板，未动用户的全局配置。Quick Desktop 的单工具调用超时尚无经核实的官方数值。[客户端说明](CLIENTS.md)
- 用户实际组织的模型权限、真实 usage、赠金抵扣与平台账单。若要进行最小实测，可单独授权 `gpt-image-2.6-flare`、`1024x1024`、`low`、1 张、提示词 `A blue circle`。按本地规划约 **0.024755 USD**，实际金额由平台决定。涉及参考图的编辑另行授权。
- 本地默认付费额度为零。手动启用参考图输入费用未知的编辑后，平台实际费用可能超过预留；发现超额会阻止后续付费请求。账户上其他调用与赠金余额需由组织所有者独立核对。
