# AI-ERP 财务能力与交付边界说明

基线 `1539fd6`，2026-12-25。审计只读现有模块，未新增完整会计/总账系统，未对真实企业财务报表签字。

## 1. 逐项能力盘点

| 能力 | 现状 | 代码/测试证据 | 交付判断 |
|---|---|---|---|
| 应收账款 | 已实现，已有测试 | `services/receivables.py`、`routers/receivables.py`、`test_pr03_sales_closure.py`、`test_pr07/15` 金额精度 | 可用于辅助台账；出库/订单口径需财务确认，不代替法定应收 |
| 应付账款 | 已实现，部分测试 | `services/payables.py`、`routers/payables.py`、`test_pr02_purchase_closure.py` | 按确认入库金额应付的用例存在；部分入库/退货/冲销需复核 |
| 收款记录 | 已实现 | `Payment` 模型、`routers/receivables.py`、核销分配模型；`test_idempotency_flow` 作废重复保护 | 可辅助使用，需与银行流水逐笔对账 |
| 付款记录 | 已实现 | `SupplierPayment`、`routers/payables.py`、`test_v108_features.py` 总账生成分支 | 可辅助使用，付款核销与总账联动需复核 |
| 采购成本 | 部分实现 | 入库行 `unit_price/amount`、`StockBalance.unit_cost`；`gl.py:362-382` 按采购单总金额 | 有价税/金额字段；未证明所有退货、运费、差异、费用分摊纳入 |
| 销售成本 / 库存计价 | 部分实现，测试不足 | `stock.compute_cogs`、`outbound_items` 成本字段、`COST_METHOD`（移动平均/FIFO）；本轮修复库存并发 | 有移动平均/FIFO 成本字段与计算，但 GL 自动凭证用当前 avg_cost 乘订单量，不是实际出库成本；不能当完整存货核算 |
| 生产成本 | 部分实现/新功能 | `services/production_center/costing.py`、`ProductionCostItem/ProductionCostSettlement`、PR #109 测试 | 有生产协同成本归集初版，复杂作业成本/费用分摊/差异未验证 |
| 成本差异 | 部分实现 | 成本/标准/实际相关模型与服务，测试仅有限 | 不具备完整标准成本差异分析/期末分摊签字 |
| 税额处理 | 部分实现 | `gl._split_tax`、订单/入库 tax_rate、`routers/tax.py`、`test_v108_features.py::test_tax_split_in_generated_vouchers` | 有销项/进项基础拆分和发票报表；不覆盖全部税种、申报、抵扣、减免，需外部财务/税务确认 |
| 财务期间 | 已实现且有测试 | `AccountPeriod`、`services/period.py`、`routers/period.py`、`test_v108_features.py` 关账/反结账 | 有期间锁定/反结账/结转凭证；不等同完整月结/年结合规 |
| 凭证 | 部分实现 | `Voucher/VoucherLine`、`gl._add_voucher`、`routers/ledger.py`、期间结账测试 | 可自动/手工生成借贷平衡凭证；缺正式审核、附件、红字冲销、完整不可篡改审计链 |
| 总账 | 部分实现 | `Account/Voucher/VoucherLine`、`services/gl.py` 余额表/利润表/现金流初版、`routers/ledger.py` | 有复式凭证与报表初版，不能称“完整会计总账”/法定总账 |
| 对账 | 部分实现 | 银行对账 `services/bank.py`、`routers/bank.py`、三单匹配/核销相关测试；无完整自动总账-明细闭环 | 需财务人工对账和外部系统复核 |
| 财务审计记录 | 部分实现 | `audit.py`、`audit_logs` 追加触发器、财务变更触发来源 | 有基础审计，不替代正式会计审计轨迹/审计师可验证导出 |

## 2. 会误导交付的具体问题

1. `services/gl.py:266-401` 的自动凭证重建按期间删除旧自动凭证后重算；销售收入/成本按 `SalesOrder.status in confirmed/completed`，不是实际出库/开票/退货状态，部分出库、取消、退货与订单金额口径可能不一致。成本取当前 `Product.avg_cost`，主数据变化可改变历史订单拟生成的成本，并非完整历史实际成本。
2. 该模块注释明确税务口径仅部分支持（`gl.py:1-8`），发票/税务、总账、库存成本未形成完整自动对账闭环。
3. 期间关账、凭证作废和自动重建是辅助控制；没有覆盖凭证审核、红字冲销、跨期调整审批、外部审计留痕的完整流程。

## 3. 可提供与不可承担的财务工作

**可提供：** 单一企业日常应收应付台账、收付款登记与核销辅助、发票/税率基础登记、辅助凭证/余额表/利润表/现金流报表初版、期间关账控制、业务单据成本字段与出库成本数据。

**不能直接承担：** 法定会计总账和财务报表签字、完整成本核算（标准成本/实际成本差异、费用分摊、在途/在制/产成品成本滚转）、全税种申报与抵扣、凭证审核和红字冲销、审计师要求的完整审计轨迹、多组织合并报表。需要专业财务系统或会计师事务所确认；本仓库能力不得对外宣称已具备完整财务核算。

## 4. 下一阶段

财务范围先由企业财务负责人确认口径；再按实际出库/退货/发票/收付款逐笔建模、保留历史成本/汇率/税率快照、补审核/红字冲销/凭证与业务对账/审计导出、补期间和税种测试。未得到专业确认前，现有模块仅作为经营辅助，不作为唯一法定会计账簿。
