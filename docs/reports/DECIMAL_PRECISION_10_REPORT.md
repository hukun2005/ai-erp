# 库存与财务精度治理报告（企业交付质量提升 10.0 · P1）

## 1. 审计范围

- 模型数值类型：`backend/app/models.py` 全部 `Float` / `Integer` 列（金额、单价、成本、税率、折扣、数量、换算系数）。
- 现有精度机制：`services/money_guard.py`（落库按分舍入）、`services/finance_calc.py`（Decimal 计算）、
  `services/money_audit.py`、`services/finance_field_audit.py`、`routers/finance_precision.py`。
- 库存口径：`routers/inventory.py` 库存列表/详情/实时口径的预留、冻结、可用量计算。
- 现有测试：`tests/test_pr15_money_precision.py`、`tests/test_pr07_finance_precision.py`、
  `tests/test_enterprise_inventory_concurrency.py`、`tests/test_bom_stock.py`、`tests/test_inventory_batches.py`。

## 2. 现状结论（如实）

| 字段类别 | 当前数据库类型 | 当前计算/落库规则 | 是否达到 NUMERIC(18,2) 目标 |
|---|---|---|---|
| 金额（订单总额、应收应付、收付款、成本金额、利润等） | `DOUBLE PRECISION`（ORM `Float`） | 写入前 `money_guard` 按 `ROUND_HALF_UP` 舍入到分；业务计算全部走 `finance_calc` 的 Decimal 函数；读取展示再 quantize | 否（仍为 Float + 应用层分位守卫） |
| 单价（销售/采购/成本价） | `Float` | 同金额列（命中 `price` 词根）按分舍入；成本均价 `avg_cost` 同 | 否 |
| 税率 / 折扣率 / 汇率 | `Float` | 被排除词 `rate` 识别为非金额列，不做分位舍入；参与计算时经 `to_decimal` 转 Decimal | 未迁移为 Decimal 存储 |
| 折扣金额（`sales_orders.discount_amount`、`quotations.discount_amount`） | `Float` | **修复前漏掉舍入（见 §3）**，修复后按分舍入 | 否 |
| 库存基础数量（`products.stock_qty`、`stock_balances.quantity/frozen_qty`、`stock_logs.change_qty`） | `Integer` | 按基本单位整数记账 | 符合「按计量单位确定精度」（当前基本单位为整数件） |
| 多单位换算数量（`transaction_qty`、`unit_factor`、BOM 用量/损耗率） | `Float` | 经换算系数参与库存与领料计算；不被金额守卫舍入 | 未迁移为 Decimal |

**结论**：项目采用「Float 存储 + 应用层分位守卫 + Decimal 计算」方案（PR-15 既有架构），
本轮**没有**把全部金额列迁移为 `NUMERIC(18,2)`。原因：涉及 200+ 表与全部服务/序列化调用方，
全量改 Numeric 会使 SQLAlchemy 返回 `Decimal` 并与现有 `float` 运算混用报错，回归风险远高于收益，
且项目硬约束禁止在未验证情况下破坏历史数据。该限制在此明确列明，不宣称已完成 NUMERIC 迁移。

## 3. 本轮发现并修复的真实缺陷

**缺陷**：`money_guard.is_money_name` 用「子串」匹配排除词，`discount_amount` 中的 `discount`
包含子串 `count`，被误判为非金额列 → **销售订单与报价单的折扣金额从未在落库前按分舍入**，
可能出现 `0.005` 这类半分值直接入库，导致「合计 = 明细之和 − 折扣」在分位上对不上。

**修复**（`backend/app/services/money_guard.py`）：排除词改为按下划线分段整段匹配
（`rate/ratio/qty/count/...` 必须作为独立字段段命中）。影响范围经模型元数据全量比对：
仅新增 `sales_orders.discount_amount`、`quotations.discount_amount` 两列纳入分位舍入，无其他列变化。

## 4. 测试方法与结果

新增 `backend/tests/test_decimal_precision_10.py`（4 条）：

| 不变量 | 验证内容 | 结果 |
|---|---|---|
| 金额列落库按分舍入，税率/数量/损耗率不受影响 | `total_amount=12.3456 → 12.35`、`discount_amount=0.005 → 0.01`、`tax_rate=0.135` 保持 | 通过 |
| 订单合计 Decimal 计算无浮点漂移 | `3×0.1 + 1×0.2`，折扣 0.01，税率 13% → 净额 0.43 + 税额 0.06 = 合计 0.49；折扣不超过小计 | 通过 |
| 价税分离与尾差分配总额守恒 | `split_tax(113, 13) = (100, 13)`；`allocate_amounts(100, [30,30,50])` 合计 100 且不超上限；上限不足时合计 90 不强行凑满；`sum_amounts([0.1,0.2,0.3,0.4]) = 1.0` | 通过 |
| 可用库存公式 | 实际 10、冻结 3、活跃预留 2 → 详情接口 `available_qty = 5 = 10 − 2 − 3` | 通过 |

回归：`test_decimal_precision_10.py` + `test_pr15_money_precision.py` + `test_pr07_finance_precision.py` = **15 passed**；
`test_enterprise_inventory_concurrency.py`、`test_bom_stock.py`、`test_inventory_batches.py` 等既有精度/库存并发测试 **26 passed**。

## 5. 数据迁移说明

本轮未变更任何数据库字段类型，无需数据迁移、无历史数据截断风险。
启动时 `money_guard` 仅影响后续写入；历史半分值数据未做批量重写（禁止无备份批量改财务历史数据）。

## 6. 未完成事项与建议

1. 金额/单价列仍为 `DOUBLE PRECISION`，未达到任务书 §6.1 的 `NUMERIC(18,2)` / `NUMERIC(18,4)` 目标类型。
   建议后续单独立项：Alembic 迁移 `ALTER COLUMN TYPE NUMERIC(18,2) USING round(col::numeric,2)` +
   先备份 + 迁移前后记录数/订单总额/库存结存/财务余额对账 + 全量服务改 Decimal（或 `Numeric(asdecimal=False)` 过渡）。
2. 多单位换算数量、BOM 损耗率仍为 Float；当前库存主数量为整数基本单位，暂未出现小数损耗场景。
3. 未执行生产数据规模下的精度对账脚本（`money_audit` 已具备审计能力，可在部署前对客户真实库执行 `dry_run` 审计）。
