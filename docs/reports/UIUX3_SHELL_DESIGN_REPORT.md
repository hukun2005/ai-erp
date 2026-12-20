# AI-ERP UI/UX 3.0 外壳与设计规范交付报告（uiux3-shell）

- 分支：`feat/ui-ux-3-visual-polish`（基于 `main` 5aaae3a，不含 PR #99）
- 工作树：`ai-erp-phase2`，全部改动留在工作树，未 commit / push / 切分支 / 更新安装包 / 发布。
- 负责范围：统一设计令牌 + 全局顶部工具栏 + PageHeader / 按钮层级 + 响应式 / 明暗主题基础 + 对应 E2E 与截图。
- 未编辑：`views/BusinessCenterTabs`、`ProductionCenter`、`Dashboard`、`CenterWorkbench`、`EnterpriseSpreadsheetGrid`、`SpreadsheetFileIo`、`AccessControl`、routes / nav / backend。

## 1. 交付摘要

| 项目 | 结果 |
|---|---|
| 设计令牌（`tokens.css`） | 在保留全部旧令牌的前提下补齐 UI/UX 3.0 语义间距 / 表面 / 状态 / 按钮 / 布局令牌；密度联动 |
| 全局样式（`main.css`） | 页面骨架、`.erp-card` / `.erp-panel` / `.erp-stack` / `.erp-cluster` / `.erp-form-grid`、按钮层级类、PageHeader 插槽层级、Element Plus 明暗映射 |
| PageHeader | 新增可选 props / slots / emits，向后兼容旧 `#actions`，页面头部最多一个实心主操作 |
| 顶栏（`MainLayout.vue`） | 左（折叠 + 面包屑 + 模块）/ 中（全局搜索 + 智能文档导入 + 快捷新建）/ 右（消息 + AI 助手 + 快捷主题 + 显示设置 + 用户菜单）三区栅格；响应式收纳入「更多工具」菜单 |
| 智能文档导入 | 复用现有 `/document-import` 路由（redirect 到 `/ai-hub?tab=document-import`）与 `document:view` 权限 + `ai-hub` 菜单授权；**未引用未合并的 PR #99 组件** |
| 侧栏（`SideNav.vue`） | 仅视觉样式：统一 `--erp-nav-*` 令牌、焦点环、激活指示条；权限 / 筛选 / 收藏 / 展开逻辑不变 |
| KeepAlive | 业务中心外层缓存 key 不随内部 `?tab=` 变化；普通页面 / 详情业务 query 语义保持不变 |
| 新 E2E（`uiux3-shell.spec.js`） | 真实后端 + 真实 Vite 前端，6 个用例全部 PASS（36.5s，admin） |
| 生产构建 | `npm run build` PASS |
| 截图证据 | `docs/qa/UIUX_3_0/checks/uiux3-shell-*.png` 共 18 张（3 个顶栏宽度、明暗主题、显示设置、PageHeader、对比度、手机端、文档导入） |

## 2. 设计令牌（`frontend/src/styles/tokens.css`）

### 2.1 语义间距与组件内边距（随密度联动，区间由 E2E 验证）

| 语义令牌 | compact（默认） | standard | loose | 3.0 规范区间 |
|---|---|---|---|---|
| `--erp-page-padding-block` / `--erp-page-padding-inline` / `--erp-page-padding` | `clamp(20px, 1.6vw, 28px)` | 同左 | 同左 | 20–28 |
| `--erp-section-gap` | 20px | 24px | 24px | 20–24 |
| `--erp-section-gap-sm` | 20px | 20px | 20px | 20–24 |
| `--erp-card-padding` | 16px | 20px | 20px | 16–20 |
| `--erp-card-padding-sm` | 16px | 16px | 16px | 16–20 |
| `--erp-panel-padding` | 16px | 20px | 20px | 16–20 |
| `--erp-form-gap` / `--erp-form-row-gap` | 12px | 14px | 16px | 12–16 |
| `--erp-form-item-gap` | 12px | 12px | 12px | 12–16 |
| `--erp-button-gap` | 8px | 8px | 8px | 8px |
| `--erp-cell-padding-y`（`--erp-table-cell-py`） | 10px | 11px | 12px | 10–14 |
| `--erp-cell-padding-x`（`--erp-table-cell-px`） | 10px | 12px | 14px | 10–14 |
| `--erp-toolbar-gap` / `--erp-toolbar-padding` | 8px / `12px 16px` | 同左 | 同左 | — |
| `--erp-modal-padding` / `--erp-drawer-padding` | 24px | 24px | 24px | — |

原有 `--erp-space-1…10` 保留，并新增 `--erp-space-7: 28px`；旧 `--erp-table-cell-py/px` 改为引用语义 cell 令牌，密度块统一设置。

### 2.2 表面、边框、圆角、阴影语义

- 表面：`--erp-surface-page/card/panel/modal/drawer/popover/topbar/sidebar/table-header/input`，以及交互态 `--erp-surface-hover/active/selected/disabled`。
- 边框：`--erp-border-card/panel/modal/drawer/popover/topbar/table/input/focus/disabled`。
- 圆角：在旧 `xs·sm·md·lg·xl·pill` 基础上新增 `--erp-radius-card/panel/control/modal/drawer/popover/table-action`。
- 阴影：保留 `xs·sm·md·lg`，新增 `--erp-shadow-card/panel/popover/modal/drawer` 语义映射。
- 交互：`--erp-focus-ring`、`--erp-focus-outline`、`--erp-focus-outline-offset`、`--erp-state-hover-bg/active-bg/disabled-bg/disabled-text/disabled-border/disabled-opacity`、`--erp-transition-fast/normal/slow`。
- 按钮：`--erp-btn-height`（跟随 `--el-component-size`）、`--erp-btn-height-sm/lg/table(26px)`、`--erp-btn-padding-x`、`--erp-btn-radius`、`--erp-btn-font-size/weight`。
- 字号语义：`--erp-font-size-page-title/section-title/card-title/body/caption`。
- 表面/状态色彩前景：`--erp-on-primary`（浅色白、深色深蓝文字）、`--erp-on-danger`（浅色白、深色深红文字）、`--erp-primary-ring`、`--erp-*-hover`。
- 布局：`--erp-sidebar-width`（216px，与 MainLayout 实际值对齐）、`--erp-sidebar-width-collapsed`（64px）、`--erp-topbar-height`（56px）、`--erp-tabs-height`（38px）、`--erp-layout-max-width`（1680px）、`--erp-topbar-padding-inline`、`--erp-topbar-gap`、`--erp-topbar-control-size`（34px）、`--erp-layout-*` 别名。
- 导航：新增 `--erp-nav-divider`、`--erp-nav-brand-from/to`；深色侧栏辅助文字 `--erp-nav-text-muted` 由 `#6b7a90` 提升到 `#7d8ca3`（对 `#080e1a` 5.65:1）。

### 2.3 密度令牌

- compact：cell 10/10、section 20、card 16、form 12、table 行高 40、`--el-component-size` 30/26/36。
- standard：cell 11/12、section 24、card 20、form 14、table 行高 44、`--el-component-size` 32/28/38。
- loose：cell 12/14、section 24、card 20、form 16、table 行高 52、`--el-component-size` 36/30/42。

### 2.4 浅 / 深主题对比度（WCAG 相对亮度计算）

| 组合 | 浅色 | 深色 |
|---|---|---|
| 主文字 / 画布 | 17.85 | 14.10 |
| 次文字 / 画布 | 7.58 | 9.65 |
| 辅助文字 / 页面底 | 5.35（`#64748b` 原仅 4.44，已加深到 `#5b6779`） | 7.30 |
| 占位符 / 输入底 | 5.74 | 6.52 |
| 主色文字 / 画布 | 5.17 | 6.84 |
| 主按钮文字 / 主色 | 5.17（白字） | 7.36（`#0b1220` 深字，原白字仅 2.5:1） |
| 主色文字 / primary-soft（合成后） | 4.75 | 5.65 |
| 危险色文字 / 画布 | 6.47 | 6.28 |
| 主按钮（危险）文字 / 危险色 | 6.47（白字） | 6.73（`#240b0b` 深字） |
| 成功 / 警告 / 信息 文字 / 画布 | 5.02 / 5.02 / 5.36 | 9.98 / 10.41 / 9.62 |
| 侧栏文字 / 侧栏底 | 9.63 | 9.39 |
| 侧栏辅助文字 / 侧栏底 | 4.91 | 5.65 |
| 深色浮层：主文字 / 弹层底 `#172238` | — | 12.88 |
| 深色浮层：次文字 / 弹层底 | — | 8.81 |

E2E 在真实页面上以「计算样式 + 逐层合成背景」复核了页面标题、描述、面包屑、顶栏搜索 / 文档导入 / 快捷新建 / AI 助手、PageHeader 主操作、当前页签、表格表头 / 正文的对比度（≥ 4.5；标题 ≥ 3），并验证深色下拉菜单背景亮度 < 0.12、菜单文字对比度 ≥ 4.5。

### 2.5 Element Plus 映射

- `:root` 统一映射字体、字号、主色、状态色、文本、背景、填充、边框、圆角、阴影。
- 深色 `html[data-theme='dark']` 逐项覆盖 `--el-color-*-light-3/5/7/8/9` 及 `dark-2`，避免 tag / plain 按钮 / hover 仍是浅色派生色。
- 深色浮层：`--el-bg-color-overlay`、`--el-bg-color`、`--el-fill-color*`、`--el-text-color-*`、`--el-border-color*` 全部走深色令牌；`--el-bg-color-overlay: #172238`（比画布 `#111a2c` 高一级）。
- 组件级映射（`main.css`）：`.el-card`、`.el-dialog`（`--el-dialog-bg-color`）、`.el-drawer`（`--el-drawer-bg-color`）、`.el-message-box`、`.el-popper.is-light/.is-pure`（popover 背景/箭头）、`.el-dropdown-menu` 及菜单项、`.el-table` 的 border / bg / header / row-hover / selected / text 变量、表头背景、cell padding（水平 `--erp-table-cell-px`、上下 `--erp-table-cell-py`）、`.el-form-item` 间距、`.el-button--primary/danger` 文字与 hover/active 背景。
- **未修改** Element Plus 源码；仅在全局样式层覆盖其 CSS 变量。

## 3. 顶部工具栏（`frontend/src/layouts/MainLayout.vue`）

### 3.1 三区结构（`grid-template-columns: minmax(0,1fr) auto minmax(0,1fr)`）

- **左** `[data-testid=topbar-left]`：折叠 / 展开侧栏按钮（桌面 `收起侧栏` / `展开侧栏`；窄屏 `打开导航` / `关闭导航`）+ 模块名 + 面包屑当前页（超长省略，不挤占标题）。原有 `aria-label="当前位置"` 保留。
- **中** `[data-testid=topbar-center]`，`role=group aria-label=高频操作`：
  - 全局搜索 `data-testid=topbar-search`，`aria-label="全局搜索（Ctrl+K）"`，点击派发原有 `erp-command-palette` 事件；
  - 智能文档导入 `data-testid=global-doc-import-entry`，`aria-label="智能文档导入"`，`router-link to="/document-import"`；仅 `document:view` 且 `ai-hub` 在菜单中（或菜单未下发）时渲染；
  - 快捷新建 `data-testid=topbar-quick-create`，`aria-label="快捷新建"`，沿用 `availableQuickActions` 与原有 `el-dropdown` 菜单。
- **右** `[data-testid=topbar-right]`：消息中心（原 badge + 未读计数 aria-label）、AI 助手（`ai:assist`）、快捷主题按钮（`aria-label="切换到浅色模式"`/`"切换到深色模式"` 随主题变化）、显示设置（`aria-label="显示设置"`，菜单含主题「浅色模式 / 深色模式」+ 表格密度「紧凑 / 标准 / 宽松」，当前项有勾选与高亮）、用户菜单（`aria-label="用户菜单"`，角色 · 数据范围 + 退出登录）。
- 全部既有 `aria-label` 保留；新增 `data-testid` 见 spec 与上列清单。

### 3.2 响应式行为

| 视口 | 行为 |
|---|---|
| > 1320px（1440 / 1366 等） | 顶栏全部文字标签：搜索「搜索 Ctrl K」、导入「智能文档导入」、新建「新建」、AI 助手、用户名。 |
| ≤ 1320px（1280 等窄桌面 / 平板） | 搜索缩短为 34px 图标按钮（`aria-label` 保留，隐藏文字与 kbd）；AI 助手收成图标；用户 chip 只留头像；智能文档导入**仍显示文字**；快捷新建保留文字。 |
| 769–1199px（侧栏变抽屉） | 同 ≤1320 规则；侧栏通过「打开导航」抽屉展示（原有逻辑）。 |
| ≤ 768px（手机，如 390×844） | 隐藏面包屑模块名保留当前页标题；快捷新建 / 消息 / AI 助手 / 快捷主题收入「更多工具」菜单（`data-testid=topbar-tools`，`aria-label="更多工具"`）；搜索与智能文档导入保留 34px 图标入口（`aria-label` 仍在）；显示设置与用户头像保留；内容区底部为既有 `MobileTabBar` 留安全距离。菜单项仍按权限过滤。 |

验证结果：在 1440×900、1366×768、1280×800 三档下，顶栏 9 个入口全部可见、位于顶栏矩形内、三区不重叠、整体 `documentElement.scrollWidth - innerWidth ≤ 1`。1280 下搜索宽度 ≤ 42px 且 `.search-text` / `kbd` 不可见，`aria-label` 仍可定位。

### 3.3 智能文档导入（未合并 PR #99 的替代实现）

- 未引用 `GlobalDocumentImportButton` / `GlobalDocumentImportDrawer`（当前分支不存在）。
- 使用现有 `/document-import` 路由（`router/routes.js` 中 redirect 到 `name: 'ai-hub', query.tab: 'document-import'`）、现有 `document:view` 权限与路由守卫的 `ai-hub` 菜单授权规则：`userStore.hasPerm('document:view') && (!allowed.length || allowed.includes('ai-hub'))`。
- 点击后在 AI 智能中心内激活「智能文档导入」tab（现有 `DocumentImport.vue`，无新建 OCR 或伪造功能）；1280 的 E2E 验证最终 URL `/ai-hub?tab=document-import`、active tab 与页面标题、以及**已在 AI 中心「AI 助手」标签时再次点击顶栏入口也能切到导入 tab**。

## 4. PageHeader 3.0（`frontend/src/components/PageHeader.vue`）

### 4.1 向后兼容
- 旧 props `title` / `description` / `freshness` 与旧 `#actions` 插槽保留，渲染位置与语义不变；根元素由 `div` 改为语义 `<header>`（保留 `.page-header.erp-page-header` 类，样式与测试选择器不受影响）。
- 旧 CSS 类 `.erp-page-heading` / `.page-title` / `.page-subtitle` / `.freshness` / `.header-actions` 保留。

### 4.2 新增可选 props / slots / emits

| 类型 | 名称 | 说明 |
|---|---|---|
| prop | `freshnessLabel` | 默认 `更新时间`；展示为「{freshnessLabel}：{freshness}」，带 Clock 图标 |
| prop | `badge` / `badgeTone` | 标题右侧胶囊徽标；tone: neutral / primary / success / warning / danger / info（走状态令牌） |
| prop | `compact` | 紧凑头部（最小高度 0、标题下间距 `--erp-section-gap-sm`） |
| prop | `moreActions` | 低频操作数组 `[{ label, command, icon?, disabled?, divided? }]`，自动渲染「更多」按钮（`aria-label="更多操作"`）+ 下拉菜单 |
| slot | `meta` | 标题右侧自定义状态 / 标签 |
| slot | `description` | 富描述覆盖纯文本 |
| slot | `secondary` | 次要操作（全局样式自动套中性描边按钮皮肤） |
| slot | `primary` | 页面唯一实心主操作（全局样式自动套主色实心皮肤） |
| slot | `more` | 自定义更多菜单（与 `moreActions` 二选一，`more` 优先） |
| emit | `more-command` | 点击 `moreActions` 项时回传该项对象 |

渲染顺序：`#actions` → `#secondary` → `#more` → `#primary`（primary 最右）。`#actions` 为空且无其他操作插槽时不渲染空 `.header-actions`。

### 4.3 按钮层级与全局样式

- 新按钮类：`.erp-btn`（基础：`height: var(--erp-btn-height)`，随密度 30/32/36px；`border-radius: 8px`；`gap: 6px`；focus-visible 环；disabled 透明度与 not-allowed）+ `.erp-btn-primary` / `.erp-btn-secondary` / `.erp-btn-ghost` / `.erp-btn-danger`；尺寸 `.erp-btn-sm` / `.erp-btn-lg`。
- 表格行内：`.erp-btn-table-action`（26px 高、6px 圆角、12px 字号、透明底、hover primary-soft；可叠加 `.erp-btn-danger` / `.erp-btn-primary` 得到对应行内语气）；容器 `.erp-table-actions`（gap 4px，去掉 El 相邻按钮的 12px margin-left）。
- 语义间距工具：`.erp-stack` / `.erp-stack-sm` / `.erp-cluster` / `.erp-form-grid` / `.erp-section-title` / `.erp-panel`；`.erp-card` 增加 `padding: var(--erp-card-padding)` 与语义表面 / 边框 / 圆角 / 阴影。
- PageHeader 插槽层级（`main.css`）：
  - `.header-actions-primary .el-button` → 实心主色（深色为亮蓝底 + 深色文字）。
  - `.header-actions-secondary .el-button` → 画布底 + 强边框 + hover 主色描边。
  - 存量 `#actions` 中直接子级的 `type="primary" plain` 按钮 → 降级为「主色描边」次级层级（不改变原 DOM / 点击行为），使页头最多一个实心强调。
  - `.header-actions .el-button + .el-button { margin-left: 0 }`，间距统一 8px。
- E2E 在 sales / purchase / warehouse 中心验证：`.erp-page-header .page-title` 为 `销售中心 / 采购中心 / 仓储中心`（20px），描述非空，header 下间距 20px（compact），操作区 gap 8px；页头实心强调按钮 ≤ 1；`#primary` 分别为「新建销售订单 / 新建采购订单 / 登记入库」，实心主色 `rgb(37,99,235)`（深色 `rgb(96,165,250)` + 深色文字）；模拟存量 `primary plain` 按钮背景被降为画布色、边框为 `rgb(191,219,254)`。
- BusinessCenterTabs 已由 uiux3-centers 采用本 API（`#primary` / `#secondary`）；旧页面（如 Dashboard 仍用 `#actions` 的 primary plain）自动走降级层级，无需改页面代码。

## 5. 侧栏视觉（`frontend/src/components/SideNav.vue`）

- 仅改 `<style scoped>`：硬编码颜色替换为 `--erp-nav-*` 令牌；筛选框高度 34 / 圆角 8 / focus-within 焦点环；分组标题、计数、缩进竖线、hover、激活态统一令牌；展开态当前项新增 3px 左侧指示条（收起态保留原指示条）；导航项、分组按钮、星标按钮 `:focus-visible` 环。
- 权限过滤、筛选、收藏、最近访问、展开状态逻辑未改（script / template 原样）。

## 6. KeepAlive 稳定缓存 key（`MainLayout.vue`）

- 背景：原 `<component :key="tabsStore.cacheKey(route)">` 含 `route.fullPath`，中心内部 `router.replace({ query: { tab } })` 会改变 key 并销毁 `BusinessCenterTabs`。
- 新 `contentCacheKey`（computed）：
  - 普通页面 / 详情页：仍返回 `tabsStore.cacheKey(route)`（path + 全部 query + 版本），业务 query（筛选、new=1、详情 id 等）缓存语义不变。
  - 业务中心路由（`route.name` ∈ `sales-center, purchase-center, partner-center, inventory-center, warehouse-center, bom-center, production-center, finance-center, ai-hub, system-center`）：返回 `route.path + 除 tab 外的 query/hash` 的 fullPath + `#` + 聚合版本。聚合版本取 `tabsStore.versions` 中该 path 及其 `?…` / `#…` 键的最大值，保证关闭 / 刷新 / 关闭其他页签后重新打开一定拿到新实例，不复用旧缓存 key。
- 未改 `stores/tabs.js`（除非必要；实际无需改）。
- E2E 在 sales-center 切「销售报价 ↔ 销售订单」、purchase-center 切「采购申请」后验证：`.business-center` DOM 标记仍在（外壳实例未重建）、一级 `.page-tab` 数量不增加（sales 为 2：经营看板 + 销售中心）；采购中心同样保留实例。

## 7. 修改 / 新增文件

### 修改
- `frontend/src/styles/tokens.css`：3.0 语义令牌、深色覆盖、Element Plus 映射、密度块（替换原文件，保留全部旧令牌）。
- `frontend/src/styles/main.css`：全局按钮层级 / 页面骨架 / 语义间距 / PageHeader 插槽层级 / Element Plus 统一（含深色浮层与表格）。
- `frontend/src/layouts/MainLayout.vue`：三区顶栏、响应式收纳、显示设置、文档导入入口、稳定 KeepAlive key、样式令牌化（script 业务逻辑除新增入口 / key / 工具菜单外保持原样，权限逻辑不变）。
- `frontend/src/components/PageHeader.vue`：新增可选 props / slots / emits，向后兼容。
- `frontend/src/components/SideNav.vue`：仅视觉样式。

### 新增
- `frontend/e2e/uiux3-shell.spec.js`：6 个真实后端 E2E 用例。
- `docs/reports/UIUX3_SHELL_DESIGN_REPORT.md`：本报告。
- `docs/qa/UIUX_3_0/checks/uiux3-shell-*.png`：18 张实机截图（见下）。

## 8. 测试与验证

### 8.1 生产构建
```
cd frontend && npm run build
```
结果：PASS（Vite 5.4.21，约 2490 模块，产物写入 `dist/`；仅仓库 `tsconfig.base.json` target es2024 的既有 warning）。

环境备注：共享工作树并发构建时，esbuild 默认 `%TEMP%` 的临时文件曾出现 `remove … Access is denied`；将 `TEMP` / `TMP` 指向工作区内的 `frontend/.tmp-uiux3-shell` 后构建稳定通过（非代码问题）。

### 8.2 新 E2E（默认真实后端，无 mock）
```
cd frontend
npx playwright test e2e/uiux3-shell.spec.js --reporter=line \
  --output=.tmp-uiux3-shell/test-results-shell
```
- 后端：真实 `uvicorn app.main:app --host 127.0.0.1 --port 8000`（`SCHEDULER_ENABLED=0 AI_ERP_SEED_DEMO=1`，admin/admin123）。
- 前端：Vite 5.4 构建产物快照预览服务 `127.0.0.1:5173`（`/api`、`/uploads` 代理到真实后端）。Playwright 配置 `reuseExistingServer: true` 会复用已存在的前端/后端服务；在不预启动服务时直接运行同一 spec 也会由默认配置拉起真实后端 + Vite dev server。
- **结果：6 passed (36.5s)**（最终一次运行使用含 uiux3-centers 最新 `syncTabFromRoute` 修复的共享树构建快照）。

用例清单：
1. `顶栏三区在 1440/1366/1280 下可见不溢出，智能文档导入可直达`：三档宽度下顶栏 9 个入口可见、在顶栏边界内、三区不重叠、页面无横向滚动；保留全部 aria-label；1280 搜索缩短为图标且 aria-label 保留；文档导入文字三档均可见；点击直达 `/ai-hub?tab=document-import`；快捷新建菜单仍含既有动作；已在「AI 助手」tab 时点击文档导入仍可切到导入 tab。
2. `显示设置可切换主题与密度，深色浮层与 Element Plus 映射可读`：显示设置菜单含主题 2 项 / 密度 3 项；切深色后 `data-theme=dark`、localStorage、快捷主题 aria-label 同步；深色下拉菜单背景亮度 < 0.12、菜单文字对比度 ≥ 4.5；compact→standard→loose 时 `--el-component-size` 30→32→36 / cell padding 变化；深色 `--el-bg-color`、`--el-fill-color-light`、`--el-table-bg-color`、表格边框、弹窗 / 抽屉背景均非浅色默认值；退出登录菜单可见。
3. `PageHeader 结构与按钮层级：销售/采购/仓储中心`：各中心页头 title / description / quick search / primary 插槽 1 个实心主按钮；header 下间距 20–24、操作 gap 8、标题 20px、实心强调 ≤ 1、无横向溢出；模拟存量 primary plain 被降级；深色下主按钮 `rgb(96,165,250)` + 文字 `rgb(11,18,32)`。
4. `浅/深主题关键文字对比度基本检查与设计系统按钮类`：dashboard 与 sales-center 在浅 / 深主题下对标题、描述、面包屑、搜索、文档导入、快捷新建、AI 助手、PageHeader 主操作、当前页签、表头、表格正文做对比度断言（≥ 4.5，标题 ≥ 3）；`.erp-btn-primary/secondary/ghost/danger/table-action` 高度 / 圆角 / 颜色契约与主色 / 危险按钮文字对比度。
5. `手机端 390x844：入口收进更多工具菜单，搜索与智能文档导入仍可达`：移动端顶栏只保留导航 / 标题 / 搜索图标 / 文档导入图标 / 更多工具 / 显示设置 / 用户头像；其余 `display:none` 且菜单中仍存在；无横向溢出、标题宽度 > 40px；点击「消息中心」菜单项跳转 /inbox；回看板后点击文档导入图标直达 `/ai-hub?tab=document-import`。
6. `业务中心内部 tab 切换保留外壳实例（KeepAlive key 不随 tab 变化）`：sales 中心内部 tab 来回切换后 `.business-center` 实例标记保留、一级页签数不变；purchase 中心切「采购申请」后实例标记保留。

> 共享工作树并发注意：多个 agent 同时对 `frontend/dist` 构建、同时跑 Playwright 会互相覆盖 `dist` 懒加载 chunk 与 `frontend/test-results`，导致懒加载 404 / trace 文件 ENOENT。本次最终验证采用「构建后复制私有 dist 快照 + `--output` 隔离 test-results」；建议并行 agent 均使用隔离输出目录，或在合并后单次运行。

### 8.3 截图证据（`docs/qa/UIUX_3_0/checks/`）
- 顶栏：`uiux3-shell-topbar-1440x900-light.png`、`-1366x768-light.png`、`-1280x800-light.png`、`-1440x900-dark.png`
- 显示设置：`uiux3-shell-display-settings-light.png`、`-dark.png`、`uiux3-shell-topbar-1440x900-dark.png`
- PageHeader：`uiux3-shell-pageheader-sales-light.png`、`-purchase-light.png`、`-warehouse-light.png`、`-sales-dark.png`
- 对比度：`uiux3-shell-contrast-light-dashboard.png`、`-light-sales-center.png`、`-dark-dashboard.png`、`-dark-sales-center.png`
- 文档导入：`uiux3-shell-doc-import-from-topbar-1280.png`
- 手机端：`uiux3-shell-mobile-390x844-light.png`、`uiux3-shell-mobile-tools-menu.png`、`uiux3-shell-mobile-doc-import.png`

## 9. 风险、依赖与后续建议

1. **已发现并已修复（uiux3-centers 文件）**：`BusinessCenterTabs.vue` 在 12:08 左右的 intermediate 版本中，`activeName` 从不采纳 `route.query.tab`，导致在同一 AI 中心实例内点顶栏「智能文档导入」被 `router.replace` 回 `?tab=assistant`。已反馈 uiux3-centers；其 `syncTabFromRoute()` 修复后，本报告最终构建快照（12:12:57）上 E2E 用例 1 的「AI 助手 → 顶栏文档导入」步骤已通过。
2. **CommandPalette 深色可读性（不在本任务允许编辑的文件内）**：`frontend/src/components/CommandPalette.vue` 仍有多处硬编码浅色（`background:#fff`、`#fafbfc`、`#eef2ff`、`#9ca3af`、`#c0c4cc` 等），深色模式下打开全局搜索面板可能白底浅字/对比不足。建议后续由该文件负责方改为 `var(--erp-surface-popover)`、`var(--erp-bg-subtle)`、`var(--erp-primary-soft)`、`var(--erp-text-*)`、`var(--erp-border-*)` 等令牌；本次未越权修改。
3. **未使用 PageHeader 的存量页面**：页头统一依赖各页面采用 `PageHeader`（或全局 `.erp-page-header` 结构）；未采用页面仍走各自 scoped 样式，只能受益于按钮类 / 令牌 / Element Plus 映射，不会自动获得 PageHeader 结构。当前只有 Dashboard / DecisionCenter / 各业务中心（BusinessCenterTabs）使用；其余页面按各自 agent 范围推进。
4. **scoped 样式优先级**：全局 `.erp-card` / `.el-*` 规则为低优先级覆盖，部分页面 scoped `:deep()` 会继续生效；如发现局部间距与 3.0 不一致，优先迁移到语义令牌而不是加 `!important`。
5. **`.erp-card` 默认 padding 的连带影响**：ChartContainer 等自带内边距的现有组件在 `.erp-card` 下会多一层 `--erp-card-padding`（16–20px），Dashboard 等截图复核布局正常；若后续视觉要求更贴近原卡片，可将 `.erp-card` padding 改为 opt-in 类，仅保留 `--erp-card-padding` 令牌。
6. **权限负向用例缺少自然账号**：seed 中除 admin（`*` 通配）外，quality / quality_manager 等角色也含 `document:view`；本次未创建额外账号，因此无「无 document:view 时入口隐藏」的真实账号 E2E；实现上入口严格按 `userStore.hasPerm('document:view')` + 菜单授权渲染，与路由守卫同一口径。后续可补一个受限角色的负向用例。
7. **旧 `primary plain` 降级依赖 DOM 结构**：仅作用于 `.erp-page-header .header-actions > .el-button--primary.is-plain` 的直接子按钮；若页面在 `#actions` 内再包一层容器，则不会降级（可改用新 `#secondary` / `#primary` 插槽）。
8. **未新增 `frontend/src/components/ui/**` 组件**：本次按钮层级通过全局 CSS 类（`.erp-btn-*`）与现有 Element Plus 组件实现，没有新增运行时依赖 / 大型库；未新增 OCR / 文档导入功能。
9. **工作树状态**：所有改动（含新增 spec / 截图 / 报告）保留在工作树未提交；`frontend/dist` 为构建产物，验证后可能被其他 agent 重新构建覆盖，不是本任务交付源码的一部分。验证用临时目录 `frontend/.tmp-uiux3-shell/`（含私有构建快照与日志）已在收尾时清理；预览服务（5173）已在收尾时停止；为不打断并行 agent 正在进行的回归测试，真实后端（8000，`uvicorn app.main:app`）保留运行，最终由 lead 统一收尾清理。
