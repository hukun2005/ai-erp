# AI-ERP 1.4.1 执行前审计

> 审计对象：`hukun2005/ai-erp` 最新 `main`
> 审计时间：2026-12-14
> 审计方式：本地 `git fetch origin main` + GitHub API（`gh`）+ 代码静态核对

## 1. 基线核对

| 项目 | 实际值 |
|---|---|
| 最新 main 完整 SHA | `41905450efe3acff454baec1a2e36b9022cf022f` |
| main 最新提交 | `Merge pull request #53 from hukun2005/release/1.4.0` |
| 后端版本 | `backend/app/config.py` → `VERSION = "0.7.0"` |
| 桌面端版本 | 1.4.0（上一轮已升级） |
| 开放 PR | 0 个（`gh pr list --state open` 返回空） |
| 最新 CI | `success`（main 4190545） |

最近提交（由近到远）：

1. `4190545` Merge PR #53 release/1.4.0
2. `d5ea98a` release(4.1): 版本升级至桌面 1.4.0 / 后端 0.7.0
3. `87fa4e5` Merge PR #50 feat/41-e-consistency-async
4. `5b1afe7` feat(4.1 PR-E): 数据一致性异步检测任务
5. `dc4e4e8` Merge PR #52 docs/41-delivery-reports
6. `5e6b079` Merge PR #51 feat/41-g-e2e-acceptance

> 说明：合并提交触发的 CI 部分显示 `cancelled`，这是 GitHub 对「同一分支新提交取消旧运行」的预期行为；被合并分支自身的 CI 均为 `success`。

## 2. 已合并能力盘点（以最新代码为准）

| PR | 能力 | 后端 | 前端入口 | 结论 |
|---|---|---|---|---|
| #46 | 单据自动关联 `document_link` | 已有 `doc-links` 接口 | 已有「业务追溯」页 | 完整 |
| #47 | 数据范围 + 字段安全 | `services/data_scope.py`、`routers/data_scope.py`、`field_guard` | **无独立管理页** | 后端完整 / 前端缺失 |
| #48 | 审批快照 | `services/approval_snapshot.py`、`routers/approvals.py`（snapshots/change-impact/reopen） | 审批页仅审批/轨迹 | 后端完整 / 前端部分 |
| #49 | QMS 自动检验 + 标准库 + 指标 | `services/quality.py`、`routers/quality.py`（standards/metrics） | 质量页无标准库、无指标 | 后端完整 / 前端缺失 |
| #50 | 一致性异步任务 | `services/consistency.py`（start/retry/进度）、`routers/consistency.py` | `ConsistencyCenter.vue` 仍用同步 `/checks` | 后端完整 / 前端未接入 |
| #51 | 幂等 + Playwright + CI e2e job | 测试与 CI 已就绪 | e2e job `continue-on-error: true` | 门禁未强制 |
| #52 | 4.1 交付文档 | docs | — | 完整 |
| #53 | 版本升级 | 1.4.0 / 0.7.0 | — | 完整 |

## 3. 关键缺口（本轮需要处理）

### 3.1 只能通过 API 使用的后端能力（P0）

以下接口后端已实现且有鉴权，但前端没有正式入口：

- `GET /api/data-scope/effective`：当前用户有效数据范围
- `GET /api/data-scope/rules`、`PUT /api/data-scope/rules`、`GET /api/data-scope/logs`：数据范围配置与变更历史
- `GET /api/approvals/{type}/{id}/snapshots`：审批版本快照
- `POST /api/approvals/{type}/{id}/change-impact`：关键字段变更是否需重审
- `POST /api/approvals/{type}/{id}/reopen`：重新进入审批
- `GET /api/quality/standards`、`POST /api/quality/standards`、`POST /api/quality/standards/{id}/archive`：检验标准库
- `GET /api/quality/metrics`：质量指标
- `POST /api/consistency/runs`、`GET /api/consistency/runs/{id}`、`POST /api/consistency/runs/{id}/retry`：一致性异步任务

### 3.2 一致性中心仍是同步流程（P0）

`frontend/src/views/ConsistencyCenter.vue` 的「执行检测」直接调用 `POST /api/consistency/checks`（同步全量扫描），没有使用已合并的异步任务接口，也没有排队/执行/完成/失败/取消状态与真实进度。

### 3.3 E2E 未纳入强制门禁（P0）

`.github/workflows/ci.yml` 的 e2e job 仍带 `continue-on-error: true`，Playwright 失败不会阻断 CI。

### 3.4 同步模型序列化缺少失败原因（配合 3.2）

`services/consistency.py::serialize_check` 未返回 `error_message`，前端无法展示任务失败原因，需要补充。

## 4. 已存在、禁止重复建设的能力

- RBAC：`backend/app/permissions.py`（`ROLE_DEFINITIONS` / `has_permission`）
- 字段权限：`services/field_guard.py`（`can_view_field` / `can_export_field` / `mask_*`）
- 数据范围：`services/data_scope.py`
- 单据关联：`services/document_link.py`
- 审批规则与流程：`services/approval_flow.py`、`services/approval_snapshot.py`、`services/approvals.py`
- 质量：`services/quality.py`（IQC/IPQC/FQC/OQC、标准库、指标、自动触发）
- 一致性：`services/consistency.py`
- 通用表格：`components/ProTable.vue`
- 动态视图：`components/DynamicTableView.vue`、`views/ViewConfigCenter.vue`
- 打印：`services/print_center` 相关接口、`components/PrintDialog.vue`、`views/DocumentCenter.vue`
- 设计系统：`src/styles`、`components/StatusTag.vue`、`directives/perm.js`

> 本轮所有前端改动必须复用以上能力，禁止创建第二套权限/审批/质量/表格实现。

## 5. 本轮 PR 拆分与依赖

| PR | 内容 | 优先级 | 依赖 |
|---|---|---|---|
| PR-A | 后端能力前端统一接入（数据范围/审批快照/质量库与指标/一致性异步） | P0 | 无 |
| PR-B | OQC 强制出库 + NCR/报废/调整审批闭环 | P0 | 复用 approval_flow |
| PR-C | 金额精度与库存可靠性审计 | P0 | 无 |
| PR-D | E2E 强制门禁 + PostgreSQL 并发测试 | P0 | 无 |
| PR-E | 专业工作台与移动端完善 | P1 | PR-A |
| PR-F | 异步任务多实例可靠性 | P1 | PR-A |
| PR-G | 下一阶段 ERP 差距路线图 | P1 | 无 |

## 6. 本轮约束

- 不更新 Windows 安装包；不创建 Release；不自动合并 PR。
- 不 force push、不删分支、不改 Branch Protection。
- 数据库迁移沿用现有 `Base.metadata.create_all` + `database.py::ensure_schema` 轻量补列机制，不做破坏性全表改类型。
- 未真正执行的测试必须在报告中标注「未执行」。
