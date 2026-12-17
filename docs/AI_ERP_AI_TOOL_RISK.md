# AI 工具风险元数据与执行保护（PR-D1）

> 基线：`main` `1168d2a`
> 本轮范围：统一 `Tool` 的风险、审批、超时、审计规则和输出 Schema 元数据；在不新增写工具的前提下，先把“模型不能自动执行需审批工具”的护栏放进注册表。
> 结论：工具权限和风险元数据已统一，但依赖审批单/人工确认流程的完整写工具通道仍未实现。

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
- 审批通过后目前只表示人工允许由业务页面办理；注册表不会自动执行被阻断工具（尚无写工具执行器）。

### 1.3 测试

新增 `backend/tests/test_ai_tool_risk.py`：

- 现有工具 schema 暴露风险、审批、超时、审计规则和输出结构。
- 高风险工具必须要求审批；非法风险等级与非法超时时间被拒绝。
- 注册表中需审批的工具执行返回 `approval_required`，handler 不执行。
- 需审批工具被阻断时写入 L3 `pending_approval` 的 `AiActionLog`，参数、工具名与用户可追溯。

回归：

- `test_ai_tool_risk.py` + `test_ai_assistant.py` + `test_ai_security.py`：33 passed（76.20s）

## 2. 当前工具风险状态

现有工具全部为只读/预览类，默认 `risk_level=low`：

- 查询类工具（库存、订单、客户、应收等）：只读。
- `propose_sales_order`：只产生预览与待确认草稿，仍标记为只读；真正落库由用户确认后走 REST 订单接口。
- 当前没有写库型 AI 工具；因此本轮没有高风险工具被错误开放。

## 3. 尚未完成

1. 需要把工具风险等级真正用于“审批单/人工确认”流程；当前已阻断自动执行并写入 L3 待审批记录，但尚未提供批准后由 AI 执行的写工具执行器；批准后只能由人工在业务页面办理。
2. `timeout_seconds` 尚未在同步执行器中强制执行；写工具接入时需使用统一任务队列/超时控制。
3. `output_schema` 目前是通用 object；各工具尚未逐一声明精确输出结构。
4. 需要与 `AutonomousTask` 任务中心对接：AI 生成动作 → 待确认任务 → 用户批准 → 统一执行 → 审计。
5. 需要补 AI 工具调用与任务日志的统一 request_id/用户 ID/单据 ID 关联。

## 4. 结论

本轮把“工具必须声明风险、需审批工具不能自动执行”的基础护栏落地，属于 AI 工具统一基础设施的第一步；完整审批/任务执行链仍需后续 PR。
