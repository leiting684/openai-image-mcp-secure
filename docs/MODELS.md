# 图像模型与参数

核验日期为 2026-11-28。下表适用于直接 Images API 的栅格生成与 multipart 编辑。服务用精确模型 ID 同时匹配能力表、价格表及所有者白名单。模型目录可列出其他 ID；开放调用前需要单独核实它们的能力与价格。[生成接口](https://developers.openai.com/api/reference/python/resources/images/methods/generate) · [编辑接口](https://developers.openai.com/api/reference/python/resources/images/methods/edit) · [图像指南](https://developers.openai.com/api/docs/guides/image-generation)

| 精确模型 ID | 尺寸 | quality | 编辑时可显式发送的 input_fidelity | background | output_format | 编辑 mask | 编辑图片输入 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `gpt-image-1-mini` | 标准 | 基础 | low | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-1.5` | 标准 | 基础 | low / high | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2` | 自定义 | 基础 | 省略 | 自动 / 不透明 / 透明（透明预览） | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2-2026-04-21` | 自定义 | 基础 | 省略 | 自动 / 不透明 / 透明（透明预览） | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2.5-flare` | 自定义 | 扩展 | 显式支持未知 | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2.5-flare-2026-09-08` | 自定义 | 扩展 | 显式支持未知 | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2.5-sunburst` | 自定义 | 扩展 | 显式支持未知 | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2.5-sunburst-2026-09-08` | 自定义 | 扩展 | 显式支持未知 | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2.6-flare` | 自定义 | 扩展 | 显式支持未知 | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |
| `gpt-image-2.6-sunburst` | 自定义 | 扩展 | 显式支持未知 | 自动 / 不透明 / 透明 | PNG/JPEG/WebP | 首图 PNG 蒙版 | 1–16 张栅格图 |

- **尺寸**。标准为 `auto`、`1024x1024`、`1536x1024`、`1024x1536`。自定义组另接受宽高均为 16 的倍数、最长边 ≤3840、宽高比介于 1:3 与 3:1、总像素介于 655,360 与 8,294,400 的尺寸，包含边界。横图与竖图均可。2 与 2.5 的大图有实验性说明，保留满足规则的尺寸。2.6 的指南给出相同范围。[尺寸与早期模型](https://developers.openai.com/api/docs/guides/image-generation) · [图像提示指南](https://developers.openai.com/api/docs/guides/image-prompting?model=gpt-image-2.6)
- **质量与背景**。基础质量为 `auto/low/medium/high`，扩展增加 `xhigh/max`。背景取 `auto/opaque/transparent`，透明输出仅限 PNG 或 WebP。表中的格式是本项目开放的格式。GIF、SVG、流式部分图、压缩率、markup 等扩展均未开放。[输出选项](https://developers.openai.com/api/docs/guides/image-generation#customize-image-output)
- **编辑保真度**。所有模型都接受工具的 `auto`，SDK 载荷中完全省略该字段。1 mini 仅允许显式 low，1.5 允许 low/high。2 要求省略。2.5/2.6 在编辑参考中未列为可显式调节，本地仅接受 auto。未知 ID 和未经确认的组合在本地返回错误。[input_fidelity 参数](https://developers.openai.com/api/reference/python/resources/images/methods/edit)
- **张数与文件**。API 的 n 为 1–10，项目在生成和编辑中取 1–4，并服从更低的所有者上限。每张输入为 PNG/JPEG/WebP，小于 50 MB。参考图合计最多 100 MiB。可附一张小于 4 MB、支持透明度且与首图同尺寸的 PNG 蒙版，完全透明的区域指示编辑位置。项目按十进制 MB 检查严格上限。HTTP 参考给 GPT Image 通用上限 16 张，2.6 官方 multipart 示例展示多图，Python 参数说明未逐一重复所有新型号的数量上限。本项目限制为 16 张，逐型号的云端边界尚无实测。蒙版取 multipart 端点更严格的限制。[HTTP 编辑参考](https://developers.openai.com/api/reference/resources/images/methods/edit) · [multipart 编辑参考](https://developers.openai.com/api/reference/python/resources/images/methods/edit)
- **模型选择**。精确 ID 在本地校验，无须联网查目录。`latest` 在本地先排除无法承接本次请求的模型，再从可见且允许的候选中选择；模型目录 API 出错时沿用所有者清单里首个兼容候选。每次付费请求只发送一次。SDK 的自动重试已关闭。换 Key 后可在允许联网时用 `list_image_models` 刷新进程内的目录缓存。可见的 `chatgpt-image-latest` 缺少本地独立核价与固定能力保证。已退役的 GPT Image 1 和 DALL-E 系列也未开放。[模型枚举与退役说明](https://developers.openai.com/api/reference/python/resources/images/methods/edit)
