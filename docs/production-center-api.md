# 智能生产协同中心 · API 说明

统一前缀：`/api/production-center`　认证：`Authorization: Bearer <token>`
错误：`400` 业务校验失败（返回中文原因）、`403` 无权限、`404` 对象不存在、`409` 重复提交。

## 1. 元数据与配置

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/meta` | view | 策略/状态/原因分类/风险等级/配置 |
| PUT | `/settings` | manage + 管理员 | 风险阈值、冻结天数、班次、损耗率 |

## 2. 生产策略

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/policies` | view | 全部产品策略（未配置返回默认值） |
| PUT | `/policies/{product_id}` | schedule | 保存 MTO/MTS/混合、库存参数、批量、提前期 |

## 3. 生产线

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/lines` | view |
| POST | `/lines` | manage |
| PUT | `/lines/{id}` | manage |
| DELETE | `/lines/{id}` | manage |
| POST | `/lines/{id}/capabilities` | manage |
| DELETE | `/lines/{id}/capabilities/{capability_id}` | manage |
| GET | `/lines/maintenances` | view |
| POST | `/lines/{id}/maintenances` | schedule |
| DELETE | `/lines/maintenances/{id}` | schedule |
| GET | `/lines/{id}/utilization` | view |
| POST | `/lines/{id}/fault` | schedule |

## 4. 工单与执行

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/orders` | view | 关键字/状态/产线/分页 |
| GET | `/orders/{id}` | view | 详情 + 材料账本 + 报工 + 入库 + 超领/损坏/退料 + 偏差 |
| POST | `/orders` | manage | 手工建单（BOM 展开用料） |
| POST | `/orders/{id}/release` | manage | 下达并固化 BOM 版本 |
| POST | `/orders/{id}/cancel` | manage | 取消并自动退料 |
| POST | `/orders/{id}/freeze` | schedule | 冻结/解冻计划 |
| GET | `/orders/{id}/readiness` | view | 齐套检查与缺料 |
| GET | `/orders/{id}/ledger` | view | 材料汇总 + 流水 |
| GET | `/orders/{id}/variance` | view | 计划实际偏差 |
| POST | `/orders/{id}/issue` | issue | 正常领料（扣库存） |
| POST | `/orders/{id}/report` | manage | 报工（数量必须平衡） |
| POST | `/orders/{id}/consume` | manage | 登记实际消耗 |
| POST | `/orders/{id}/complete` | manage | 完工入库（幂等） |
| GET | `/orders/{id}/print` | view | 交给智能单据中心；未安装返回 501 |

## 5. 销售需求与备货

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/sales-orders/{id}/analysis` | view |
| POST | `/sales-orders/{id}/plan` | schedule |
| GET | `/replenishment` | view |
| GET | `/forecast?product_id=&days=` | view |

## 6. 排程与计划版本

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/schedule/run` | schedule | 自动排程（支持 `dry_run`） |
| POST | `/schedule/reschedule` | schedule | 动态重排 |
| GET | `/schedule/board?days=` | view | 多产线时间轴与冲突 |
| GET | `/plan-versions` | view | 版本历史 |
| POST | `/plan-versions/{id}/restore` | schedule | 恢复历史版本（保护已开工/冻结） |
| POST | `/schedule/urgent/analyze` | view | 加急三方案 |
| POST | `/schedule/urgent/apply` | schedule | 低风险自动执行，中高风险转审批 |
| GET | `/change-requests?status=` | view | 待审批变更 |
| POST | `/change-requests/{id}/approve` | approve | 批准 |
| POST | `/change-requests/{id}/reject` | approve | 驳回 |

## 7. MRP 与采购协同

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/mrp?production_id=` 或 `?product_id=&quantity=` | view |
| GET | `/shortages` | view |
| GET | `/purchase-suggestions` | view |
| GET | `/suppliers/performance` | view |

## 8. 物料分配与备料

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/allocations` | view | 预留记录 |
| GET | `/allocations/board` | view | 现存/预留/可用 |
| POST | `/allocations` | issue | 预留（不扣库存） |
| POST | `/allocations/{id}/release` | issue | 释放预留 |
| GET | `/prep-tasks` | view | 仓库备料任务 |

## 9. 超领

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/overissues` | view |
| POST | `/overissues` | manage |
| GET | `/overissues/{id}` | view |
| POST | `/overissues/{id}/submit` | manage |
| POST | `/overissues/{id}/approve` | approve |
| POST | `/overissues/{id}/reject` | approve |
| POST | `/overissues/{id}/issue` | issue |
| POST | `/overissues/{id}/cancel` | manage |

## 10. 损坏与退料

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/damages` | view |
| POST | `/damages` | manage |
| POST | `/damages/{id}/confirm` | manage |
| GET | `/returns` | view |
| POST | `/returns` | issue |
| POST | `/returns/{id}/release` | issue |

## 11. 异常与分析

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/exceptions` | view |
| POST | `/exceptions/scan` | manage |
| POST | `/exceptions/{id}/resolve` | manage |
| GET | `/overview` | view |
| GET | `/today-schedule` | view |
| GET | `/learning` | view |
| GET | `/variance` | view |

## 12. 请求示例

```bash
# 自动排程
curl -X POST http://127.0.0.1:8000/api/production-center/schedule/run \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"reason":"周五计划","dry_run":false}'

# 正常领料
curl -X POST http://127.0.0.1:8000/api/production-center/orders/12/issue \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"warehouse_id":1,"items":[{"product_id":7,"quantity":20,"batch_no":""}]}'

# 超领发料（必须先批准）
curl -X POST http://127.0.0.1:8000/api/production-center/overissues/3/issue \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"quantity":2,"warehouse_id":1}'
```
