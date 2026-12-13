# AI-ERP 2.2 智能仓库作业中心报告（现状与缺口）

> 结论：本次**未新建**仓库作业中心页面。现有入库、出库、调拨、盘点、调整已能完成实际作业，
> 缺的是「统一作业台」视图与跨单据的作业流水串联，以下如实记录。

## 1. 现有能力（可直接复用）

| 作业 | 路由/服务 | 能力 |
|---|---|---|
| 采购入库 | `routers/inbounds.py` + `services/stock.apply_stock_change` | 草稿→确认入库→取消回滚；批次/效期；照片识别 |
| 销售出库 | `routers/outbounds.py` + `services/stock.deduct_stock` | 一单多批发货；确认出库扣库存；签收；取消回滚 |
| 调拨 | `routers/transfers.py` + `services/transfer.in_transit_map` | 发出扣源仓、在途、到达入目标仓 |
| 盘点 | `routers/stocktakes.py` | 实盘录入、差异处理、按库位调整 |
| 库存调整 | `routers/adjustments.py`、`/api/inventory/adjust` | 盈亏、报损、批量调整 |
| 批次追溯 | `GET /api/inventory/batch-trace` | 入库→库存→出库→销售订单 |
| 库存流水 | `stock_logs` + `GET /api/inventory/logs` | 每笔变动前后数量、单号、操作人 |
| 库存口径 | PR-D `services/inventory_center.py` | 实际/预留/冻结/可用/待入/待出/在途 |

## 2. 缺口

- 没有「今日待收货 / 待发货 / 待上架 / 待拣货 / 待盘点」统一作业台，需逐页进入；
- 没有拣货任务模型：出库单只有草稿/已出库/签收，没有「拣货中、部分拣货」；
- 没有库位推荐与上架策略，入库需人工选库位；
- 批次追溯只到销售订单，未反查「领料→生产订单→完工品」（生产侧有物料记录，但追溯页未串联）；
- 没有作业绩效（人均行数、及时率）。

## 3. 后续实施建议

1. 先建只读「仓库作业台」：聚合待确认入库单、待发货出库单、在途调拨、待盘点任务，
   复用各模块列表接口，不新建数据；
2. 再引出库拣货任务表（出库单行 → 库位/批次分配），库存扣减仍走 `deduct_stock`；
3. 库位推荐使用 ABC/近效期规则，先在服务层提供建议，不自动改库存；
4. 批次追溯补齐生产领料与完工入库链路，复用 `production_materials` 与 `stock_logs.ref_no`。

## 4. 风险

- 直接新建「作业中心」独立库存表会与 `stock_balances` 冲突，必须禁止；
- 拣货任务需与预留（`stock_reservations`）口径一致，否则可用量会重复扣减。
