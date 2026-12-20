# AI-ERP UI/UX 3.0 全局视觉统一与业务中心升级报告

## 1. 基线审计

- 最新 main：`5aaae3a`（Release 1.5.2 bump 后）；**PR #99 仍未合并**，因此本分支基于 main，不包含 PR #99 的 BOM 自定义/RBAC/全局文档入口改动。
- 开放 PR：`#99`（BOM/RBAC，CLEAN、未合并）、`#83`（Open API，DIRTY、未合并）；均未改动/合并/关闭。
- 最新 main CI run `50484497215` 为 failure（继承的 Release bump 后运行，未由本次任务修改）；本任务基线视觉 E2E 在 fresh SQLite + 当前 main 上通过。
- 现有能力保留复用：tokens.css 已有明暗主题/密度变量，MainLayout 已有全局搜索/快捷新建/主题密度/用户菜单，CenterWorkbench、PageHeader、BusinessCenterTabs、ProductionCenter 分组改造、ProTable/EnterpriseSpreadsheetGrid/SpreadsheetFileIo 均基于现有实现扩展，未新建第二套导航/表格/按钮系统。

## 2. 实施结果

### 2.1 全局设计规范与顶部工具栏（Batch 1–2）

- `tokens.css` 补齐页面 padding、section gap、card/panel/form/button/cell 语义间距，统一色/边框/阴影/焦点/on-primary/on-danger/布局令牌；完善 dark 主题 Element Plus overlay/fill/table border/popper/dialog/drawer 与派生色对比度。
- `main.css` 增加 `.erp-btn-primary/secondary/ghost/danger/table-action`、`.erp-btn-sm/lg`、`.erp-table-actions`、`.erp-stack/.erp-cluster/.erp-form-grid/.erp-panel`，统一按钮层级/表单/栈布局。
- `MainLayout.vue` 顶栏三区：左侧折叠+面包屑+模块，中间搜索+智能文档导入（现有 `/document-import` 路由与 `document:view`/菜单授权，不依赖未合并 PR #99）+快捷新建，右侧消息/AI/快捷主题/显示设置（主题+密度）/用户菜单。<=1320 搜索缩短、低频图标化；<=768 低频操作进入更多工具菜单，搜索与智能文档入口仍可达；保留所有原业务入口、aria-label、data-testid。
- PageHeader 3.0 向后兼容旧 props/slots，并支持 badge/meta/primary/secondary/more/compact；销售/采购/仓储中心采用统一页头与唯一实心主操作，旧 primary plain 操作降级为次级。
- KeepAlive 外层 key：中心路由按 path + 排除一次性 `tab`/`new` query + 聚合版本；普通页面/详情保持原 tabsStore.cacheKey。`utils/quickCreate.js` 改为 onMounted + watch query，解决已挂载中心内点页头快捷新建不打开表单的问题。

### 2.2 工作台、Dashboard、业务中心导航（Batch 3–4）

- ProductionCenter 16 个原标签全部保留：常用 `生产总览 / AI 智能排程 / 生产订单` 置顶，其余按 `生产执行 / 物料与 BOM / 设备与人员 / 分析与追溯` 四组菜单；`CenterGroupedTabs` 支持原生 button、role=menu/menuitemradio、方向键/Home/End/Esc/Enter、当前分组高亮；`?tab=orders|collab` 直达保留。
- BusinessCenterTabs 新增有限 LRU KeepAlive（最多 5 个标签）、按标签滚动位置恢复、账号切换清空缓存、权限收回/标签下线销毁不可用缓存；URL `?tab=` 合法值采纳，不可用值归一。
- CenterWorkbench 默认展示前 3 项待办，可展开更多/整块收起，按用户+中心持久化偏好；折叠时不请求待办计数；保留独立接口加载/错误/重试/权限。
- Dashboard 5 个语义区，核心 KPI 从 6 收敛为 4（今日待办仍然保留其余指标链接），AI 建议明确标“非预测”，真实数据独立标识；修复暗色 quick-item 硬编码白底。
- DecisionCenter 10 KPI 全保留，5 列紧凑布局；异常/决策闭环默认前 3 条可展开，预测整卡保留并明确 A 真实余额 / B、C 情景预测及“预测 · 情景模拟”标签。
- AiCenter 去掉与页头重复的 H1/双层 padding，需求预测标“预测 · 非实际销量”。
- 其余销售/采购/库存/仓储/财务等中心原标签均未删除（新 E2E 逐项核对 9 个中心清单）。

### 2.3 表格工具栏、抽屉/生命周期、表单（Batch 5–8）

- 新增公共 `TableToolbar.vue`：按能力/slots 动态显示搜索、筛选、高级筛选、重置、查询、导入/导出、刷新、更多；接入 ProTable、销售/采购订单页、EnterpriseSpreadsheetGrid 内置工具栏、SpreadsheetFileIo inline 工具栏。
- 采购订单行操作从 10 个平铺按钮收敛为 详情 + 常用主动作 + 更多（低频打印/到货进度/驳回/取消/删除仍保留权限/确认）；销售批量栏显示已选数量；表格工具栏显示选区格数/行列数。
- 新增 `DocumentLifecycle.vue`：销售/采购详情抽屉接入真实详情字段、审批记录、有权限时的审计日志与关联单据；无数据显示空态，不伪造节点/时间，不调用假接口。
- 关闭详情抽屉恢复 `main.content` 滚动位置；保留筛选条件。
- 销售复制表单/采购弹窗增加字段分组、必填标记、字段/明细就近错误、失败保留输入、loading、before-close/beforeunload 未保存保护。
- EnterpriseSpreadsheetGrid 保留虚拟滚动/列设置/粘贴/撤销/校验；显式导入 Element Plus 控件，保证独立 benchmark fixture 无全局注册也能跑。5000 行基准：首屏 19.7ms，DOM 216 cells/36 rows，粘贴 30000 cells 500.1ms，撤销 59.8ms，平均滚动帧 17.0ms。
- 多分辨率 1920/1600/1440/1366/1280：工具栏 flex-wrap/min-width:0，深色令牌对比度检查通过，无整体横向溢出。

### 2.4 多分辨率与视觉截图

- 新增 `frontend/e2e/uiux3-visual.spec.js`：11 个页面（Dashboard、DecisionCenter、AiCenter、SalesCenter、PurchaseCenter、InventoryCenter、WarehouseCenter、ProductionCenter、FinanceCenter、BOM 中心、系统管理中心）× 5 分辨率（1920×1080、1600×900、1440×900、1366×768、1280×800）+ 6 个深色关键页；检查标题可见、整体 `scrollWidth - innerWidth <= 1`，保存真实运行截图。
- 修改前：`docs/qa/UIUX_3_0/before/`（61 张）；修改后：`docs/qa/UIUX_3_0/after/`（61 张）；组件专项实机截图：`docs/qa/UIUX_3_0/checks/`（30 张，涵盖顶栏壳/主题/生产分组/工作台/详情生命周期/表单）。
- 修改前基线跑于本次实现之前（同一脚本、fresh SQLite、真实后端）；修改后截图在最终代码上复跑生成。

## 3. 验证结果

- `npm run build`（工作区本地 TEMP 规避 Windows esbuild 临时清理 EACCES）：**PASS**
- `uiux3-shell.spec.js`：**6/6 PASS**（顶栏三区/多宽度/无溢出、智能文档可达、主题密度/深色浮层、PageHeader 按钮层级、对比度、390 手机菜单收纳、KeepAlive 外壳实例）
- `uiux3-centers.spec.js`：**6/6 PASS**（生产 16 标签分组、键盘菜单、KeepAlive 输入/滚动保留与 LRU、URL 前进后退/权限清理、工作台 3 项/偏好/折叠不发请求、Dashboard/DecisionCenter 分区/真实预测、其他 9 中心标签不丢失）
- `uiux3-tables.spec.js`：**7/7 PASS**（工具栏分组/列设置筛选、5000 行虚拟滚动/查找/编辑/撤销、录入工作区四分辨率/深色、销售详情生命周期/筛选滚动保持、采购详情、行操作收敛/批量/权限、复制表单必填/错误/loading/离开保护）
- `uiux3-visual.spec.js`：**2/2 PASS**（多分辨率 55 张 + 深色 6 张）
- 最终集成定向回归：`uiux3-shell + uiux3-tables + hybrid-sales` **15 passed**；`uiux3-centers + uiux3-visual` **8 passed**（fresh SQLite）
- 组件 agent 既有回归抽样：hybrid-bom、hybrid-virtual-scroll、hybrid-excel-io、hybrid-purchase、phase2-workspace **10 passed**；navigation-centers / phase2-workspace / decision-center / role-nav / mobile-layout / visual-responsive 抽样通过。
- 合并后修复：`SalesCenter` 页头“新建销售订单”与 SalesOrders 内按钮重复导致 hybrid-sales strict mode；统一为 PageHeader 唯一主按钮，并把 quickCreate query 变化改为已挂载中心内监听，不改原测试断言。
- 本报告不宣称已跑完全部后端 pytest；后端未改，最终 CI 结果以 PR 页面为准。

## 4. 兼容性与未完成事项

### Win7 / Chromium108 专项清理

- 当前 main 的 CI 仍含 `backend-win7`、`frontend-win7` 与 release 的 `win7` job；本分支已安全移除这些专项 job，保留 `backend`、`frontend`、`desktop-config`（改名桌面端配置检查）、`e2e`。
- `frontend/package.json` 移除 `build:win7`/`check:win7`，`vite.config.js` 移除 chrome108/win7 分支；`desktop/scripts/check-runtime-config.mjs` 改为只校验现代 Electron 45.7.0 配置。未删除通用后端/前端/E2E/权限测试。
- 因同时基于 main，与 PR #99 的同类 CI 清理文件存在重叠；合并前按 UIUX 任务书与 PR #99 约定合并处理，两者都保持 Win7 不再作为验收条件。

- PR #99 仍未合并：本分支独立基于 main `5aaae3a`；PR #99 的 BOM 自定义字段/视图、全局文档导入抽屉、RBAC 增强不在本次 diff；合并时需人工处理与 PR #99 的 MainLayout/BusinessCenterTabs/PageHeader/SideNav/网格等重叠文件冲突，勿直接覆盖任一方能力。
- CommandPalette.vue 不在本次可编辑范围，仍有硬编码白色背景，深色主题下全局搜索面板可读性建议后续替换令牌。
- 未使用 PageHeader 的旧页面不会自动获得新页头结构；本次仅销售/采购/仓储等已改造中心接入主/次操作层级；需后续逐步迁移。
- KeepAlive LRU 上限 5；超过的早先标签未保存表单/筛选可能被淘汰（界面有缓存提示），未实现强制禁止淘汰未保存数据。
- 生命周期时间线依赖真实审批/审计日志；本机测试 `/api/audit-logs/summary` total=0 时使用真实详情字段回退；真实有审计数据的环境仍需人工复核审计来源分支。
- 表格复制表单/采购弹窗有未保存保护；更深层复杂工作空间原有校验保留但未逐一新增 beforeunload；未删除任何业务字段/API/权限。
- 视觉截图仅证明当前真实测试数据/主题在这些分辨率的布局无整体横向溢出与关键文字对比度，不代替全量业务回归。
- 未更新安装包、未创建 Release、未执行 Win7/Chromium108 专项测试。
