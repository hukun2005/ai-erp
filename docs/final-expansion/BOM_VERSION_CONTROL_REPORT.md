# BOM 与工艺版本管理报告

## 1. 版本模型

| 表 | 说明 |
|---|---|
| `production_bom_versions` | BOM 版本头 + JSON 原材料明细（用量、损耗率、替代料、备注），版本号在产品内唯一 |
| `production_route_versions` | 工艺路线版本 + JSON 工序（顺序、设备、产线、标准工时、产能、换线时间、参数、依赖、损耗） |
| `production_order_version_locks` | 工单版本快照（BOM/工艺版本、锁定人、锁定时间、完整快照 JSON） |

版本状态机：`draft → approving → approved → effective → obsolete`。同一产品只允许一个 `effective` 版本，新版本生效时旧版本自动停用但**永不删除**。

## 2. 工单版本锁定

- `POST /orders/{id}/version-lock`：锁定当前生效 BOM/工艺；无版本化 BOM 时固化当前 `BillOfMaterials` 快照。
- 已开工（有 `started_at` 或已报工或状态为生产中/已完工）的工单禁止重新锁定，只能走变更审批。
- 锁定后新版本生效不会改变旧工单的 `bom_version`、材料需求与成本基准。

## 3. 生产中的版本变更

`POST /orders/{id}/version-change` 生成 `production_change_requests`（`change_type=version_change`），payload 包含：

- 原/目标 BOM、工艺版本；
- 原材料用量差异 `diff`；
- 已领料、已消耗数量；
- 各材料剩余需求；
- 材料成本差额、工艺标准工时差；
- 风险等级（已消耗或成本有差异 → high）。

审批通过（`production:approve`）后才执行：更新版本快照，并只调整**未领部分**的材料需求，已领/已消耗历史不变；AI 不能自行覆盖锁定版本。

## 4. 版本成本分析与对比

- `GET /bom-versions/compare`：两个版本逐材料用量、损耗、理论成本差额。
- `GET /version-cost-analysis`：同一产品全部版本的理论材料成本、单位成本、标准工时。

## 5. 测试覆盖

- V1 锁定后发布 V2，新工单使用 V2、旧工单仍为 V1 且快照用量不变。
- 生产中发起变更 → 状态 `pending`；销售角色审批 403；管理员审批后锁定版本更新。
- 已开工工单强制重新锁定返回 400。
