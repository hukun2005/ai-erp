# AI-ERP 2.2 MRP 与生产协同联动报告

> 结论：MRP、排程、齐套、领料/报工/入库在生产协同中心已完整实现，本次**未重建**；
> 只做了 BOM 侧口径对齐（PR-C）与库存口径统一（PR-D），以下说明现状、复用关系与缺口。

## 1. 现有能力（禁止重建）

`services/production_center/`：

- `mrp.py`：多级 BOM 展开（最大 6 层、环检测）、净需求、齐套检查、缺料清单、建议采购；
- `bom_versions.py`：生产 BOM 版本、工单版本锁定、变更申请与审批、版本差异与成本影响；
- `orders.py`、`scheduling.py`、`materials.py`、`execution.py`、`allocations.py`、
  `monitor.py`、`prediction.py`、`knowledge.py`：MTO/MTS、排程、领料/超领/退料、
  报工入库、异常闭环、延期预测。
- `routers/production_center.py` 暴露对应接口。

## 2. 2.2 本次对齐点

1. BOM 主从（PR-C）保存与审核均做循环引用检测，和 `mrp.explode` 的环检测形成前后两道防线；
2. BOM 成本（PR-C）按「物料成本价/移动加权/最近采购价」计算，与 MRP 理论成本口径一致，
   但 MRP 仍使用 `avg_cost` 作为默认价格，未自动读取 BOM 已计算结果；
3. 库存可用量（PR-D）明确为「实际 − 预留 − 冻结」，MRP 净需求当前仍以现存量扣减，
   **这是已知口径差异**：冻结库存可能被 MRP 当作可用；
4. 生产订单下达固化 BOM 快照（PR-C），工单版本锁定机制保持 2.1 行为不变。

## 3. 缺口（本次未做）

- MRP 未接入 PR-D 的 `available_qty`，也未扣减冻结数量；
- MRP 建议采购未写入「到货进度」信息（PR-E 已提供接口，未在建议界面展示）；
- BOM 成本结果未回写 `products` 或 MRP 理论成本；
- 生产齐套未考虑调拨在途（`transfer.in_transit_map`）。

## 4. 后续实施建议

1. MRP 需求计算统一调用 `services/inventory_center.py` 的可用量口径，先只读替换，不改表；
2. 建议采购列表增加「在途/待入/已订购未到」列，复用 PR-E 的 `receipt_summary`；
3. 齐套检查把调拨在途计入「预计可用」，并按到达日期排序；
4. BOM 成本计算保留手工触发，避免每次 MRP 都跑成本递归。

## 5. 风险

- MRP 口径切换会影响建议采购数量，需保留「按现存量」与「按可用量」对比一版再切换；
- 冻结库存若被 MRP 当作可用，会导致缺料工单被误判为齐套。
