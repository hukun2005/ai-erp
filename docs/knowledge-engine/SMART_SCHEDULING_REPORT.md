# SMART_SCHEDULING_REPORT

## 1. 与原有排程的关系

本次不新建独立排产系统。原有 `scheduling` 服务继续负责正式计划写入、计划冻结、计划版本与加急三方案；新增能力用于「选线、工期、日期」的可解释计算。

## 2. 产能来源改造

`scheduling._duration` 改为三级取值：

1. 学习模型（`knowledge.effective_speed`，按产品 / 产线 / BOM 版本匹配）；
2. 企业配置（`ProductionLineCapability.speed` → `ProductionLine.speed × efficiency`）；
3. 都没有 → 返回 400：「没有学习到的产能，也未配置标准产能」，不估算工期。

未产生知识样本时完全沿用原逻辑，原有 35 个生产协同测试通过（含排程、加急、冻结、版本恢复）。

## 3. 选线依据（预测 / 模拟器）

| 因素 | 处理 |
| --- | --- |
| 产品适配 | `ProductionLineCapability.allowed` |
| 产线状态 | 故障 / 暂停直接排除；维护中标记不可用 |
| 当前负荷 | 产线已有 `plan_end` 作为排程游标 |
| 历史效率 | 学习模型产能，按可信度加缓冲 |
| 换线成本 | `changeover_minutes` 计入工期 |
| 物料齐套 | 未齐套 → 不给开工日期 |
| 设备维护 | `place_forward` 跳过维护 / 停机窗口 |
| 成本 | 人工 / 设备 / 材料可计算部分参与 `cost` 目标比较 |

不会「只选当前最空闲的产线」：默认按最早完工选线，并返回所有候选与理由。

## 4. 优化目标与取舍

- `balance` / `due`：交期优先（最早完工）。
- `cost`：预计成本更低，但仅比较有真实配置依据的成本。
- `utilization`：单位产能更高（减少换线、提升利用率）。
- 冲突时结果同时保留基线与方案两侧数据，由人工判断；AI 不隐藏取舍。

## 5. 计划状态与冻结

沿用 `ProductionPlanVersion` + 工单 `frozen`：
- 草稿 / AI 推荐 / 待审批 / 已批准 / 已冻结 / 执行中 / 已完成 / 已取消 均由现有状态与计划版本表达；
- 已批准或已开工工单不被 AI 覆盖，调整必须创建新计划版本；
- 自我纠错与恢复版本都会新增 `ProductionPlanVersion` 记录。

## 6. 人员与班次规划

- 班次窗口来自 `ProductionShift`（未定义时使用设置的 `shift_hours` / `shift_start_hour`）。
- 人员需求与产出关系来自 `production_staffing_configs`（人工配置或真实样本学习）。
- 没有人员数据时，排程只给设备/产线口径日期，并在结果中标注「人员数据不足」，不编造人数与效率。

## 7. 多工序

- 工序顺序、设备、适配产线、标准工时、标准产能、换线时间、等待与转移时间均从 `ProductionRouteVersion.steps` 读取。
- 工序之间串行传递完成时间，支持不同工序使用不同产线。
- 工序产能未知时该工序标记不可行，后续工序时间仅作参考并提示。

## 8. 验收证据

- `test_multi_line_choice_and_conflicts`：多线比较、故障排除、占用冲突改选。
- `test_date_prediction_respects_material_calendar_and_maintenance`：维护窗口不可排产。
- `test_production_center.py` 35 项：原有排程、冻结、加急、版本恢复无回归。
