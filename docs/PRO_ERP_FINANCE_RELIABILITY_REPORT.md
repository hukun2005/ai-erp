# PRO ERP 财务可靠性报告：金额精度与核销对拍（PR-07 / G-06）

- 基线：main `63ee5df`
- 分支：`feat/pro-erp-finance-precision`
- 范围：金额计算边界统一 Decimal、核销分摊分位精确、税额与订单/出库金额对拍
- 不在本 PR：数据库列类型从 Float 迁移到 Numeric/分单位整数（涉及 114 个字段与旧库重建，见 §4 限制与后续计划）

---

## 1. 审计结论（原实现已具备）

| 能力 | 代码证据 | 结论 |
|---|---|---|
| 统一财务计算引擎（Decimal + ROUND_HALF_UP） | `services/finance_calc.py`：`to_decimal` / `quantize` / `money` / `line_amount` / `split_tax` / `order_totals` | 已实现 |
| 价税分离合计闭合 | `split_tax`：`net = quantize(gross/(1+rate))`，`tax = quantize(gross-net)` | 已实现 |
| 应收按出库金额确认（PR-03） | `services/receivables.py::receivable_basis` | 已实现 |
| 核销 / 作废回退 / 对账单快照 | `receivables.allocate`、`payables.allocate`、`freeze_statement` | 已实现 |
| 三单匹配与发票 | `routers/invoices.py`、`services/invoice_matching.py` | 已实现 |
| 期间结账与总账 | `services/gl.py`、`routers/period.py`、`routers/ledger.py` | 已实现 |

结论：系统已有金额计算引擎，但**并非所有写入口都使用它**，且核销分摊仍在用 float 逐笔减法 + `0.005` 容差，存在分位漂移与「尾差被静默吞掉」的风险。

---

## 2. 本次修复的真实缺口

### 2.1 GAP-A：核销分摊用 float 逐笔相减，合计可能与收款/付款金额差 1 分

- 原行为（`receivables.allocate` / `payables.allocate`）：
  - `remaining = round(float(payment.amount), 2)`，每笔 `round(remaining - amount, 2)`；
  - 校验用 `amount > balance + 0.005`；
  - 自动 FIFO 在 `remaining <= 0.005` 时停止，剩余零头既不核销也不报错。
- 风险：多笔分摊后合计与收款金额可能出现 1 分差异；对账单期末余额与订单余额对不平。
- 修复：核销金额与额度统一转「分」整数比较与分摊，自动分摊复用 `finance_calc.allocate_amounts`：
  - 每笔金额严格 ≤ 对应订单未结余额（±0.005 容差取消，改成分位严格比较）；
  - 分摊合计 = min(收款金额, 未结余额合计)，按分精确、不再丢尾差；
  - 明细指定核销时逐笔累计校验合计不超收款金额。

代码位置：[receivables.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/services/receivables.py)、[payables.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/services/payables.py)

### 2.2 GAP-B：订单/出库/发票金额各自 `round()`，未统一走计算引擎

| 位置 | 原实现 | 现实现 |
|---|---|---|
| `services/sales_orders.py` 建单行金额与合计 | `round(qty*price, 2)`、`round(total-discount, 2)` | `finance_calc.line_amount`、`to_decimal` 相减后 `money()` |
| `routers/sales.py` 编辑订单行金额与合计 | 同上 | 同上 |
| `services/outbound.py` 出库行金额与合计 | `round(qty*price, 2)`、`round(total_amount, 2)` | `finance_calc.line_amount`、`finance_calc.sum_amounts` |
| `routers/invoices.py` 税额与价税合计 | `round(amount*rate/100, 2)` | Decimal 计算后 `finance_calc.money` |

统一后：同一张单据的「行金额之和 = 单据合计 = 应收/应付基数」，报表、AI、打印不再各自 round。

### 2.3 GAP-C：缺少金额分位对拍测试

新增 `finance_calc.sum_amounts`（Decimal 累加后统一舍入）与 `allocate_amounts`（按分分摊），并补 6 个对拍用例，见 §3。

---

## 3. 验收证据

测试文件：[test_pr07_finance_precision.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/tests/test_pr07_finance_precision.py)（6 用例全部通过）

| 用例 | 验证内容 |
|---|---|
| `test_line_amount_and_sum_are_cent_exact` | `0.1+0.2`、`3×0.1`、10 笔 0.1 求和均精确到分 |
| `test_allocate_amounts_keeps_total_exact` | 分摊合计 = min(金额, 额度合计)；不丢分、不超额度 |
| `test_split_tax_round_trip_is_exact` | 13% 价税分离 `88.50 + 11.50 = 100.00`；0.03 元小额不产生负税额 |
| `test_order_outbound_and_receivable_stay_cent_aligned` | 两行 `3×0.1 + 1×0.2`：订单 0.50、出库 0.50、应收基数 0.50 三处一致 |
| `test_fifo_allocation_sums_to_payment_and_clears_orders` | 自动 FIFO 核销 0.30：分摊合计 0.30、按先进先出分配到两张订单、核销后无未结订单 |
| `test_over_allocation_by_one_cent_is_rejected` | 核销超未结余额 1 分被拒绝（不再有 0.005 容差） |

回归（同一环境执行）：

- `tests/test_finance_calc.py`、`tests/test_pr03_sales_closure.py`、`tests/test_document_link_completion.py`、`tests/test_idempotency_flow.py`、`tests/test_v108_features.py`、`tests/test_e2e_business_flow.py`：**32 passed**
- 前端无改动，`npm run build` 不受影响（本 PR 未改前端）

---

## 4. 仍存在的限制（如实记录）

1. **数据库金额列仍为 Float（114 个字段）**：本次只统一了计算边界与写入口，存储层仍用 REAL/FLOAT。SQLite 无法原地改列类型，直接改 114 个字段需逐表重建（`CREATE TABLE new / INSERT SELECT / RENAME`），风险高于本 PR 范围；已在路线图 PR-12/PR-13 登记。
2. **历史数据可能残留分位尾差**：本次不回溯修数；如需清理，应单独做一次「金额尾差扫描 → 人工确认 → 修正」作业，不允许静默改历史。
3. **分单位整数方案未采用**：改为「分」存储会影响所有接口与 Excel/打印导出格式，需与前端同步，PR-13 多币种时一并评估。
4. **税额计算仍分「价内/价外」两种语义**：发票更新按价外税（`amount × rate`），订单按价内价税合计（`split_tax`），本 PR 未统一业务语义，只统一了舍入方式；统一语义需财务口径确认。
5. **对账单/凭证金额来自快照与 Float 汇总**：`receivable_total` 等仍以 float 汇总再一次 round，理论上仍可能差 1 分；已由 `test_pr07` 的订单→出库→应收链路覆盖常见场景，极端多单据叠加需 PR-12 全链路对拍。

---

## 5. 后续动作

| 动作 | 归属 |
|---|---|
| 金额尾差扫描与修数工具（只读报告 + 人工确认） | PR-12 |
| 核销/期间结账全链路对拍（含多单据叠加 1 分差） | PR-12 |
| Float → Numeric/分单位迁移评估与分批实施 | PR-13（依赖多币种） |
| 价格/成本字段权限（字段权限扩展） | PR-09 |
