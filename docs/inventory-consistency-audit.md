# 库存一致性与事务安全审计

基线 `1539fd6`。本轮真实复现并发问题后修复，新增回归文件 `backend/tests/test_enterprise_inventory_concurrency.py`。

## 1. 统一口径

- 实物余额以 `backend/app/models.py::StockBalance` 的 `quantity` 为准；可用量扣除 `frozen_qty` 和活跃 `StockReservation`。`sync_product_stock` 把余额汇总回 `Product.stock_qty`。
- 本轮在 `stock.py::physical_available_map` 统一“未冻结实物量”：存在余额行时用余额，否则兼容旧数据回退到商品库存；`reservation.available_quantities` 再扣活跃预留。这样预留校验不会把冻结库存当成可用库存。
- 所有库存变更应走 `stock.apply_stock_change`/`deduct_stock`；本轮在入口增加按商品 ID 排序的行锁（SQLite/其他数据库均以不改变业务数量的 UPDATE 取得写锁），防止读改写丢更新。

## 2. 复现前故障（5 项动态失败）

修复前运行新回归：**5 failed / 1 passed，64.06s**。证据保存在审计执行记录（未提交的 `ai-erp-live-state/pre-fix-inventory-concurrency.xml`）。

| 用例 | 初始 | 并发 | 修复前实际 | 预期 |
|---|---|---|---|---|
| 同一入库单重复确认 | 0 | 两次 confirm | 2 个 200，重复入库路径 | 仅一次成功 |
| 两个不同入库单各 +50 | 100 | 两线程 confirm | 最终 150 | 最终 200，流水连续 |
| 同一出库单并发 ship | 100（销售 10 已预留） | 两线程 ship | 一个 200、一个 500，状态竞争 | 仅一次成功，无 5xx，最终 90 |
| 已出库单并发 cancel | 出库后 90 | 两线程 cancel | 两个均 200，重复回库/流水/预留副作用 | 仅一次成功，最终 100，回库流水 1 条 |
| 两订单各预留 70 | 100 | 两线程 confirm | 两个均 200，总预留 140 | 仅一单成功，预留 70 |

## 3. 修复后的回归

**7 passed / 0 failed，52.75s**（含并发销售退货确认：8/10 退货仅一次成功，库存 90→98，退货入库流水 1 条；以及冻结 30/总量 100 时 80 的订单被拒绝、70 的订单可确认的冻结口径校验）。

修复方法：

1. `versioning.claim_status`：先 flush 本事务参数，再执行 `UPDATE ... WHERE id=? AND status IN (...) SET status=?`；rowcount=0 表示其他请求已声明该状态，返回现有 400/409；相关库存/流水/业务记录与状态在同一事务，失败整体回滚。
2. `inbounds.py`：confirm 为 `draft→confirmed`，cancel 为 `draft|confirmed→cancelled`；确认/取消前先声明，防重复入库/重复回冲。
3. `outbound.py`：ship 为 `draft→shipped`；sign 为 `shipped→signed`；cancel 为 `draft|shipped|signed→cancelled`；ship 在声明状态后才扣库存/写流水/建 OQC。
4. `purchase.py`：直接采购 receive/cancel 同样条件声明；`sales.py` 的销售订单直发确认由 `confirm_order` 条件声明，出库模式由预留检查 + 失败回滚约束。
5. `reservation.py`：确认订单前锁商品行，检查同一订单活跃预留防重复，按冻结后的实物量减活跃预留做整单校验；允许欠货路径复用同一计算。
6. `returns.py` / `transfer.py`：销售/采购退货确认/取消、调拨发出/到达/取消均在副作用前声明状态；退货还锁商品行后再算已退数量防跨退货单超退。
7. 首次分支 E2E 发现并修复状态声明后的退货自计数：当前退货单已置为 confirmed 后，`sales_returned_qty/purchase_returned_qty` 必须排除当前退货单 ID，否则会把自己的数量算成已退而误拒合法退货；新增 8/10 退货回归通过。

## 4. 当前边界与未完成项

- 修复覆盖 SQLite 主部署；PostgreSQL/MySQL 未在本轮做数据库实测，虽然使用通用 SQLAlchemy/SQL 行锁思路，不能标记已验证。
- SQLite 仍是单写者模型；一写多读和小规模并发可用，不等于 100 并发写 SLA。长事务会阻塞其他写者，`DB_POOL_TIMEOUT` 不能替代业务幂等与重试。
- 盘点 `stocktakes.py`、手工调整 `adjustments.py`、质量冻结/解冻、生产领退料/成本冲销、批量导入等未全部完成专用并发复现；它们仍可能直接写余额或依赖应用级幂等检查，下一阶段必须补同表并发测试和异常注入。
- 本轮未执行真实生产库核对；建议上线前在隔离副本运行一致性核对（余额 vs 流水、商品汇总 vs 余额、仓库/批次/预留/冻结、采购入库/销售出库/生产领退料），将异常清单交业务确认。
- 禁止用前端禁用按钮、仅靠 API 200 或仅靠唯一键报错来认定一致；应以事务最终余额、流水、预留、状态和失败回滚为依据。

## 5. 恢复与异常处理结论

在已覆盖的并发场景中，失败请求会返回 4xx 并回滚，不再出现 5xx 或重复成功；原库存不足/超收等业务错误有明确 detail。未执行数据库中途崩溃、断电、网络断开后重试、后台任务重复执行等真实故障注入，不能标记为通过。
