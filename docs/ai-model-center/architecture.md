# AI 模型接入中心：架构说明

## 1. 目标与边界

- 平台**不卖模型、不绑定模型、不替客户承担模型费用**。
- 客户自填 `API Key / Base URL / Model ID`，可用一家模型完成全部受支持能力，第二家仅作为可选备用。
- 平台负责：统一接入、能力检测、任务路由、费用控制、故障处理、数据安全、调用审计。
- 平台不负责：提供共享 Key、代付费用、保证某家服务商永久免费、保证某个型号在客户所在地区可用。

## 2. 分层

```
前端「AI 模型接入中心」AiModelCenter.vue
        │  /api/ai/models/*
        ▼
routers/ai_models.py           权限 ai:model:view / ai:model:manage，审计
        │
        ├── ai_models/service.py        配置 CRUD、连接测试、能力落库、预算与用量
        ├── ai_models/router.py         统一任务路由、主备切换、调用留痕
        ├── ai_models/capabilities.py   真实能力探测
        ├── ai_models/adapters.py       Provider Adapter（OpenAI 兼容 / Gemini / Anthropic）
        ├── ai_models/crypto.py         API Key 加密与脱敏
        ├── ai_models/ssrf.py           自定义 Base URL 防护
        └── ai_models/catalog.py        服务商目录、能力清单、任务清单（数据而非逻辑）
                │
                ▼
        既有 AI 调用点：ai_service（问答）、vision（图片）、doc_import（分类/映射）
```

关键点：**业务代码不认识厂商**。业务层只调用 `ai_models.router`，由 Adapter 负责协议差异；
新增一家服务商 = 目录加一条记录（必要时加一个 Adapter）+ 测试，不改 ERP 业务逻辑。

## 3. 数据模型

| 表 | 作用 | 关键约束 |
|---|---|---|
| `ai_provider_configs` | 服务商 / Base URL / 加密 Key / 自定义请求头 | 按 `tenant_id + provider_key + base_url` 复用 |
| `ai_model_configs` | Model ID、主力/备用、费用状态与单价、超时 | 默认最多 2 条启用 |
| `ai_model_capabilities` | 能力 × 状态 × 详情 × 耗时 | `uq_ai_model_capability(model_config_id, capability)` |
| `ai_model_health_checks` | 连接测试流水 | 失败原因分类 |
| `ai_task_routes` | 任务 → 所需能力 / 工具开关 / 允许切换 / 超时 | `uq_ai_task_route_key` |
| `ai_budget_policies` | 调用与费用上限、切换策略 | 按 `tenant_id` 唯一 |
| `ai_usage_records` | 每次调用的 token / 费用 / 来源 / 切换标记 | 与 `request_id` 对应 |
| `ai_fallback_events` | 切换事件（含被拒绝的切换） | `allowed` 区分切换与否 |

复用而非新建：工具执行审计仍写 `ai_action_logs` 与 `audit_logs`；权限沿用 RBAC；
文档解析仍是 `openpyxl/python-docx/pypdf`，模型只做语义补充。

## 4. 一次调用的完整链路

1. 业务调用 `router.run(db, task_key, ModelRequest(...))`。
2. 读取任务规则（能力要求、是否允许工具、是否允许切换、超时）。
3. 取客户已启用模型（主力优先），逐个检查能力是否 `SUPPORTED`。
4. 逐项检查预算：零费用策略、禁止付费、日/月调用上限、日/月费用上限、任务级费用上限。
5. Adapter 组装请求 → 传输层（关闭重定向）→ 解析统一结果。
6. 记录 `ai_usage_records`（token、费用、来源、耗时、错误分类）。
7. 失败且属于服务故障类（超时/网络/5xx/限流）时，按策略决定是否切备用；
   费用/授权/能力类错误写 `ai_fallback_events(allowed=false)` 并停止。
8. 成功结果返回业务层；业务层再做自己的校验（例如文档解析仍走结构校验与本地规则交叉）。

## 5. 与既有模块的兼容策略

- 问答链路：DB 里存在启用模型 → 走 Router；否则仍用 `.env` 的 `LLM_API_KEY` 旧通道。
- 视觉识别 / 文档分类 / 字段映射：先尝试 Router（要求对应能力已验证），失败或未配置 → 回落旧通道；
  旧通道也不可用时，返回明确提示或降级为本地规则，绝不伪造结果。
- `/api/ai/status` 保留 `llm_enabled` 与 `mode` 字段，新增 `model_center` 子结构，老前端不受影响。

## 6. ERP 确定性计算与模型的边界

模型只做：理解自然语言、解析文档、识别图片、抽取结构化信息、解释结果、总结异常、提建议。
以下一律由 ERP 计算：库存与可用库存、采购数量、MRP、BOM 用量、产能、排程、交期、
成本、应收应付、金额、税务、出入库、审批。模型输出不写库，工具调用经注册中心（L1–L4）。
