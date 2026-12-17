# AI-ERP 财务金额字段审计（PR-E1）

> 基线：`main` `1168d2a`
> 本轮范围：静态扫描 SQLAlchemy 模型的全部 Float 列，区分金额、数量、比率/测量值与语义不明确字段；**不修改数据库字段，不执行数据迁移**。
> 结论：真实金额字段仍使用 Float；统一 Decimal 计算工具已存在，但调用覆盖不完整；复杂迁移需独立 PR。

## 1. 扫描结果

| 分类 | 数量 | 含义 |
|---|---:|---|
| money | 108 | 金额/成本/价格/税额/借贷金额等，建议优先迁移 |
| quantity | 82 | 数量、库存、批次、工时数量等 |
| rate_or_measurement | 57 | 税率、损耗率、毛利率、置信度、速度、工时/分钟等 |
| ambiguous | 4 | 因业务语义不唯一，不能自动判定为金额 |
| other_float | 0 | 未分类 |
| **合计** | **251** | 当前模型中的全部 Float 列 |

扫描命令（在 `backend` 目录）：

```bash
python scripts/audit_money_fields.py
python scripts/audit_money_fields.py --json
```

扫出的 108 个金额字段按表汇总：

| 表 | 金额字段 |
|---|---|
| ai_budget_policies | daily_cost_limit, monthly_cost_limit |
| ai_task_routes | daily_cost_limit |
| ai_usage_records | cost |
| approval_rules | min_amount, max_amount |
| approval_snapshots | amount |
| bank_statement_matches | amount |
| bank_statements | amount |
| bom_items | unit_price, amount, tax_price, tax_amount, work_amount |
| boms | material_cost, labor_cost, energy_cost, manufacturing_cost, total_cost |
| consistency_issues | risk_amount |
| credit_overrides | amount, over_amount |
| customers | credit_limit |
| decision_records | cost |
| document_links | amount |
| inbound_items | unit_price, amount |
| inbound_orders | total_amount |
| invoices | amount, tax_amount, total_amount |
| opening_balances | amount |
| outbound_items | unit_price, amount, unit_cost, cost_amount |
| outbound_orders | total_amount |
| payment_allocations | amount |
| payments | amount |
| production_batch_movements | unit_cost, amount |
| production_batches | unit_cost |
| production_cost_items | unit_cost, amount |
| production_cost_settlements | material_cost, damage_cost, labor_cost, equipment_cost, repair_cost, energy_cost, other_cost, total_cost, unit_cost |
| production_equipment_faults | repair_cost |
| production_equipments | hour_cost |
| production_expenses | amount |
| production_maintenance_tasks | material_cost, labor_cost, total_cost |
| production_material_ledger | unit_cost, amount |
| production_orders | total_cost, material_cost |
| production_sales_profit | revenue, cost, expense, profit |
| production_settings | high_risk_amount |
| production_staffing_configs | labor_hour_cost |
| products | cost_price, avg_cost, sale_price |
| purchase_inquiry_quotes | unit_price |
| purchase_order_items | unit_price, amount |
| purchase_orders | total_amount |
| purchase_requisition_items | est_price, amount |
| purchase_return_items | unit_price, amount |
| purchase_returns | total_amount |
| quotation_items | unit_price, amount |
| quotations | total_amount |
| sales_order_items | unit_price, amount |
| sales_orders | total_amount |
| sales_return_items | unit_price, amount |
| sales_returns | total_amount |
| statement_snapshots | opening_amount, increase_amount, decrease_amount, closing_amount |
| stock_adjustment_items | unit_cost, amount |
| stock_adjustments | total_amount |
| stock_balances | unit_cost |
| supplier_payment_allocations | amount |
| supplier_payments | amount |
| supplier_statements | opening_amount, increase_amount, decrease_amount, closing_amount |
| voucher_lines | debit, credit |
| vouchers | total_debit, total_credit |

### 1.1 比率/测量值（不能按金额迁移）

共 57 列，典型字段：

- 税率：`invoices.tax_rate`、`bom_items.tax_rate`、`sales_orders.tax_rate`、`purchase_orders.tax_rate`。
- 损耗/产出率：`bom_items.loss_rate`、`bom_items.usage_ratio`、`boms.yield_rate`、`bom_item_substitutes.usage_ratio`。
- 毛利/风险：`production_sales_profit.margin`、`production_settings.medium_risk_ratio`、`production_settings.loss_rate_default`。
- 测量/置信度：`confidence`、`accuracy`、`efficiency`、`speed`、`speed_per_hour`、`unit_minutes`、`_hours`、`_seconds`、`range_low/high`、`factor`、`quality_score`、`aql`。
- 完整清单可由 `python scripts/audit_money_fields.py` 的 `rate_or_measurement` 段输出。

### 1.2 语义不明确的 4 列

| 表 | 字段 | 说明 |
|---|---|---|
| decision_records | actual_effect | 可能是金额、数量或百分比，取决于建议类型 |
| prediction_snapshots | predicted | 需求/销售/现金流共用一张表 |
| prediction_snapshots | actual | 同上 |
| prediction_snapshots | error | 预测误差，可能是金额或数量 |

这些字段不能自动按金额迁移；需按 `kind` 或关联业务类型读取实际语义后再决定。

### 1.3 汇率

当前模型未发现独立的汇率字段；只有 `currency` 字符串字段（`ai_model_configs`、`sales_orders` 等）。因此本轮没有汇率精度迁移项。

## 2. 计算方式现状

- 已存在统一计算工具：`backend/app/services/finance_calc.py`，内部使用 Decimal、ROUND_HALF_UP，统一到分。
- 覆盖范围：采购/销售/发票/税务/应收应付等部分服务已引用 `finance_calc`（当前约 15 个文件）。
- 未覆盖：代码中仍有大量直接 `round(...)` 处理金额/总价/单价（当前约 233 处匹配）；这些需要结合调用上下文逐项确认，不能一次性全部替换。
- 存储口径：数据库字段仍为 Float；`finance_calc` 在计算边界转 Decimal，返回 float。该方式能减少计算误差，但不能消除数据库长期存储的浮点表示误差。

## 3. 风险

1. **直接 Float 存储金额**：数据库保存和读取后仍可能产生分位漂移；跨表汇总、多次核销、退款/退货、成本分摊场景风险最高。
2. **直接 round 未统一**：不同页面可能使用不同舍入顺序，导致“页面金额与接口金额/凭证金额不一致”。
3. **核销分摊**：`finance_calc.allocate_amounts` 已按分分摊，但并非所有核销/退款调用都使用它。
4. **迁移风险**：把 Float 改为 Numeric 或在数据库使用整数最小货币单位，需要同时处理 SQLite/其他数据库、历史数据、ORM 序列化、前端 JS number 精度和报表。
5. **预测/决策表的字段复用**：`prediction_snapshots` 的字段语义随 `kind` 变化，不能简单按列名迁移。

## 4. 建议迁移方案（独立 PR）

### 4.1 阶段 A：以读取/对账为主，不改表

1. 对 108 个金额字段生成真实数据扫描：空值、负数、极大值、超出 2 位小数、跨表合计差异。
   - 已新增只读扫描脚本 `backend/scripts/audit_money_tails.py`（SQLite `mode=ro`，只执行 SELECT）。
   - 扫描两类候选：金额与 `ROUND(value,2)` 的尾差（阈值默认 `1e-9`）、半厘边界值（`x.xx5` 附近的舍入敏感值）。
   - 对本地开发库 `backend/erp.db`：扫描 63 个已存在的金额列，45 个列因旧库缺表跳过；尾差 0、半厘边界 0。
   - 对 `repro-setup-main/erp.db`：扫描 108 个金额列，尾差 0、半厘边界 0。
   - 以上只是本地开发/复现库，不是生产库；脚本必须先对生产只读副本执行，不能把“本地 0 尾差”当成生产结论。
2. 对采购、销售、库存、应收、应付、发票、凭证、生产成本分别建立对账口径。
3. 记录当前接口/页面/报表金额，作为迁移前基线。
4. 对 4 个语义不明确字段按 `kind` 拆分统计，确定真实类型。

### 4.2 阶段 B：统一计算入口

1. 先把未走 `finance_calc` 的金额计算迁入统一工具，特别是核销、退款、成本结算和税额。
2. 新增金额一致性测试：同一单据在列表、详情、报表、凭证中金额一致。
3. 不改变数据库字段，仅统一计算和舍入。

### 4.3 阶段 C：分表迁移（需备份/回滚）

1. 选择财务核心表先行：`voucher_lines`、`vouchers`、`invoices`、`payments`、`payment_allocations`、`receivables/payables` 相关表。
2. 每张表单独迁移，提供迁移前备份、数据扫描、SQL 迁移、回滚脚本和迁移后对账。
3. 数据库兼容性验证必须覆盖真实 SQLite、PostgreSQL（如项目支持）以及 ORM/前端序列化。
4. 保留旧列/双写/回读校验，确认无差异后再切换。

## 5. 本轮交付

- `backend/app/services/finance_field_audit.py`：分类规则与扫描函数。
- `backend/scripts/audit_money_fields.py`：可重复生成 JSON/Markdown 清单。
- `backend/tests/test_finance_field_audit.py`：金额/数量/比率/歧义分类回归测试。
- `backend/scripts/audit_money_tails.py`：SQLite 只读尾差/半厘扫描；不写入任何数据。
- `backend/tests/test_finance_tail_scan.py`：验证半厘候选发现、缺表跳过、数据库字节前后一致。
- 本轮文档录入 2 个本地库扫描结果；未在生产库执行。
- 明确不做：不改数据库字段、不迁移历史数据、不自动替换 233 处 `round` 调用。

## 6. 结论

金额字段审计已完成，108 个真实金额字段已识别；只读尾差扫描脚本和本地开发库扫描结果已补充（本地 0 尾差，不等于生产 0 尾差）。**财务精度尚未完成“统一计算 + 数据库迁移”验收**。下一阶段应先对生产只读副本执行扫描、完成计算入口统一，再对核心财务表做独立迁移 PR，不能在本 PR 中直接改表。
