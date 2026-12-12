# PRODUCTION_KNOWLEDGE_MODEL_REPORT

## 1. 知识库结构

新增 7 张表（`backend/app/models.py` 末尾），全部由 `create_all` 自动建表，不改动已有表：

| 表 | 作用 | 关键字段 |
| --- | --- | --- |
| `production_knowledge_samples` | 工单级知识样本（一张工单一条，唯一约束） | product/line/bom_version/route_version/shift_code、elapsed_hours、downtime_hours、effective_hours、speed_per_hour、people_count、valid、invalid_reason、quality_score、source_type |
| `production_capacity_models` | 产品×产线×BOM版本×工艺版本×班次的能力模型 | speed_per_hour、unit_minutes、range_low/high、sample_count、confidence、confidence_level、source_type、status、version、factors |
| `production_capacity_model_versions` | 模型版本快照 | snapshot、change_reason、sample_ids、status(active/superseded/rolled_back) |
| `production_learning_logs` | 学习记录 | learning_type(collect/train/feedback/staffing/rollback)、samples_used、samples_rejected、updates、idempotency_key |
| `production_staffing_configs` | 人员与班次配置 | people_count、roles、labor_hour_cost、overtime_multiplier、measured_speed_per_hour、source(manual/learned)、confidence |
| `production_work_calendars` | 工作日历 | calendar_date、is_workday、shift_codes |
| `production_simulation_scenarios` | 只读模拟方案 | scenario_type、params、baseline、result、comparison、status、applied_plan_version |

## 2. 知识来源类型（不得混淆）

- `erp`：企业真实业务记录（工单、报工、设备故障、维护窗口）。
- `manual`：企业人工配置（产线速度、人员单价、日历）。
- `equipment`：设备接口采集（预留，当前仅人工/ERP 导入）。
- `real`：由真实样本学习出的模型结论。
- `configured`：无样本时使用的企业配置参数。
- `estimate` / `assumption`：AI 估算与未验证假设，模型列表与预测结果都会显式标注。

## 3. 知识隔离

- 多企业隔离：当前代码库为单租户架构，没有租户表；知识按 `product_id × line_id × bom_version × route_version × shift_code` 分桶，企业间隔离依赖部署级数据库隔离（文档已标注为限制）。
- 产品隔离：不同产品各自建模，绝不因分类或名称相似复用产能。
- 工艺隔离：BOM / 工艺版本进入模型键，版本升级不会污染旧版本模型。

## 4. API

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/production-center/knowledge/overview` | production:view | 知识总览 |
| GET | `/knowledge/models` | production:view | 模型列表（产品/产线筛选） |
| GET | `/knowledge/samples` | production:view | 样本列表（含无效原因） |
| POST | `/knowledge/collect` | production:manage | 采集样本（幂等键） |
| POST | `/knowledge/train` | production:manage | 学习建模（生成版本） |
| GET | `/knowledge/records` | production:view | 学习记录 |
| GET | `/knowledge/confidence` | production:view | 可信度看板 |
| GET | `/knowledge/models/{id}/versions` | production:view | 版本历史 |
| POST | `/knowledge/models/{id}/rollback` | production:manage | 回滚 |
| GET/POST | `/knowledge/calendar` | view / manage | 工作日历 |
| GET/POST | `/knowledge/staffing` | view / manage | 人员班次配置 |
| POST | `/knowledge/staffing/learn` | production:manage | 学习人员组合效率 |
| POST | `/knowledge/predict` | production:view | 日期与产能预测 |
| GET | `/orders/{id}/prediction` | production:view | 工单预测 |
| GET | `/orders/{id}/plan-vs-actual` | production:view | 计划实际对比 |
| GET | `/orders/{id}/cause-analysis` | production:view | 偏差原因证据 |
| POST | `/knowledge/feedback` | production:manage | 反馈学习 |
| GET | `/knowledge/deviations` | production:schedule | 偏差扫描 |
| POST | `/knowledge/correct` | production:schedule | 分级纠错 |
| POST/GET | `/simulator/scenarios` | schedule / view | 模拟方案 |

所有写操作均写审计日志；采集、学习、反馈、纠错带幂等键，重复执行不重复建模或重复改计划。

## 5. 前端

`frontend/src/views/production-center/KnowledgeCenter.vue` 嵌入「AI 生产知识」页签：
知识总览 / 产品与产线能力 / 人员与班次 / 模型可信度 / 生产样本 / 学习记录 / 生产模拟器 / 动态监控与纠错 / 模型版本弹窗。
