# PRO ERP 业务链路图（PR-02 采购闭环定稿）

- 基线：main `a3d4cc0`
- 本 PR 分支：`feat/pro-erp-purchase-closure`
- 对应缺口：G-01（采购入库不形成应付业务口径）、G-09 部分（采购结算明细口径）
- 审计依据：`PRO_ERP_FULL_GAP_AUDIT.md` §2 / §5，`PRO_ERP_REUSE_AND_DUPLICATION_MAP.md`

---

## 1. 采购主链路（代码取证）

| 环节 | 入口 | 关键实现 | 落库/联动 |
|---|---|---|---|
| 采购申请 | `routers/requisitions.py`（7 路由） | `convert` 转订单 | `PurchaseRequisition` |
| 采购订单 | `routers/purchase.py` | `POST /api/purchase-orders` 建草稿；`/status` 支持 submit/approve/reject/order/receive/cancel | `PurchaseOrder` + `PurchaseOrderItem` |
| 审批 | `approval_flow` + `approvals` | 金额分级、快照 `approval_snapshots` | `approval_logs` |
| 到货汇总 | `services/purchasing.receipt_summary` | 订购/已入/剩余/超额四列，多次入库累计 | 只统计 `status='confirmed'` 入库单 |
| 入库单 | `routers/inbounds.py`（8 路由） | 草稿 → confirm；confirm 内 `apply_stock_change`（唯一库存入口） | `InboundOrder`/`InboundItem` + `stock_logs` + `StockBalance` |
| 单据追溯 | `services/document_link.link_inbound_to_purchase` | 采购订单 ↔ 入库单双向链 | `document_links` |
| 来料检验 | `services/quality.auto_iqc_for_inbound` | confirm 时自动建 IQC | `QualityInspection` |
| 采购退货 | `routers/returns.py` 采购段 | 可退明细按原单派生，确认后走库存服务 | `PurchaseReturn` |
| 应付 | `routers/payables.py` + `services/payables.py` | 账龄、未结清订单、付款核销、供应商对账单快照 | `SupplierPayment`/`SupplierPaymentAllocation`/`SupplierStatement` |
| 结算明细 | `services/pro_data.purchase_settlement` | 入库行 + 订单级应付/已付/发票 | 只读派生 |

结论：采购链路**本来就走同一套库存服务与单据追溯**，本次不新建任何表、不新建第二套库存或应付系统。

---

## 2. 本次 PR-02 的变更

### 2.1 应付入账口径：订单金额 → 已确认入库金额（G-01）

变更前：

```
应付 = sum(PurchaseOrder.total_amount where status='received') − 采购退货 − 已付款 + 期初
```

问题：部分入库时订单状态仍是 `ordered`，**完全不计应付**；而一旦有人手工把订单置为 `received`，又按**订单全额**计应付，两个方向都错。

变更后：

```
应付基数(订单) = sum(InboundOrder.total_amount where status='confirmed')
应付 = Σ应付基数 − 采购退货 − 已付款核销 + 期初
```

- 唯一取数入口：`services/payables.payable_basis()`；`supplier_payables` / `payable_total` / `open_orders` / `build_statement` / `pro_data.purchase_settlement` 全部改为调用它，**不存在第二套应付算法**。
- 口径与库存一致：草稿、已取消入库单不计应付；取消已确认入库单后应付自动回退。
- 应付日期由「订单日期」改为「该订单首张已确认入库单的入库日期」，账龄更贴近真实到期。

旧库兼容（不破坏历史数据）：

- 历史订单若状态已是 `received` 且**没有任何已确认入库单**（旧版支持直接改订单状态入库），仍按订单金额计应付，避免升级后应付凭空消失。
- 只要订单存在任意一张已确认入库单，**一律以入库金额为准**，不再混用订单金额。

### 2.2 超收拦截（可配置）

- 新增系统设置项 `system_settings.over_receipt_policy`：
  - `warn`（默认）：保持旧行为，确认入库放行，`receipt_summary.warnings` 继续提示超额。
  - `block`：确认入库前校验「本次入库数量 ≤ 订单未入数量」，超收直接 400，且**在扣减/增加库存之前**拦截，不产生脏库存、不产生应付。
- 校验入口：`services/purchasing.over_receipt_detail()`（复用 `received_qty_by_product`，按商品聚合，同商品多行不会漏检）。
- 设置读写：`GET/PUT /api/settings`，权限 `notify:manage`，审计 `system_setting` + 变更项描述。

### 2.3 入库行税率与生产日期

- `InboundItem` 新增 `tax_rate`（进项税率百分数，0 表示未填）、`production_date`（生产日期，可空）。
- 老库由 `ensure_schema` 幂等补列（`FLOAT DEFAULT 0` / `DATETIME`），历史行不影响既有金额。
- 前端 `Inbound.vue` 明细表新增「生产日期」「税率%」两列，保存时随明细提交。

---

## 3. 行为对比（可核对）

| 场景 | 变更前 | 变更后 |
|---|---|---|
| 订单 10 件 ×38.5，已入库 4 件 | 应付 0（订单未 received） | 应付 154.00 |
| 订单 10 件 ×38.5，已入库 4+3 件 | 应付 0 或手工 receive 后 385.00 | 应付 269.50 |
| 入库单为草稿 | 不计应付 | 不计应付 |
| 取消已确认入库单 | 应付不变（错误） | 应付回退 |
| 重复确认同一入库单 | 第二次 400（原有保护） | 第二次 400，应付不会双计 |
| 超收 12 / 订单 10（策略 block） | 允许，库存多入 2 | 400 拒绝，库存与应付均不变 |
| 超收（策略 warn，默认） | 允许 + 提示 | 允许 + 提示（行为不变） |

---

## 4. 测试证据（真实执行）

```
cd backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr02_purchase_closure.py
# 7 passed in 46.56s

.\.venv\Scripts\python.exe -m pytest -q tests/test_purchase_receipts.py tests/test_v108_approval_exec.py
# 14 passed in 89.55s

.\.venv\Scripts\python.exe -m pytest -q tests/test_pro_data.py
# 7 passed in 45.37s

.\.venv\Scripts\python.exe -m pytest -q tests -k "payable or reconciliation or exchange or report or settings or settlement"
# 22 passed, 496 deselected in 137.17s

cd frontend && npm run build
# ✓ built in 10.90s
```

新增用例（`backend/tests/test_pr02_purchase_closure.py`）：

1. `test_payable_uses_confirmed_inbound_amount` —— 部分入库只按入库金额计应付（269.50，而非 385）。
2. `test_draft_inbound_does_not_accrue_and_cancel_rolls_back` —— 草稿不计提、确认后计提、取消后回退。
3. `test_reconfirm_does_not_double_accrue` —— 重复确认被拒且不双计。
4. `test_over_receipt_blocked_by_policy` —— block 策略下 400、库存为 0、应付为 0；改回 warn 可确认。
5. `test_over_receipt_warn_is_default` —— 默认 warn，超额提示保留。
6. `test_inbound_item_tax_rate_and_production_date_persisted` —— 税率/生产日期落库并回显。
7. `test_payable_requires_permission` —— 无 `payable:view` 直调 403。

---

## 5. 销售链路现状（PR-03 待办，本轮未改）

- 出库：`routers/outbounds.py`，`ship` 内扣库存 + OQC 拦截 + 审批规则；预留/可用量走 `reservation`。
- 应收：`services/receivables.py` 目前仍按 `SalesOrder.total_amount` 计应收，**未按出库实际金额**，与本次采购侧修正后口径不对称。
- 退货：`returns.py` 销售段按退货单确认，未按原出库行冲减。
- 结论：应收口径修正归属 PR-03，本文档不提前声称为已完成。

---

## 6. 已知限制（保留）

1. 应付基数取「已确认入库单金额合计」，入库单金额按入库时单价计算；若后续修改采购订单单价，历史入库金额不回算（属正常业务语义，不做自动追溯）。
2. 采购报表（`reports.py::purchase_report`）仍缺价格趋势、及时交付率、采购员绩效（G-09 未完成部分）。
3. 金额字段仍为 `Float`（G-06），本次不引入 Decimal，税额仅存税率不落税额（税额口径归 PR-07）。
4. 旧版 `POST /api/purchase-orders/{id}/status {"action":"receive"}` 仍可无入库单直接入库并计应付（兼容路径），建议在 PR-08 单据生命周期统一时标注为「历史入口」。
