# AI-ERP UI/UX 2.0 第二阶段最终缺口审计与验收

- 仓库：`hukun2005/ai-erp`
- 目标分支：`feat/ui-ux-2.0-phase2-workspaces`
- `main` 基线：`9ae173e0315357947e45d1683887f46af9a13ee3`
- 审计/收尾日期：2026-12-18
- 验收原则：真实代码、真实接口、真实浏览器运行；没有数据的指标不补 0、不伪造、不硬编码。

## 1. 仓库、PR 与继承关系

本轮开始前已对最新远端重新 `fetch`，并核对 `main`、目标分支、开放 PR 与各自最新 CI：

| 对象 | 状态与依据 |
|---|---|
| `main` | `9ae173e`；本轮未向 `main` 提交或合并 |
| 目标分支 | `feat/ui-ux-2.0-phase2-workspaces`，起点 `de4d570`，父链包含 PR #95 的两个提交 |
| PR #95 `feat/ui-ux-2.0-ai-center-resilience` | OPEN；未合并；后端测试失败（历史金额审计扫描数 251/实际 253），其余检查成功 |
| PR #83 `feat/pro-erp-open-api-ops` | OPEN；最新 CI 均成功；本轮未修改或关闭 |
| 第二阶段 PR | 审计时不存在；此前仅有文档记录的创建阻塞，GitHub 当前授权允许推送和创建 PR |
| 其他分支 | 未发现另一个已实现本轮范围且可复用的第二阶段分支 |

PR #95 的 `AiCenter.vue` 模块级懒加载、独立重试、权限/用户切换时旧请求隔离和缓存失效均已保留，并在本轮合并进 AI 中心统一工作台。未合并 PR #95；第二阶段新 PR 会带出这条继承链，人工合并前需按审批顺序处理。

## 2. 现有组件与重复/冲突审计

实际检查了 `BusinessCenterTabs.vue`、`ProTable.vue`、`StatusTag.vue`、`PageHeader.vue`、`MetricCard.vue`、`ChartContainer.vue`、`Dashboard.vue`、`DecisionCenter.vue`、`AiCenter.vue`、路由 `router/routes.js`/`router/index.js`、Pinia `stores/user.js`、导航 `utils/nav.js`/`SideNav.vue`/`CommandPalette.vue`、主要 API 封装与真实 E2E。

### 已复用，不重复开发

- `ProTable.vue`：继续使用原有动态视图中心（`/api/view-config/effective`）持久化列显示、列宽、固定列、顺序和多字段排序；未新建第二套表格或视图后端。
- `StatusTag.vue`、`PageHeader.vue`、`MetricCard.vue`、`ChartContainer.vue`：原样复用其语义颜色、统一标题、加载/错误/空状态；本轮仅扩展布局与组合。
- ECharts：`Dashboard.vue` 原有 ECharts 体系继续使用，新增财务趋势图只增加一个 `ChartContainer` + ECharts 实例；没有引入第二套图表库。
- `BusinessCenterTabs.vue`：继续作为 12 个中心的统一标签/路由兼容容器；没有合并不同状态机，也没有用标签壳冒充完成。
- 各中心独立流程：采购申请/订单/收货/结算、仓储入库/调拨/调整/盘点、BOM/生产/质量/财务/审批等原有独立 API、权限和业务规则全部保留。
- `SystemCenter.vue` 只组合现有 `Users`、`AccessControl`、`DataScope`、`AuditLogs`、`SystemSettings`、`Automation`、`DataExchange`、`ApprovalSettings`、`Backup`、`SetupCenter`；没有复制管理逻辑。
- AI 中心：继续使用 `AiCenter.vue` 原有模块加载与 `autonomous` 任务/审批能力，不绕过 `ai:insight`、`autonomous:view` 等权限和后端审批。

### 发现并处理的重复/冲突风险

- 本轮前 `Central workbench` 只有标题、标签和少量按钮，没有统一的真实待办与全局搜索；本轮新增 `CenterWorkbench.vue` + `CenterQuickSearch.vue`，并以 `config/centerWorkbench.js` 配置各中心真实接口，不复制页面业务。
- 原 `ProTable` 保存个人列设置时携带 `id` 调 `create`，不能可靠更新已有个人视图；已改为 `update(personalViewId, payload)`。
- 原 `pro-table-density` 是全局键，不同账号会互相覆盖；已改为租户/用户/角色/权限版本隔离键。
- 原 `CommandPalette.vue` 未按后端菜单白名单过滤，会展示已收口的旧系统页；已与侧栏统一按后端菜单过滤。
- 系统旧地址改为 `meta.legacy` 直达兼容：管理员仍可直接访问旧路由，权限拦截不变；侧栏、命令面板和搜索不再重复显示旧系统页，只保留“系统管理中心”统一入口。
- 金额审计失败不是本轮引入：PR #81 在 `production_step_reports` 新增 `std_hours` / `actual_hours` 两个工时列（`Float`，单位小时）。已核对模型、报工接口和业务含义，显式归为 `rate_or_measurement`，不是金额，并补充分类回归测试；这是分类与扫描依据修复，不是把 251 直接改成 253 了事。

## 3. 12 大业务中心逐项状态

> 统一工作台只从当前账号可见的真实列表/概览接口读取数量；每个入口独立请求、独立加载/错误/重试，没有真实数据的指标不显示伪造数量。所有数量均以接口 `total` 或真实概览字段为准，不在前端根据当前页重算全量。

| # | 中心 | 本轮实际代码 | 真实任务/指标来源 | 业务状态 |
|---|---|---|---|---|
| 1 | 经营管理（经营看板 + 驾驶舱） | `Dashboard.vue` 增加真实财务趋势图、统一全页快速搜索；`DecisionCenter.vue` 增加销售环比、现金余额、年化库存周转、经营异常卡片 | `dashboardApi.*`、`financeApi.trend`、`decisionApi.overview/health/anomalies` | COMPLETED（可用指标）；生产/订单完成率和部分趋势字段仍 BLOCKED，见第 5 节 |
| 2 | 销售中心 | `SalesCenter.vue` 接入销售工作台；`SalesOrders.vue` 监听 `status` 路由变化；`Outbounds.vue` 支持 `keyword/status` 预填并监听；保留快速搜索 | `salesApi.list(status)`、`outboundApi.list(status)`、`quoteApi.list(status)` | COMPLETED；AI 识别→字段核对→销售人员确认→草稿/提交仍走原有 `SalesOrders.vue` 流程 |
| 3 | 采购中心 | `PurchaseCenter.vue` 工作台；`PurchaseOrders.vue` 监听 `status` 路由变化；申请/订单/到货入口按权限分开 | `requisitionApi.list`、`purchaseApi.list`、`inboundApi.list` | COMPLETED；申请、询价、订单、收货/结算状态机保持独立 |
| 4 | 客户与供应商中心 | `PartnerCenter.vue` 工作台；显示客户档案与供应商档案真实总数并提供直达对应标签；统一搜索 | `customerApi.list`、`supplierApi.list` | COMPLETED；历史交易/风险仍由现有客户/供应商详情页与后端数据提供 |
| 5 | 库存中心 | `InventoryCenter.vue` 工作台；低于安全库存任务链接带 `low=1`；`ProInventory.vue` 迁移到 ProTable 全局搜索/高级筛选/导出入口 | `inventoryApi.stock({ only_low: true })`、`purchaseApi.list` | COMPLETED；库存数量和可用量继续完全由后端返回，不在前端重算 |
| 6 | 仓储中心 | `WarehouseCenter.vue` 工作台；入库、调拨、调整、盘点分别独立计数；原页面标签与操作不改 | `inboundApi.list`、`transferApi.list`、`adjustmentApi.list`、`stocktakeApi.list` | COMPLETED；入库/出库/调拨/盘点规则未合并 |
| 7 | BOM 与工程中心 | `BomCenter.vue` 工作台；`ProBom.vue` 接入搜索与 BOM 类型/审核状态高级筛选；原有版本、影响分析、BOM 工作台保留 | `bomApi.list(audit_status)` | COMPLETED；未在前端计算库存可用量，版本/审核仍走原 API |
| 8 | 生产中心 | `ProductionHub.vue` 工作台；`Production.vue` 支持 `keyword/status` 预填；待开工、生产中、异常独立入口 | `productionApi.list(status)`、`productionCenterApi.exceptions(status=open)` | COMPLETED；排程、齐套、报工、追溯仍由现有生产服务处理 |
| 9 | 质量中心 | `QualityCenter.vue` 原真实任务卡保留；本轮增加统一全页快速搜索；原有 IQC/IPQC/FQC/OQC、NCR、CAPA、批次追溯标签和权限不变 | `qualityApi.overview`（原页面已调用） | COMPLETED；质量判定/放行/处置的权限与审批仍由后端控制 |
| 10 | 财务中心 | `FinanceCenter.vue` 工作台；待认证进项、账龄 60 天以上客户、有待结应付供应商入口；Dashboard 增加收入/成本/毛利真实趋势；Decision 增加财务卡片 | `invoiceApi.summary`、`receivablesApi.summary`、`payablesApi.summary`、`financeApi.trend` | COMPLETED（可用字段）；应收/应付趋势接口缺失的部分 BLOCKED；金额计算与记账规则未改 |
| 11 | AI 智能中心 | `AiHub.vue` 工作台；待人工确认、待审批、异常任务、执行中任务均来自真实 `autonomous` 概览；保留 PR #95 标签懒加载/重试 | `autonomousApi.overview` | COMPLETED；重大业务变更仍需后端授权/审批，未新增自动执行绕过 |
| 12 | 系统管理中心 | 新增 `SystemCenter.vue`，组合 10 个现有管理页面；后端 `nav.py` 收口为单一系统中心入口；旧地址 `legacy` 直达兼容；工作台显示账号数与备份文件数 | `userApi.list`、`backupApi.list` + 既有管理页 API | COMPLETED；权限校验不降级，旧地址仍可直达且仍受原权限守卫 |

## 4. ProTable 企业级升级与性能验收

### 实际能力

- 服务端分页/排序/筛选继续由父页面 API 执行；`ProTable` 只收集条件并通过 `query-change` 发出，不在前端覆盖服务端分页结果。
- 搜索与高级筛选：`searchable`、`filterFields`（文本、下拉、日期范围、金额/数值范围）、清空条件、应用筛选、激活条件数量、空/错误/加载状态和重试。
- 个人筛选方案：按 `租户 + 用户 + 角色 + 权限版本 + 模块 + 可筛选字段签名` 隔离存储，支持保存/应用/删除；浏览器存储异常或字段不匹配时自动回退，不把他人配置套到当前账号。
- 列管理：原有显示/隐藏、列宽、列顺序、左右固定、列对齐、多字段排序、个人默认视图保留；保存已有个人视图改为 `update`。
- 密度：紧凑/标准/宽松，按账号身份隔离并兼容旧全局值回退。
- 批量操作：`selectable`、当前页勾选/跨页保留、`selection-change`、`batch-actions` 插槽保留；库存明细的批量冻结仍调用真实后端逐行校验。
- 导出：`exportable` + `export` 事件；库存明细与采购入库结算均接真实导出 API，按当前筛选条件导出。
- 大数据：`virtual`/`virtualThreshold=2000`，客户端数据超过阈值且非手机端时切换到 Element Plus 已有 `el-table-v2` 虚拟滚动；普通业务表仍服务端分页，不无条件渲染数万 DOM。移动端仍走原有卡片列表。
- 兼容性：既有页面原有插槽、列定义、分页双向绑定、行点击、排序事件保持；移动端截图验收无横向溢出。

### 可重复性能基准

- 基准入口：`frontend/e2e/pro-table-performance.spec.js`，真实挂载 `ProTable.vue`（Element Plus + Pinia），合成数据只用于性能测量，不代表业务数据。
- 结果文件：`frontend/benchmarks/pro-table-performance.json`，执行命令见第 7 节。

### 性能结果（Chromium 1259 / 1440×900；数值单位 ms，内存为 MB）

| 行数 | 首次渲染（旧，>2000 全量） | 首次渲染（现，>2000 虚拟） | 搜索（现） | 排序（现） | 状态筛选（现） | 12 帧滚动均帧（现） | 内存（现） |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 1,180.1 | 1,517.3 | 62.0 | 943.4 | 764.9 | 14.1 | 242 |
| 5,000 | 5,578.3 | 33.2 | 26.1 | 33.6 | 33.3 | 16.7 | 242 |
| 10,000 | 9,377.0 | 20.3 | 24.2 | 32.9 | 33.5 | 16.7 | 242 |
| 50,000 | 10 分钟超时未完成 | 21.7 | 30.4 | 32.4 | 33.3 | 16.4 | 242 |

说明：旧值来自首次引入虚拟滚动前的真实基准（该次 50,000 行在 600s 测试超时；1k/5k 的旧搜索词无匹配，不能当作搜索耗时对比）；新结果在启用阈值 2000 后重新执行，四档均完成并生成结果文件。1,000 行仍在普通表格模式，单次本机测量存在波动（1,123–1,603ms）；5,000 行起进入虚拟模式后首次渲染稳定在约 20–38ms。虚拟模式保留工具栏、过滤、排序事件和批量选择入口。

## 5. 经营驾驶舱真实指标、图表与缺失字段

### 已用真实数据展示

- 销售额、销售环比、销售单量、毛利/毛利率、采购额/单量、库存资金/商品数、应收、应付、现金余额与现金来源、年化库存周转、经营异常摘要。
- 财务趋势图：收入、成本、毛利，数据来自 `GET /api/finance/trend?days=...`；只有 `finance:view` 权限才加载。
- 健康评分、异常列表、现金流 A/B/C 分层、情景、风险/建议、决策闭环继续使用原 `decision` 真实接口。
- 数据钻取：卡片跳转至销售、采购、库存、应收、应付、财务、报表等原业务页面；权限由路由与后端继续校验。
- 现有模块级独立加载保留；任何模块失败只影响自身并显示重试，不回退为单一全页空白。

### 缺失 / BLOCKED（不从其他口径推算）

- 后端 `decision.overview` 目前没有生产完成率、订单完成率的明确字段或独立趋势接口。
- 后端目前没有采购金额趋势、库存金额趋势、应收/应付趋势、经营风险趋势的专用接口；不能由前端用随机数或不同口径推算代替。
- 后续需由后端新增口径明确、带日期范围和权限/数据范围的接口；在这些接口存在前保持不展示，不以 `0` 伪装。

## 6. 全局 UI/UX、导航与响应式验收

- 新增统一业务工作台与全页快速搜索，使用真实 `GET /api/search`；搜索只返回后端按当前账号权限过滤的类别，前端只负责展示和跳转。
- `PageHeader` 支持换行，移动端操作区不挤出视口；工作台任务卡在窄屏改为单列。
- 全局导航继续使用 `meta.group` 与后端菜单白名单；系统管理旧页在侧栏/命令面板隐藏、旧地址保留直达兼容，没有增加一级导航。
- 视觉验收由真实后端 + Vite 运行页面的 Playwright 截图完成，覆盖 13 个页面 × 4 个视口：
  - 1920×1080：`desktop-1920x1080-*.png`
  - 1440×900：`laptop-1440x900-*.png`
  - 768×1024：`tablet-768x1024-*.png`
  - 390×844：`mobile-390x844-*.png`
- 验收覆盖经营管理中心、经营驾驶舱、销售、采购、客户与供应商、库存、仓储、BOM、生产、质量、财务、AI、系统管理；每个页面运行时检测 `documentElement.scrollWidth - innerWidth <= 1`，并保存运行截图到 Playwright 输出目录（CI 自动上传 `test-results` 产物）。
- 当前采用运行截图 + 布局/溢出断言，不把 Windows 本机字体渲染产生的像素差当作 Ubuntu CI 的硬门禁；这属于视觉验收证据，不是跨操作系统像素基线。若需要像素回归，应在 CI Linux 环境首次生成并固定基线。

## 7. 实际执行测试与结果

环境：Windows，Node 24.22.1，Python 3.13.15；前端依赖 `npm ci`；E2E 使用独立 SQLite 目录，未写入开发库。

| 检查 | 结果 |
|---|---|
| `npm run build` | PASS（Vite 构建成功；仓库既有 `tsconfig` es2024 目标警告不影响构建） |
| 全量前端 E2E（`npm run test:e2e`） | 26 PASS / 1 SKIPPED；仅默认跳过需显式开启的性能基准；新增功能、原有业务回归、权限和四视口均通过 |
| 前端新 `phase2-workspace.spec.js` | 4/4 PASS：真实待办数量与状态直达、全局搜索、ProTable 高级筛选/方案持久化、系统管理中心 |
| `navigation-centers.spec.js` + `role-nav.spec.js` | 4/4 PASS：中心单入口、旧路由兼容、角色菜单与接口 403 |
| `visual-responsive.spec.js` | 4/4 PASS：13 页面 × 4 视口截图与无横向溢出 |
| `pro-table-performance.spec.js`（`RUN_PROTABLE_BENCH=1`） | 1/1 PASS：1k/5k/10k/50k 完成并写入结果文件 |
| 后端 `test_access_control.py` | 7/7 PASS |
| 后端定向集（`test_finance_field_audit.py`、`test_access_control.py`、`test_dynamic_view.py`、`test_workflow_overview.py`、`test_inventory_center.py`、`test_bom_management.py`） | 30/30 PASS（修复前 29/30；唯一失败为历史金额审计扫描数，已定位并修复） |
| 后端 `test_finance_field_audit.py` | 修复后 2/2 PASS |

金额审计结论：`production_step_reports.std_hours` / `actual_hours` 来自 PR #81 的工序级报工模型，类型 `Float`，单位小时；原正则本已归为 `rate_or_measurement`，但历史预期未随字段新增更新。本轮增加显式 `TIME_MEASUREMENT_EXTRA` 分类，核对模型/接口/业务语义后补充回归测试并更新总数 253、测量值 59。没有改业务金额字段、没有跳过测试、没有把金额误改成数量。

## 8. 剩余风险与未完成项

| 项 | 状态 | 原因/后续 |
|---|---|---|
| 生产完成率、订单完成率以及采购/库存/应收应付/风险趋势图 | BLOCKED | 后端缺少口径明确的结构化趋势/完成率字段；需要后端 API 设计、权限数据范围与测试后再接入 |
| 跨系统像素级视觉回归 | PARTIAL | 已建立真实页面运行截图与四分辨率溢出门禁；像素基线需在 CI Linux 统一生成，避免 Windows 字体导致假失败 |
| 大表虚拟模式下的全功能（分组/复杂固定列/移动端） | PARTIAL | 超过 2000 行仅对客户端大表启用 Table V2；复杂分组和移动端仍用原普通/卡片路径；常规业务优先服务端分页 |
| 全量后端测试 | PARTIAL | 本轮只运行与改动/历史失败相关的定向集；全量后端由 CI Linux 承担，不能以定向测试代替 |
| PR #95 / #83 | OPEN，不处理合并 | 本任务禁止合并或关闭；新第二阶段 PR 只面向 `main` 创建，不操作其他 PR |
| PR 创建与 CI | 待执行/待回填 | 完成本地验证后推送并查重创建 PR，再回填 URL、提交 SHA 和 CI 状态 |
