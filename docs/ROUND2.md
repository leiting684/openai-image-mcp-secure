# Round 2 发布前验收 · 2026-11-28

## A. 修改清单

项目工作目录为独立的 `openai-image-mcp-secure` 仓库。修改前已确认 `codex/secure-image-mcp` 工作区干净，HEAD 为 `bf7dcba1da5b33a5a43f7c7fbd90270faebf1b9e`，相对 `upstream/main` 领先一个提交、落后零个。Windows CPython 3.13.9 原样复跑 168/168，通过后创建 `codex/round2-compatibility-hardening`。上游 MIT 版权和基线信息见 [UPSTREAM.md](../UPSTREAM.md)。

| 仓库相对路径 | 修改原因 | 实际修改 | 对已有功能的影响 |
| --- | --- | --- | --- |
| `.github/workflows/ci.yml` | 独立私库需要任意开发分支的测试 | 增加 main PR、所有分支 push、手动触发、Windows 版本矩阵与凭据实测，checkout 不持久化 token | 改变 CI |
| `.github/workflows/release.yml` | 现阶段按本地交付 | 删除自动发布工作流 | 关闭自动 Release |
| `.github/scripts/release_version.py` | 移除已过时的触发说明 | 标明独立运行的本地版本计算器 | 仅注释 |
| `.gitignore` | 凭据互斥文件是本地状态 | 忽略 credentials.lock | 仅 Git |
| `pyproject.toml` | 工作流测试要解析 YAML | dev 组增加 PyYAML | 仅开发依赖 |
| `uv.lock` | 双版本要使用同一组依赖 | 锁入 PyYAML 6.0.4 及其发行文件哈希 | 运行库版本保持基线 |
| `manage.py` | CLI 名称与私有项目一致 | 更新模块说明 | 仅文案 |
| `src/openai_image_mcp/capabilities.py` | 集中管理官方模型差异 | 10 个精确 ID、质量与尺寸分组、可显式发送的保真度及通用栅格规则 | 收紧模型准入 |
| `src/openai_image_mcp/server.py` | 在 MCP 边界阻止未知参数和不可执行请求 | 校验付费工具与报价入参、按本次参数筛 latest、先准备编辑文件、传递来源 | 改变非法参数及模型选择行为 |
| `src/openai_image_mcp/images.py` | 修复编辑参数、蒙版和默认目录 | 使用能力校验，发送已核验字节，检查蒙版与字节上限，兼容旧目录 | 改变非法输入行为与全新安装默认目录 |
| `src/openai_image_mcp/key.py` | 避免环境 Key 意外替代及替换丢失 | 显式回退、来源标签、锁内写入/回读/清理与失败恢复、异常脱敏 | 改变凭据行为 |
| `src/openai_image_mcp/windows_vault.py` | 旧 Windows 后端覆盖时可能保留副本 | 专用单账户目标直接使用 WinVault 原位写入，检查目标所属用户名 | 改变 Windows 写入方式 |
| `src/openai_image_mcp/admin.py` | 管理端须区分来源并适配两端 | 查询和验钥传递来源，更新帮助与诊断；历史注册与卸载函数仅留库内 | 改变 CLI 文案和凭据处理 |
| `src/openai_image_mcp/apps.py` | 界定历史接口用途 | 标注旧客户端配置辅助函数的用途 | 仅说明 |
| `src/openai_image_mcp/settings.py` | 通用工具描述 | 修改 trigger 模式注释 | 仅注释 |
| `src/openai_image_mcp/ledger.py` | 两客户端需要核对凭据来源 | 旧表加可空 key_source，元数据查询及付费预留保存类别，复用跨进程文件锁 | 扩展私有表结构 |
| `src/openai_image_mcp/billing.py` | 付费记录需要关联正确的来源 | 传递当前 SDK 客户端的 key_source 至预留记录 | 扩展记录字段 |
| `tests/conftest.py` | 测试隔离 | 为每例清除环境回退开关 | 仅测试 |
| `tests/test_images.py` | 旧合成模型名不在能力表，默认目录已更新 | 换为已核验模型，仍精确检查 SDK 载荷，检查新安装目录 | 仅测试 |
| `tests/test_key_and_apps.py` | 验钥增加来源，CLI 已通用化 | 验明交互式来源与新重启提示 | 仅测试 |
| `tests/test_server.py` | 新默认模型及环境回退约束 | 使用可执行模型、新的内部参数和显式开关，保留原场景 | 仅测试 |
| `tests/test_release_version.py` | 去掉测试仓库身份依赖 | 使用虚构仓库并校验完整比较链接 | 仅测试 |
| `tests/test_capabilities.py` | 验证模型差异与检查顺序 | 逐模型编辑载荷、边界、蒙版、stdio、Windows 路径和旧目录 | 新增测试 |
| `tests/test_credentials.py` | 验证失败保护与来源审计 | 注入部分写入/回读/清理故障，检查副本、旧账本迁移和 SDK 模拟请求 | 新增测试 |
| `tests/test_workflows.py` | 验证私有仓库发布策略及两套模板 | YAML 解析、触发器与权限、固定 Actions、无发布步骤、模板字段 | 新增测试 |
| `tests/windows_vault_smoke.py` | Mock 无法证明 Windows 后端实际行为 | 以随机专属项验证真实替换、旧重复项清理、删除和最终清理 | 独立 Windows 实测 |
| `README.md` | 让安装与使用说明匹配当前实现 | 更新环境开关、目录选择、矩阵及验收入口 | 仅文档 |
| `SECURITY.md` | 明确凭据和文件边界 | 记录替换过程、实际字节与蒙版限制 | 仅文档 |
| `UPSTREAM.md` | 保持上游出处及准确的发布说明 | 记录首轮、本轮分支与 Release 状态 | 仅文档 |
| `CHANGELOG.md` | 记录本轮变更 | 增加兼容性、凭据和 CI 条目 | 仅文档 |
| `docs/CLIENTS.md` | 区分桌面配置、权限和超时 | 更新 Google 与 AWS 来源，列出零费用实机验收步骤 | 仅文档 |
| `docs/COSTS.md` | 解释新账本字段 | 列出来源取值及旧记录的含义 | 仅文档 |
| `docs/VERIFICATION.md` | 保留首轮历史证据 | 增加指向当前验收的链接 | 仅文档 |
| `docs/MODELS.md` | 给使用者可核查的模型参数依据 | 逐 ID 列出支持、限制、未知项与官方来源 | 新增文档 |
| `docs/ROUND2.md` | 完成 A–F 交付 | 记录文件清单、判断依据及实测边界 | 新增文档 |

`.python-version` 继续指定 3.12。两份客户端模板的字段与当前资料一致，新增的测试直接解析模板并检查差异。仍需客户端的实际导入结果才能验证桌面版本。历史 Claude 配置辅助函数、对应回归测试及旧目录识别保留，私有 CLI 不提供注册或卸载客户端的入口。[客户端核验](CLIENTS.md)

## B. 模型兼容性

10 个精确 ID 的尺寸、质量、input_fidelity、背景、输出、首图蒙版和输入图像列在专项表中。1.5 可显式 low/high，1 mini 仅 low，2 系列在本项目省略该字段。2.5/2.6 可显式调节保真度的能力标为未知。不可用组合在文件读取、预算预留和发出图像请求前拒绝。`latest` 也先过滤本地的兼容候选，待编辑字节核验后才查模型目录。专用测试对文件、客户端与账本入口加了失败哨兵，并检查成功编辑的精确载荷。[逐模型矩阵与官方来源](MODELS.md)

## C. API Key 安全结果

默认读取当前 Windows 用户的 Credential Manager。只有凭据库成功返回空值且 `OPENAI_IMAGE_MCP_ALLOW_ENV_API_KEY=1` 时才允许读取进程的 `OPENAI_API_KEY`。读取异常会终止请求。账本保存实际来源类别，升级前的记录保留空值。显式允许回退时，已保存的 Key 仍优先。

替换期间在进程内保留原值。Windows 在同一目标写入新值，再读回、清除旧版复合目标并复核主项。新值写入失败、写后抛错、返回错误值、短暂读失败、清理失败均有故障注入测试。可以恢复时，测试检查恢复后的实际内容和副本数量。后端持续拒绝恢复时会返回“恢复未能核验”的错误，需所有者检查凭据库。恢复路径没有明文临时文件。

对两个 Python 版本分别运行真实 WinVault 测试。每次仅使用随机测试目标及其复合名，先验证两者均不存在，写入合成值、原位替换，再用锁定的旧后端重建重复项，验证升级后只余主项。删除后在 finally 中复查两个精确目标均不存在。整个测试没有读取生产条目。

## D. 测试结果

| 环境 | 上轮 168 项 | 本轮新增 111 项 | 完整套件 | 另行执行的真实凭据测试 |
| --- | --- | --- | --- | --- |
| Windows 11，CPython 3.12.16，SQLite 3.54.1 | 168/168 | 111/111 | 279/279 | 通过，清理通过 |
| Windows 11，CPython 3.13.9，SQLite 3.50.4 | 168/168 | 111/111 | 279/279 | 通过，清理通过 |

两套环境使用同一锁文件，含 pywin32 312、pywin32-ctypes 0.2.3、keyring 25.7.0、Pillow 13.0.0、MCP 2.3.0、OpenAI Python 3.51.0。完整回归包含本地路径、NTFS 联接和硬链接、Pillow 解码与预览、模板生产入口、stdio 工具发现、并发预留和超时重连。付费路径全用 Mock，实际 OpenAI 请求数为 0，真实消费 **0 USD**。无失败或跳过。旧 Windows 文件符号链接特权问题及上轮 WSL 验证见 [首轮记录](VERIFICATION.md)。

## E. GitHub 准备情况

独立私库可以直接使用此 CI。所有分支 push、目标 main 的 PR、手动派发均运行 Windows 双版本矩阵。Actions 固定为既有 checkout 与 setup-uv 的完整提交，token 仅有 contents:read。自动 Release 工作流已删除，版本辅助脚本仅计算版本与文案。可执行逻辑没有上游仓库名称条件，MIT License 与上游一致。

归档只取本轮本地提交的跟踪文件。检查覆盖配置模板、用户路径、常见访问令牌格式、私钥块、图片、日志、SQLite、虚拟环境和 Git 元数据。仓库只包含占位配置、合成数据及负例测试。GitHub 托管的 CI 留待获准推送后的首次运行。分支为 `codex/round2-compatibility-hardening`，完整提交 SHA 随 ZIP 交付；在仓库可执行 `git rev-parse HEAD`。本轮未执行 push 或创建远端仓库。

## F. 结论与实机边界

1. **可以进入双客户端零费用实机接入。** 两套配置可启动同一安装入口并发现七个工具。桌面程序本身的导入、审批弹窗、预览、长任务超时及取消需要在各自版本实测。[实机步骤](CLIENTS.md)
2. **可以上传经检查的源码到 GitHub Private Repository。** 仓库创建与上传仍需所有者授权。MIT 声明随包保留。
3. **本轮范围没有已知未解决的 P0。** 官方未明确的显式参数采取本地拒绝策略；真实云端逐模型行为、账户可见模型与赠金抵扣留待授权后验证。
4. **真实请求前**，先保持预算为零，确认两端使用同一 Windows 用户和同一可执行文件，能读取相同预算与账本。核对付费工具审批、专用输入/输出目录、项目 Key 归属、官方计费及本地单次/日/月限额，再由所有者明确授权首次真实请求。蒙版和参考图编辑还需所有者选择允许未知输入成本。发生客户端超时先查原 UUID。
5. **可延后**逐模型质量对比、云端逐笔对账、未确认模型能力、托管 CI 的首次实跑及自动发布。独立源码交付不依赖这些事项。
