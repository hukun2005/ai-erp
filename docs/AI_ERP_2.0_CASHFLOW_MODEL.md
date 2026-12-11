# AI-ERP 2.0 现金流预测模型说明（v2）

- 模型版本：`cashflow_v2_scope_scenario`
- 代码位置：`backend/app/services/cashflow.py`
- 接口：`GET /api/decision/cashflow?days=7|30|90`、`GET /api/decision/cashflow/risks`、`GET /api/decision/cashflow/suggestions`
- 留痕：`POST /api/decision/cashflow/snapshot`、`GET /api/decision/cashflow/evaluation`

## 一、三层资金分类

| 类别 | 定义 | 数据来源 | 是否可当作真实资金 |
|---|---|---|---|
| **A 确定性资金** | 真实银行/现金余额 | 总账 `1001/1002`（`Voucher/VoucherLine`，已过账），无凭证时退回 `BankStatement` 收付净额 | 是（仅这一层） |
| **B 概率性资金** | 已开单未收/未付余额，按客户/供应商历史天数推算到期 | `SalesOrder` + `SalesOrderItem`、`Payment` + `PaymentAllocation`、`SalesReturn`、`PurchaseOrder`、`SupplierPayment` + `SupplierPaymentAllocation`、`PurchaseReturn`、`OpeningBalance` | 否 |
| **C 趋势预测** | 尚未发生的新增业务收入/支出 | 近 90 天已确认销售订单金额、已下单/已入库采购金额，按天均摊 | 否 |

**A 类为什么只有余额**：仓库当前没有「发票到期日」「付款计划」「银行账户余额」模型（`Invoice` 无 `due_date`，`BankStatement` 只有流水方向与金额）。因此"已确认且有明确到期日的资金计划"无法成立，不把应收应付塞进 A 类，避免把预测当成已确定资金。

## 二、单据级防重复

v1 使用"客户汇总应收 / 供应商汇总应付"，同一客户多张订单会被合并成一条，既无法定位单据，也难以判断是否已收款。v2 改为**逐单计算**：

```text
订单未结余额 = 订单金额 − 已过账收款核销 − 已确认退货 + 客户期初应收（单独一条）
采购未结余额 = 采购金额 − 已过账付款核销 − 已确认退货 + 供应商期初应付（单独一条）
```

- 已取消订单不在 `AR_STATUS/AP_STATUS` 内，自然排除；
- 已完成且全额收付的订单余额为 0，自动跳过；
- 每张单据在预测里只出现一次，`order_no` 唯一，前端可直接追溯到单据。

## 三、客户回款 / 供应商付款模型

对每个客户（供应商）统计已过账收付款的 `付款日 − 下单日`（限 0–365 天）：

| 指标 | 含义 |
|---|---|
| `samples` | 历史样本笔数 |
| `avg_days` / `median_days` | 平均 / 中位回款（付款）天数，取中位优先，抗极端值 |
| `cv` | 离散系数（标准差/均值），衡量稳定性 |
| `confidence` | 置信度 = 0.35 + min(样本,10)/10 × 0.45 − min(cv,1.5) × 0.2，夹在 [0.15, 0.9] |

预计到期日：`today + max(周期 − 账龄, 0)`。没有历史样本时退化为 30 天默认周期，置信度 0.2，并在依据里写明"样本 0 笔"。
风险等级：账龄 > max(2×周期, 60) 为高，账龄 > 周期 为中，其余为低。

## 四、三情景

| 情景 | 回款时间 | 回款金额 | 新增收入 | 采购支出 |
|---|---|---|---|---|
| 保守 | ×1.20（推迟 20%） | ×0.85 | ×0.8 | ×1.1 |
| 基准 | ×1.00 | ×1.00 | ×1.0 | ×1.0 |
| 乐观 | ×0.85（提前 15%） | ×1.00 | ×1.2 | ×1.0 |

情景系数集中在 `SCENARIOS`，接口会把每档假设原文返回给前端（`scenarios.*.assumption`），不做隐性调整；A 类余额在三种情景中完全一致。

## 五、滚动区间与分桶

| 预测周期 | 分桶 | 说明 |
|---|---|---|
| 7 天 | 按天（7 桶） | 短期资金安排 |
| 30 天 | 每 7 天（5 桶） | 常规经营节奏 |
| 90 天 | 每 15 天（6 桶） | 季度资金规划 |

每桶给出 `b_inflow / c_inflow / b_outflow / c_outflow / net / closing_balance`；
`期末预计资金 = 期初资金 + 预计流入 − 预计流出`，逐桶滚动。

**区间口径**：只把到期日落在预测区间内的 B 类单据计入 `summary`；区间外的应收应付仍完整列在 `inflows/outflows` 与 `certainty.B` 中，前端可查看但不会虚增本区间资金。

## 六、预测留痕与准确率

`record_forecast` 写入 `prediction_snapshots`：

| 字段 | 内容 |
|---|---|
| `kind` | `cashflow` |
| `model` | `cashflow_v2_scope_scenario` |
| `predicted` | 基准情景期末余额 |
| `period_start/period_end` | 预测日 / 预测日 + 周期 |
| `confidence` | B 类平均置信度 |
| `owner` | 数据范围（空=全部数据） |
| `detail` | 三情景汇总、A/B/C 金额、余额来源（JSON） |

`evaluate_forecasts` 只回填 **已结束周期**（`period_end <= now`）的快照：

```text
误差 = |预测期末余额 − 实际资金余额| / max(|预测|, |实际|, 1)
准确率 = 1 − 平均误差
```

- 未结束周期不参与统计（不会把"还没发生"当成预测错误）；
- 数据范围为个人的快照拿不到企业真实余额，标记 `skipped_scope_limited`，不伪造实际值；
- 按 7/30/90 天分档输出准确率，样本不足时明确返回 `samples=0`。

## 七、风险预警

| 类型 | 触发条件 | 关键字段 |
|---|---|---|
| `cash_gap_7d / 30d / 90d` | 对应周期基准情景最低余额 < 0 | 缺口金额、缺口日期、A/B/C 依据、相关应付单据 |
| `receivable_delay` | 存在账龄 > 30 天的未结订单 | 逾期客户、金额、最长账龄、订单号 |
| `payable_concentration` | 单一供应商占预计付款 ≥ 40% | 供应商、金额、占比 |
| `cashflow_deterioration` | 近 30 天净现金流 < 前 30 天 × 70% | 两期净现金流与变化率 |
| `purchase_over_cash` | 近 30 天采购额 > 账面资金 | 采购额、资金余额 |

AI 只根据这些结构化风险生成建议，不执行付款、转账或记账；建议内容全部来自规则计算，大模型仅负责解释。

## 八、与旧版（v1）的兼容

- `buckets / summary / inflows / outflows / opening_balance / balance_source / balance_label / assumptions / certainty_note` 字段保留，旧前端可继续读取；
- `buckets` 新增 `a_inflow / b_inflow / c_inflow / b_outflow / c_outflow`；
- `confirmed_inflow / confirmed_outflow` 恒为 0（A 类已体现在期初余额，不再重复计入流量），避免"期初余额 + 已确认流入"重复计算。
