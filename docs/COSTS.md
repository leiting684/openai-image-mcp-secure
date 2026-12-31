# 费用、预算和对账

## 共享额度和客户端额度

顶层额度控制三个客户端的合计消费。`client_limits` 可为 `antigravity`、`amazon_quick` 或 `dsh` 单独设限。例如 `"client_limits": {"amazon_quick": {"daily_usd": "5"}}` 表示 Quick 当天最多占用 5 美元，同时所有客户端合计受顶层每日预算约束。省略的字段继承共享值，0 表示没有可用容量。当前客户端填入比共享上限更大的数值时，共享上限仍生效。

发送前，同一 SQLite 事务核对两组限额，在一个请求 UUID 下预留一次。预留金额取共享和当前客户端两者的较低单次上限。未结清的预留同时占用两组容量；已结算金额按请求归属汇总。历史 `amazon-quick` 和新标签 `amazon_quick` 一同计入 Quick。配置专属额度后，付费请求须通过带已知客户端标签的启动入口。`get_budget_status` 顶层显示合计，`client_budget` 显示当前客户端的额度和用量。`estimate_image_cost` 使用与发送相同的双层准入规则。

## 调用前

`estimate_image_cost` 在本地使用与发送入口相同的报价、白名单、预算和计数规则。预估结果反映查询当时的容量，发送时会在独立事务内重新检查。金额全部为 USD，SQLite 使用整数 nano-USD。

例如，`{"model":"gpt-image-2.6-flare","size":"1024x1024","quality":"low","n":1,"prompt":"A猫"}` 的图像输出估价为 **0.02469 USD**。官方计算器显示该规格为 823 个**估算**输出 token，按每百万 30 USD 计算。提示词占 4 个 UTF-8 字节，本地按每个字节预留一个文本 token 的规划值，加上 0.00002 USD，得到 0.02471 USD。实际文本 token 须看响应。未提供提示词时采用 32,000 个字符、每字符最多 4 字节的规划值；多图按张计入文本余量。[官方计算器](https://developers.openai.com/api/docs/guides/image-generation#calculating-costs)

2、2.5、2.6 系列使用官方计算器的尺寸、质量与舍入规则；1.5 和 1 mini 使用官方列出的每图输出估价。尺寸或质量取 `auto` 时，显示可选范围内的保守输出估值。输入图像的尺寸和编码字节数不足以推出当前模型的计费 token。带参考图或蒙版时总价为 `unknown`，仍返回可估的输出费用。未核价的模型始终拒绝。模型 ID、计费维度、价格单位、核验日、来源和本地价格快照的启用时间集中在一个文件。更新时应保留旧版 Git 记录并重跑定价用例。[价格配置](../src/openai_image_mcp/prices.json) · [官方定价](https://developers.openai.com/api/docs/pricing#image-generation)

## 准入与结算

1. 图像工具校验输入、模型、允许的文件与数量。在即将调用 SDK 时用 `BEGIN IMMEDIATE` 开启写事务，检查单次、当日、当月预算及每日次数。全额预留本地单次上限后先提交，才发出一次 Images 请求。HTTP 调用期间释放 SQLite 锁。
2. 日、月均按请求开始时的 UTC 日期计算。每日次数包含已经发送或发送情况不明的图像请求。模型目录查询单独记为 metadata。新记录的 `key_source` 只保存来源类别。`credential_store` 表示系统凭据库，`environment` 表示显式环境回退，`interactive` 表示用户主动输入以联网验钥。升级前的行保留空值。所有尚未结清的预留会持续占用当前可用额度，包括跨天、跨月及进程重启。
3. 核对 SDK 的输入、输出、总 token 与明细之和，按模型单价加总。账本分别保留最初的预估、原始预留、仍占用的金额、usage 折算费用和人工核对费用。只在同一个 UUID 上结算一次。先持久化 usage，再保存图像，因此本地解码或写盘失败仍可查到费用。
4. 对于标准栅格图像，按文本输入、图片输入及图片输出分别计价。有独立文本输出费率的模型还需要输出分项。存在未知计费维度、缓存分项、SVG 作者用量、负数、类型异常或不一致的计数时，保留预留并转待核验。只保存 usage 中受支持的数值字段，异常字符串和未知字段名可能包含私密数据，会被舍弃。[生成响应](https://developers.openai.com/api/reference/python/resources/images/methods/generate) · [编辑响应](https://developers.openai.com/api/reference/python/resources/images/methods/edit)
5. 收到合理的 usage 时，按公开价格计算并释放多余预留。如果折算费用大于预留，会记录全额并停止新增付费请求，直到所有者完成对账。输入不明的编辑只有在所有者手动开启后才可发送。服务端可以限制本项目发起请求和预留容量；官方端点未提供本工具可设置的单请求美元封顶参数。已经发出的请求仍可能超过本地估价。
6. 新请求若收到 HTTP 400，仅当响应只含结构化的 `invalid_request_error`、可识别的图片参数和明确的参数校验错误码时，才自动解除该笔本地预占。原始预留、UUID 和调用次数保留，费用字段留空。状态码本身、自由文本和缺失的请求编号都不足以判断费用。旧记录不做追溯释放。超时、断线、含 usage 的异常响应及其他不确定错误继续待核验。

| 记录 | 含义与处理 |
| --- | --- |
| `settled / usage_based` | 响应用量完整，已按记录日期的标准公开费率计算。 |
| `rejected / parameter_rejected` | 参数校验被拒，已解除本地预占。可根据平台账单核实实际计费。 |
| `pending / unknown` | 可能在途、曾超时、发生 API 错误或进程退出。保留整笔预留。 |
| `review / estimated` 或 `review / unknown` | 已有响应，计费信息不足。可以返回图像，保留预留。 |
| `overrun` | 账面费用超过本次预留，阻止后续付费准入。 |
| `reconciled / owner_verified` | 所有者按平台记录录入金额，保留原始 usage 和折算值。 |
| `lookup_*` | 模型目录元数据请求，独立于图像消费次数。 |

`delivery` 描述本地交付；`status` 描述计费。使用 `get_usage(request_id)` 查看 `provider_id`（如有）和本地 UUID。SDK 发送 `X-Client-Request-Id` 便于关联。客户端提前超时或断开时，先查账本。具有相同 UUID 的再次调用会在本地拒绝。省略或更换 UUID 的调用会被当作新请求。

## 人工核对

在 Antigravity、Amazon Quick、DeepSeek Harness 或 WorkBuddy 的图像设置中点击 **预占管理**。Quick 的只读预览卡可改从 Windows 开始菜单打开 **Amazon Quick 图像设置**。更新代码后，已有的服务进程需要重新连接以加载新规则。

本机窗口列出共享账本中各客户端的待核验记录，包含早于本日或本月的预占。点击一行可复制 UUID 和已有的 OpenAI 请求编号。列表展示本机时间，预算按 UTC 归属。先核实平台费用，再输入该笔的完整美元金额，点击 **核对这笔…** 并确认。若已确认无费用，输入 `0` 并选择 **确认无费用并释放**。取消操作会保留原记录。出现其他窗口已核对或记录状态改变时，请刷新列表。

窗口会阻止核销可能仍在处理的请求。若服务异常退出且没有留下结束记录，请先核实进程已结束和真实费用，再使用下方命令。也可在项目根目录直接打开管理窗口。

```powershell
.\.venv\Scripts\python.exe -I -B -m openai_image_mcp.reservations
```

先确认该请求的进程已经结束或调用已经返回，再在目标组织核对 Usage、账单、时间、模型与请求编号。账单存在聚合或延迟时继续保留待核验。确认归属于该请求的金额后，由所有者在本机运行以下命令，将尖括号部分替换为实际值。只有已确认无费用时才填写 `0`。

```text
.venv\Scripts\python.exe manage.py reconcile <request-uuid> <verified-usd>
```

本地预算只覆盖本仓库共用此数据库的请求。组织或项目的消费限制由平台执行，实际效果取决于告警及硬限制的配置；组织 Credit grants 则记录赠金及有效期。标准费用不包含合同折扣、税费、赠金抵扣或其他程序的消耗。平台报表未必提供可匹配的逐请求账单。[平台消费限制](https://help.openai.com/en/articles/6614457-troubleshooting-api-usage-and-spend-limits) · [赠金与余额](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions)

## 存储

同一用户的两个服务进程使用 `%LOCALAPPDATA%\openai-image-mcp-secure\usage.sqlite3`。数据库采用 WAL、FULL 同步和事务。操作系统文件锁覆盖短暂的数据库连接与关闭阶段，兼容本机 Python 附带的 SQLite 3.50.4。SQLite 官方记录了部分旧版本在 WAL 写入与 checkpoint 并发时的缺陷。网络调用与文件解码均在锁外进行。应将状态目录放在本地磁盘；备份时关闭两个进程，保留整个状态目录。丢弃或更换账本会丢失历史预算依据。[SQLite WAL 说明](https://sqlite.org/wal.html)
