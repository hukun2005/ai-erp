# PRODUCTION_KNOWLEDGE_ENGINE_AUDIT

## 1. 审计范围

- 仓库：`hukun2005/ai-erp`，基线分支 `main`，提交 `02829e9`（PR #17 已合并）。
- 审计时无开放 PR，#13–#17 均已合并；工作区干净。
- 本次在独立分支 `feature/production-knowledge-engine` 开发，未修改任何其他分支，未绕过 Branch Protection。

## 2. 已有能力（直接复用，不重复开发）

| 领域 | 现有实现 | 复用方式 |
| --- | --- | --- |
| 生产工单 | `ProductionOrder`（status / started_at / completed_at / plan_start / plan_end / reported_qty / good_qty / line_id / bom_version / priority / frozen） | 知识样本唯一来源 |
| 报工 | `ProductionReport`（分批、班次、良品/不良/返工/报废/损耗） | 计算实际产出与班次维度 |
| 生产线 | `ProductionLine`、`ProductionLineCapability`（产品×产线适配、速度、效率、换线） | 候选产线集合与配置产能兜底 |
| 排程 | `scheduling`（优先级排程、冻结窗口、维护窗口、计划版本、加急三方案） | 正式计划写入与版本留痕 |
| MRP | `mrp`（多层展开、齐套检查、在途、缺料） | 最早开工的物料约束 |
| 设备 | `ProductionEquipment`、`ProductionEquipmentFault`、`ProductionLineMaintenance` | 停机时长与维护窗口 |
| 班次 | `ProductionShift`、`ProductionShiftHandover` | 班次窗口与交接班数据 |
| 版本 | `ProductionBomVersion`、`ProductionRouteVersion`、`ProductionOrderVersionLock` | 产能按 BOM / 工艺版本隔离 |
| 成本 | `costing`、`ProductionCostItem`、`ProductionSalesProfit` | 方案成本与利润口径 |
| 自动化 | `automation.execute`、`ProductionAiDecision`、`ProductionException` | 幂等执行、决策留痕、偏差入异常中心 |
| 审批 | `ProductionChangeRequest`（risk_level / pending / approve） | 中高风险变更审批 |
| 权限与审计 | `require_perm("production:view/manage/schedule/approve")`、`_audit` | 全部新接口沿用 |

## 3. 缺失能力（本次开发）

1. 生产知识样本、产能模型、模型版本、学习记录、人员班次配置、工作日历、模拟方案共 7 张表。
2. 从完工工单自动采样、样本有效性判定、可信度计算、模型版本与回滚。
3. 最早开工 / 预计完工 / 乐观 / 风险四类日期，基于班次窗口逐段推进（禁止「数量÷日均产量」）。
4. 多产线比较与选线理由、多工序串行日期、工作日历与维护窗口约束。
5. 只读生产模拟器（人员、班次、工时、换线、顺序、延期、停机、插单、交期、备货）。
6. 生产偏差扫描、原因证据清单、分级自我纠错（低风险自动 / 中高风险审批）。
7. AI 生产知识中心前端页签与 8 个内部视图。

## 4. 历史数据可用性

- 可得到：开工/完工时间、累计投产、良品/不良/返工/报废、生产线、班次、BOM 版本、设备故障停机、维护窗口、材料台账。
- 缺失（系统本身未记录）：设备实时接口数据、考勤与岗位技能、承诺到货日期、真实换线开始/结束时间。
- 结论：**足以建立产品×产线×班次的实际产能模型**；人员效率只有在补录人数后才可学习；交期承诺类数据不可用，预测只给生产日期与风险，不给客户交付承诺。

## 5. 数据缺口与处理原则

- 未完工工单、缺开工/完工时间、有效工时不足 0.15 小时、产能超出 0.01~20000 件/小时、无产线归属的工单 → 样本标记 `valid=false` 并写明原因，不进入模型。
- 停机时长只取 `ProductionEquipmentFault` 与 `ProductionLineMaintenance(kind=downtime/changeover)` 的真实重叠小时。
- 人员数量缺失时 `people_count=0`，预测按产品/产线/班次聚合产能，不猜测人数。

## 6. 与现有 PR / 代码的冲突风险

- 无开放 PR，冲突风险低。
- `scheduling._duration` 改为「优先学习模型 → 配置产能」：没有样本时行为与原来完全一致（原有 35 个生产测试全部通过）。
- 新增表通过 `Base.metadata.create_all` 自动创建，不改动已有表结构，老库升级无迁移风险。

## 7. 实施顺序（已按此执行）

1. 模型与迁移 → 2. 知识采集与建模 → 3. 日期预测 → 4. 模拟器 → 5. 动态监控与纠错 → 6. 路由权限审计 → 7. 前端知识中心 → 8. 测试 A–H → 9. 文档与 CI。

## 8. 明确不做

- 不做独立质量管理系统、视觉质检、自动良品判定。
- 不引入机器学习/深度学习依赖，全部为可解释统计计算。
- 不新增与 ERP 正式库存、工单、采购并行的「影子数据」。
