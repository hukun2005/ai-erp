# 能力自动检测

## 1. 四种状态

| 状态 | 含义 | 界面表现 |
|---|---|---|
| `SUPPORTED` | 已通过真实测试 | 绿色，可用于依赖该能力的任务 |
| `UNSUPPORTED` | 已确认不支持 | 灰色，明确提示该功能不可用 |
| `UNKNOWN` | 尚未验证 | 黄色，不允许执行依赖该能力的任务 |
| `FAILED` | 测试失败 | 红色，附带失败原因（鉴权/额度/网络等） |

硬规则：**能力只能由探测写入**。模型能聊天不代表能看图、能调工具、能输出 JSON；
任务路由只认 `SUPPORTED`，未验证一律不放行。

## 2. 探测项与判定方式

| 能力 | 探测请求 | 判定 |
|---|---|---|
| `text` 文本理解 | 单轮「只回复 OK」 | 有内容 → SUPPORTED；接口 2xx 但空内容 → FAILED |
| `multi_turn` 多轮 | 三轮对话（记住 7 → 追问 +1） | 回答含 8 → SUPPORTED，否则 UNSUPPORTED |
| `image_input` 图片 | 1×1 PNG data URI + 「主色调是什么」 | 成功接收 → SUPPORTED；400 且提到 image/vision → UNSUPPORTED |
| `structured_output` 结构化 | `response_format=json_object` + 要求输出 JSON | 能解析为对象 → SUPPORTED，否则 UNSUPPORTED |
| `tool_calling` 工具调用 | 下发 `ping_probe` 工具并要求调用 | 返回 tool_calls → SUPPORTED，未返回 → UNSUPPORTED |
| `long_context` 长文本 | 约 4K 字输入 + 定位问题 | 成功 → SUPPORTED；长度类 400 → UNSUPPORTED |
| `embedding` 向量 | `{base}/embeddings` | 200 且有向量 → SUPPORTED；400/404/405 → UNSUPPORTED |
| `file_input` 文件 | 不做自动探测 | 固定 UNKNOWN，说明「各厂商文件接口差异大，优先用 ERP 本地解析」 |
| `streaming` 流式 | 不做自动探测 | 固定 UNKNOWN，说明当前以非流式为主 |
| `error_handling` 错误分类 | 不伪造错误请求 | 固定 UNKNOWN，错误分类在真实调用链路中实时判定 |

## 3. 快速失败，不打无用请求

先探测 `text`。若文本都不通（鉴权失败、额度不足、网络不可达），其余能力统一标记 `FAILED`
并写明「文本连通测试未通过：…」，不再逐项轰炸客户账户。

## 4. 能力与 ERP 功能的映射

| ERP 功能 | 前置能力 | 能力不足时的处理 |
|---|---|---|
| AI 经营问答 / 洞察解读 / 排程解释 | `text` | 退回内置规则引擎，功能仍在 |
| 文档智能分类 / 字段映射 | `structured_output` | 使用本地关键词与别名规则，并提示「AI 暂不可用」 |
| 单据图片识别 | `image_input` | 提示不可用；可用现有 OCR 组件或手工录入 |
| AI 自动化 / 工具调用 | `text` + 工具注册中心校验 | 工具清单按角色过滤，写操作仍需 L3/L4 审批 |

## 5. 结果持久化

- 每次探测写 `ai_model_capabilities`（一条能力一行，含 detail 与耗时）与 `ai_model_health_checks`。
- 界面「测试连接」按钮可随时重测；重测覆盖旧结论并刷新 `last_test_at`。
- 能力结论不做版本猜测：换模型、换 Base URL、换 Key 后建议重新测试。

## 6. 已知限制

- 部分服务商把「不支持图片」返回成 500 或 200+空内容，此时判断为 `FAILED` 而非 `UNSUPPORTED`（宁可保守）。
- `file_input` / `streaming` 不做自动探测，因此不会显示 SUPPORTED；这是有意的保守设计。
- 探测会消耗少量 token，属正常调用费用（由客户自己的 Key 承担），界面上有说明。
