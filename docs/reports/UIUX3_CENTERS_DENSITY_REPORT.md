# UI/UX 3.0 Batch 3-4：业务中心导航、有限标签缓存、工作台与看板密度

范围：`feat/ui-ux-3-visual-polish` 共享工作树（基于 `main 5aaae3a`，未包含 PR99）。全部改动留在工作树，未切分支、未 commit/push、未更新安装包。

## 1. 交付文件

| 类型 | 文件 |
| --- | --- |
| 业务中心标签缓存 / 导航 | `frontend/src/views/BusinessCenterTabs.vue` |
| 缓存工具（新增） | `frontend/src/components/center/useCenterTabCache.js` |
| 生产协同分组导航（新增） | `frontend/src/components/center/CenterGroupedTabs.vue` |
| 生产协同页面 | `frontend/src/views/ProductionCenter.vue` |
| 业务中心工作台 | `frontend/src/components/CenterWorkbench.vue` |
| 经营看板 | `frontend/src/views/Dashboard.vue` |
| 经营驾驶舱 | `frontend/src/views/DecisionCenter.vue` |
| AI 经营分析标题层级 | `frontend/src/views/AiCenter.vue`（仅标题/留白/标签；未改业务） |
| 新 E2E | `frontend/e2e/uiux3-centers.spec.js` |
| 截图 | `docs/qa/UIUX_3_0/checks/centers-*.png`（6 张） |
| 本报告 | `docs/reports/UIUX3_CENTERS_DENSITY_REPORT.md` |

SalesCenter / PurchaseCenter / InventoryCenter / WarehouseCenter / FinanceCenter 的标签清单与权限审计后保持原样（见 §2.3），未删任何标签或业务入口；其页面文件未改动。

## 2. 导航审计与分组前后清单

### 2.1 生产中心（ProductionHub → ProductionCenter）

- 外层 `ProductionHub.vue`（未在可编辑范围，未改）仍为 2 个一级标签：`生产订单`（Production）/ `生产协同`（ProductionCenter）；outer `?tab=orders|collab` 名称、顺序与权限不变。
- 内层 `ProductionCenter.vue` 原有 16 个 `el-tab-pane`，旧实现是平铺 `el-tabs`，且所有 pane **非 lazy 一次性全量挂载**。本次改为“常用置顶 + 4 个业务域分组菜单”，并只保留常用入口直接可见。所有原 `name` / `label` / 组件 / `mode` 原样保留。

**分组前（16 个平铺，按原模板顺序）**

`生产总览`、`AI 智能排程`、`生产订单`、`生产线管理`、`BOM 与工艺`、`设备维护`、`批次追溯`、`交接班`、`成本与利润`、`MRP 与采购协同`、`备料与领料`、`生产超领`、`损坏与退料`、`异常中心`、`AI 生产知识`、`AI 学习与分析`

**分组后**

| 位置 | 标签（name → 标签） | 实际内容（审计） |
| --- | --- | --- |
| 直接展示（常用） | `overview` 生产总览 | 10 个生产 KPI、今日生产安排；页内数据由 ProductionCenter 根组件加载 |
| 直接展示（常用） | `schedule` AI 智能排程 | 排程/试排/重排/加急插单入口、7 天产线时间轴、计划版本、待审批变更；表单 `scheduleForm.reason` 在根组件 |
| 直接展示（常用） | `orders` 生产订单 | `production-center/ProductionOrders.vue`（真实筛选/新建/审批/领料/报工） |
| 分组：生产执行 | `prep` 备料与领料、`overissue` 生产超领、`damage` 损坏与退料 | 同一 `ProductionMaterials.vue`，分别 `mode=prep/overissue/damage`（原 props 不变；缓存按 tag 名隔离，互不串状态） |
| 分组：物料与 BOM | `bom` BOM 与工艺、`mrp` MRP 与采购协同 | `BomVersions.vue`；`ProductionMaterials.vue mode=mrp` |
| 分组：设备与人员 | `lines` 生产线管理、`equipment` 设备维护、`handover` 交接班 | `ProductionLines.vue`、`EquipmentMaintenance.vue`、`ShiftHandover.vue` |
| 分组：分析与追溯 | `trace` 批次追溯、`cost` 成本与利润、`exceptions` 异常中心、`knowledge` AI 生产知识、`learning` AI 学习与分析 | `BatchTrace.vue`（production-center）、`CostProfit.vue`；异常中心 inline（扫描/处理）；`KnowledgeCenter.vue`；AI 学习 inline（重新分析/建议） |

- 分组菜单：`<nav aria-label="生产协同功能标签">` 内为原生 `button`（直接标签 + 分组触发按钮，`aria-haspopup="menu"` / `aria-expanded` / `aria-controls`），下拉为 `role="menu"` + `role="menuitemradio"` + `aria-checked`。
- 高亮：直接标签使用 `.is-active` + `aria-current="page"`；若当前标签在分组内，分组触发按钮高亮 `.is-active`、`aria-current` 文本显示当前子标签（如“分析与追溯 批次追溯”），菜单内当前项也有勾选与高亮。
- 键盘：触发按钮 `Enter/Space` 打开；`ArrowDown/ArrowUp` 打开并聚焦当前项/首项；菜单内 `ArrowUp/ArrowDown/Home/End/Escape/Tab` 均已处理，`Escape` 关闭并把焦点还给触发按钮，`Enter` 选中后把焦点还给触发按钮。
- 窄窗口：`.cgt-row` 允许换行（不是把页面撑宽）；≤720px 菜单相对导航条左右贴边；390px 下整体 `scrollWidth - innerWidth <= 1`（E2E 覆盖）。
- 直达兼容：`ProductionCenter` 内部标签此前就不是 URL query 参数（外层 `?tab=collab` 才是地址），本次未改变；外层 `?tab=orders|collab`、`/production` → `/production-center?tab=orders` 均由 BusinessCenterTabs 继续兼容。分组菜单可直达所有原内层标签。

### 2.2 其他中心逐项审计（标签全部保留）

| 中心（路由） | 标签数 | 标签清单（原样保留） | 审计结论 |
| --- | --- | --- | --- |
| 销售中心 `/sales-center` | 4 | 销售报价、销售订单、销售出库、退货管理 | 标签无重复；二级页面标题不同（销售订单等）保留；未重组 |
| 采购中心 `/purchase-center` | 4 | 采购申请、采购询价、采购订单、入库结算明细 | 同上 |
| 库存中心 `/inventory-center` | 4 | 库存总览、库存明细、库存预警、批次追溯 | `库存总览`/`库存明细` 是“经典总览”与“专业库存明细（ProTable）”两种入口，功能不同；保留 |
| 仓储中心 `/warehouse-center` | 5 | 入库单、库存调拨、库存调整、库存盘点、仓库与库位 | 无重复；≤5 不需要缓存提示，全部平铺 |
| 财务中心 `/finance-center` | 9 | 财务分析、应收与对账、应付与付款、对账总览、发票管理、发票三单匹配、总账与报表、税务报表、银行对账 | `应收与对账`（明细/收款/对账）、`对账总览`（应收应付汇总）、`银行对账`（流水匹配）是不同模块，未删；9 个平铺标签保留，新增“最近访问的 5 个标签…”缓存提示；一级 `el-tabs` 结构不动以保持既有 tab 语义/回归用例 |
| AI 智能中心 `/ai-hub` | 7 | AI 经营分析、AI 助手、AI 自动工作、AI 模型中心、风险预警、自动化规则、智能文档导入 | 外层平铺不改；`AiCenter.vue`（AI 经营分析）内部二层标签 4 个：客户智能/需求预测/供应商评分/AI 操作审计，保留 |
| BOM 中心 `/bom-center` | 2 | BOM 清单、BOM 工作台 | 未改（文件不在本批可编辑范围）；<5 无缓存提示 |
| 客户与供应商中心 `/partner-center` | 2 | 客户管理、供应商管理 | 未改；工作台仅有指标（客户档案/供应商档案），无重复任务 |
| 系统管理中心 `/system-center` | 10 | 用户管理、角色权限、数据范围、审计日志、系统配置、自动化管理、数据交换、审批与信用、备份与恢复、初始化向导 | 未改（文件不在本批可编辑范围）；标签不丢，新增缓存提示行 |

**AiCenter 标题层级整理（唯一非生产中心的功能外小改）**：旧模板在 `BusinessCenterTabs` 的 PageHeader（“AI 智能中心”）下面又渲染一个同名的 `<h1>AI 智能中心</h1>`，形成两级同名标题 + 双层 `.page` 留白。现改为 `<h2>AI 经营分析</h2>` 并去掉内层 `.page` padding/max-width；外层 PageHeader 仍提供页面标题。需求预测卡片补了“预测 · 非实际销量”标签，副标题补“真实数据/预测”说明。

### 2.3 保留项

- `CenterWorkbench` 仍位于 `BusinessCenterTabs` 中、标签缓存之外（每个中心实例只挂一次）；`CenterQuickSearch` 仍在 PageHeader `#actions`；全局“智能文档导入”入口在 MainLayout 未改；各标签 `perm` / `permsAny` / `actions[].perm` 的过滤逻辑逐条保留。
- `BusinessCenterTabs` 头部操作改为 PageHeader 3.0 层级：`#actions` 放 CenterQuickSearch；`activeActions[0]` 放入 `#primary`（唯一实心主操作），其余放 `#secondary`；权限过滤仍在 `activeActions` computed 中。
- 一级导航仍由 Element Plus `el-tabs` 渲染（`role=tab`、键盘左右切换、既有 `.center-tabs > .el-tabs__header .el-tabs__item` 选择器不变），只把 pane 内容改为下方独立 stage 中的动态组件 + KeepAlive。

## 3. BusinessCenterTabs 状态保护策略

### 3.1 有限 KeepAlive（最多 5 个已访问标签）

- 新增 `useCenterTabCache({ prefix, active, availableTabs })`：维护 `visited`（按“最近访问”排序，最旧在前）。`active` 变化时把它移动到末尾；超过 `CENTER_TAB_CACHE_LIMIT = 5` 时 `shift()` 掉最早且最久未用的标签。
- 每个标签用 `defineComponent({ name: 'CenterTab_<center>_<tab>' })` 的轻量包裹组件渲染（内部 `h('div', { class: 'center-tab-panel', 'data-center-tab': tab.name }, [h(tab.component, tab.props)])`），再用 `<KeepAlive :include="cacheInclude" :max="5">` 包裹动态组件。唯一 name 避免匿名/同名 SFC 在 include 中误匹配，也支持 ProductionMaterials 这种“同一组件多个 mode”标签共用缓存。
- 淘汰路径：`include` 随 `visited` 收缩 → KeepAlive 的 `pruneCache` 销毁对应实例（触发其 unmount）；同时清理该标签的滚动位置记录。`cacheInclude` 只包含仍在 `visited` 的标签，不会无限缓存；KeepAlive 自身的 `:max="5"` 是第二道保险。
- 权限/标签下线：`availableTabs` 变化时 `visited` 只保留仍可用的 name（KeepAlive 销毁不可用实例）；当前 active 不可用则归一到第一个可用标签并 `router.replace` 同步地址栏（见 §3.3）。
- 切换账号：`watch(userStore.user?.id)` → 清空 `visited`、清空滚动记录、`cacheEpoch++`（`<component :key="active:cacheEpoch">` 强制新实例），再 `touch(activeName)`，防止上一个账号的表单/数据留在缓存里。
- 关闭：中心级页签关闭会由 MainLayout 递增版本号并销毁整个中心实例（连同其内部 KeepAlive 一起释放）；并没有给每个中心标签再加独立“×”按钮，LRU 与权限清理就是标签实例的释放路径；`data-cached-tabs` 实时暴露当前访问顺序，`center-cache-hint` 在标签数 >5 的中心向用户说明“最近访问的 5 个标签会保留筛选与填写状态（已缓存 N/5）；更早的标签重新进入时会重置”。生产协同同理（`data-cached-tabs`、`pc-cache-hint`）。

### 3.2 保留的状态与不重复请求

- 标签组件不销毁，输入框值、筛选条件、未提交的弹窗表单、表格本地状态随实例保留；切回已缓存标签不再触发 `onMounted`/初始 API 请求（E2E：销售订单页输入“KEEP-E2E-订单号”→ 切销售报价 → 切回，输入仍在；期间 `/api/sales-orders?` GET 请求数不增加；工作台实例也不重建）。
- 滚动：`.content` 是 MainLayout 的统一滚动容器，切换 tab 时会复用，因此 BusinessCenterTabs 按标签记录/恢复 `.content.scrollTop`（`activeName` 变更前保存 prev、`nextTick` 后恢复 next；`onActivated/onDeactivated` 处理中心级 KeepAlive 往返；被淘汰标签的记录同步删除）。E2E 验证销售订单页滚动 260px → 切销售报价 → 切回仍为 260px（±2px 容差）。
- ProductionCenter 内部同样处理 `.content` 滚动与标签级 KeepAlive（12 个组件标签共用上限 5；4 个 inline 标签 `overview/schedule/exceptions/learning` 留在根组件模板，`scheduleForm.reason` 等根状态天然保留）。旧实现 12 个组件标签首屏一次性挂载，现在首次进入才挂载，已访问的在 5 个上限内复用（E2E：生产订单输入“KEEP-PC-订单”→ 切批次追溯 → 切回仍在）。

### 3.3 URL / 路由兼容（依赖 uiux3-shell 的 MainLayout key）

- `BusinessCenterTabs` 以挂载时的 `ownRouteName` 作为实例归属；`activeName` 是本地 ref，只有 `active` setter 与 `syncTabFromRoute()` 会改它。
- 当前路由 === `ownRouteName` 时 `syncTabFromRoute()` 读取 `route.query.tab`：**合法 requested 会被采纳并写回 activeName**（外部链接、redirect、地址栏 hash 变化、顶栏“智能文档导入”等都可用）；requested 不可用或为空时：不可用则归一到第一个可用标签并 `router.replace({...route.query, tab: activeName})`（保留其他 query 参数），为空则显示第一个可用标签（与旧 resolveTab 一致，不改 URL）。
- 当前路由不是 `ownRouteName`（中心被外层 MainLayout KeepAlive 停用）时，只维护“activeName 仍是一个可用标签”，**忽略**全局 route 的 name/query 变化，也不会 `router.replace` 别的页面的 URL（这是开发中修掉的一个回归：被停用的销售中心曾把生产中心的 `?tab=collab` 改成 `quotes`）。
- `onActivated` 时再 `syncTabFromRoute()`（兼容中心级 KeepAlive 恢复时 URL 已变）；`active` setter 中点击 tab → 先更新 activeName 再 `router.replace({...route.query, tab})`，因此：直达 URL、浏览器后退/前进、旧地址 redirect（`/sales-orders` → `/sales-center?tab=orders` 等）、`CenterQuickSearch`/工作台 `router.push` 深链（带 `status`/`keyword`/`new` 等其他 query 参数）都正常。
- 依赖：`frontend/src/layouts/MainLayout.vue` 的中心路由缓存 key 已由 uiux3-shell 调整为“path + 除 tab 外 query/hash + 聚合版本号”（`CENTER_CACHE_ROUTES` 含全部 10 个中心），所以 `?tab=` 切换不再重挂整个中心；若未来回退该 key，本页内部 KeepAlive 会因整页重挂而失效（代码仍正确，只是状态不保留）。`/sales-center` 等无 `tab` 时行为沿用旧逻辑。

## 4. CenterWorkbench

- 默认只显示配置顺序（即业务影响顺序）前 **3** 项待办（`DEFAULT_VISIBLE_TASKS = 3`）；`CenterWorkbench` 配置中最多的是 4 项（sales/purchase/warehouse/ai），因此默认最多隐藏 1 项，由“展开其余 N 项”按钮展开；“收起其余事项”可收回。按钮带 `aria-expanded`，`data-testid="workbench-toggle-tasks"`。
- 整个工作台可“收起/展开”：折叠后仅一行紧凑摘要条（“已收起 · N 类待办入口 · 更新于 hh:mm:ss”）与“展开”按钮，`data-collapsed="true"`；`section` 可访问名称仍为“业务中心工作台”。
- 本地偏好：`localStorage['erp.uiux3.centerWorkbench.v1.<userId>.<centerKey>'] = {"collapsed":boolean,"expanded":boolean}`；`userId` 取 `userStore.user.id`（无则 username/anonymous）。读写带 try/catch（隐私模式/满存不影响使用）。账号切换 / centerKey 变化时重新读取并清空旧账号计数；写入另一个用户 id 的 key 不会影响当前用户（E2E 验证）。
- 首屏占用：默认 3 张 190px 小卡一行 + 头部 ≈ 150px 以内（E2E 断言 boundingBox 高度 < 260px）；折叠后 ≈ 40px。看板/中心主体仍在首屏。
- 请求：默认展开时冷启动 `refresh()` 并发独立请求每个可见入口（`Promise.allSettled`，每个入口独立 `loading/count/error`，失败显示“加载失败 · 原因 · 重试”，不影响其他入口）；**折叠状态下（含刷新后恢复为折叠）不发起任何待办计数请求**，展开时再拉取（E2E 验证折叠刷新后没有 `page_size=1` 的 sales-orders 请求，展开后重新出现且计数加载完成）。权限裁剪 `canAccess` 未改；`erp:permissions-changed` 仍触发重新刷新（折叠时不请求）。
- 指标入口（partner/bom/system 的 metric）与任务不重复；未增加任何重复入口。`taskCount` 是可见待办入口数，非“待办条数”。

## 5. Dashboard 信息密度

- 模板重排为 5 个语义区（带 `aria-labelledby` 的小标题）：
  1. **核心经营指标**：保留 4 张 MetricCard（今日销售额、本月销售额、今日有效订单、库存资金占用），全部标注“真实数据 · 已发生单据汇总 · 点击指标可进入对应明细”；`stat-grid` 在 ≥1180px 时由原来 3 列 ×2 行（1440 下）变为 4 列 ×1 行，卡片 padding/min-height/字号局部收紧。
  2. **销售趋势与今日待办**：销售趋势 ChartContainer + 今日待办（`todo-card`）。
  3. **利润与成本**：财务趋势 ChartContainer（具备 `finance:view` 时）。
  4. **业务链路**：`WorkflowBoard`（原在 KPI 之上，占满首屏；现移到趋势之后）。
  5. **经营洞察与结构**：AI 经营洞察 + 最新销售订单 + 品类销售占比。
- 去重：原 6 张 KPI 中的“库存预警商品 / 待入库采购单”与今日待办中的 `low / purchase` 项完全重复。现 KPI 只保留 4 张核心卡，两项预警/待办数量仍在“今日待办”中显示且可点击（`/inventory?low=1`、`/purchase-orders?status=ordered`），没有删除数据或入口。
- 真实/预测区分：Dashboard 没有预测数据。核心指标、趋势、订单、占比、业务链路均标“真实数据 / 真实单据”；AI 洞察卡明确标“AI 建议 · 非预测”，区标题也写“AI 洞察只是建议、不是预测口径”。AI 洞察的“更多 →”与待办/卡片链接保持原样。
- 暗色主题：`quick-item` / `chart-overlay` / 待办计数与 hover / `more-link` / `insight-action` 等原来写死 `#fff`/`#6366f1` 的颜色改为 `--erp-surface-card` / `--erp-border-base` / `--erp-primary` / `--erp-bg-hover` 等令牌（uiux3-shell 反馈的白底浅字问题一并修复）。
- `WorkflowBoard`、图表、洞察、订单表均未删除或隐藏；`ChartContainer` 等组件未改。1440 首屏现在能看到：头部、常用操作、4 个 KPI、销售趋势 + 今日待办、利润与成本区标题。

## 6. DecisionCenter 信息密度

- KPI 区：10 个 MetricCard 全保留，改为 5 列 ×2 行（≤1080 3 列，≤560 2 列）；局部收紧 padding/min-height/字号/hint 省略（原 1440 下 7+3 的不整齐布局变 5+5 两行，高度约 161px）；区标题“核心经营指标”+“真实单据”标签 + 统计区间 note。所有 KPI 的 `to` 点击明细链接未改。
- 健康评分 / 今日经营简讯：标题加“规则计算 · 真实数据”/“规则汇总”标签；维度网格 `minmax(160px→120px)`、gap 12→8、分数 46→38px、详情行高/间距收紧；`.card` 补齐 scoped 样式（背景/边框/圆角/阴影/内边距），修复当前全局 CSS 下未命中的外观。
- 经营异常：保留全部数据与“查看关联业务/加入决策”操作；默认只显示前 3 条（按后端返回顺序），有 `展开其余 N 项异常` / `收起，只看前 3 项` 按钮（`aria-expanded`，`data-testid="decision-anomaly-toggle"`），当前条数与“优先展示前 3 项”说明在标题栏；`anomalySummary` 统计仍按全量显示。
- 现金流预测：**整卡默认保留可见**，标题加“预测 · 情景模拟”标签 + 说明段（A 类=真实资金余额、各情景一致；B/C=预测值，不当作实际余额、不触发付款入账）；“确定性资金 / 概率性资金 / 趋势预测”、A/B/C 分层卡、7/30/90 天、保守/基准/乐观情景、保存快照、区间表格、资金风险/建议全部保留。A/B/C 三列 3 列等宽，gap/padding 收紧；`cash-tabs` 可换行；`certainty-strip` 在 ≤720px 单列。情景切换文案（如“保守”提示“回款平均推迟 20%”）保持。
- 决策执行闭环：保留全部记录与采纳/驳回/准确率；默认前 3 条，其余“展开其余 N 条决策”/收起（`data-testid="decision-record-toggle"`）。
- 响应式：`.grid-2` 用 `minmax(min(360px,100%),1fr)` 防窄屏溢出；1440/1280/1024/768/390 五档实测 Dashboard 与 DecisionCenter `scrollWidth-innerWidth ≤1`（E2E）。
- 未新增预测图表/数据，未删除任何图表、表格、行或按钮；既有 `decision-center.spec.js` 两条断言（现金流预测标题、A/B/C 分层文本、三情景按钮、金额与接口一致、情景切换）全部通过。

## 7. 测试与证据

### 7.1 新 E2E（`frontend/e2e/uiux3-centers.spec.js`，admin 真实账号 + 真实后端，无 mock）

| # | 用例 | 关键断言 |
| --- | --- | --- |
| 1 | 生产协同：16 个原标签分组可达、菜单键盘可操作、隐藏标签可加载并保留编辑状态 | 外层 2 标签；3 个置顶 + 4 组菜单；3+（3+2+3+5=13）并集=16 且无重复/无缺失；逐项打开全部 16 个标签并校验内容挂载（inline 文案 / `data-center-tab`）；订单输入切走再切回仍在；分组高亮显示当前子标签；ArrowDown/ArrowUp/Escape/Enter 键盘路径；1440 与 390 无整体横向溢出 |
| 2 | 有限 KeepAlive：保留输入与滚动、不重复请求、LRU 上限 5 | 销售订单输入“KEEP-E2E-订单号”→ 切销售报价 → 切回仍在且 `/api/sales-orders?` GET 不增加；`.content` 滚动 260px 切回恢复（±2px）；财务中心依次访问 应收与对账/应付与付款/对账总览/发票管理/发票三单匹配，每步缓存 ≤5，之后 finance 被淘汰（缓存=`receivables,payables,reconciliation,invoices,three-way-match`）；切回财务分析为新实例（近 7 天 → 默认近 30 天）；缓存提示“已缓存 5/5” |
| 3 | URL 直达/前进后退 + 权限收回清理 | `?tab=orders` 直达 → 点击切换 `?tab=quotes` → goBack 离开 → goForward 回到 quotes 且 stage=quotes；点击退货管理后缓存 `orders,quotes,returns`；运行期把 Pinia user.permissions 改为仅 quote/sales/outbound 后：`退货管理` 标签消失、URL 归一 `?tab=quotes`、缓存 `orders,quotes`、returns 面板移除、工作台 3 项可见 |
| 4 | CenterWorkbench 默认 3 项、展开/收起偏好按用户持久化、折叠不请求 | 默认 3 项标签顺序（待审核销售订单/待出库销售订单/待发货出库单）；高度 <260px；展开其余 1 项后 4 项，localStorage `{collapsed:false,expanded:true}`；收起后仅摘要条、`data-collapsed=true`；写入其他 userId key 后 reload 仍恢复 admin 的 collapsed/expanded，且折叠状态无 `page_size=1` 请求；展开后恢复 4 项并重新请求；再收起为 3 项且 `{collapsed:false,expanded:false}` |
| 5 | Dashboard / DecisionCenter 分区、真实/预测、长列表收敛、多分辨率无溢出 | 5 个 Dashboard 区标题；4 张 KPI 标签、stat-grid 不含库存预警、`todo-card` 含库存预警/待收货且链接 `/inventory?low=1`；AI 洞察“AI 建议 · 非预测”；趋势/工作流/占比标题可见；Decision 10 KPI、“真实单据”、现金流预测卡“预测 · 情景模拟”+说明、确定性/概率性/趋势预测文本、点击保守出现“回款平均推迟 20%”；异常默认 3 条 → 展开 >3 → 收起回 3；1440/1280/1024/768/390 两页全部无整体横向滚动 |
| 6 | 其他中心标签无丢失 | 9 个中心逐项 `toHaveText` 原标签清单（4/4/4/5/9/7/2/2/10 共 51 个一级标签）；每个中心 `.center-workbench` 可见；财务/AI 显示缓存提示；`CenterQuickSearch` 与 `global-doc-import-entry` 可见；AI 中心 `document-import` 标签面板挂载；`role=tab` 财务分析仍可用 |

### 7.2 实际执行的命令与结果

- `cd frontend && npm run build` → **成功**（vite 5.4.21，2492 modules，约 11s；本机默认 `%TEMP%` 下 esbuild 删除临时产物报 `Access is denied`，把 `TEMP/TMP` 指向工作区内 `.tmp-esbuild` 后稳定通过；这是本机临时目录权限/并发扫描的环境问题，不是代码错误）。
- `npx playwright test --config .tmp-uiux3-centers/playwright.config.mjs`（临时配置：`vite preview` 在 **5198** 端口 + 真实后端 8000 + 最新 `dist`；因 5173 被并行 agent 的预览/开发服务占用并会并发重建 `dist`，用独立端口避免互相干扰；临时配置与临时目录已删除、不提交）→ **6 passed（30.7s）**。等价的正式入口仍是 `npx playwright test e2e/uiux3-centers.spec.js`（默认配置 `playwright.config.js`，5173/baseURL 与真实后端）。
- 回归（同一临时 preview 配置）：`navigation-centers.spec.js`、`phase2-workspace.spec.js`、`decision-center.spec.js`、`role-nav.spec.js`、`mobile-layout.spec.js`、`visual-responsive.spec.js` 共 17 条 → 第一轮 **16 passed / 1 failed**；失败的是 `navigation-centers` 第 2 条在 `login` 等待用户名输入（截图为纯白页面，发生在并行 agent 重建 `dist` / 共享 dev server 崩溃窗口，非断言失败）；单独重跑 `navigation-centers.spec.js` → **2 passed（8.8s）**。
- 另做过人工 Playwright 探针（未提交）：确认 390/768/1024/1280/1440 Dashboard/Decision 无横向溢出；键盘菜单路径；Pinia 权限收回；被停用中心不再改写其他中心 URL；顶栏“AI 助手”→“智能文档导入”后 `ai-hub?tab=assistant → document-import`（修复 uiux3-shell 报告的回归，已回复其确认）。

### 7.3 截图（`docs/qa/UIUX_3_0/checks/`，均由新 spec 最终运行产出）

- `centers-production-collab-1440.png`：生产中心→生产协同，置顶 + 分组导航（`生产总览` 激活）。
- `centers-production-grouped-1440.png`：访问过分组标签后的状态（当前分组高亮 + 子标签显示）。
- `centers-workbench-collapsed-1440.png`：销售中心、工作台收起后的紧凑摘要条。
- `centers-center-cache-finance-1440.png`：财务中心、LRU 后缓存提示与选中标签。
- `centers-dashboard-1440.png`：Dashboard 分区/密度（fullPage）。
- `centers-decision-1440.png`：DecisionCenter 分区/密度（fullPage）。

## 8. 风险、限制与后续建议

1. **LRU 上限 5 的取舍**：超过 5 个不同标签后的最早标签会释放，未提交的表单/筛选会重置（界面提示行已说明；`data-cached-tabs` 可观测）。9/10 标签的中心（财务、AI、系统）里这是有意取舍；若产品希望更长保留或“有未保存内容禁止淘汰”，需增加脏状态跟踪与离开确认（本次未实现）。标签组件内部的弹窗表单在 KeepAlive 内会被保留，但被 LRU 淘汰的实例会销毁。
2. **依赖 MainLayout 的稳定 center key**：`BusinessCenterTabs` 内 KeepAlive 生效前提是 uiux3-shell 的 `MainLayout.contentCacheKey` 对 `?tab=` 变化保持稳定（当前实现已满足：按 route.name 的 10 个中心，key=path+非 tab query/hash+聚合版本）。若该逻辑被回退，页面功能、URL 正常但状态不保留。回归 E2E 覆盖“切 tab 后输入仍在/无重复请求”，可直接发现。
3. **权限/账号清理由运行期 Pinia 模拟验证**：E2E 权限回收直接改 `$pinia._s.get('user').user.permissions` 并派发 `erp:permissions-changed`（不改后端、不写 localStorage），覆盖组件清理路径；真实管理员在后台改角色后，下一次 `auth.me()/menus` 刷新 `userStore.user` 同样走 `availableTabs` → 清理路径（`permVersion` 变化时若用户对象未替换，需要刷新接口更新 permissions；本次未改 auth 流程）。
4. **生产协同内层标签无可直达 URL**：旧实现内层就没有 query 参数，本次保持（外层 `?tab=collab` 直达生产协同，内层再点分组）。如要支持 `?ptab=...` 直达，需要同步扩展 MainLayout key 的非 tab query 规则；未做以免影响外层 tab 约定。
5. **AiCenter 内部 4 个二级标签**仍是原有 `el-tabs lazy`，未纳入有限缓存；它们不是一级中心标签，切换会重新拉取对应模块（原行为）；本次仅修正重复标题/双层 padding + 预测标识。
6. **并发工作树**：测试期间其他 agent 同时修改 `tokens.css/main.css/MainLayout/SalesOrders/PurchaseOrders` 并重建 `dist`，共享 5173/测试目录导致过两次环境性失败（白屏/预览退出）。最终 6 条新 spec 在稳定 preview 上全过；建议合并前在空闲窗口用默认 `npm run build && npx playwright test e2e/uiux3-centers.spec.js` 再跑一次，并清理 `frontend/.tmp-*` 下各 agent 的临时目录。
7. **全局 `.card` 类**：当前工作树 `main.css` 没有全局 `.card` 规则（其他很多页面也在用 `.card`）。本次在 Dashboard / DecisionCenter 的 scoped CSS 里自行补齐了 `.card` 外观（背景/边框/圆角/阴影/内边距），避免依赖全局；若 uiux3-shell 后续补全局 `.card` 别名，两处局部样式可能重复但不会冲突，可再收敛。其它未涉及页面（如某些老页面的 `.card`）不在本批范围。
8. 本批未改 `tokens.css / main.css / MainLayout.vue / PageHeader.vue / SideNav.vue / EnterpriseSpreadsheetGrid / SpreadsheetFileIo / backend / routes / nav`；`PageHeader` 3.0 新 API 仅被 `BusinessCenterTabs` 以兼容方式使用（`#actions`、`#primary`、`#secondary`）。
