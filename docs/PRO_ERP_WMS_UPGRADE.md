# PRO ERP 高级 WMS 仓储升级验收报告（PR-19）

对应任务书：第八部分（§8.1–§8.4）。

## 1. 交付内容

### 8.1 库存状态分类

`GET /api/wms/stock-status` 按商品输出九类状态口径，并由测试固定「待检 ≠ 冻结」：

| 状态 | 口径来源 | 字段 |
|---|---|---|
| 正常/在手库存 | `stock_balances.quantity` 汇总 | `on_hand_qty` |
| 可用库存 | 在手 − 冻结 − 预留 | `available_qty` |
| 预留库存 | `stock_reservations` 活跃行 | `reserved_qty` |
| 待检库存 | `quality_inspections.hold_qty > 0`（IQC hold） | `pending_inspection_qty` |
| 冻结库存 | `stock_balances.frozen_qty` 扣除待检部分（客诉/待处理隔离） | `frozen_qty` |
| 不合格库存 | 未关闭 NCR 的 `remaining_qty` | `unqualified_qty` |
| 已分配库存 | 待发货出库单明细数量 | `allocated_qty` |
| 在途库存 | 调拨已发出未到达 | `in_transit_qty` |
| 待入库存 | 未完成采购订单未入库数量 | `pending_inbound_qty` |
| 报废库存 | NCR 处置方式=报废的累计数量 | `scrapped_qty` |

要点：IQC 待检冻结在强制口径上仍然占用 `frozen_qty`（保证不可出库），
但状态报表把「待检」和「业务冻结」分列，不再混为同一个业务状态；
可用量只扣一次，不会出现「待检 + 冻结」双重占用。

### 8.2 批次与指定批次出库

- 批次维度沿用 `stock_balances`（商品 × 仓库 × 库位 × 批次 + 效期），继续支持 FEFO/FIFO 选批；
- `POST /api/wms/issue` 指定批次出库：必须填写批次号与原因，批次不存在返回 404，
  超量返回 400，扣减精确落在这一个批次行上，不退化到其他批次；
- 批次冻结/解冻沿用 `POST /api/inventory/frozen`（PR-04），波次分配时自动跳过冻结数量。

### 8.3 仓库作业：波次拣货 + 拣货复核

新增模型 `wave_pick_tasks` / `wave_pick_lines`，接口：

| 接口 | 说明 |
|---|---|
| `POST /api/wms/waves` | 创建波次：可合并多张待发货出库单，也可手工指定商品 + 批次 |
| `GET /api/wms/waves` | 波次列表（状态/仓库筛选） |
| `GET /api/wms/waves/{id}` | 波次明细 |
| `POST /api/wms/waves/{id}/pick` | PDA/扫码拣货（条码或 SKU + 批次 + 数量） |
| `POST /api/wms/waves/{id}/verify` | 拣货复核（必须全部拣满） |
| `POST /api/wms/waves/{id}/post` | 复核后出库（统一库存服务扣减） |
| `POST /api/wms/waves/{id}/cancel` | 取消未出库波次 |

状态机：`picking → picked → verified → posted`，另有 `cancelled`。
- 未拣满不能复核（返回未拣满明细）；
- 未复核不能出库；
- 已出库重复提交、已出库取消均返回 400，保证幂等；
- 扫码超量、扫到不在本波次的商品直接拒绝。

### 8.4 库存安全

- 波次出库与指定批次出库都只调用 `services.stock.apply_stock_change`，
  库存余额、`stock_logs` 流水、商品总库存三者同事务更新；
- 出库使用原子条件更新 `quantity - frozen_qty >= take`，并发下不会超卖；
- 波次明细逐行记录计划量/已拣量/已出库量，出库流水 `biz_type=波次拣货出库` 可按波次号追溯；
- 状态机 + 500ms 级别不允许重入的接口校验，避免重复扣减。

## 2. 验收证据

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr19_wms.py
# 4 passed

.\.venv\Scripts\python.exe -m pytest -q tests/test_pr09_permission_matrix.py `
  tests/test_pr04_warehouse_closure.py tests/test_pr06_quality_hold.py tests/test_inventory_center.py
# 19 passed
```

`tests/test_pr19_wms.py` 覆盖：
1. 待检与冻结分列、可用量只扣一次；
2. 波次按 FEFO 拆批次、扫码拣货、复核、出库后批次余量精确；
3. 重复出库/未复核出库/已出库取消被拒绝，流水合计等于出库数量；
4. 手工指定批次必须命中真实批次；指定批次出库不影响其他批次，超量与缺批次/原因被拒绝。

## 3. 未完成与边界（如实登记）

| # | 事项 | 现状 | 计划 |
|---|---|---|---|
| 1 | PDA 客户端 App | 后端已提供扫码拣货接口（条码/SKU + 批次 + 数量），无独立 PDA 应用 | 需要时做 PWA 或安卓壳，复用现有接口 |
| 2 | 上架/库位转移/装箱/出库复核独立单据 | 库位转移复用调拨单与库存调整；装箱与出库复核暂以波次复核覆盖 | 按真实装箱场景再建模 |
| 3 | 波次与销售预留的联动 | 波次分配只避开冻结量，不消耗 `stock_reservations` 预留 | 接入预留后可防止同一订单被重复拣货 |
| 4 | 序列号级拣货 | 库存仍按数量管理，`serial_managed` 仅为主数据标记 | 与序列号台账一起做 |
| 5 | 前端口径页面 | 状态分类与波次仅有后端接口 | 按需补「仓储作业」前端页 |
