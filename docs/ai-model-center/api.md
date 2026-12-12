# AI 模型接入中心 API

前缀：`/api/ai/models`。所有接口都需要登录，并按权限校验：

- `ai:model:view`：查看状态、列表、目录、用量、日志、切换事件、预算、任务规则
- `ai:model:manage`：添加、修改、删除、测试、设为主力/备用、保存预算与任务规则

默认只有 `admin`（`*` 权限）可访问；可通过角色配置授予其他角色只读权限。

## 1. 目录与状态

### `GET /api/ai/models/catalog`

返回服务商目录、能力清单、能力状态枚举、费用状态、切换模式、费用来源、任务清单。

### `GET /api/ai/models/status`

```json
{
  "configured": true,
  "enabled_count": 1,
  "mode": "single",
  "primary": { "id": 1, "model_id": "deepseek-chat", "role": "primary", "capabilities": [ ... ] },
  "backup": null,
  "models": [ ... ],
  "budget": { "fallback_mode": "service_only", "allow_paid": true, "require_free_only": false },
  "usage": { "today": {"calls": 3, "cost": 0.0}, "month": {"calls": 12, "cost": 0.0} },
  "tasks": [ { "task_key": "ai.chat", "required_capability": "text", "allow_tools": true } ],
  "max_enabled_models": 2,
  "blocking_reasons": ["未配置任何 AI 模型：…"]
}
```

## 2. 模型配置

### `GET /api/ai/models`

模型列表，含每个模型 10 项能力的当前状态（Key 已脱敏）。

### `POST /api/ai/models`

```json
{
  "provider_key": "deepseek",
  "model_id": "deepseek-chat",
  "display_name": "DeepSeek Chat",
  "api_key": "sk-...",
  "base_url": "",
  "role": "primary",
  "fee_status": "UNKNOWN",
  "input_price_per_1k": 0.001,
  "output_price_per_1k": 0.002,
  "price_source": "user",
  "timeout_seconds": 45,
  "verify": true
}
```

- `verify=true`：保存后立即做真实能力探测（默认开启，约 6 次小请求）。
- 默认最多 2 个启用模型，超出返回 400。
- 新增主力模型会自动把原主力降为备用。

### `PATCH /api/ai/models/{id}`

可改：`api_key`（留空不改）、`base_url`（仅自定义服务商）、`display_name`、`role`、`enabled`、
`fee_status`、`fee_note`、单价、`context_window`、token 上限、`timeout_seconds`、`extra_headers`。

### `DELETE /api/ai/models/{id}`

删除配置与凭证，返回 `usage_records_kept`（保留的审计流水条数）。

### `POST /api/ai/models/{id}/test`

重新执行连接测试 + 能力探测，返回 `ok` 与最新能力列表。

### `POST /api/ai/models/{id}/role?role=primary|backup`

设为主力或备用；设为主力时原主力自动降为备用。

## 3. 用量、预算与任务规则

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/usage?days=30` | 今日/本月调用与费用、按模型/任务聚合、被拦截次数、切换次数 |
| GET | `/logs?limit=50&status=&task_key=` | 调用流水（token、费用、来源、耗时、错误、是否切换） |
| GET | `/fallbacks?limit=50` | 主备切换事件（含被拒绝的切换与原因） |
| GET | `/budget` | 预算与切换策略 |
| PUT | `/budget` | 保存预算与切换策略 |
| GET | `/tasks` | 任务路由规则 |
| PUT | `/tasks/{task_key}` | 修改任务规则（工具开关、是否允许切换、超时、任务费用上限、启用） |

## 4. 相关既有接口

- `GET /api/ai/status`：新增 `model_center` 子结构（`configured / enabled_count / mode / primary / backup / blocking_reasons`）。
- `POST /api/ai/chat`：模型可用时走任务路由，不可用时自动回落规则引擎。
- `GET /api/ai/actions`、`POST /api/ai/actions`：工具调用与 L1–L3 分级审计（未改动）。

## 5. 错误码约定

| HTTP | 场景 |
|---|---|
| 400 | 参数非法、Base URL 不安全（SSRF）、超出 2 个启用模型、未填 Key |
| 401 | 未登录 |
| 403 | 缺少 `ai:model:view` / `ai:model:manage` |
| 404 | 模型或服务商不存在（含跨租户访问） |
