# AI-ERP 2.2 库存实时明细中心报告

## 1. 本次解决的问题

原库存页面只有「现存 / 已占用 / 在途」三个口径：

- 没有冻结数量，质检、客诉、待处理商品仍会被出库占用；
- 没有「待入库」「待出库」的真实单据口径，只看现存容易误判可用量；
- 没有最后入库/出库时间，无法判断库存是否长期呆滞；
- 明细下钻只有仓库/库位/批次数量，没有冻结与可用分列，也没有冻结操作入口。

## 2. 统一口径（`services/inventory_center.py`）

| 口径 | 计算方式 | 数据来源 |
|---|---|---|
| 实际库存 | 各仓库/库位/批次余额求和 | `stock_balances.quantity` |
| 预留 | 销售确认订单产生的活跃预留 | `stock_reservations(status=active)` |
| 冻结 | 库存行冻结数量求和 | `stock_balances.frozen_qty` |
| 可用 | 实际 − 预留 − 冻结 | 聚合计算 |
| 待入库 | 未完成采购订单数量 − 关联这些订单的已确认入库数量（按商品，不小于 0） | `purchase_orders` + `purchase_order_items` + `inbound_orders/items` |
| 待出库 | 活跃预留数量（已有有效分配但未完成出库） | `stock_reservations` |
| 在途 | 调拨已发出未到达确认数量 | `services/transfer.in_transit_map` |
| 最后入库/出库 | `stock_logs` 中 in/out 的最大时间 | `stock_logs` |

说明：
- 「待入库」只按真实未完成采购单与已确认入库单计算，**不把在途当可用**；
- 预留是商品级口径，仓库明细里不按比例摊派，避免编造仓库分配；
- 所有口径在一个只读服务内实现，列表、详情、MRP 与后续首页共用，前端不再自行算库存。

## 3. 冻结能力

- `stock_balances.frozen_qty` 新列，冻结只影响可用量，**不写库存流水**（不伪造出入库）。
- `POST /api/inventory/frozen`：设置冻结数量（0 = 解冻），必须填写原因，写入审计日志。
- 出库与盘亏全部按「可用量」校验：
  - 手工跨库位出库、销售出库、调拨、盘点调整均不能动用冻结数量；
  - 原子扣减条件改为 `quantity - frozen_qty >= 扣减量`，并发下不会超卖冻结部分。

## 4. API 变化

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/inventory/stock` | 新增 `frozen_qty`、`pending_in_qty`、`pending_out_qty`、`last_in_at`、`last_out_at` |
| GET | `/api/inventory/stock/{id}` | 新增冻结/待入/待出/最后出入库；分布行新增 `frozen_qty`、`available_qty`、`balance_id` |
| GET | `/api/inventory/realtime/{id}` | 单商品实时口径快照：汇总 + 余额 + 最近 20 条流水 |
| POST | `/api/inventory/frozen` | 冻结/解冻，`inventory:adjust` 权限 |

## 5. 前端

- 库存列表新增：冻结、待入库、待出库、最后入库列；有冻结数量时高亮。
- 商品详情新增：冻结、待入库、待出库、最后入库、最后出库。
- 库存分布表新增冻结/可用列与「冻结」按钮，弹窗填写数量与原因，保存后刷新详情与列表。

## 6. 数据库迁移

- `stock_balances` 增加 `frozen_qty INTEGER DEFAULT 0`，老库启动时自动补列；
- 不新增库存表、不改历史流水；
- 回滚：忽略新列即可，旧代码按现存扣减（恢复 2.1 行为）。

## 7. 测试

`backend/tests/test_inventory_center.py`（3 个用例，全部通过）：

1. 冻结 3 件后可用降为 2；出库 3 被拒绝、出库 2 允许；超限冻结被拒绝；解冻后可用恢复；
2. 采购订单产生待入库 10；销售确认订单产生预留/待出库 2，可用与快照一致；
3. 入库确认后最后入库时间有值，实时明细返回余额与流水。

回归：`test_inventory_batches`、`test_concurrency`、`test_outbounds` 共 12 个用例通过；前端 `npm run build` 通过。

## 8. 未完成 / 限制

- 冻结历史只写审计日志，没有独立的冻结/解冻履历表；需要逐条回放时查审计日志。
- 「待出库」等于活跃预留，未单独统计已确认但未开始拣货的出库任务（系统尚无拣货任务模型）。
- 批次维度的预留仍不可指定到批次（预留是商品级），批次分配在出库时按 FEFO 决定。
- 首页业务流程节点尚未接入本服务（PR-B 未完成）。
