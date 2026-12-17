# AI-ERP UI/UX 2.0 第二阶段审计

- 审计时间：2026-12-17
- 仓库：`hukun2005/ai-erp`
- 基线：PR #95 源分支 `feat/ui-ux-2.0-ai-center-resilience`
- PR #95 状态：OPEN / 未合并
- 当前工作分支：`feat/ui-ux-2.0-phase2-workspaces`
- main 基线：`9ae173e0315357947e45d1683887f46af9a13ee3`

## 仓库继承

PR #95 的实际差异已确认包含：

- `frontend/src/views/AiCenter.vue` 的标签懒加载与模块缓存。
- 客户、需求预测、供应商、AI 审计模块独立错误及重试。
- 权限、数据范围及用户切换时的缓存失效与旧请求结果隔离。
- 两份 UI/UX 2.0 基线审计文档。

当前分支直接基于 PR #95 源分支创建，并保留上述提交。未合并 PR #95，也未修改 main。

## 已审计范围

- 业务中心：销售、采购、客户与供应商、库存、仓储、BOM、生产、质量、财务、AI、系统管理。
- 统一容器：`frontend/src/views/BusinessCenterTabs.vue`。
- 导航与旧路由兼容：`frontend/src/router/routes.js`、`frontend/src/utils/nav.js`。
- 经营看板：`frontend/src/views/Dashboard.vue`。
- 经营驾驶舱：`frontend/src/views/DecisionCenter.vue`。
- 后端真实指标：`backend/app/services/decision_center.py` 与 `backend/app/routers/decision.py`。
- 图表：现有 ECharts 页面；本轮未引入第二套图表库。
- 表格：现有 `ProTable.vue` 及动态视图配置。
- 权限：路由菜单、Pinia 用户权限、后端 `require_perm` 与数据范围。

## 核心发现

- 业务中心已经统一了旧路由重定向和页面内 Tab，但没有统一标题、说明和工作区骨架。
- 经营驾驶舱已有真实销售、毛利、采购、库存、应收应付、健康评分、风险、现金流和决策闭环能力；指标来自后端规则，不是前端模拟。
- 原驾驶舱首次加载使用一个整体 `Promise.all`，任一接口失败会阻断所有模块。
- 原图表由页面直接初始化 ECharts；没有统一加载、错误、空数据、更新时间和重试容器。
- `MetricCard`、`PageHeader` 和 `ChartContainer` 在仓库中不存在，本轮新增为可复用组件。
- `ProTable` 已具备分页、排序、列配置、分组、汇总和移动端降级；本轮未盲目替换为虚拟滚动，因 1k/5k/10k/50k 基准尚未建立。

## PR 冲突

- 当前开放 PR：#95 本阶段继承分支，#83 OpenAPI 运维分支。
- 本轮只触及共享工作区、经营看板、经营驾驶舱和三类公共组件；未发现与 #83 的文件重叠。
- #95 已确认未合并，不擅自合并或关闭。
