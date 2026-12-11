# 智能生产协同中心 · 架构设计

## 1. 分层

```
前端 ProductionCenter.vue
  ├─ production-center/ProductionOrders.vue    工单 / 材料账本 / 领料 / 报工 / 完工
  ├─ production-center/ProductionMaterials.vue MRP / 备料 / 超领 / 损坏退料
  └─ production-center/ProductionLines.vue     产线 / 适配 / 维护 / 故障
API  routers/production_center.py（/api/production-center）
服务 services/production_center/
  ├─ orders.py       销售需求分析、工单创建/下达/取消、MTS 备货建议
  ├─ scheduling.py   自动排程、重排、冻结、加急三方案、计划版本/恢复
  ├─ lines.py        产能、适配、维护窗口、冲突与利用率
  ├─ mrp.py          多级 BOM、净需求、缺料、采购建议、供应商表现
  ├─ allocations.py  全局物料预留、备料任务、分配总览
  ├─ materials.py    领料、消耗、超领、损坏、报废、退料、台账
  ├─ execution.py    报工、完工入库、材料成本、计划实际偏差
  ├─ exceptions.py   异常扫描、去重指纹、处理
  ├─ analytics.py    总览指标、今日安排、学习建议
  └─ serializers.py  统一输出结构
数据 models.py / database.ensure_schema（老库自动补列）
依赖 services/stock.py（库存与流水）、reservation.py、demand_forecast.py、audit.py、permissions.py
```

## 2. 数据模型

| 表 | 作用 | 关键约束 |
|---|---|---|
| `production_policies` | 产品策略 MTO/MTS/混合、安全库存、批量、提前期 | `product_id` 唯一 |
| `production_lines` | 产线状态、班次、标准产能、效率、换线 | `code` 唯一 |
| `production_line_capabilities` | 产品 × 产线优先级/速度/效率 | `(line_id, product_id)` 唯一 |
| `production_line_maintenances` | 维护/换线/停机窗口 | 排程跳过 |
| `production_plan_versions` | 排程快照（JSON 明细） | `version` 递增 |
| `production_material_allocations` | 全局预留账本 | 预留不产生库存流水 |
| `production_material_ledger` | 领料/超领/消耗/损坏/报废/退料流水 | `idempotency_key` 唯一 |
| `production_overissues` | 超领单与分阶段数量 | `overissue_no` 唯一 |
| `production_damage_records` | 损坏记录与处理状态 | 仓库损坏才扣库存 |
| `production_return_records` | 退料与质量状态 | 只有合格/放行才恢复库存 |
| `production_reports` | 报工（投入=良品+不良+返工+报废+损耗） | `idempotency_key` 唯一 |
| `production_finished_receipts` | 完工入库（良品入可售库存） | `idempotency_key` 唯一 |
| `production_exceptions` | 异常与指纹 | 未处理不自动消失 |
| `production_change_requests` | 加急/重大变更审批 | 审批通过才执行 |
| `production_ai_decisions` | AI 决策留痕 | 记录风险与是否自动执行 |
| `production_settings` | 风险阈值、冻结天数、班次 | 单行配置 |

`production_orders` / `production_materials` 通过 `ensure_schema` 增量补列，老库升级不需要重建。

## 3. 关键流程

### 3.1 销售驱动（MTO）

1. `GET /sales-orders/{id}/analysis`：订单数量 − 可分配库存（扣除他人预留与安全库存）→ 待生产数量。
2. `POST /sales-orders/{id}/plan`：按待生产数量创建工单，同一销售订单同一产品不重复建未完工工单。
3. 工单 `draft → planned（排程）→ released（下达/固化 BOM 版本）→ in_progress（领料/报工）→ completed`。

### 3.2 排程

- 排序：优先级 DESC → 计划开始 → ID。
- 产线：产品适配关系，跳过故障/暂停/维护产线；未配置标准产能直接跳过并说明原因。
- 时长：`换线分钟 + 数量 / (速度 × 效率) × 60`。
- 时间窗：每天 `班次 × 每班工时 × 效率 − 清洁时间`，跨天顺延，跳过维护窗口。
- 冻结：`in_progress / completed / frozen / 已开工 released / 冻结窗口内` 不移动。
- 每次排程写 `production_plan_versions`，可恢复；恢复同样保护已开工与冻结工单。

### 3.3 超领状态机

```
draft → submitted → （低风险且开启自动批准）approved
                 → （中风险）submitted → approved / rejected
                 → （高风险）warehouse_review → approved / rejected
approved → partial_issued → issued → partial_returned → completed
```

- 申请、批准、发料、退料四组数量分开存储。
- 发料写入 `StockLog`（biz_type=生产超领）与材料台账（overissue_issue）。
- 退料合格才回库；待检/不合格只登记。

### 3.4 材料平衡

```
正常领料 + 超领发料 = 实际消耗 + 损坏（含报废） + 退料 + 线边余额
```

完工前若线边仍有整数余额，默认自动退料；小数或无法退回时阻止完工并列出明细。

### 3.5 完工入库

1. 校验已报工且良品 > 0。
2. 未登记消耗时按 `实际投产 × BOM × (1+损耗)` 计算，整单位向上取整。
3. 良品入正常库存（`生产入库`），不良/返工只登记不进入可售库存。
4. 材料成本 = 消耗 + 损坏 − 不计退料重复；加制造费用写回工单与商品成本。

## 4. 权限

| 权限 | 管理员 | 销售 | 采购 | 仓管 | 财务 |
|---|---|---|---|---|---|
| `production:view` | ✓ | ✓ | ✓ | ✓ | ✓ |
| `production:manage` | ✓ | | | ✓ | |
| `production:schedule` | ✓ | | | ✓ | |
| `production:issue` | ✓ | | | ✓ | |
| `production:approve` | ✓ | | | | ✓ |

风险分级、低风险自动批准开关只允许管理员修改。

## 5. 并发、幂等与失败恢复

- 领料/超领发料使用服务端事务 + 库存服务校验，库存不足直接失败，不出现负库存。
- 报工、完工入库、退料、超领发料均支持 `idempotency_key`，重复提交返回既有结果或 409。
- 同一批库存通过预留账本防重复占用；实际扣减仍以库存服务为准。
- 排程失败不影响已下发工单；排程结果落版本，可恢复。
- 异常记录按指纹去重，未处理不会自动消失。
