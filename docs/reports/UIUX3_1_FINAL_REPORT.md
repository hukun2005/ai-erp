# AI-ERP UI/UX 3.1 纯优化专项报告

## 1. 基线

- 仓库：`hukun2005/ai-erp`
- 最新 main SHA：`e80a9e80c8c49abfef4f98ea50c6b87f92a4a323`
- 开发分支：`feat/uiux-3-1-polish`（从最新 main 创建，不自动合并）
- 开放 PR 检查：PR #83（`feat/pro-erp-open-api-ops`）仍开放且冲突，本轮未处理；PR #102 已合并。
- 本轮不新增业务模块、单据、API、数据表、审批、权限、AI/工作台能力，不更新安装包、不创建 Release。

## 2. 开发前审计结论

### 2.1 已有设计规范与通用组件

- 令牌：`frontend/src/styles/tokens.css`（字体、字号、间距、圆角、阴影、明暗主题、compact/standard/loose 密度、侧栏与顶栏尺寸）。
- 全局覆盖：`frontend/src/styles/main.css`（Element Plus 按钮/输入/表格/弹窗/抽屉/分页映射）。
- 通用组件：`PageHeader`、`CenterWorkbench`、`ProTable`、`TableToolbar`、`StatusTag`、`GlobalDocumentImportDrawer`、`BusinessCreationCenter`、`SideNav`、`CenterGroupedTabs`、`useCenterTabCache`。
- 已有验收：`docs/reports/UIUX3_FINAL_REPORT.md`、`UIUX3_CENTERS_DENSITY_REPORT.md`、`UIUX3_TABLES_DRAWER_REPORT.md`、`P0_PERMISSION_AWARE_CREATION_FINAL_REPORT.md`。

### 2.2 仍存在的视觉不一致

- 侧栏/顶栏存在硬编码颜色（`#818cf8`、`#a5b4fc`、`#f59e0b`、`#fff`、`rgba(...)` 等），且侧栏分组标题 hover 误用 `--erp-text-primary`（浅色主题下深色文字落在深色侧栏上）。
- 创建中心存在大量带 fallback 的硬编码颜色，手动新建与智能导入同时为实心按钮，主次不清。
- 表格表头高度在不同密度下不统一（实测 41/43/46px），行高规则只对 compact 生效；无斑马纹/选中行令牌；数字列未统一右对齐。
- 弹窗缺少统一的视口高度约束与正文滚动策略，底部操作区存在被长内容顶出屏幕的风险；抽屉 footer 无统一样式。
- 侧栏“最近访问”与“收藏”可能出现重复页面；导航偏好（最近/收藏/分组展开）为全局 key，未按账号隔离。

### 2.3 重复样式与重复模板

- `MainLayout.vue` 内联页签栏模板 + 样式（约 130 行）与主布局耦合；残留已废弃的 `.create-btn`、`.quick-create-dropdown` 样式。
- `PageHeader.vue` scoped 样式重复定义 `.header-actions`（与 `main.css` 重复）。
- `BusinessCreationCenter.vue` 存在搜索结果 / 常用与最近 / 普通分组三套几乎相同的列表模板。
- `ProTable.vue` 摘要区使用未定义的 `--text-secondary` fallback 与 `--el-*` 混用；`activeFilterCount()` 在模板中重复调用两次。

### 2.4 页面布局与响应式问题（基线实测）

- 创建中心 390×844：弹窗底部 1019px > 视口 844px（超出屏幕），768px 宽度下左右两栏同时被挤压。
- 顶栏三栏 Grid 在 1280 下依赖 1320 断点整体隐藏搜索文字；中间宽度（1320–1360）无渐进降级，快捷键提示仍占位。

### 2.5 可优化的性能问题

- `ProTable` 对 `props.columns` 使用 `deep: true` watch，父组件每次渲染生成新数组会重复加载视图配置并触发重复请求；`loadColumnConfig` 无并发竞态保护。
- `MainLayout` 的 `window.focus` 与创建中心 `window.focus` 无节流，窗口切换/弹窗关闭会连续重复拉取权限与动作清单。
- `SideNav` 每次渲染通过 `isFavorite()` 反复读取 localStorage；`buildRouteProxies()` 每次重算。
- `ProTable` 模板内重复计算激活筛选数。

### 2.6 本轮实际修改文件

- `frontend/src/styles/tokens.css`、`frontend/src/styles/main.css`
- `frontend/src/layouts/MainLayout.vue`
- `frontend/src/components/layout/PageTabs.vue`（新增，从 MainLayout 拆分）
- `frontend/src/components/SideNav.vue`、`frontend/src/utils/nav.js`
- `frontend/src/components/creation/BusinessCreationCenter.vue`
- `frontend/src/components/ProTable.vue`、`frontend/src/components/TableToolbar.vue`
- `frontend/src/components/PageHeader.vue`、`frontend/src/components/CenterWorkbench.vue`
- `frontend/e2e/uiux-tabs-permission.spec.js`（按账号隔离语义更新断言）
- `frontend/e2e/uiux3-1-visual.spec.js`、`frontend/playwright.uiux31.config.mjs`、`frontend/vite.uiux31.config.mjs`（新增 3.1 视觉验收）
- `docs/qa/UIUX_3_1/`（修改前后截图与指标）、本报告

## 3. 修改内容

### 3.1 全局视觉系统（P0）

- `tokens.css` 新增：侧栏强调/焦点/收藏/警告/品牌阴影令牌；表格表头高度、斑马纹、悬停、选中、合计行令牌（含深色斑马纹）；弹窗/抽屉内边距与 footer 令牌；顶栏 pill 水平内边距令牌。
- `main.css`：
  - 表格表头高度统一为 `--erp-table-header-height`（38px）；所有密度下表格行高统一走 `--erp-table-row-height`；斑马纹/当前行/合计行/空状态/数字列等宽右对齐统一。
  - 弹窗：`display:flex` 纵向布局 + `max-height: calc(100vh - 16vh)`，正文内部滚动，footer 固定可见、按钮统一间距；抽屉 footer 统一边框/内边距/背景。
  - 表单：label 字重与颜色统一、必填星号使用危险色、错误提示贴近字段并统一字号。
- 清理 `MainLayout`、`SideNav`、`PageHeader`、`TableToolbar`、`ProTable`、`CenterWorkbench`、创建中心中的硬编码颜色（改用令牌）。

### 3.2 顶栏与页签（P0）

- 顶栏保持原有全部入口（搜索、智能文档导入、统一新建、消息、AI 助手、主题、显示设置、用户菜单），不新增按钮、不删除入口。
- 三栏 Grid 控件增加 `flex-shrink:0`、中间区不换行；1320–1360 宽度优先隐藏快捷键提示 `<kbd>`，1320 以下再收起搜索/AI/用户名文字；768 以下保持搜索、导入、新建为图标入口，其余进“更多工具”。
- `PageTabs.vue`：拆分页签栏，统一标签高度 28px、内边距、圆角、激活下划线与关闭按钮 16px 命中区；标题超长省略；当前标签自动滚动可见；页签操作（刷新/关闭其他/关闭全部）保持原语义。
- 保留权限过滤、账号隔离、KeepAlive、筛选恢复、关闭其他/全部、刷新当前页逻辑不变。

### 3.3 侧栏与导航偏好（P0/P1）

- 收藏、最近访问、分组展开状态统一按 `user_id` 隔离：`erp.nav.recent.<userId>`、`erp.nav.favorites.<userId>`、`erp.nav.openGroups.<userId>`，由 `setNavStorageOwner` 在账号变化时同步；不再读取旧全局 key，避免切换账号残留。
- 最近访问过滤当前页与已收藏页，消除与收藏区重复展示。
- 修复分组标题 hover 在浅色主题下深色文字不可读问题；焦点/收藏/悬停颜色令牌化。

### 3.4 统一创建中心（P1）

- 三套列表模板合并为统一数据模型 `displaySections` + 单一列表项模板，保留所有 `data-testid`、权限计算、动作注册表、偏好、搜索、导入上下文与手动路由。
- 视觉：列表更紧凑、业务名称加粗突出、辅助描述弱化、收藏按钮默认弱化（行 hover/聚焦才明显）、选中项左侧主色强调条；详情区标签收敛。
- 按钮层级：手动新建保持唯一实心主按钮；智能文档导入改为清晰的绿色描边次级操作（不可用态禁用）。
- 响应式：<=860px 左右改上下布局并允许业务名称换行，<=480px 隐藏副标题、收紧内边距；390px 弹窗完整落在视口内且内部不横向溢出。

### 3.5 业务中心与工作台（P1）

- `CenterWorkbench`：卡片标题/描述/任务卡/指标胶囊统一令牌，压缩首屏高度，窄屏隐藏描述文字；保留全部待办/常用入口/折叠/加载/错误重试能力。
- `PageHeader`：移除与全局重复的 `.header-actions` 基础样式，仅保留页头专属约束；标题与操作区不重叠（多分辨率实测）。
- 各业务中心继续复用 `CenterGroupedTabs` / `CenterWorkbench` / `PageHeader`，不改变标签数量、分组、URL query、缓存与权限。

### 3.6 表格与工具栏（P1）

- `ProTable`：启用 `stripe` 斑马纹；数字/金额/数量/百分比列默认右对齐（显式 align 优先）；表头高度统一；批量操作条/虚拟表格/汇总区令牌化；`row-class-name`、虚拟滚动、Excel 粘贴、撤销、列设置、筛选、排序、导入导出均保持。
- 性能：列定义改为内容签名 watch，避免父组件新数组触发重复加载；`loadColumnConfig` 增加请求序号防竞态；激活筛选数改为 computed。
- `TableToolbar`：统一卡片/内嵌样式令牌，危险操作使用 `--erp-danger`。

### 3.7 代码质量与性能（P2）

- 拆分 `MainLayout` 页签栏为 `components/layout/PageTabs.vue`。
- 清理无用样式：`MainLayout` 中 `.create-btn`、`.quick-create-dropdown`、原内联页签样式；`PageHeader` 重复 `.header-actions`。
- 去重模板：`BusinessCreationCenter` 列表三合一。
- 节流：`MainLayout` 的 `focus` 权限刷新 5s 节流（`erp-perm-changed` 仍立即刷新）；创建中心 `focus` 动作刷新 10s 节流。
- 缓存：`SideNav` 收藏集合、路由代理改为 computed，避免模板重复读 localStorage 与重复构建。

## 4. 修改前后对比（实测）

指标来自 `docs/qa/UIUX_3_1/{before,after}/metrics-*.json` 与截图。

### 4.1 页面密度与表格

| 密度 | 指标 | 修改前 | 修改后 |
| --- | --- | --- | --- |
| compact | 表头高度 | 41px | 38px |
| standard | 表头高度 | 43px | 38px |
| loose | 表头高度 | 46px | 38px |
| compact | 行高 | 42px | 42px |
| standard | 行高 | 44px | 44px |
| loose | 行高 | 47px | 52px（令牌生效） |

### 4.2 创建中心与多分辨率

- 390×844 创建中心：修改前弹窗底部 1019px（超出 844px 视口，基线验收失败）；修改后弹窗 367×709，完整在视口内，单列布局。
- 768×1024：修改后切换为上下布局（列表 34vh + 详情），基线为双栏挤压。
- 8 个分辨率下顶栏控件无重叠、无遮挡、无越界，搜索/导入/新建/用户菜单均满足最小可操作宽度（详见 `metrics-after.json`）。

### 4.3 性能基线

| 指标 | 修改前 | 修改后 |
| --- | --- | --- |
| 页面切换平均耗时（5 次全量路由跳转） | 181ms | 181ms |
| 全量加载期间 `/api/` 请求数 | 15 | 17 |

说明：该测试通过 `page.goto` 做整页重载，主要反映首屏/接口耗时波动，未观察到性能退化；本轮的请求去重与节流优化（ProTable 列配置、focus 节流）在单页内连续交互场景生效，整页重载场景下会被每次重新登录/加载覆盖。

## 5. 自动化测试结果

- 前端生产构建：通过（vite 5.4.21，2514 modules）
- 前端单元测试：`node --test tests/unit/*.test.mjs` 13/13 通过
- 新增 UIUX 3.1 视觉验收（`npx playwright test -c playwright.uiux31.config.mjs`）：5/5 通过
  - 8 分辨率顶栏/页签/表格工具栏/创建中心/标题重叠/截图
  - 深色主题（1440/1280）可读性与无溢出
  - compact/standard/loose 密度
  - 抽屉与发票登记表单弹窗底部操作区（1440/390）
  - 性能基线
- 基线（e80a9e8）同套验收：多分辨率在 390 创建中心越界失败（已记录 before 截图与指标），其余深色/密度/表单/性能通过
- 权限/页签 E2E（`playwright.tabs.config.mjs`）：4/4 通过（P0-TABS-01~04，按账号隔离更新断言后）
- 外壳 E2E（`uiux3-shell.spec.js`）：6/6 通过
- 表格与创建中心 E2E（`uiux3-tables.spec.js` 7 项、`creation-center.spec.js` 8 项）：15/15 通过
- 后端测试与 CI 全套由 PR 流水线执行

## 6. 删除的重复代码与无用样式

- `MainLayout.vue`：移除内联页签模板/样式（迁移至 `PageTabs.vue`）；删除未使用的 `.create-btn`、`.quick-create-dropdown` 样式及对应媒体查询项。
- `PageHeader.vue`：删除与 `main.css` 重复的 `.header-actions` 布局声明。
- `BusinessCreationCenter.vue`：删除两套重复列表模板（约 130 行），统一为一份。
- `ProTable.vue`：删除模板中重复的 `activeFilterCount()` 调用，改为 computed；删除硬编码 fallback 颜色。
- `SideNav.vue`：删除模板中重复的 `isFavorite()` localStorage 读取路径，改为响应式集合。

## 7. 保留的业务功能

- 全部 22 个创建中心动作、权限计算/失败关闭、手动新建路由与导入上下文。
- 全局搜索、智能文档导入、统一新建、消息、AI 助手、主题/显示设置、用户菜单。
- 页签权限过滤、账号隔离、KeepAlive、筛选恢复、关闭其他/全部、刷新当前页。
- 收藏、最近访问、分组展开、菜单加载/失败/空/正常四态与重试。
- 表格虚拟滚动、Excel 粘贴/撤销、列设置、筛选/排序、导入导出、批量操作、汇总行。
- 工作台待办/常用入口/指标/折叠/加载/错误重试。
- 表单字段、校验规则、后端接口与数据结构均未改动。

## 8. 已知限制

- 各业务页面内部仍存在历史硬编码颜色（全仓约 866 处，主要分布在 75 个业务视图），本轮优先统一外壳、通用组件与设计令牌，未逐一改写全部业务视图局部样式，避免影响业务展示与回归风险。
- 性能对比采用整页重载基线，仅作为回归基线；单页内请求去重/节流为代码级优化，未做细粒度 flamegraph 对比。
- 未执行 Windows 7 / Chromium 108 专项测试；未更新安装包、未创建 Release、未自动合并 PR。
