# P0 全系统权限感知标签、账号隔离与入口过滤交付报告

- 分支：`feat/permission-aware-tabs-creation-center`（基线 `main` @ `1aa64a6`）
- 工作树：`ai-erp-phase2`，全部改动未提交（无 commit / push / 切分支 / 安装包 / Release 改动）
- 范围：顶部页签、账号隔离、菜单快照状态机、业务中心内部标签、导航/最近访问/收藏/命令面板/首页快捷入口/移动端入口；并按约定挂载 `BusinessCreationCenter`
- 协作：`p0-creation-center` 负责的 `components/creation/BusinessCreationCenter.vue` 由对方创建；本任务只在 `MainLayout.vue` 引入并挂载，不编辑该组件或 `creationCenter.js`

## 1. 结论摘要

1. 页签存储从全局 `sessionStorage['erp.tabs']` 改为按后端稳定 `user.id` 隔离的 `erp.tabs.{user_id}`；没有 `user_id` 时不读不写任何页签存储（也不读旧全局/旧账号 key）。登录、切换账号、登出时清内存并恢复当前账号；恢复后立即按最新 `/auth/menus` 最终有效权限过滤。
2. 顶部页签、侧栏、最近访问、收藏、命令面板、首页快捷入口、移动端入口统一使用 `utils/centerPermissions.js`：**最终有效权限 + 后端 `/auth/menus` 成功快照中的菜单（或显式 `meta.legacy` 直达兼容）**，并在菜单快照不可用时 fail-closed。
3. 后端成功返回空菜单、菜单加载失败、菜单未加载、菜单正常四种状态在 UI/数据层区分；空菜单绝不回退本地全量路由；失败时不使用旧账号菜单；空菜单/无可用页面时外壳显示明确空状态提示，不渲染 `router-view`（不展示经营数据）。
4. 所有业务中心容器内部标签（10 个 `BusinessCenterTabs` 容器 + `ProductionCenter`）统一走 helper；`ProductionCenter` 16 个标签补齐独立 `perm`/`permsAny`，当前标签被撤销会自动切到首个可用标签、空分组隐藏、无可用标签时显示明确提示；撤销权限的顶部页签立即清理并 bump KeepAlive 版本。
5. 修复了联调中发现的 `403 → 刷新 → 403` 反馈环（CenterWorkbench 监听 403 事件自刷新）与并发 `refreshMenu` 活锁（任一更新的请求开始就让旧响应作废，导致风暴下任何响应都无法落地）。
6. 与 CreationCenter 的接线：顶栏旧「新建」下拉已替换为单个 `<BusinessCreationCenter />`（自包含触发按钮 + 对话框，内部按最终权限过滤）；旧的 `QUICK_ACTIONS` / `availableQuickActions` 保留在 `utils/nav.js` 供旧入口（命令面板、首页常用操作）兼容，并新增目标路由访问判定参数。

## 2. 根因（审计现状）

| # | 现状问题 | 位置（改造前） | 后果 |
|---|---|---|---|
| 1 | `TABS_KEY='erp.tabs'` 全局单 key，`readTabs()` 无条件注入固定 HOME（dashboard），恢复时不做权限过滤 | `stores/tabs.js` | 同浏览器切换账号后看到上一账号的页签/筛选 query；无 `dashboard:view` 也被注入经营看板 |
| 2 | `tabs = computed(() => tabsStore.tabs)` 直接展示 | `MainLayout.vue` | 顶部标签可保留已撤销权限页面或他人页面 |
| 3 | `routes` 在 `!allowed.length` 时 `return base`（本地全量可见路由）；`groups` 在 `menu.length===0` 时 `buildNavGroups(routes)`；命令面板同样 fallback | `MainLayout.vue`、`CommandPalette.vue` | 后端成功空菜单被当成“无缓存”，回退展示本地全量菜单（越权入口） |
| 4 | 路由守卫直接读 localStorage `erp_menu`；`syncMenuSnapshot` 失败保留旧缓存；`writeMenuSnapshot` 无账号校验/无请求序号 | `router/index.js`、`stores/user.js` | 网络异常/账号切换时旧账号菜单/旧权限仍可用于渲染与守卫 |
| 5 | 守卫在空菜单时把人踢回登录页，没有外壳级“无可用页面/加载失败/空菜单”明确状态 | `router/index.js`、`MainLayout.vue` | 无法区分空菜单与网络失败；登录态用户收到短时 toast 后停在登录页 |
| 6 | `ProductionCenter` 16 个内部标签全部没有 `perm`/`permsAny`，固定 `tab='overview'`；空分组/当前标签被撤销无处理 | `views/ProductionCenter.vue` | 能进生产中心就能看到全部生产标签；无 `production:schedule` 仍看到 AI 排程等 |
| 7 | 内部标签过滤逻辑分散（BusinessCenterTabs 各写一遍、CenterWorkbench 另写一份、actions 再一份），且 CenterWorkbench 监听的是从未被派发的 `erp:permissions-changed` | `BusinessCenterTabs.vue`、`CenterWorkbench.vue` | 口径不一致；权限变化后工作台条目不更新 |
| 8 | 顶栏 AI 助手、文档导入、`MobileTabBar` ITEMS、Dashboard `quickActions`/`todos`/卡片链接、`MyWorkbench` KPI 入口只看 `hasPerm`，不看最终菜单；`CommandPalette`/`CenterQuickSearch` 不按账号/权限清理在途搜索结果 | 多个入口 | 自定义角色/权限被菜单收窄后仍出现可点击但会 403/跳转的入口；跨账号切换瞬间旧远程结果残留 |
| 9 | `router/helper.js` 的 `defaultPath()` 仅按本地权限列表选第一个，不看后端菜单 | `router/helper.js` | 登录落点可能不在最终菜单内（再被守卫二次跳转） |
| 10 | `SideNav` 收藏项用 `buildRouteProxies()` 把带前导 `/` 的 path 再交给 `toNavItem()`，生成 `//dashboard`，与 `activePath` 比较失败 | `SideNav.vue` | 当前页收藏未按预期去重，收藏链接可能是协议相对 URL |
| 11 | 联调发现的并发缺陷：`CenterWorkbench` 监听 `erp-perm-changed`；`api/http.js` 每个 403 都派发该事件 → 工作台刷新 → 403 → 再刷新；同时 `refreshMenu` 用“最新请求开始就作废旧响应”的序号语义 | `CenterWorkbench.vue`、`stores/user.js` | `inventory:view` 撤销时 2.5 秒内 457 次 `/auth/menus` 请求，任何响应都因被更新请求作废而无法应用，页面无法跳转（活锁） |
| 12 | Dashboard 的 `/api/ai/insights` 不判断 `ai:insight` 就请求 | `Dashboard.vue` | 无 `ai:insight` 角色（如仓库）进入看板时出现 403 与未捕获 AxiosError |

## 3. 实现

### 3.1 统一权限 helper：`frontend/src/utils/centerPermissions.js`（新增）

不读 localStorage、不创建 Pinia store，所有判定基于传入的 `userStore`，供守卫、外壳、组件和单测共用。

- 路由级：
  - `resolveEffectiveRoute(location)`：沿 `redirect` 函数链解析到最终落点（`/sales-orders?new=1` → `sales-center` 等）。
  - `isMenuUsable(userStore)`：当前账号是否有成功菜单快照（真实 store 用 `menuUsable` getter；纯对象要求 `menu` 数组）。
  - `canAccessRoute(userStore, route)`：`isMenuUsable` + `routePermissionAllowed(meta.perm/meta.permAny)` + 菜单白名单（或 `meta.legacy`）；**成功空菜单时连 legacy 也不放行**（`allowed.size===0` 直接 false）。
  - `canAccessRouteName` / `canAccessLocation` / `accessibleRoutesFor` / `firstAccessibleRoute`（优先后端菜单顺序）/ `firstAccessiblePath`。
  - `canAccessTopTab` / `filterTopTabsByPermissions`：顶部页签过滤。
- 内部条目级（fail-closed）：
  - `hasExplicitPermission(item)`；`canAccessCenterTab(item, userStore)` 要求条目显式声明 `perm` 或非空 `permsAny`（同时声明时两者都要满足），未声明视为无权。
  - `filterTabsByPermissions(tabs, userStore)` 用于所有中心内部标签；`filterCenterItemsByPermissions(items, userStore)` 用于页头动作、工作台条目。
- 数据范围说明：路由/标签层只做“页面可访问性”判定；记录级数据范围由后端 `effective_data_scope` / `effective_resource_scope` / `scope_owner` 每个请求强制执行（本次未改其后端语义）。账号隔离的页签存储 + KeepAlive key 含 `user_id` + 顶部页签不携带数据，避免跨账号残留筛选条件/缓存数据。

### 3.2 账号隔离页签：`frontend/src/stores/tabs.js`

- `tabsStorageKey(ownerId)` 只接受 `user.id`：`erp.tabs.{user_id}`；空/`null`/`undefined` 返回空串。**不再读也不再写全局 `erp.tabs`**。
- `bindAccount(ownerId, canAccess)`：
  - 无 owner → `resetMemory()`（清内存，不删该账号已持久化页签，便于下次登录恢复）；
  - owner 变化 → 清空 `versions`、读取新账号 key、`reconcile(canAccess)`；
  - owner 相同 → 仅按最新权限快照 `reconcile`。
- `reconcile(canAccess)`：不合法页签立即移除并 `bumpVersion(path)`（KeepAlive key 中的版本自增）；合法页签保留原 path（筛选 query 与草稿随组件缓存保留）；仅当 `canAccess(HOME_TAB)`（即 dashboard 路由在最终权限+菜单/legacy 口径下可访问）才将固定「经营看板」置于首位，否则不占位。
- `sanitizeTabs`：只允许 `/dashboard` 为固定页签，防历史数据把普通页签标 `fixed` 导致无法关闭；去重并限制 12 个。
- `removeTab` / `closeAll` 不再无条件 push HOME；无页签时返回空串，由 `MainLayout` 用 `firstAllowedPath()` 挑当前账号首个可访问页。
- `addTab(route, canAccess)`：未绑定账号（无 `user_id`）不新增不持久化；传入 `canAccess` 时再次校验，拒绝越权写入。
- `syncTabQuery` 保持原中心内 `?tab=` 同步语义（仅已有页签同步 query，不新增一级页签）。

### 3.3 菜单快照状态机：`frontend/src/stores/user.js`

新增 state/getter：`menuStatus: idle|loading|ready|error`、`menuError`、`hasMenuSnapshot`、`menuOwnerId`、`menuUsable`、`menuLoading`、`userId`。

- 初始：只信同一份缓存 `erp_user.menu`（`Array.isArray` 才视为快照）；不再把顶层 `erp_menu` 当初始权威，避免旧版全局缓存跨账号。
- `setUser(user)`：账号变化时递增 `menuAccountEpoch`、重置 `menuAppliedSeq`；`menu` 仅来自该用户响应里的 `menu`；无 `menu` 字段时 `hasMenuSnapshot=false`、`menuStatus='idle'`（不沿用上一个账号）。
- `refreshMenu()`：
  - 捕获 `epoch` / `token` / `uid` / 自增请求序号 `seq`；
  - 响应返回时要求 `epoch` 未变、token 未变、`uid === 当前 user.id`（账号切换/登出/换 token 的在途响应一律丢弃，不写回任何状态）；
  - 同账号并发：只拒绝 `seq < menuAppliedSeq` 的更旧响应，**不再因为“另一个更新请求已开始”就让所有响应作废**；最新序号响应可落地，消除 403 风暴下活锁；
  - 成功：`applyMenuSnapshot(data, uid)` 再次校验 owner，替换 `menu`（包括空数组）、更新 `permissions` / `perm_version` / `data_scope` / `next_expiry` 并同步 localStorage；空数组不保留旧菜单；
  - 失败：同账号才标记 `menuStatus='error'`（保留同账号上一次成功快照供使用并显示 stale 提示）；没有快照则纯 error。
- `logout()`：清 token/user/menu/快照/错误并移除本地缓存；`api/http.js` 的 401 清 localStorage 后刷新/登录会按无快照处理。

### 3.4 路由守卫与落点：`frontend/src/router/index.js`、`router/helper.js`

- `syncMenuSnapshot(force)` 统一委托 `userStore.refreshMenu()`（不再自己读 localStorage 菜单/自己写回），失败不抛出、不采用旧账号数据。
- `beforeEach`：
  - 受保护页面每次导航强制同步 `/auth/menus`（原有即时撤销语义保留）；
  - `!isMenuUsable(store)` → 放行外壳渲染加载中/失败状态；**外壳在无菜单快照时不渲染 `router-view`**（见 3.5），绝不回退本地全量路由/加载页面组件；
  - 成功空菜单 / 无可访问页 → 放行外壳显示“当前账号没有可访问的业务页面”提示（不再只弹 toast 回登录页）；
  - 有可访问页但当前路由不在最终有效菜单/权限内 → 保留 `ElMessage.warning('当前账号无权访问「…」')` 并 `{ name: firstAccessibleRoute.name }` 重定向；
  - 公开页 `/login`：有 token 且菜单快照可用、存在可访问页时跳 `defaultPath()`；否则允许停留登录页。
- `defaultPath()`：优先使用 `userStore` 菜单快照的 `firstAccessibleRoute`，没有快照才按本地权限选第一个（随后仍会被守卫按最新快照校验），不再固定 `/dashboard`。

### 3.5 `layouts/MainLayout.vue`

- **菜单/路由只来自后端快照**：
  - `menuUsable = userStore.menuUsable`；`accessibleRoutes = accessibleRoutesFor(userStore)`；`routes = accessibleRoutes` 去 `legacy`（旧地址不重复进侧栏/面板）；
  - `groups = menuUsable ? buildNavGroupsFromMenu(userStore.menu, routes) : []`（删除 `buildNavGroups(routes)` 本地回退）；
  - `navState`: `loading` / `error` / `empty` / `ready`，`navStateText` 传 `SideNav`；`menuUsable && menuStatus==='error'` 时显示非阻塞 stale 提示 [权限校验暂不可用，显示最近一次成功校验的菜单 · 重试]；
  - 删除 `visibleRoutes` 本地全量 `routes`、`quickActions` 顶栏下拉。
- **外壳状态**（取代无条件 `router-view`）：
  - `!menuUsable`：`data-testid="menu-state"` 加载中（`Loading` 图标 + 正在加载导航权限…）或失败（`WarningFilled` + 导航权限加载失败 + 错误信息 + 重新加载按钮）；不渲染 router-view；
  - `menuUsable && accessibleRoutes.length===0`：`data-testid="no-accessible-pages"` 「当前账号没有可访问的业务页面」+ 退出登录；不渲染 router-view；
  - 正常但当前路由暂时无权（如权限撤销到跳转完成之间）：`.router-stage` 用 `v-show="canAccessCurrentRoute"` 隐藏内容但**保留 KeepAlive 缓存**，同时显示 `data-testid="current-route-denied"` 过渡提示；避免直接销毁 KeepAlive 误伤合法页面草稿；`refreshPermissions` 随后 `router.replace(firstAccessibleRoute)`。
- **账号与页签同步**：
  - `watch([user?.id, userStore.menu, menuUsable])` → `tabsStore.bindAccount(userStore.user?.id, tabAccessPredicate)`；菜单从失败恢复时补记当前合法页签；
  - 路由变化仅在 `canAccessRouteName(userStore, name)` 时 `rememberVisit` / `addTab(route, tabAccessPredicate)`；`tabs = filterTopTabsByPermissions(tabsStore.tabs, userStore)`；
  - `openTab(tab)` 点击前用 `canAccessTopTab` 复核，越权历史页签直接移除并 toast；实际跳转仍走 `router.push` → 守卫（不绕过）；
  - `contentCacheKey` 前缀加入 `u{userStore.userId}`，中心缓存版本聚合 `centerVersion(path)` 不变；账号切换绝不命中上一账号的 KeepAlive 实例；被撤销页签的版本 bump 通过 `versions[fullPath]` 聚合到 `centerVersion('/center')`，重新授权后是新实例；
  - `handleLogout` 调 `userStore.logout()` + `tabsStore.resetMemory()`。
- **入口同一口径**：
  - 顶栏「AI 助手」：`hasPerm('ai:assist') && canAccessLocation(userStore,'/ai')`；
  - 「智能文档导入」：`canUseGlobalEntry && canAccessLocation(userStore,'/document-import')`（`useDocumentImportAccess` 仍按最终 `document:view/import` + 后端 status.allowed）；
  - 消息中心铃铛：`canAccessRouteName(userStore,'inbox')`；
  - 移动端「更多工具」：移除快捷新建项（由 CreationCenter 统一提供），只保留 `canOpenInbox` / `canOpenAiAssistant` 过滤后的消息中心/AI 助手，空菜单时不显示下拉；
  - 旧快捷新建 `<el-dropdown>` 替换为 `<BusinessCreationCenter />`（import 自 `../components/creation/BusinessCreationCenter.vue`；该组件自包含触发按钮与按最终权限过滤的对话框，空菜单时自身隐藏）。
- `refreshPermissions()`：`await userStore.refreshMenu()`（try/catch 不吞掉同一账号快照）、重排到期刷新、刷新文档导入状态、当前路由不被 `accessibleRoutes` 包含时 toast「当前账号已无权访问…」并 `router.replace('/'+firstAccessibleRoute.path)`；`erp-perm-changed`（403）、`focus`、`visibilitychange`、60s 定时器沿用；`onBeforeUnmount` 保持解绑。

### 3.6 内部标签：`views/BusinessCenterTabs.vue`、`views/ProductionCenter.vue`

**BusinessCenterTabs**
- `availableTabs = filterTabsByPermissions(props.tabs, userStore)`；`activeActions = filterCenterItemsByPermissions(tab?.actions || [], userStore)`。
- 保留 UIUX3：`useCenterTabCache`（5 个有限 KeepAlive）、`?tab=` 归一/回写、`CenterWorkbench`、`CenterQuickSearch`、`GlobalDocumentImportButton`（上下文预选）、页头 primary/secondary 动作、账号切换 `resetCache()`。
- `availableTabs.length===0` 时：不渲染 `CenterWorkbench`，显示 `data-testid="center-no-accessible-tabs"` 的 `el-empty`「当前账号没有可访问的业务页面，请联系管理员授权」；不再把旧 tab 当占位。

**ProductionCenter**（16 个标签补齐独立权限；全部为后端 `nav.PERMISSION_LABELS` + `ALL_PERMISSIONS` 已有代码）

| 标签 | 权限 | 判定依据（对应后端接口/能力） |
|---|---|---|
| 生产总览 overview | `perm: production:view` | overview / today-schedule / meta 读取 |
| AI 智能排程 schedule | `perm: production:schedule` | schedule/run、reschedule、urgent/apply |
| 生产订单 orders | `perm: production:view` | 工单列表/详情读取（执行按钮由页面内 v-perm 与后端管理） |
| 生产线管理 lines | `permsAny: [production:manage, production:schedule]` | 产线维护/维护窗口/故障重排 |
| BOM 与工艺 bom | `permsAny: [production:manage, production:approve]` | BOM/工艺版本维护与审批 |
| 设备维护 equipment | `permsAny: [production:manage, production:schedule]` | 设备/维修维护、故障转线排程 |
| 批次追溯 trace | `perm: production:view` | 批次查询/追溯分析读取 |
| 交接班 handover | `perm: production:view` | 交接班报告读取（生成/签收在页面内 v-perm + 后端 manage） |
| 成本与利润 cost | `permsAny: [finance:view, production:manage, production:approve]` | 成本明细/结算/利润分析（敏感财务数据） |
| MRP 与采购协同 mrp | `perm: production:view` | mrp/shortages/purchase-suggestions 读取 |
| 备料与领料 prep | `perm: production:issue` | 物料预留/备料/领料执行 |
| 生产超领 overissue | `permsAny: [production:manage, production:approve, production:issue]` | 超领申请/审批/发料 |
| 损坏与退料 damage | `permsAny: [production:manage, production:issue]` | 损坏登记/确认/退料 |
| 异常中心 exceptions | `perm: production:view` | 异常列表读取（扫描/处理为 manage，后端限制） |
| AI 生产知识 knowledge | `perm: production:view` | knowledge overview/models/samples 读取 |
| AI 学习与分析 learning | `perm: production:view` | learning 分析读取 |

- `availableTabs = computed(() => filterTabsByPermissions(PRODUCTION_TABS, userStore))`；`componentTabDefs` 改为 computed 传入 `useCenterTabCache`，`active = activeComponentTabName`。
- `tab = ref(resolveProductionTab('overview'))`；watch `availableTabs`：当前标签不可用 → 自动切 `tabs[0].name`，无可用标签 → `tab=''`；模板 `v-if="availableTabs.length"` 才渲染 `CenterGroupedTabs` 与缓存提示，否则 `data-testid="production-no-accessible-tabs"` 的 `el-empty`「当前账号没有可访问的生产协同标签，请联系管理员授权」；`CenterGroupedTabs` 原有 `.filter(group => group.items.length)` 已隐藏空分组。
- 保留：`CenterGroupedTabs` 置顶/业务分组、`useCenterTabCache` 有限 KeepAlive（`CENTER_TAB_CACHE_LIMIT=5`）、按标签滚动位置记忆、页头 `GlobalDocumentImportButton`（module=bom 上下文）、账号切换 `resetProductionCache()` + `productionCacheEpoch` 改变组件 key。
- `loadAll()` 无可用标签时直接返回；默认数据只读接口均 `production:view`，进入本页必有该权限。

**其他中心容器审计**：`AiHub / BomCenter / FinanceCenter / InventoryCenter / PartnerCenter / ProductionHub / PurchaseCenter / SalesCenter / SystemCenter / WarehouseCenter` 每个 tab 均已有 `perm` 或非空 `permsAny`，逐项核对与后端目录一致，未发现缺声明；未改其权限语义（例如 warehouse 角色内部子集由后端模板已有权限自然裁剪）。`tests/test_tabs_access.py` 会扫描这些文件的权限码必须存在于后端 `PERMISSION_LABELS` 与 `ALL_PERMISSIONS`，且 `ProductionCenter` 含 `production:view/schedule/issue/approve`。

### 3.7 其他入口同一口径

- **SideNav**：新增 props `state`（loading/error/empty/ready）、`stateText`、emit `retry`；非 ready 时不显示分组/收藏/最近访问，显示状态文案/重试按钮；修复 `buildRouteProxies` path 前导 `/` 问题（收藏链接不再 `//xxx`、当前页收藏正常去重）；收藏项仍从 `props.groups`（已按最终权限过滤）构建，因此不会出现越权收藏。
- **CommandPalette**：导航项改为 `accessibleRoutesFor(userStore).filter(!legacy)`；`quickPool = availableQuickActions(hasPerm, action => canAccessLocation(userStore, action.path))`；`open/close` 清空远程结果并递增请求序号；搜索回调校验 `ownerId === userStore.user?.id && userStore.token`，并对每个远程结果 `canAccessLocation` 复核（过滤失效/越权 path，空组剔除）；`choose` 前复核 path，越权则 toast 不跳转；监听 `[user.user?.id, user.menu]` 立即作废远程结果/在途请求。
- **CenterQuickSearch**：结果返回校验账号与 token；点击前 `canAccessLocation` 复核；监听 `[user.id, user.menu]` 清空历史结果。
- **CenterWorkbench**：`canAccess(item) = canAccessCenterTab(item, userStore) && canAccessLocation(userStore, item.to)`（显式权限 + 目标页在最终菜单内）；移除 `erp-perm-changed` 监听（避免 403 自刷新环），改为 watch `visibleEntries` 的 key 串：权限变化导致可见条目变化才刷新一次，清空时重置状态；`erp:permissions-changed` 历史误写不再使用。
- **utils/nav.js**：`availableQuickActions(hasPerm, canAccess?)` 支持目标路由访问判定；`QUICK_ACTIONS`、`canSeeRoute`、`visibleRoutes`（仅按权限的兼容 helper）保留导出；`recentNavItems`/`favoriteNavItems` 仍对传入 routes 过滤（调用方已改为菜单感知 routes）。
- **MobileTabBar**：每项 `(!perm || hasPerm(perm)) && canAccessLocation(userStore, item.path)`。
- **Dashboard（首页常用入口）**：`quickActions`/`todos` 增加 `canAccessLocation(userStore, action.to/item.to)`；卡片 `:clickable` 与 `openCard` 做路由访问判断；「问 AI 要建议」/空态「去开第一张销售订单」/「AI 更多」/「最新销售订单 全部」均加权限+菜单判断；`insights` loader 无 `ai:insight` 时不请求 `/api/ai/insights`；库存洞察点击前复核 `/inventory`。
- **MyWorkbench**：KPI 与面板链接（approvals / inbox / risk-radar / workflow-overview / ai）按 `canAccessLocation`（AI 另加 `ai:assist`）条件渲染。
- **业务中心上下文导入按钮**：`GlobalDocumentImportButton` 保持；`useDocumentImportAccess` 权限口径未改（最终有效权限 + `/document-import/status.allowed`），顶栏入口额外加菜单允许；中心页头按钮仍由后端 status 的 `allowed` 决定可用/禁用原因。

### 3.8 与 CreationCenter 协作

- 按 `p0-creation-center` 约定：文件 `frontend/src/components/creation/BusinessCreationCenter.vue` 默认导出、无必需 props，自包含单个「新建」触发按钮（窄屏图标化）+ 创建对话框；在 `MainLayout.vue` 的 `.topbar-center` 直接挂载 `<BusinessCreationCenter />`，替换旧 `quick-create-dropdown`；移除移动端 tools-menu 的旧快捷新建项，确保顶栏只有一个「新建」入口；`GlobalDocumentImportDrawer` 保持挂载以承接 `erp:document-import-open`。
- 对方组件已使用本任务 `centerPermissions.js` 的 `isMenuUsable` / `canAccessLocation` 复核对菜单与手动/导入动作的访问；空菜单场景（mock `/auth/menus` → `[]`）下经对方修复后触发按钮也隐藏（本任务 E2E P0-TABS-04 断言 `creation-center-trigger` count 0 通过）。
- `QUICK_ACTIONS` / `availableQuickActions` 保留导出供旧入口（命令面板、首页）兼容，未删除。

## 4. 测试与证据

### 4.1 新增/执行

| 测试 | 命令 | 结果 |
|---|---|---|
| 后端 pytest（真实 FastAPI 路由 + 临时 SQLite；`test_tabs_access.py`） | `cd backend; python -m pytest tests/test_tabs_access.py -q` | **6 passed**（15.22s） |
| 前端单测（helper + tabs key；含既有 clipboard） | `cd frontend; node --test tests/unit/*.test.mjs` | **13 passed**（tabs-permissions 9 条 + 既有 4 条） |
| 真实后端 E2E（fresh SQLite + real API + Vite；`uiux-tabs-permission.spec.js`） | `cd frontend; npx playwright test -c playwright.tabs.config.mjs`（隔离端口 5186/8016，临时 SQLite 数据目录） | **4 passed**（2.3m，最终代码状态复跑） |
| 前端生产构建 | `cd frontend; npm run build`（本机 esbuild 临时目录清理受限时把 TEMP 指向 `frontend/.tmp-build`） | **✓ built**（2514 modules） |

> 环境说明：本机并行协作时系统 `%TEMP%` 下 esbuild 临时目录偶发 `Access is denied`，构建/测试时把 `TEMP/TMP` 指向工作树内 `.tmp-build` 即通过；临时目录已在收尾删除。`vite.tabs-e2e.config.mjs` 使用轮询 watcher 并忽略 `.*.tmpdir`/`.tmp-*`/`e2e`/`dist`，避免其他 agent 原子写源码导致的 Windows chokidar `EBUSY` 影响测试服务。

**E2E 覆盖点（`frontend/e2e/uiux-tabs-permission.spec.js`）**

- `P0-TABS-01`：对 admin / sales / purchaser / warehouse / production（production_staff）/ finance / multi（sales+warehouse 多角色）逐个新浏览器上下文登录；访问各允许中心，校验每个中心内部标签（含 `ProductionCenter` 内层 16 标签按权限裁剪：如 production_staff 无「AI 智能排程」；finance 无「备料与领料/损坏与退料」等；sales/purchaser/warehouse 只有 8 个生产只读/基础标签）；校验顶部页签恰为「经营看板 + 访问过的可访问中心」；校验 `sessionStorage` 存在 `erp.tabs.{user_id}` 且无全局 `erp.tabs`；校验每个角色直达其无权限中心被守卫拦回经营看板并出现「无权访问」toast，页签不增加。
- `P0-TABS-02`：同一浏览器上下文 admin 打开销售/生产/财务/系统中心并写收藏 → 登出 → 登录 sales：首屏仅「经营看板」页签；`erp.tabs.{adminId}` 与 `erp.tabs.{salesId}` 分开；侧栏无财务/系统/access-control；收藏仅 `sales-center`、`inbox` 出现（finance/access-control 被过滤）；最近访问无越权项；命令面板无财务/系统管理、快捷操作仅「新建销售订单」「新增客户」、输入「财务」远程搜索无财务中心；首页 quick-bar 仅「新建销售订单」「问 AI 一句」；再向 sales 的 sessionStorage key 注入 `finance-center`/`system-center` 页签并写入旧全局 `erp.tabs` 后刷新：恢复时被过滤只余 `/dashboard`、页面不出现财务页签；随后直达 `/finance-center` 被守卫拦截（历史页签点击/直达不能绕过）。
- `P0-TABS-03`：`tabs_revoke`（warehouse）先打开仓储中心「库存调整」（`.business-center` DOM 标记 `warehouse-keep`）再打开库存中心（标记 `inventory-old`）；管理员 PUT 用户级 `deny inventory:view` 后派发 `erp-perm-changed`（模拟 403/焦点/定时刷新链路）→ 当前库存中心页自动跳 `/dashboard` 并显示「已无权访问」toast（截图 `tags-revoke-current-page-redirect.png`）；顶部页签立即变为仅 `经营看板 / 仓储中心`，`erp.tabs.{uid}` 不再含 `/inventory-center`；再进仓储中心：内部标签变为 `入库单 / 库存调拨 / 库存盘点`（「库存调整」消失），URL 自动归一为 `?tab=inbounds`，当前标签为「入库单」，且 `.business-center` 标记仍为 `warehouse-keep`（合法中心 KeepAlive 实例/草稿缓存保留）；清空 grants 重新授权后库存中心恢复可见；重新进入 `/inventory-center?tab=overview` 时旧标记 `inventory-old` 不存在（撤销时 bump 版本 → 新实例）。
- `P0-TABS-04`：新上下文拦截 `/api/auth/menus` 返回成功空菜单（200 `{menu:[],permissions:[]...}`）登录 admin：显示 `no-accessible-pages`「当前账号没有可访问的业务页面」、`nav-state-empty`；无 `.page-tab`、无侧栏 page 链接/分组、无经营看板标题、无 AI/文档导入/新建入口；`localStorage.erp_menu === []`（截图 `tags-empty-menu-no-fallback.png`）。另一上下文：admin 正常登录并打开财务中心 → 登出 → 拦截 `/api/auth/menus` 持续 500 → 登录 sales：显示 sales 自己的菜单（有 `sales-center`，无 `finance-center/system-center`）+ `nav-stale-banner`「权限校验暂不可用，显示最近一次成功校验的菜单」；刷新后仍为 sales 快照（无管理员菜单）。

**后端 pytest 覆盖（`backend/tests/test_tabs_access.py`）**

- 五角色（sales/purchaser/warehouse/production_manager/finance）真实 `/api/auth/menus` 页面集合的 must-have / must-not-have；返回的每个页面都被同一份最终 `permissions` 满足；
- 多角色（sales + 附加 warehouse）菜单为并集且仍非管理员全量；
- `PAGE_ACTIONS['production-center']` 含 `production:manage/issue/approve`，`production:schedule` 在目录中；
- 前端 11 个中心容器内 `perm`/`permsAny` 权限码逐一必须存在于 `nav.PERMISSION_LABELS` 与 `ALL_PERMISSIONS`（防造权限码）；ProductionCenter 必须含 view/schedule/issue/approve；
- `nav.menu_for(lambda _: False)` 只返回免权限页 `{my-workbench, inbox}`；角色模板权限码均在权限目录、data_scope 合法。

**前端单测（`frontend/tests/unit/tabs-permissions.test.mjs`）**

9 条：权限+菜单双条件（含 `/sales-orders` 重定向落点、`/returns` 由内部标签再过滤）；空菜单 fail-closed 不回退（含 legacy 关闭）；菜单未加载/失败全拒绝；legacy 仅权限满足且菜单可用；内部标签必须显式声明且 perm/permsAny 同用时均需满足；缺声明/空声明拒绝；`filterTabsByPermissions` / `filterCenterItemsByPermissions` 顺序与结果；顶部页签过滤（撤销/无 dashboard:view 时固定首页签亦不合法）；存储 key `erp.tabs.{id}`、空/null/undefined 不产生 key 且不等于 `erp.tabs`。

### 4.2 截图（`docs/qa/PERMISSION_AWARE_CREATION/tags-*.png`）

- 各角色「新建前页签状态」：`tags-admin-tabs-before-create.png`、`tags-sales-tabs-before-create.png`、`tags-purchaser-tabs-before-create.png`、`tags-warehouse-tabs-before-create.png`、`tags-production-tabs-before-create.png`、`tags-finance-tabs-before-create.png`、`tags-multi-tabs-before-create.png`
- 无权限直达跳转：`tags-sales-no-permission.png`、`tags-purchaser-no-permission.png`、`tags-warehouse-no-permission.png`、`tags-production-no-permission.png`、`tags-finance-no-permission.png`、`tags-multi-no-permission.png`、`tags-history-tab-denied.png`
- 撤销/隔离/空菜单/网络失败：`tags-revoke-current-page-redirect.png`、`tags-switch-sales-no-residue.png`、`tags-empty-menu-no-fallback.png`、`tags-menu-sync-failed-sales.png`

## 5. 残余与后续建议

1. **旧 UIUX3 shell 断言需要 lead 同步**：`frontend/e2e/uiux3-shell.spec.js` 仍引用已被按需求替换的旧顶栏 `topbar-quick-create` / `.quick-menu` / `.create-btn`，并在移动端工具菜单断言包含「新建销售订单」。这些是旧快捷新建下拉的测试，已被 `BusinessCreationCenter` 单入口取代（`creation-center.spec.js` 反而断言 `topbar-quick-create` count 0），本次未修改该测试文件（不属于本任务新测试/文件范围）。需要按新 `[data-testid="creation-center-trigger"]` + 创建对话框口径更新这些旧断言。
2. **页面内部动作按钮**：`v-perm` 指令为挂载时一次性移除，不随权限热更新；部分页面内部按钮未加 `v-perm`（如 `ProductionMaterials`、`ProductionLines` 的操作按钮），后端 403 仍会拒绝；E2E 中 warehouse 等角色在 `Inbound` 页触发的 `GET /api/suppliers/all` 403 属于页面内辅助数据加载，不是标签/入口泄漏（E2E 对 403 AxiosError 做了白名单，其余 pageerror 为 0）。建议后续统一让 `v-perm` 响应式并补齐页内动作权限。
3. **页签/收藏/最近访问存储隔离范围**：页签已按 `user_id` 隔离；`erp.nav.recent` 与 `erp.nav.favorites` 仍是全局 localStorage，但显示时按当前账号最终菜单+权限过滤，不泄露越权入口。如需彻底账号隔离可后续用同一 `user_id` 命名空间（本次未改以免影响既有测试/偏好连续性）。
4. **非容器型页内 `el-tabs`**（如 QualityCenter、AutonomousWorkCenter、AiCenter、DocumentCenter 等页面内部的 `el-tabs`）不是本次「业务中心容器内部标签」范围；它们所在页面已受路由级最终权限+菜单控制，内部子标签未逐项引入 helper。若 P0 要求覆盖所有页内子 tab，需要单列页面动作权限矩阵再改。
5. **`BusinessCreationCenter` 的 mock 空菜单边界**：由 `p0-creation-center` 负责修复（其导入动作已增加 `canAccessLocation(userStore,'/document-import')` 复核），本任务仅消费该组件；最终代码状态的 P0-TABS-04 已验证空菜单下触发按钮隐藏。
6. **`useDocumentImportAccess` 的 `loadedFor` 以 username 缓存**（既有实现，非本次新增）；因每次账号刷新/挂载都会重新 `loadDocumentImportStatus(true)` 且 `loadedForCurrentUser` 以当前用户名为准，暂未发现跨账号数据泄漏，但后续可改为 `user.id` 并纳入请求代际。`GlobalDocumentImportDrawer` 内容的权限由所属 agent 的组件/status 语义负责，本任务只在顶栏入口增加菜单允许判定并在 `BusinessCenterTabs` 保持权限口径。
7. 后端业务代码未改动（未改 `nav.py` / `access_control.py` 的有效权限语义）；仅新增 `backend/tests/test_tabs_access.py`。工作树中 `backend/app/main.py`、`doc_import/*`、`creation_center*`、`frontend/src/api/index.js`、`DocumentImport.vue`、`useDocumentImportAccess.js`、`documentImportContext.js`、`creation/*` 等改动属于其他 agent，未在本任务修改/回退。

## 6. 本任务变更文件

**修改（15）**
- `frontend/src/stores/tabs.js`（账号隔离 key、bindAccount/reconcile、版本 bump、HOME 权限化）
- `frontend/src/stores/user.js`（菜单快照状态机、账号代际/并发序号、owner 校验、空菜单/失败/初始缓存语义）
- `frontend/src/router/index.js`（守卫走 store、空/失败外壳状态、无本地回退）
- `frontend/src/router/helper.js`（defaultPath 菜单感知）
- `frontend/src/utils/nav.js`（availableQuickActions 目标路由判定）
- `frontend/src/layouts/MainLayout.vue`（唯一入口过滤、页签/账号同步、状态 UI、CreationCenter 挂载、KeepAlive 账号 key/v-show 保缓存、入口 gating）
- `frontend/src/components/SideNav.vue`（菜单状态 slots、收藏 path 修复）
- `frontend/src/components/CommandPalette.vue`（菜单感知、快捷池、结果复核与账号代际、执行前复核）
- `frontend/src/components/CenterWorkbench.vue`（helper + 目标路由、移除 403 事件自刷新、条目变化刷新）
- `frontend/src/components/CenterQuickSearch.vue`（账号代际、结果复核、刷新清理）
- `frontend/src/components/MobileTabBar.vue`（菜单+权限过滤）
- `frontend/src/views/BusinessCenterTabs.vue`（helper、actions helper、空中心不渲染工作台）
- `frontend/src/views/ProductionCenter.vue`（16 标签权限、自动切换、空状态、缓存/分组/导入按钮保留）
- `frontend/src/views/Dashboard.vue`（首页常用操作/待办/卡片/链接 gating、insights 权限判断）
- `frontend/src/views/MyWorkbench.vue`（首页快捷 KPI/链接 gating）

**新增**
- `frontend/src/utils/centerPermissions.js`（统一权限 helper）
- `frontend/e2e/uiux-tabs-permission.spec.js`（真实后端 E2E 4 个用例）
- `frontend/playwright.tabs.config.mjs`、`frontend/vite.tabs-e2e.config.mjs`（隔离端口 5186/8016 + fresh SQLite，轮询 watcher 防 EBUSY）
- `frontend/tests/unit/tabs-permissions.test.mjs`（helper/存储 key 单测 9 条）
- `backend/tests/test_tabs_access.py`（后端菜单与权限目录校验 6 条）
- `docs/reports/P0_TAGS_ACCOUNT_ISOLATION_REPORT.md`（本报告）
- `docs/qa/PERMISSION_AWARE_CREATION/tags-*.png`（E2E 截图）

**未提交**：全部保留在工作树（无 commit/push/切分支）。
