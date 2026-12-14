# AI-ERP 4.1 QMS 自动化报告（PR-D）

- 分支：`feat/41-d-qms-automation`
- PR：**#49**（开放，未合并）
- 本地测试：新增 3 用例 + 回归 55 用例通过
- CI：以后端/前端流水线结果为准

## 1. 目标

把已有 IQC/IPQC/FQC/OQC 建模变成「业务事件自动触发 + 标准版本化 + 指标可追溯」的闭环。

## 2. 修改文件

| 文件 | 变更 |
|---|---|
| `backend/app/models.py` | 新增 `quality_standards`；质检单增加 `standard_id/standard_version/aql/sample_level` |
| `backend/app/database.py` | 老库补列（ADD COLUMN），历史检验单版本记 0 |
| `backend/app/services/quality.py` | 标准库、自动触发、质量指标 |
| `backend/app/routers/quality.py` | 标准与指标接口 |
| `backend/app/routers/production.py` | 报工 → IPQC（首道含首件）；完工 → FQC |
| `backend/app/services/outbound.py` | 出库确认前 → OQC |
| `backend/tests/test_qms_automation.py` | 新增 3 用例 |

## 3. 自动触发矩阵（已实现）

| 业务事件 | 触发 | 幂等键 |
|---|---|---|
| 采购收货确认 | IQC（既有） | 来源+物料+批次 |
| 工序报工 | IPQC | 生产工单+物料+批次+工序 |
| 首道工序报工 | 首件检验（IPQC，工序名「首件检验」） | 同上 |
| 生产工单完工 | FQC | 生产工单+物料+批次+「完工检验」 |
| 销售出库确认前 | OQC（按明细行） | 出库单+物料+批次 |

重复事件不会重复建单；`create_inspection` 本身不校验重复，避免影响人工补检。

## 4. 检验标准库

- 表：`quality_standards`，字段含编号、名称、类型（iqc/ipqc/fqc/oqc）、物料（0=通用）、分类、版本、状态、检验方式、AQL、抽样水平、检验项目 JSON。
- 版本策略：同编号再次保存自动 `version+1`，旧版置 `archived`（不删除）；新检验单自动套用该类型+物料的最新启用标准，并把检验项目复制为快照。
- 历史可还原：检验单保存 `standard_id`、`standard_version`、AQL、抽样水平与项目快照，标准升版不改写历史。
- 接口：`GET/POST /api/quality/standards`、`POST /api/quality/standards/{id}/archive`。

## 5. 质量指标（`GET /api/quality/metrics?days=90`）

全部由真实记录聚合，无数据返回 0：

- 检验总量、受检数量、不合格数量、总体不良率；
- 按 IQC/IPQC/FQC/OQC 分类型不良率；
- NCR：总数/未关闭/已关闭/作废；
- 处理方式汇总（让步/返工/返修/报废/退供应商）；
- 返工量、报废量；
- CAPA：总数、关闭数、按期关闭数、超期未关闭数、按期关闭率。

## 6. 测试结果（本地）

```
tests/test_qms_automation.py        3 passed
回归：test_quality / test_outbounds / test_production_center /
      test_production_final_expansion    共 55 passed
```

覆盖：标准升版与归档、检验单自动套用 v2 与项目快照、IPQC/首件/FQC/OQC 幂等、指标来自真实检验记录。

## 7. 未完成项与风险

1. **OQC 不阻断出库**：目前生成检验任务但允许发货，避免改变既有出库流程；「未检验禁止出库」需企业级开关。
2. 让步接收、NCR 关闭未接入统一审批（见 PR-C 未完成项）。
3. 抽样方案为记录 AQL/水平，未实现自动样本量计算与 Ac/Re 判定表。
4. 检验图片/附件上传未新增（附件中心已有通用能力，未与质检单绑定）。
5. 前端标准库与指标页面未实现。
6. 本 PR **未合并**，等待人工审查。
