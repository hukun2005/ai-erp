# PRODUCTION_DATE_PREDICTION_REPORT

## 1. 计算流程（`services/production_center/prediction.py`）

1. **解析目标**：工单（按剩余数量）或产品 + 数量；销售净需求 = 需求 − 可分配成品库存（不含安全库存与在制）。
2. **物料约束**：工单走 `mrp.order_readiness`；产品走 `mrp.explode` 展开到叶级原料并逐项比对库存，采购在途不作为确定可用。
3. **候选产线**：`candidate_capabilities`（allowed、启用、非故障/暂停），可选指定产线。
4. **产能来源**：学习模型 → 企业配置产线速度 → 未知（不可排）。
5. **工期**：`准备/换线时间 + 数量 ÷ 产能 × 60 × (1 + 缓冲)`，缓冲由可信度与停机比例决定。
6. **向前排程**（`place_forward`）：
   - 从产线已有负荷游标与 `max(now, 物料齐套)` 开始；
   - 跳过非工作日（企业日历，默认周一至周五）；
   - 每日使用 `ProductionShift` 定义的班次窗口（无定义时按设置单班）；
   - 跳过维护 / 停机窗口；
   - 任务跨天时拆成多个班次段，逐段消耗剩余分钟。
7. **多工序**：读取工单锁定的工艺版本或生效工艺版本，按 `seq` 串行传递时间，支持每道工序不同产线、`changeover_minutes`、`std_hours`、`std_capacity`、`wait_minutes`、`transfer_minutes`。
8. **结果**：候选产线明细（产能、来源、工期、起止、成本、跳过日期）、选中产线及理由、四类日期、风险、置信度。

**严禁**「数量 ÷ 平均日产量」直接给出交期；所有日期都可回溯到班次窗口与具体约束。

## 2. 日期口径

| 字段 | 含义 |
| --- | --- |
| `earliest_start` | 同时满足物料、产线、维护、日历、班次的最早开工时间 |
| `expected_finish` | 最可能完工时间（含缓冲） |
| `optimistic_finish` | 产能取区间上限时的完工时间 |
| `risk_finish` | 产能取区间下限（或无区间时加 50% 缓冲）时的完工时间 |
| `due_date` / `delay_probability` | 客户要求交期与延期概率（正态近似，仅风险提示） |
| `estimated_ship_date` | 固定为 `null`，并说明「生产完工 ≠ 客户交付」，需按检验/包装/物流确认 |

`plan_start` / `plan_end` 与 `started_at` / `completed_at` 继续由工单字段维护，预测不覆盖已开工工单。

## 3. 多产线比较

- 逐条产线推演，按优化目标选择：
  - `balance`/`due`（默认）：最早完工；完工相同则取可信度高者；
  - `cost`：预计成本更低（仅比较有配置依据的成本）；
  - `utilization`：单位产能更高。
- 未选中的产线仍返回明细与不可行原因，便于人工判断取舍。
- 冲突：`candidate_capabilities` 过滤故障/暂停产线；`place_forward` 跳过维护窗口；已排工单占用产线时游标后移。

## 4. 成本估算

- 人工：`人员配置单价 × 人数 × 工时`（仅当配置了单价）；
- 设备：产线设备 `hour_cost` 合计 × 工时；
- 材料：BOM 展开需求 × 商品均价 / 参考成本；
- 缺失项写入 `cost.missing`，不填充 0 冒充准确。

## 5. 风险与置信度

- `material_shortage`（high）：关键原料未齐套；
- `unverified_capacity`（medium）：使用配置产能，无样本验证；
- `low_confidence`（medium）：模型可信度低，建议试生产；
- `due_risk`（≥0.5 / ≥0.7）：延期概率提示；
- 置信度取选中产线产能置信度，若物料未齐套上限 0.25。

## 6. API

- `POST /api/production-center/knowledge/predict`：`{product_id|order_id, quantity, line_id?, due_date?, goal?}`
- `GET /api/production-center/orders/{id}/prediction?line_id=&due_date=`
- `GET /api/production-center/orders/{id}/plan-vs-actual`：计划/实际数量、工时、产能差距、样本
- `GET /api/production-center/orders/{id}/cause-analysis`：偏差原因证据清单

## 7. 验收证据

`test_date_prediction_respects_material_calendar_and_maintenance`：
- 100 件 / 10 件每小时 = 10 小时，单班 8 小时必须跨天；
- 交期早于完工时延期概率 > 0.5；
- 原料库存清零 → 无开工日期、风险 high、置信度 ≤ 0.25；
- 登记停机维护 → 开工时间不早于维护结束。

`test_multi_line_choice_and_conflicts`：慢线 5 件/小时与快线 20 件/小时同时适配时选快线并给出「交期优先」理由；快线故障时被排除；快线被占用 7 天时改选慢线。
