# PRODUCTION_SELF_CORRECTION_REPORT

## 1. 偏差识别（`monitor.scan`）

扫描 `planned / released / in_progress` 工单，识别 6 类偏差，写入 `ProductionException`（按 fingerprint 去重）：

| 类型 | 判定依据 | 默认风险 |
| --- | --- | --- |
| `behind_schedule` | 按计划窗口比例应完成量 − 实际累计投产 > max(15%×数量, 1) | 比例 >70% high，否则 medium |
| `possibly_delayed` | 用真实产能与产线负荷推算完工 > 计划完工 0.5 天 | >3 天或关联客户订单 high，否则 medium |
| `material_shortage` | 计划 2 天内开工但 MRP 未齐套 | high |
| `line_downtime` | 产线存在未关闭设备故障 | high |
| `efficiency_drop` | 生产中实际小时产出 < 模型产能 70% | medium |
| `reporting_delay` | 超过 3 个班次未报工且仍未完成 | low |

## 2. 原因分析（`monitor.cause_analysis`）

逐项核对并给出**证据与来源**：物料齐套、设备停机、实际运行时间、报工完整性、同产线资源占用。
结论只在有正式记录时成立，否则输出「未发现可核实的异常证据，原因未知；不要据此下调产能模型」。相关不等于因果。

## 3. 分级自我纠错（`monitor.correct`）

| 风险 | 条件 | 动作 |
| --- | --- | --- |
| low | 未开工、未冻结、无客户订单、延期 ≤1.5 天 | 自动重算 `plan_start/plan_end`，写新计划版本、AI 决策与自动化执行记录，异常标记 resolved |
| medium | 延期 >1.5 天 / 已冻结 / 需要换线 | 创建 `ProductionChangeRequest(plan_adjust, risk=medium, pending)`，AI 决策 `approval_required=true` |
| high | 已开工 / 已下达并开工 / 关联客户订单 / 延期 >3 天 | 创建高风险审批请求，工单计划保持不动 |

- `dry_run=true`（默认）只返回 `would_adjust / would_request_approval`，不写任何数据。
- 幂等键 `self-correct:{order_id}:{推算完工小时}`，重复执行写入 `skipped`，不会重复改计划。
- 已开工工单的 `plan_end` 在任何情况下都不被自动修改（测试断言前后一致）。

## 4. 审批与授权

- 正式使用 `ProductionChangeRequest` 现有审批流；AI 不能自行通过。
- 自动执行只覆盖低风险内部计划时间，不涉及库存、采购、客户交期、价格或财务凭证。
- 所有动作写入 `ProductionAiDecision` 与 `ProductionAutomationRun`，并带审计日志。

## 5. 恢复与版本

- 每次自动顺延都调用 `scheduling._save_version` 新增计划版本（source=`self_correction`），可用既有「恢复计划版本」功能回退。
- 异常记录保留处理人、处理时间与处理说明。

## 6. 学习闭环（`monitor.feedback`）

1. 采集最新完工工单为新样本；
2. 重新学习产能模型（生成新版本）；
3. 输出计划 vs 实际的数量、工时、产能差距列表，供成本与交期复盘。

模型只被真实完工样本影响；进行中工单与异常备注不会改变产能。

## 7. API

- `GET /api/production-center/knowledge/deviations`（production:schedule，写审计）
- `POST /api/production-center/knowledge/correct`：`{dry_run, order_ids?}`
- `POST /api/production-center/knowledge/feedback`
- `GET /api/production-center/orders/{id}/cause-analysis`

## 8. 验收证据

`test_self_correction_low_risk_auto_high_risk_approval`：
- 进度落后 + 未开工 → 试算 `would_adjust`；执行后 `auto_rescheduled`，`plan_end` 更新、计划版本含 `self_correction`；
- 重复执行 → `skipped` 命中幂等；
- 已开工且延期 → `approval_requested`，`plan_end` 不变、生成 pending 高风险变更申请；
- 完工后反馈学习 → 样本与模型均更新。
