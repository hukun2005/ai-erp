# PRO ERP 金额精度治理（PR-15）

- 分支：`feat/pro-erp-money-precision`
- 对应任务书：§5.1 金额字段全量审计、§5.2 统一金额精度、§5.3 历史数据迁移与对拍
- 结论先行：**没有改表结构**，用「模型元数据推导 + 写入边界统一舍入 + 体检/规整接口」替代全量 Numeric 迁移；存储仍是 Float，这一点如实登记在 §5。

---

## 1. 金额字段重新审计（不沿用旧结论）

用模型元数据重新扫描，不再依赖旧报告的「114 个」数字：

| 指标 | 实测 |
|---|---|
| 金额语义列 | **110**（56 张表；另 3 列按 §2 例外规则不做分位舍入） |
| 推导规则 | 列名命中 `amount/price/cost/debit/credit/profit/revenue/expense/value` |
| 排除规则 | 命中 `rate/ratio/qty/quantity/percent/confidence/score/efficiency/factor/multiplier/hours/minutes/seconds/count/speed/capacity/batch/level/predicted/range/measure/timeout/aql/yield/usage` |
| 例外列 | `ai_usage_records.cost`、`ai_model_configs.input_price_per_1k`、`ai_model_configs.output_price_per_1k`（AI 按 token 计费，单次成本常小于 1 分，按分舍入会归零） |
| 实现 | `services/money_guard.money_columns()`（随模型自动更新，无需人工白名单） |

覆盖的核心表：`sales_orders`、`purchase_orders`、`sales_order_items`、`purchase_order_items`、`inbound_orders/items`、`outbound_orders/items`、`payments`、`supplier_payments`、`payment_allocations`、`invoices`、`voucher_lines`、`vouchers`、`opening_balances`、`statement_snapshots`、`supplier_statements`、`production_cost_*`、`boms`、`products`、`stock_balances`。

完整清单见附录 §6。

## 2. 统一舍入：写入边界

`services/money_guard` 在 ORM `Session.before_flush` 上注册统一守卫：

- 新增 / 修改对象的所有金额列，按 `ROUND_HALF_UP` 舍入到 **2 位小数**；
- 舍入幂等，不会与 `services.finance_calc` 的 Decimal 计算冲突（计算仍用 Decimal，落库用分）；
- 非金额列（税率、数量、工时、评分）不受影响；
- 失败不阻断业务写入，但会记录 `logger.exception`，避免精度问题静默扩散。

效果：任何入口（API、后台任务、导入、AI 工具）只要走 ORM，写进数据库的金额都是「分」的整数倍，`合计 = 明细之和` 不再出现 0.0000001 级尾差。

## 3. 历史数据：体检 + 规整（默认 dry-run）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/finance/precision/audit` | `finance:view` | 每列的行数、非零行、**超 2 位小数行数**、合计；`only_issues=true` 只返回有尾差的列 |
| POST | `/api/finance/precision/normalize` | `finance:manage` | 默认 `confirm=false` 只报告；`confirm=true` 才把超分位值 `ROUND(col, 2)`，并写审计日志 |

为什么默认 dry-run：任务书 §5.3 明确「不能静默修改历史金额」。这里只消除分位以下的表示误差，**不重算、不删除、不合并任何业务金额**；实际操作前建议先 `backup_before_upgrade` 留副本。

## 4. 验收证据

`pytest -q tests/test_pr15_money_precision.py` → **5 passed**

| 用例 | 结论 |
|---|---|
| `test_money_columns_registry_covers_amounts_not_rates` | 110 列被识别；`total_amount/unit_price/cost_price` 在册；`tax_rate/stock_qty/loss_rate` 不在册；AI 计费 3 列按例外排除 |
| `test_quantize_money_rounds_half_up` | 12.3456→12.35，0.005→0.01，-0.005→-0.01，None 原样 |
| `test_orm_write_rounds_money_to_cent` | 商品 12.3456/0.005、订单 1005.005 落库后分别为 12.35/0.01/1005.01 |
| `test_audit_detects_and_normalizes_legacy_drift` | 绕过 ORM 写入 15.678 → 体检 `normalized=false` 且命中 `products.cost_price`；dry-run 不改数据；`confirm` 后变 15.68 且体检转 `normalized=true` |
| `test_audit_requires_finance_permission` | 销售角色读写接口均 403 |

回归：
- `pytest -q tests/test_pr07_finance_precision.py tests/test_finance_calc.py tests/test_pr05_bom_production.py tests/test_pr04_warehouse_closure.py` → **29 passed**
- `pytest -q tests/test_pr02_purchase_closure.py tests/test_pr03_sales_closure.py tests/test_purchase_receipts.py` → **15 passed**

## 5. 未完成与边界（如实登记）

| # | 事项 | 现状 / 影响 | 建议 |
|---|---|---|---|
| 1 | 金额列仍是 `Float`（DDL 未改 `Numeric`） | 极小数场景仍依赖 Python 侧 Decimal 计算；存储层只保证 2 位小数，超过 15 位有效数字的理论误差仍存在 | 独立迁移 PR：SQLite 需重建表 + 全量对拍 + 回滚脚本；建议在引入 PostgreSQL 时一并切 `NUMERIC(18,4)` |
| 2 | 多币种与汇率 | 订单已有 `currency` 字段；无币种表、汇率表、折算与汇兑损益 | 需领域模型先行（`PRO_ERP_EXTENSIONS.md` §3） |
| 3 | 不同货币小数位 | 当前统一按 2 位（人民币口径）；日元/第纳尔等 0/3 位货币未支持 | 与币种表一起做，`money_guard` 的 `CENT` 需按币种参数化 |
| 4 | 历史数据规整需人工确认 | `normalize` 默认 dry-run，CI 不会自动改库 | 上线前由财务在预发库执行一次并留存报告 |
| 5 | 税额计算的税率来源 | 订单/入库行税率分散在字段与 `tax` 模块 | 已在 `finance_calc.split_tax` 统一算法，税率来源统一属下一个 PR |

## 6. 附录：110 个金额列清单

按表列出（列名已排序）：

| 表 | 金额列 |
|---|---|
| ai_budget_policies | daily_cost_limit, monthly_cost_limit |
| ai_task_routes | daily_cost_limit |
| approval_rules | max_amount, min_amount |
| approval_snapshots | amount |
| bank_statement_matches | amount |
| bank_statements | amount |
| bom_items | amount, tax_amount, tax_price, unit_price, work_amount |
| boms | energy_cost, labor_cost, manufacturing_cost, material_cost, total_cost |
| consistency_issues | risk_amount |
| credit_overrides | amount, over_amount |
| customers | credit_limit |
| decision_records | cost |
| document_links | amount |
| inbound_items | amount, unit_price |
| inbound_orders | total_amount |
| invoices | amount, tax_amount, total_amount |
| opening_balances | amount |
| outbound_items | amount, cost_amount, unit_cost, unit_price |
| outbound_orders | total_amount |
| payment_allocations | amount |
| payments | amount |
| production_batch_movements | amount, unit_cost |
| production_batches | unit_cost |
| production_cost_items | amount, unit_cost |
| production_cost_settlements | damage_cost, energy_cost, equipment_cost, labor_cost, material_cost, other_cost, overissue_cost, repair_cost, returned_value, rework_cost, total_cost, unit_cost |
| production_equipment_faults | repair_cost |
| production_equipments | hour_cost |
| production_expenses | amount |
| production_maintenance_tasks | labor_cost, material_cost, total_cost |
| production_material_ledger | amount, unit_cost |
| production_orders | material_cost, total_cost |
| production_sales_profit | cost, expense, profit, revenue |
| production_settings | high_risk_amount |
| production_staffing_configs | labor_hour_cost |
| products | avg_cost, cost_price, sale_price |
| purchase_inquiry_quotes | unit_price |
| purchase_order_items | amount, unit_price |
| purchase_orders | total_amount |
| purchase_requisition_items | amount, est_price |
| purchase_return_items | amount, unit_price |
| purchase_returns | total_amount |
| quotation_items | amount, unit_price |
| quotations | total_amount |
| sales_order_items | amount, unit_price |
| sales_orders | total_amount |
| sales_return_items | amount, unit_price |
| sales_returns | total_amount |
| statement_snapshots | closing_amount, decrease_amount, increase_amount, opening_amount |
| stock_adjustment_items | amount, unit_cost |
| stock_adjustments | total_amount |
| stock_balances | unit_cost |
| supplier_payment_allocations | amount |
| supplier_payments | amount |
| supplier_statements | closing_amount, decrease_amount, increase_amount, opening_amount |
| voucher_lines | credit, debit |
| vouchers | total_credit, total_debit |
