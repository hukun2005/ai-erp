# AI 工具风险元数据与执行保护（PR-D1）

> 基线：`main` `1168d2a`
> 本轮范围：统一 `Tool` 的风险、审批、超时、审计规则和输出 Schema 元数据；实现“需审批工具不能自动执行 → 写入 L3 待审批记录 → 人工批准后按审批单执行一次”的工具注册表通道；不新增业务写工具。
> 结论：工具风险、待审批记录和审批后执行器已在注册表层实现，但尚未接入 `AutonomousTask` 任务链，也尚未给真实业务写工具开放高风险能力。

## 1. 修改

### 1.1 `Tool` 统一元数据

`backend/app/ai/tools/base.py` 的 `Tool` 新增：

| 字段 | 默认值 | 用途 |
|---|---|---|
| `risk_level` | `low` | `low/medium/high`；高风险必须 `requires_approval=True` |
| `auto_executable` | `true` | 是否允许模型自动执行 |
| `requires_approval` | `false` | 是否需要人工确认 |
| `timeout_seconds` | `15` | 工具调用超时约束 |
| `audit_rule` | `tool_call` | 审计留痕分类 |
| `output_schema` | 通用 object | 工具输出结构描述 |

`Tool.schema()` 现在向前端/模型暴露以上字段；`effective_auto_executable` 会强制把 `requires_approval` 或 `high` 风险工具标记为不可自动执行。

### 1.2 执行器保护

`backend/app/ai/tools/registry.py`：

- 在权限检查之后、参数校验之前，检查 `effective_auto_executable`。
- 不可自动执行的工具直接返回 `approval_required`，不会调用 handler。
- 被阻断的工具尝试也会写入 `ai_action_logs`：按未知动作进入 **L3 / pending_approval**，记录工具名、参数、用户、角色，返回审批记录编号；写日志失败也不能放行工具。
- 工具调用审计详情增加风险等级和审计规则。
- `POST /api/ai/tools/run` 新增可选 `approval_log_id`；带审批单时调用 `execute_approved`。
- `execute_approved` 必须同时匹配：L3、`approval_status=approved`、`status=approved`、同一用户、同一工具、同一参数；执行前仍重新校验当前权限和参数。
- 审批记录只能使用一次：成功后状态改为 `success`，再次使用返回 `approval_not_available`；执行失败改为 `failed`。
- 审批单参数/工具/用户不匹配时不会调用 handler。

### 1.3 测试

新增 `backend/tests/test_ai_tool_risk.py`：

- 现有工具 schema 暴露风险、审批、超时、审计规则和输出结构。
- 高风险工具必须要求审批；非法风险等级与非法超时时间被拒绝。
- 注册表中需审批的工具执行返回 `approval_required`，handler 不执行。
- 需审批工具被阻断时写入 L3 `pending_approval` 的 `AiActionLog`，参数、工具名与用户可追溯。
- 管理员批准后，同用户以完全相同的工具/参数和 `approval_log_id` 执行成功一次；参数不匹配、重复使用均被拒绝且 handler 不执行。

回归：

- `test_ai_tool_risk.py` + `test_ai_assistant.py` + `test_ai_security.py`：34 passed（89.50s）

## 2. 当前工具风险状态

现有工具全部为只读/预览类，默认 `risk_level=low`：

- 查询类工具（库存、订单、客户、应收等）：只读。
- `propose_sales_order`：只产生预览与待确认草稿，仍标记为只读；真正落库由用户确认后走 REST 订单接口。
- 当前没有写库型 AI 工具；因此本轮没有高风险工具被错误开放。

## 3. 尚未完成

1. 审批后执行器已实现，但只覆盖工具注册表通道；尚未与 `AutonomousTask` 任务中心连接，尚未有真实业务高风险写工具接入。
2. `timeout_seconds` 尚未在同步执行器中强制执行；写工具接入时需使用统一任务队列/超时控制。
3. `output_schema` 目前是通用 object；各工具尚未逐一声明精确输出结构。
4. 需要与 `AutonomousTask` 任务中心对接：AI 生成动作 → 待确认任务 → 用户批准 → 统一执行 → 审计。
5. 需要补 AI 工具调用与任务日志的统一 request_id/用户 ID/单据 ID 关联；审批记录尚缺过期时间策略。

## 4. 结论

本轮把“工具必须声明风险、需审批工具不能自动执行、人工批准后按审批单执行一次”的注册表护栏落地，属于 AI 工具统一基础设施的第一步；与 `AutonomousTask` 的任务执行链仍需后续 PR。
