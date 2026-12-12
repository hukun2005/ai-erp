# AI 模型接入中心：最终验收报告

- 分支：`feature/ai-model-center`
- 基线：`main @ ba7b5ae`
- 交付内容：客户自主选择 AI 模型 + 全球多供应商统一接入 + 最多双模型智能路由 + 零平台 API 成本

## 一、验收清单（对照任务书第二十二节）

| 验收项 | 结论 | 证据 |
|---|---|---|
| 客户可以只接入一家模型 | 通过 | 单模型测试 `test_single_model_is_enough`；界面 `mode=single` 显示「已可完整使用 AI 功能」 |
| 客户可以选择任意已适配服务商 | 通过 | 目录 11 家 + 自定义；`test_catalog_lists_providers_without_forcing_a_brand` |
| 不强制使用 Qwen / GLM | 通过 | 目录为数据表，任务逻辑不出现任何品牌判断 |
| 支持客户自定义模型服务商 | 通过 | `custom` + OpenAI 兼容 adapter；`test_custom_public_endpoint_is_allowed` |
| 最多支持两家启用模型 | 通过 | 服务端 `MAX_ENABLED_MODELS=2`；`test_third_enabled_model_is_rejected` |
| 可以指定主力模型 | 通过 | `POST /api/ai/models/{id}/role`；`test_switching_primary_demotes_previous_one` |
| 可以选择是否启用备用模型 | 通过 | 第二模型可选；`fallback_mode=never` 时 `test_fallback_disabled_by_policy` |
| 模型能力经过真实检测 | 通过 | 探测走真实请求；`test_connection_test_records_real_capabilities` |
| 图片功能只用具备能力的模型或现有 OCR | 通过 | 能力未验证时视觉任务直接拦截且不发请求；`test_capability_gap_blocks_task_without_calling_model` |
| 文件解析优先复用 ERP 现有组件 | 通过 | Word/Excel/CSV 仍走 `doc_import/parsers`，模型只做分类与映射 |
| 现有 AI 功能通过统一路由入口调用 | 通过 | 问答、视觉、文档分类、字段映射均接入 `ai_models.router` |
| 不允许未授权的模型调用 | 通过 | 无启用模型即不可用；权限 `ai:model:view/manage`；`test_model_center_requires_permission` |
| 不允许未经授权产生额外费用 | 通过 | 零费用策略 / 禁止付费 / 预算上限三重校验 |
| 免费额度耗尽不自动切收费模型 | 通过 | `test_quota_exhausted_stops_instead_of_switching`（备用模型零请求） |
| API Key 安全加密 | 通过 | HMAC-SHA256 流加密 + 认证标签；`test_api_key_is_encrypted_and_never_returned` |
| 不同企业数据与 Key 隔离 | 通过（单企业独立库） | 所有查询按 `tenant_id` 过滤；`tenant_id` 列已预留 |
| 自定义 Base URL 具备 SSRF 防护 | 通过 | 私网/localhost/元数据/异常端口/内网 DNS 5 组用例 |
| 模型失败不阻塞 ERP 基础业务 | 通过 | `test_erp_falls_back_to_rules_when_model_fails`、`test_no_model_means_ai_unavailable_but_erp_works` |
| AI 不直接写数据库 | 通过 | 路由只返回文本/工具调用；写操作走原业务服务与审批 |
| AI 工具调用经过正式权限与业务服务 | 通过 | 复用 `ai/tools` 注册中心与 L1–L3 审计（未改动，回归通过） |
| 预算与调用日志准确 | 通过 | `ai_usage_records`（token/费用/来源）+ `ai_fallback_events` |
| CI 真实通过 | 见 PR | 后端测试 / Python 3.8 / 前端构建 / Win7 前端构建 / 桌面检查 |
| Windows 构建真实通过 | 见 PR（Win7 实机未做） | `docs/ai-model-center/windows-compatibility.md` |
| 没有未经说明的功能回归 | 通过 | 既有 AI/OCR/文档导入用例全部重跑通过 |

## 二、交付物

| 文档 | 位置 |
|---|---|
| 仓库审计报告 | `AI_MODEL_PROVIDER_IMPLEMENTATION_AUDIT.md` |
| 架构说明 | `docs/ai-model-center/architecture.md` |
| 服务商与协议清单 | `docs/ai-model-center/providers-and-protocols.md` |
| 能力检测说明 | `docs/ai-model-center/capability-detection.md` |
| 路由 / 切换 / 费用 | `docs/ai-model-center/routing-fallback-cost.md` |
| 密钥安全与 SSRF | `docs/ai-model-center/security-keys-ssrf.md` |
| API 清单 | `docs/ai-model-center/api.md` |
| 测试报告（单/双/自定义/费用/故障） | `docs/ai-model-center/testing-report.md` |
| Windows 兼容性 | `docs/ai-model-center/windows-compatibility.md` |
| 限制与后续计划 | `docs/ai-model-center/limitations.md` |

## 三、代码变更概要

新增：

- `backend/app/ai_models/`：`crypto` / `ssrf` / `catalog` / `adapters` / `capabilities` / `service` / `router`
- `backend/app/routers/ai_models.py`：15 个接口
- `backend/app/models.py`：8 张表
- `backend/tests/test_ai_model_center.py`：29 个用例
- `frontend/src/views/AiModelCenter.vue` + 路由 + API 封装

修改（最小面）：

- `services/ai_service.py`：问答优先走 Router，旧 `.env` 通道保留
- `services/vision.py`：先 Router 再旧通道，提示文案兼容旧断言
- `services/doc_import/classifier.py`、`mapping.py`：同上，保留本地规则
- `routers/ai.py`：`/status` 新增 `model_center` 字段
- `permissions.py`：新增 `ai:model:view` / `ai:model:manage`
- `main.py`：注册新路由

## 四、尚未完成 / 需客户参与

1. 真实厂商 Key 的端到端计费调用需客户自行完成（平台不持有客户凭证），步骤见测试报告第 6 节。
2. Gemini / Anthropic 原生协议未对真实端点验证。
3. Windows 7 SP1 实机验收未做（无设备），只提供静态审计与自动化测试结论。
4. AI 任务队列（排队/取消/恢复/手动重跑）未实现，见 `limitations.md`。

## 五、产品原则复述

AI-ERP 不卖模型、不绑定模型、不替客户承担模型费用。平台提供可靠的接入、检测、路由与审计能力，
客户自己选择、自己授权、自己控制费用。
