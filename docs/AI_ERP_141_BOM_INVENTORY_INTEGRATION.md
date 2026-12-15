# AI-ERP 1.4.1 P0：BOM 实时库存联动交付说明

## 1. 审计结论（先复用，未重复建设）

| 能力 | 现有实现 | 本轮处理 |
|---|---|---|
| 库存口径 | `backend/app/services/inventory_center.py`（实际/冻结/待检/待入）、`reservation.py`（预留）、`transfer.py`（在途） | 直接复用，BOM 聚合只做批量读取 |
| 库存扣减与流水 | `services/stock.py::apply_stock_change / deduct_stock` | 领料、出库仍走原服务，BOM 查询不触碰库存 |
| MRP | `services/production_center/mrp.py::explode / stock_context / active_bom` | 需求测算复用 explode，未另写算法 |
| 生产领料 | `production_center/materials.py`（正常领料、超领、退料、批次占用、幂等） | 新增只读领料预览接口，页面展示需求/库存/批次 |
| 批次与库位 | `StockBalance` + `StorageLocation` + `inventory` 路由 `/stock/{id}` | 批量批次查询 + 复用 `StockDetailPanel` 下钻 |
| BOM 主从 | `routers/bom.py`、`views/Bom.vue` | 扩展库存接口与主从表列，不新建 BOM 系统 |

BOM 原有字段仅有 `stock_qty`（总库存），无法区分可用/预留/冻结，也没有仓库分布、批次库位、逐层展开与缺料清单。

## 2. 后端新增接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/boms/{id}/stock?planned_qty=&warehouse_id=&include_batches=` | 成品库存 + 子件库存（实际/可用/预留/冻结/待入/在途/仓库分布/更新时间） |
| GET | `/api/boms/{id}/stock-tree?planned_qty=&warehouse_id=` | 多级 BOM 逐层库存展开，含每层需求/可用/缺料/仓库分布 |
| GET | `/api/boms/{id}/requirements?planned_qty=&warehouse_id=` | 复用 MRP 的生产需求、缺口与建议采购、缺料清单 |
| GET | `/api/production-orders/{id}/issue-preview?warehouse_id=` | 工单领料预览：需求、已领、待领、可用、冻结、批次/库位 |

所有接口均要求 `bom:view` 或 `production:view`，服务端 `require_perm` 校验。

### 2.1 库存口径（与既有库存服务一致）

```
可用库存 = 实际库存 − 预留库存 − 冻结库存
```

- 实际：`StockBalance.quantity` 汇总；
- 预留：销售确认订单占用（`StockReservation` 活跃记录）；
- 冻结：`StockBalance.frozen_qty`；
- 待入 / 在途：只作为未来供应参考，不计入可用；
- 指定仓库时，实际与冻结按仓库过滤，预留按商品整体保守扣减（预留记录不区分仓库），宁可少算可用，不允许超发。

### 2.2 批量查询与性能

- 成品与全部子件库存：1 次分组 SQL；
- 仓库分布：1 次分组 SQL；
- 批次/库位：1 次查询后按商品分组，默认每商品 30 条；
- 需求测算：叶级物料一次批量取库存与商品档案；
- 多级展开：商品与子 BOM 使用进程内缓存，避免逐节点重复查询；
- 展开上限 2000 行、层级上限沿用 MRP `MAX_BOM_DEPTH`，循环引用直接截断并返回 warning。

测试 `test_bom_stock_query_is_batched_for_large_bom` 构造 1000 个子件 BOM，断言：
- 返回 1000 行；
- 请求耗时 < 10s；
- SQL 执行次数 < 200（远低于逐子件 N+1 的 1000+ 次）。

## 3. 多级 BOM 逐层展开

- 每一层单独一行（`level`、父商品、本层需求），**不同层级需求不合并**；
- 每层子件需求 = 父层需求 × 单位用量 ÷ 标准产出 × 单位换算 × (1 + 损耗率)；
- 每层单独计算可用与缺料，并给出 `level_summary`（本层物料数/需求/可用/缺料/缺料项）；
- 替代料沿用既有 BOM 替代料规则（MRP 展开逻辑），本模块不另建替代料算法。

## 4. 生产需求计算

- 直接调用 `mrp.explode`，叶级物料汇总；
- 本轮修正 MRP 展开：理论需求纳入 BOM 行损耗率（`need × (1 + loss_rate)`），与 BOM 成本口径一致；
- 输出：计划数量、理论需求、已领（BOM 维度为 0，工单维度由领料预览给出）、待领、实际、可用、预留、冻结、缺口、建议采购；
- `建议采购数量 = max(缺口 − 待入 − 在途, 0)`，并附带中文计算口径说明；
- 缺料清单可在页面导出 CSV。

## 5. 生产领料联动

- 选择工单后加载 `issue-preview`，展示 BOM 需求、已领、待领、可用、冻结、缺料、仓库与批次/库位；
- 支持部分领料、多次领料；提交仍调用既有 `/issue`，库存扣减与流水由 `stock.py` 事务完成；
- 库存不足时后端返回 400，页面明确提示；禁止负库存由库存服务统一保证；
- 超领、退料、补料继续走生产协同中心 `production_center/materials.py`（超领需权限与审批，带幂等键）。

## 6. 一致性与事务

- 查看 BOM、打开需求页、预览领料均为只读，不修改任何余额；
- 草稿保存不扣减库存；
- 只有正式领料/出库过账才写入 `StockLog` 并扣减 `StockBalance`；
- 并发扣减、重复提交由既有两个机制保障：行级条件更新 + 幂等键（生产协同中心）；
- BOM 库存查询与库存服务使用同一数据源，不维护第二套库存表。

## 7. 前端

`frontend/src/views/Bom.vue`：
- 主从详情抽屉新增「实时库存」区：成品实际/可用/预留/冻结/待入/在途/仓库分布/更新时间；
- 子件表新增：子件编码、名称、规格、单位、BOM 用量、损耗率、理论需求、当前库存、可用、已预留、冻结、缺料、状态、库存仓库；
- 计划数量与仓库筛选变化后重新聚合；
- 点击库存数字打开 `StockDetailPanel` 查看批次/库位/流水；
- 「需求与缺料」弹窗展示需求、库存、缺口、建议采购、计算口径，并支持导出缺料清单；
- 「多级库存展开」弹窗展示逐层表格与逐层汇总。

`frontend/src/views/Production.vue`：
- 领料改为预览弹窗，自动加载 BOM 需求与库存，展开行显示批次/库位，支持部分领料与多次领料。

## 8. 测试结果

后端：

```
pytest tests/test_bom_stock.py -q
5 passed
```

覆盖：成品/子件库存、可用=实际−预留−冻结、按仓库筛选、查看不扣库存、MRP 损耗率需求、缺料清单、多级层级不合并、部分领料后待领/可用变化、超领/负库存拦截、1000 子件批量性能。

Playwright：

```
npx playwright test e2e/bom-stock.spec.js --reporter=list
3 passed
```

覆盖：BOM 详情库存与子件列、库存下钻批次弹窗、需求与缺料弹窗/导出按钮、多级展开、生产领料预览字段、未登录访问 401/403。

全量后端回归：见 `docs/AI_ERP_141_BOM_STOCK_E2E_REPORT.md` 与 CI 结果。

## 9. 已知限制

1. 简单生产订单 `/issue` 仍按整单剩余数量校验，不带幂等键；需要幂等与超领审批时使用生产协同中心领料。
2. 批次扣减仍由库存服务按 FEFO 自动选择，页面展示批次但不支持指定批次出库（避免绕开既有批次策略）。
3. 指定仓库时预留为商品级保守扣减，可能出现「其他仓预留导致本仓可售偏少」，属于安全侧偏差。
4. 多级展开为按需接口，未做跨请求缓存；超大 BOM 建议按层懒加载。

## 10. PR

- PR-A：https://github.com/hukun2005/ai-erp/pull/58
