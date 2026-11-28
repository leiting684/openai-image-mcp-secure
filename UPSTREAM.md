# 上游来源

| 项目 | 固定基线 |
| --- | --- |
| 来源 | [rogadev/openai-image-mcp](https://github.com/rogadev/openai-image-mcp) |
| 分支 | `main` |
| Commit | [c65b788410b56c2cbb27997b74eec0272a190ae9](https://github.com/rogadev/openai-image-mcp/commit/c65b788410b56c2cbb27997b74eec0272a190ae9) |
| 许可证 | MIT，Copyright (c) 2026 Ryan Roga，完整声明在 [LICENSE](LICENSE) |
| 首轮本地基线 | `codex/secure-image-mcp`，`bf7dcba` |
| Round 2 分支 | `codex/round2-compatibility-hardening` |

审查时工作区已有其他项目。该项目在新目录独立克隆，原上游分支工作区干净，保留全部 Git 历史。上游以 Python、uv、MCP SDK、OpenAI SDK、Pillow、keyring 实现本地 stdio 服务，有三项 MCP 工具和 115 项测试。基线全部通过。

本分支沿用上游的包名、入口、请求选项、模型发现、文件格式校验、全尺寸输出、预览、修订命名及管理命令中的密钥流程。新增代码集中在 policy、files、pricing、ledger、billing 和独立价格配置。私有版本的所有者设置位于 LocalAppData，Windows 凭据另有命名。私有分支已移除自动发布工作流，CI 使用只读权限在 Windows 两个 Python 版本上执行。[变更记录](CHANGELOG.md)

比较整套补丁和原版文档可在仓库根目录运行以下命令。

```powershell
git diff --stat c65b788410b56c2cbb27997b74eec0272a190ae9 HEAD
git show c65b788410b56c2cbb27997b74eec0272a190ae9:README.md
```
