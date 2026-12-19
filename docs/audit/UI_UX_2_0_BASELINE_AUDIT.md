# AI-ERP UI/UX 2.0 基线审计

- 审计时间：2026-12-17
- 仓库：`hukun2005/ai-erp`（https://github.com/hukun2005/ai-erp）
- 默认分支：`main`
- 审计基线：`9ae173e0315357947e45d1683887f46af9a13ee3`
- 工作区：基线检出时干净；审计后在 `feat/ui-ux-2.0-ai-center-resilience` 开展工作。
- 方法：核对实际路由、页面、共享组件、API 封装、权限/状态存储、现存审计与测试报告，以及 GitHub PR/Actions 元数据。未把未执行的浏览器/真机检查记为通过。

## 仓库与协作状态

| 项目 | 结果 |
|---|---|
| 仓库身份 | 确认为目标 AI-ERP 仓库，Git remote 与 GitHub 元数据一致 |
| 仓库访问权限 | GitHub 返回 `ADMIN`；可读取仓库并创建本地分支 |
| PR 写入权限 | 尚未通过推送/创建 PR 实际验证 |
| 分支保护 | GitHub App 查询保护规则返回 403 `Resource not accessible by integration`，因此本审计不能断言具体保护规则 |
| 开放 PR | #83「开放 API 运维中心」，与本次前端改造文件无交集；`mergeStateStatus=CLEAN`，其 CI 检查全部成功 |
| 最近合并的相关改动 | #85 已整合重复业务导航并保留旧路由重定向；#91 包含经营概览性能工作；#90 包含 AI 操作风险与审批；#94 加强多实例权限即时重载 |
| main 最新 CI | `50037885480` 失败；失败点为既有后端测试 `tests/test_finance_field_audit.py::test_money_field_audit_classifies_float_columns`，断言统计值 `253` 与预期 `251` 不符。前端构建、Win7 构建、桌面配置、E2E、Python 3.8 兼容任务成功 |
| 其他 Agent 会话 | 当前可用 GitHub 接口未提供仓库级活跃 Copilot 会话枚举；不能据此确认是否存在未关联 PR 的会话 |

## 前端现状

前端位于 `frontend/src/`，采用 Vue 3、Vue Router、Pinia、Element Plus、ECharts 与 Axios。路由在 `router/routes.js`，请求封装在 `api/`，RBAC 状态在 `stores/user.js`，路由/菜单权限逻辑在 `utils/nav.js` 与 `layouts/MainLayout.vue`。

已存在并应优先复用：

- `styles/tokens.css` / `styles/main.css`：浅色/深色主题、紧凑/标准/宽松密度、语义颜色、间距/圆角/阴影、Element Plus 变量映射。
- `components/ProTable.vue`：服务端分页配套接口、列配置、个人视图、排序、分组、汇总/空/错误/加载处理、移动端卡片降级。
- `components/StatusTag.vue` 与 `constants/status.js`：统一单据状态字典和状态呈现。
- `views/BusinessCenterTabs.vue`：按当前权限过滤标签，以 URL query 保存活动标签；旧入口路由继续重定向至中心页。
- `components/DocDetailDrawer.vue`、`WorkflowBoard.vue`、`PageTabs.vue`、`MobileTabBar.vue`、`composables/useBreakpoint.js`：单据详情、流程、页签和窄屏导航能力。
- `frontend/e2e/`：真实后端 E2E 已覆盖关键模块、业务中心兼容、角色菜单、驾驶舱和移动布局；未发现专门验证 AI 中心懒加载/局部失败恢复的用例。

## 主要发现与本轮处理

1. 设计令牌与主导航整合已实现，不需要另建一套 Design System、ProTable 或业务中心框架。
2. 业务中心路由保留旧 URL 兼容；销售订单、审批与库存变更由现有页面/API 流程负责。本轮不修改业务状态机、订单人工确认、审批权限或库存写入。
3. `AiCenter.vue` 原先在挂载时依次加载客户、需求预测、供应商和 AI 审计四组数据；全局 `Promise.all` 链中任何请求失败都会终止后续模块，且错误覆盖在整页级。非活动标签也会在打开页面时请求，造成不必要的等待与请求。
4. 本轮将 AI 中心改为仅加载活动标签，成功模块缓存至组件卸载；模块请求独立显示错误与重试，标签内多接口使用部分成功保留已取得的数据，权限过滤仍然复用原权限 store。需求范围切换只刷新当前模块。
5. 其他可能需要后续分阶段治理的聚合页（包括 `DecisionCenter.vue`）仍有多个接口聚合加载逻辑；此次未改动它们，不能宣称所有页面均已具备局部失败隔离。
6. ProTable 既有报告已明确：虚拟滚动未实现；没有 1k/5k/10k/50k 基准数据，不应盲目替换表格引擎。本轮未做无证据性能优化。
7. 现有指标口径、驾驶舱数据、真实 API、销售订单上传/人工确认流程优先沿用；本轮没有增加模拟业务数据或重复指标计算。

## 验收边界

本报告记录代码级审计，不等同于全量页面人工巡检或多分辨率视觉验收。完整 12 个中心的入口/权限/功能现状及未完成项见 [`UI_UX_2_0_MODULE_AUDIT.md`](UI_UX_2_0_MODULE_AUDIT.md)。本轮实现与测试结果见 [`../reports/UI_UX_2_0_FINAL_REPORT.md`](../reports/UI_UX_2_0_FINAL_REPORT.md)。
