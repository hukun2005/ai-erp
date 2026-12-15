# PRO ERP 销售链路与应收口径（PR-03）

- 基线：main `a3d4cc0`
- 分支：`feat/pro-erp-sales-closure`
- 对应缺口：G-02（应收按订单金额而非出库实际金额）
- 前置阅读：`PRO_ERP_FULL_GAP_AUDIT.md` §2 销售域、§5 G-02

---

## 1. 变更内容

新增 `services/receivables.receivable_basis()` 作为应收的**唯一取数入口**：

| 订单情形 | 应收入账基数 | 来源标记 |
|---|---|---|
| 已有出库单（`shipped`/`signed`） | 该订单**已出库金额合计** | `outbound` |
| 没有任何出库记录的已确认订单（`confirmed`/`completed`） | 订单金额（保持旧行为） | `order` |
| 已取消订单 | 不计应收 | — |

调用方全部改为使用该入口：

- `customer_receivables`（账龄）
- `receivable_total`（应收总额）
- `open_orders`（核销候选）
- `build_statement`（客户对账单期初/本期增加）

未新建表、未新增第二套应收算法。

### 为什么保留「未出库按订单金额」

`credit.exposure`（信用占用）、现金流预测（B 类流入）、`period` 结账、`automation` 逾期提醒都依赖
「确认订单即形成应收」的既有语义。若改成「仅出库才确认应收」，已确认未发货订单会从应收、
信用占用和现金流中同时消失，属于跨模块行为破坏。因此本 PR 只修正**已经出库**的部分：
一旦开始出库，应收立刻以实际出库金额为准，不再按订单全额高估。

---

## 2. 行为对比

| 场景 | 变更前 | 变更后 |
|---|---|---|
| 订单 4×100=400，未出库 | 应收 400 | 应收 400（不变） |
| 订单 400，已出库 2 件 | 应收 400（高估） | 应收 200 |
| 出库单取消 | 应收 400 | 应收回到 400 |
| 收款核销 400（已出库 200） | 允许，核销后余额 -200 | 400 拒绝，提示未结余额 200 |
| 对账单本期增加 | 订单金额 | 已出库订单记「销售出库」，未出库记「销售确认」 |

---

## 3. 测试（真实执行）

```
cd backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr03_sales_closure.py
# 4 passed in 27.28s

.\.venv\Scripts\python.exe -m pytest -q tests/test_e2e_business_flow.py tests/test_approval_credit.py
# 5 passed in 34.95s
```

新增用例：

1. `test_receivable_uses_shipped_amount_after_partial_shipment` —— 部分出库后应收 400 → 200。
2. `test_unshipped_order_keeps_order_basis` —— 未出库订单仍按订单金额计应收（兼容）。
3. `test_cancel_shipped_outbound_restores_order_basis` —— 取消出库应收回退。
4. `test_allocation_capped_by_shipped_amount` —— 核销超已出库金额被拒。

既有 `test_e2e_business_flow`（确认即应收 600、现金流 B 类 600）与 `test_approval_credit`（额度拦截）
未修改、全部通过，证明没有破坏「确认即应收」链路。

---

## 4. 已知限制

1. 应收确认点仍是「订单确认 + 出库修正」，不是标准的「出库过账生成应收单」；
   要彻底落地需要应收单据化（G-08 单据生命周期），不在本 PR 范围。
2. 金额仍为 `Float`（G-06），税额未拆分，归 PR-07。
3. 销售报表的及时交付率、退货率、人员业绩仍未实现（G-09 剩余部分）。
4. 出库单取消后应收回退依赖 `shipped`/`signed` 状态过滤，历史脏数据（手工改状态）不在自动修复范围。
