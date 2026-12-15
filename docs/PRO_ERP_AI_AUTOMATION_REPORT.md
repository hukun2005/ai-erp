# PRO ERP AI 经营中心与数据范围（PR-11）

- 基线：main `6f9e02e`（PR-10 合并后）
- 分支：`feat/pro-erp-ai-scope`
- 依赖：PR-09 数据范围能力（`services/data_scope`）
- 验收目标（G-04 延伸）：AI 查询按数据范围过滤；越权查询被拒并留审计；AI 建议可转业务草稿

---

## 1. 本次改动

### 1.1 AI 查询纳入数据范围

| 工具 | 之前 | 现在 |
|---|---|---|
| `get_stock`（库存查询） | 直接用 `Product.stock_qty` 全仓汇总，仓库级数据范围无效 | 配置「指定仓库」后改从 `stock_balances` 按授权仓库汇总；返回 `warehouse_scoped=true`；无授权仓库时返回空，不泄露其它仓库库存 |
| `get_customer_profile`（客户画像） | 客户按 own 范围校验，但客户下的订单、应收、最近订单没有范围过滤 | 聚合、最近订单、未结金额三处都追加 `apply_owner_scope`，只能看到本人负责的订单 |
| `get_payables`（应付账龄） | 返回全部供应商应付 | 配置「指定供应商」范围时只返回范围内供应商，`supplier_id` 过滤在结果层完成 |

其余工具原本已带范围过滤，本次未改：`query_sales`、`search_orders`、`get_price_history`、`get_receivable`、`search_returns`、`query_stocktakes`、`get_replenishment_plan`（`analytics.product_sales(owner)`）。

新增 `services/data_scope.customer_scope` / `supplier_scope`，与既有 `warehouse_scope` 同一口径：未配置自定义规则返回 `None`（不限制），配置了但列表为空按「无数据」失败关闭。

### 1.2 越权查询留痕

`ai/tools/registry.execute` 在权限不足时：

1. 仍然写通用审计（`audit.record`，`result=denied`）；
2. 新增写 `ai_action_logs`（`services/ai_audit.log_denied`），字段含用户、角色、数据范围、工具名、拒绝原因，`status=denied`；
3. 审计写入失败只记日志，不影响拒绝结果本身。

### 1.3 AI 建议转业务草稿（生产）

新增 `POST /api/ai/replenishment/create-production`：

- 权限：`ai:replenish` + `production:manage`；
- 数据来源：与 `/api/ai/replenishment` 同一套补货算法（`services/replenishment`），own 范围只统计本人订单；
- 只处理「成品 + 启用中 BOM」的建议，其余返回 `skipped` 原因（非成品走采购补货；无 BOM 无法生产）；
- 只生成 `status=draft` 的生产订单，不下载、不展开用料、不动库存；
- 写 `ai_action_logs`（L2 `production_plan_draft`），支持 `idempotency_key` 防重复建单（重复返回 409）。

前端 `AiAssistant.vue` 增加「生成生产草稿」按钮（仅 `production:manage` 可见），并展示跳过数量。

---

## 2. 验收证据

| 用例 | 结论 |
|---|---|
| `tests/test_pr11_ai_scope.py::test_sales_ai_query_only_sees_own_orders` | 销售角色通过 `search_orders` 只看到本人单据，看不到 admin 创建的单 |
| `tests/test_pr11_ai_scope.py::test_stock_query_respects_warehouse_scope` | 配置仓库范围后，AI 库存结果只含授权仓库商品，且数量取授权仓库余额 |
| `tests/test_pr11_ai_scope.py::test_denied_tool_writes_ai_audit` | 销售调用 `get_payables` 返回 `ok=false/forbidden`，`ai_action_logs` 出现 `status=denied` 记录 |
| `tests/test_pr11_ai_scope.py::test_replenishment_can_create_production_drafts` | 缺货成品 + 启用 BOM → 生成生产订单草稿；重复幂等键返回 409 |

执行：`cd backend && .venv\Scripts\python.exe -m pytest -q tests/test_pr11_ai_scope.py` → **4 passed**。
回归：`pytest -q tests -k "ai or ai_tool or replenish" --ignore=tests/test_pr11_ai_scope.py` → **112 passed, 459 deselected**。
前端：`cd frontend && npm run build` → **成功**。

---

## 3. 未完成与限制（如实登记）

| 事项 | 现状 | 建议 |
|---|---|---|
| 生产建议未考虑产能/工单在制 | 仅按缺货量生成草稿，排程仍需人工 | 与生产协同中心排程（`production_center`）联动 |
| AI 库存查询在仓库范围内最多扫描 500 个商品再分页 | 商品极多时可能漏排 | 后续改为数据库侧聚合分页 |
| 应付/客户画像的范围过滤在结果层 | 数据量大时性能一般 | 后续下推到 SQL（payables 汇总需重构） |
| AI 对话自动选工具的范围回归 | `execute()` 层已强制范围，但对话链路未逐工具做 E2E | 增加对话级 E2E（需真实模型或替身） |
| 多实例缓存 | 数据范围规则每次请求现查 DB，无缓存不一致问题 | 无需额外处理 |

> 结论：AI 查询的数据范围、越权审计与「建议转生产草稿」已落地并有测试；对话链路逐工具 E2E 与产能排程未完成，按上表推进。
