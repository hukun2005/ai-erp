# 生产最终扩展实施报告（PRODUCTION_FINAL_EXPANSION_IMPLEMENTATION）

## 1. 总体说明

本次是在 PR #16 智能生产协同中心之上的**增量扩展**，未重建任何已有能力。MTO/MTS 分析、排程、MRP、领料/超领/损坏/退料、报工/完工、异常中心与 AI 学习全部保留并继续通过原有测试。

分支：`feature/production-final-expansion`　PR：#17（见 PR 链接）

## 2. 新增数据表

| 模块 | 表 |
|---|---|
| 追溯 | `production_batches`、`production_batch_movements`、`production_batch_trace_links` |
| 版本 | `production_bom_versions`、`production_route_versions`、`production_order_version_locks` |
| 设备 | `production_equipments`、`production_equipment_runs`、`production_equipment_faults`、`production_maintenance_plans`、`production_maintenance_tasks` |
| 交接班 | `production_shifts`、`production_shift_handovers` |
| 成本利润 | `production_cost_items`、`production_cost_settlements`、`production_sales_profit` |
| 自动化 | `production_automation_runs` |

全部为新增表，旧库自动建表，无需删除或改写历史数据。版本变更复用既有 `production_change_requests`（`change_type=version_change`）。

## 3. 新增服务

| 文件 | 职责 |
|---|---|
| `services/production_center/traceability.py` | 批次建档、台账钩子、正向/反向追溯、影响分析、批次冻结 |
| `services/production_center/bom_versions.py` | BOM/工艺版本状态机、工单版本锁定、变更申请与执行、版本对比与成本分析 |
| `services/production_center/equipment.py` | 设备、运行、故障、维护计划/任务、故障排程分析与低风险自动转线 |
| `services/production_center/handover.py` | 班次定义、交接班报告、下一班任务、签收 |
| `services/production_center/costing.py` | 材料成本分列、成本明细、结算（暂估/最终）、差异、订单利润 |
| `services/production_center/automation.py` | 幂等执行留痕、跨模块巡检、经营简报 |

## 4. 集成点（复用而非复制）

- 材料台账 `append_ledger` 写入后调用 `traceability.hook_ledger`，批次流水与业务流水一一对应。
- 领料/超领/退料自动带出真实批次号（先入先出挑选，批次不足不硬凑）。
- 完工入库 `execution.complete` 自动生成成品批次并建立原料→成品追溯关系。
- 排程继续跳过 `production_line_maintenances`；设备故障会写入该停机占用。
- 成本只从台账与成本明细汇总，不改动既有 `order.total_cost` 的语义，结算结果独立成表。
- 审计沿用 `audit.record`；权限沿用 `require_perm` + `has_permission`。

## 5. 新增 API（`/api/production-center`）

- 追溯：`/batches`（列表/建档/详情/冻结）、`/trace/forward`、`/trace/backward`、`/trace/impact`
- 版本：`/bom-versions`（列表/新建/状态/对比）、`/route-versions`、`/version-cost-analysis`、`/orders/{id}/version-lock`、`/orders/{id}/version-change`、`/version-changes`、`/version-changes/{id}/decide`
- 设备：`/equipments`、`/equipments/{id}/runs/start|stop`、`/equipments/{id}/runs`、`/equipments/{id}/faults`、`/equipment-faults`、`/equipment-faults/{id}/resolve|schedule-analysis|auto-plan`、`/maintenance-plans`、`/maintenance-tasks`、`/maintenance-tasks/generate-due`、`/maintenance-calendar`
- 交接班：`/shifts`、`/handovers`、`/handovers/generate`、`/handovers/{id}`、`/handovers/{id}/confirm`
- 成本利润：`/orders/{id}/cost-items`、`/orders/{id}/cost-settlement`、`/orders/{id}/cost-settle`、`/orders/{id}/cost-variance`、`/sales-orders/{id}/profit`、`/profit/overview`
- 自动化：`/automation/scan`、`/automation/runs`、`/automation/brief`

## 6. 权限

- 查看：`production:view`
- 建档、锁定、登记、生成、自动转线：`production:manage` / `production:schedule`
- 版本批准生效、批次冻结、版本变更审批、最终成本核算、维护任务审批：`production:approve`

## 7. 前端

生产协同中心新增 5 个页签：BOM 与工艺、设备维护、批次追溯、交接班、成本与利润，共 11 个页签，不新增左侧菜单。页面包含版本对比、工单锁定、版本变更、设备故障影响分析、维护任务、交接班任务清单、正/反向追溯时间线与成本差异视图。

## 8. 自动化与安全

- 自动化执行全部写 `production_automation_runs`，带幂等键。
- AI 只生成建议与低风险动作（未开工工单转线）；冻结、召回、版本变更、最终核算、重大维修均需审批。
- 不伪造批次、数量、设备实时数据；缺失数据显式标记。
- 交接班与巡检幂等，重复执行不产生重复任务与流水。

## 9. 测试与 CI

- 新增 13 项后端测试覆盖 A–F 场景（详见 `PRODUCTION_E2E_TEST_REPORT.md`）。
- 全量后端测试与前端构建结果见 PR CI 链接。
