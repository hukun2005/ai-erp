# 设备与生产线维护报告

## 1. 数据模型

| 表 | 说明 |
|---|---|
| `production_equipments` | 设备档案：编号、名称、所属产线、类型、产能、状态、投产时间、维护周期、小时成本、数据来源 |
| `production_equipment_runs` | 运行记录：人工登记或设备接口，未接入接口时不伪造实时数据 |
| `production_equipment_faults` | 故障记录：发生/恢复时间、停机分钟、维修费用、生产影响 |
| `production_maintenance_plans` | 维护计划：周期、下次到期、标准时长、备件说明 |
| `production_maintenance_tasks` | 维修/保养任务：风险等级、审批状态、计划与实际时间、材料与人工成本 |

## 2. 设备状态与停机联动

- 登记故障：设备状态置为 `fault`，同时写入 `production_line_maintenances` 停机占用，排程窗口自动跳过。
- 处理完成：设备恢复 `idle`，维修费用可回填。
- 运行记录：开始/结束运行，计算运行小时与产出；同一设备不允许并行运行记录。

## 3. 维护任务

- 到期任务生成：`POST /maintenance-tasks/generate-due`，同一计划同一到期日只生成一次，生成后计划自动顺延一个周期。
- 低风险例行保养可直接计划；产线相关或中高风险任务 `approval_status=pending`，未审批不能开始。
- 完成时登记备件与人工成本，汇总为任务总成本，可计入工单维修成本。

## 4. 故障排程影响分析

`GET /equipment-faults/{id}/schedule-analysis` 输出：

- 受影响工单（产线、剩余数量、是否已开工）；
- 可替代产线（按工艺能力匹配、状态正常、换线时间与预计耗时）；
- 交期影响与建议。

`POST /equipment-faults/{id}/auto-plan` 仅对**未开工**且存在正常替代产线的工单自动转线；存在已开工工单时 `skipped=true`，必须人工确认。所有自动执行写入 `production_automation_runs`。

## 5. 测试覆盖

- 设备故障后分析出受影响工单与替代产线，自动转线 1 张未开工工单并校验产线变更。
- 维护计划到期生成任务幂等（第二次生成 0 条）；产线任务未审批开始返回 400。
