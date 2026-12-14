# AI-ERP 1.4.1 前端统一接入报告（PR-A）

## 结论
已把 #47–#50 合并后只能通过 API 使用的后端能力接入正式 ERP 页面。PR：`feat/141-a-frontend-integration`（#54）。

## 已接入能力

### 1. 数据范围权限管理（新增页面 · 系统设置）
- 路由：`/data-scope`（`perm: user:manage`），入口在「用户与角色」页头「数据范围」按钮。
- 复用接口：`GET /api/data-scope/effective`、`GET/PUT /api/data-scope/rules`、`GET /api/data-scope/logs`。
- 支持：按角色/用户、按业务模块（销售/采购/库存/客户/供应商）配置 `all/own/department/warehouse/customer/supplier`；仓库/客户/供应商多选；保存前预览变更；展示服务端有效范围（用户级 > 角色级 > 默认）；变更历史。
- 约束：前端不推断最终授权，一律以 `/effective` 与后端查询层为准；留空表示清除配置、沿用角色默认。

### 2. 审批版本快照（审批中心）
- 待办审批每行新增「版本」抽屉：展示 `GET /api/approvals/{type}/{id}/snapshots` 的流程版本、状态、金额、发起人、业务数据快照。
- 具备 `approval:manage` 的用户可做 `POST /change-impact` 关键字段变更影响评估（是否需重审及原因），以及 `POST /reopen` 重新进入审批。
- 普通审批人仅可查看快照，管理员专属操作按权限隐藏且后端二次校验。

### 3. 一致性异步任务（重写 ConsistencyCenter）
- 默认走 `POST /api/consistency/runs` 创建后台任务，`GET /runs/{id}` 每 2 秒轮询真实进度。
- 状态区分：排队中 / 执行中 / 已完成 / 失败 / 已取消；展示进度、已检查数量、异常数量、当前模块、失败原因。
- 失败/取消可重试（`POST /runs/{id}/retry`）；历史记录可查看进度与重试；进入页面自动接入仍在执行的任务。
- 离开页面 `onBeforeUnmount` 停止轮询；前端防重复创建，后端同范围复用进行中任务。
- 旧同步 `POST /checks` 仍保留兼容，但页面不再默认使用。

### 4. 质量中心增强
- 新增「检验标准库」Tab：标准编号/名称/类型/适用物料/检验方式/AQL/抽样水平/项目/版本/状态，支持新建（同编号自动升版）、停用归档。历史检验单保留原标准快照不变。
- 新增「质量指标」Tab：数据来自 `GET /api/quality/metrics`，展示检验单数、综合不良率、分类不良率、返工/报废/让步/退供应商数量、NCR/CAPA 指标；分类不良率可下钻到「不合格检验明细」。
- 物料级不良率接口未提供，页面明确说明不前端拼凑，避免假数据。

## API 封装
`frontend/src/api/index.js` 新增 `dataScopeApi`，扩展 `approvalApi.snapshots/changeImpact/reopen`、`qualityApi.standards/createStandard/archiveStandard/metrics`、`consistencyApi.startRun/getRun/retryRun`、`qualityApi.waiveInspection`。

## 后端配套
`services/consistency.py::serialize_check` 增加 `error_message`，供前端展示失败原因。

## 验证
- `frontend: npm run build` 通过（本地）。
- `backend: pytest tests/test_consistency_async.py tests/test_qms_automation.py` 5 passed（本地）。
- CI：PR #54 的前端构建、桌面配置、E2E 均成功（后端全量测试结果见 PR 状态）。

## 未完成 / 后续
- 移动端审批/库存/质量视图、打印中心统一入口、ProTable 大数据压测属于 PR-E 范围，本轮未实现。
