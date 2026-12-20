# 全角色权限感知标签 + 统一业务创建中心 + 入库单智能导入 交付总报告

## 1. 审计基线

- 最新 main：`1aa64a6ca918d3030b631d0b395524dccfae09d1`（Merge PR #101 release 1.5.3）；本分支 `feat/permission-aware-tabs-creation-center` 从 origin/main 创建。
- 开放 PR：仅 **#83**（`feat/pro-erp-open-api-ops`，DIRTY，未动）。
- 最近合并：PR #101（1.5.3 版本 bump，`1aa64a6`）、PR #99（BOM/RBAC/Excel 自定义/全局文档导入，`a14f09d`）、PR #100（UI/UX 3.0，`3bd249b`）。
- main 最近 CI：`50590641461`（1.5.3 merge 后触发），前两次合并 main CI `50588173696` / `50584817552` 成功；本分支 CI 以 PR 页面为准。
- 数据库迁移状态：本任务**不新增表/不改 schema**；沿用现有 ensure_schema 自动兼容（BOM 自定义字段三表来自已合并 PR #99）；入库导入写现有 `inbound_orders` / `inbound_items` 草稿，不改库存/不绕过确认过账。
- 复用现有架构：DocumentImport.vue、GlobalDocumentImportDrawer.vue、documentImportApi、backend doc_import registry/parsers/matching/validation/dispatcher/tasks、PR99 的最终有效权限 `effective_permissions`、UIUX3 的 CenterWorkbench/PageHeader/KeepAlive/TableToolbar，未重写 OCR 或第二套导航/表格。

## 2. 发现的问题与根因

| 问题 | 根因 |
|---|---|
| 顶部已开标签权限不一致 | tabsStore 单一 `erp.tabs` sessionStorage key，MainLayout 直接展示全部 tabs；恢复不按最终权限再过滤 |
| 切换账号残留页签/场景 | 全局 tabs key + 全局 KeepAlive key 不含 user_id；登出/切换不清理内存、仍可读旧 key |
| 无 dashboard:view 仍看到经营看板 | readTabs 无条件注入固定 HOME，不校验菜单/权限 |
| 菜单失败/空菜单仍显示全量 | MainLayout/CommandPalette fallback 到本地 base routes；router 直接读 localStorage erp_menu，网络失败保留旧账号快照，无账号代际/请求序号校验 |
| 内部标签越权 | 多数中心容器按中心页权限显示全部内部标签；ProductionCenter 16 标签全部没有独立 perm/permsAny；过滤口径分散 |
| 其他入口越权 | 侧栏收藏/最近访问/首页 quick 链/命令面板/AI 助手/MobileTabBar 只按 hasPerm 或未看后端菜单；远程搜索结果未按账号代际清理 |
| 快捷新建覆盖少、权限不一致 | nav.js 仅 6 个手工 QUICK_ACTIONS，写在顶栏下拉；无法表达手动/导入独立权限与支持原因 |
| 仓库入库入口看似不一致 | 审计结果：仓库操作员/仓库管理员模板均含 inbound:view+inbound:manage，Inbound.vue 新建按钮/API POST 均为 inbound:manage，无权限代码错配；真实差异是 **warehouse 操作员默认无 document:import**，所以只能手动入库、不能智能导入（安全按最终权限展示原因），管理员授权后即可用 |
| 入库单导入暂不支持 | doc_import registry 无 inbound 模块、context 标“暂不支持”、分类/匹配/校验/dispatcher 不支持入库草稿创建 |
| 并发权限刷新风暴 | CenterWorkbench 监听 403 事件自刷新形成 403→刷新→403；refreshMenu 请求序号语义使风暴下响应全被作废活锁 |

## 3. 实施内容

### 3.1 全系统权限感知标签与账号隔离

- `frontend/src/utils/centerPermissions.js`：统一路由/顶部页签/内部标签/工作台动作判定：最终有效权限 + 后端 /auth/menus 成功快照白名单（或显式 meta.legacy）+ 菜单已加载；空菜单/未加载 fail-closed；内部标签/页头动作无显式 perm/permsAny 视为无权。
- `stores/tabs.js`：账号隔离 `erp.tabs.{user.id}`；无 user_id 不读写旧全局 key；bindAccount/reconcile 登录/切换/登出清理恢复并过滤；被撤销页签移除并 bump versions 清 KeepAlive；固定 dashboard 仅在可访问时存在；合法筛选 query/草稿保留。
- `MainLayout.vue`：只展示经二次过滤的顶部页签；侧栏/模块只由后端菜单构建；区分加载中/加载失败可重试/成功空菜单/正常四态，空菜单不回退本地全量；当前页撤销 toast+跳首个可访问页；KeepAlive key 含 user_id。挂载单一 `<BusinessCreationCenter />` 替换旧 quick-create 下拉，移动端不堆按钮。
- `stores/user.js` / `router/index.js` / `router/helper.js`：menuStatus、menuOwnerId/menuUsable、账号代际、并发应用序号；丢弃旧账号/旧 token/过期响应；空菜单仍留在外壳显示明确空状态不渲染经营数据。
- `BusinessCenterTabs.vue` / `ProductionCenter.vue`：统一 helper 过滤；ProductionCenter 16 标签逐个补齐独立最终权限（已有后端权限代码），空组隐藏、当前撤销自动切首个可用、无可用空态；保留分组/键盘/限 5 缓存/滚动记忆/上下文导入。
- `SideNav`、`CommandPalette`、`CenterQuickSearch`、`CenterWorkbench`、`MobileTabBar`、`Dashboard`、`MyWorkbench`、`utils/nav.js`：统一口径过滤最近访问/收藏/全局搜索/命令面板/工作台待办/首页常用/移动端入口；修复收藏路径双斜杠；远程结果账号代际清理；修复 403 刷新风暴与 refreshMenu 活锁。
- `useCenterTabCache.js`：LRU touch 改同步 flush，权限过滤重算时缓存顺序立即一致。

### 3.2 统一业务创建中心与创建权限矩阵

- 新增 `backend/app/services/creation_center.py`：22 个真实业务创建动作注册表，按 `effective_permissions` 聚合多角色并集+用户级 allow−deny 动态算 `manual_allowed` / `import_allowed` / `denied_reason`；导入能力实时读取 doc_import registry；含权限矩阵生成 CLI。
- 新增 `GET /api/creation-center/actions`（backend/app/routers/creation_center.py + main.py 2 行）：只返回 allowed 动作，权限门禁过既有测试；前端 `creationCenterApi.actions()`。
- 新增 `frontend/src/components/creation/BusinessCreationCenter.vue` + `utils/creationCenter.js`：顶部唯一「新建」触发按钮 + 统一对话框；7 个业务领域分组、搜索业务类型/“智能文档导入”、最近/置顶/常用方式偏好按 user_id；A 手动新建走原业务页面 `?new=1` 原表单；B 智能文档导入调用现有 `openDocumentImport` 打 GlobalDocumentImportDrawer 并带 module/docType/center/context；无导入权限只显示手动+精确原因，无手动/无权限不显示；暗色/390px/键盘 Esc/自动聚焦；`/document-import` 菜单不可访问时 fail-closed 隐藏导入动作。
- 为 13 个真实业务子视图加 `useQuickCreate(openCreate)` 最小接入：Production(生产订单执行工作区)、Quotations、Inquiries、Returns（采购/销售 kind）、Outbounds、Transfers、Stocktakes、StockAdjustments、Bom、Suppliers、Invoices、Payables、Ledger；旧新建按钮与表单逻辑不变。22 个动作中 **20 个可手动两步内打开真实原表单**；`inventory_import` 仅导入；`receivable_payment` 因收款弹窗必须从客户应收行带入客户/余额、无独立选择器，明确标注未接入，不伪造入口。
- 仓库入库权限审计：未改默认角色/权限代码；新增 pytest 锁定模板/路由依赖/真实新建成功。仓库操作员手动可入库、无 document:import 只能看到导入禁用原因；管理员授权后可用。入库当前只有 inbound:view / inbound:manage 既有语义：manage 同时控制新建与确认入库（过账），未造重复审批键；其余单据审批/过账独立测试证明。
- 输出 `docs/reports/CREATION_PERMISSION_MATRIX.md`：22 业务 × 页面/手动/导入/审批/过账 × 16 类账号场景（15 模板+多角色+用户 grant/deny）。

### 3.3 智能文档导入深度整合 + 入库单导入

- 支持类型（真实 registry）：**支持 9 类** sales_order、quotation、purchase_order、supplier、customer、product、bom、inventory、**inbound（本任务新增）**；暂不支持并明确原因 6 类：outbound、return、receivable、payable、bank_statement、employee。
- 入库导入：registry inbound（permission=inbound:manage、document:view+document:import 同时要求），分类关键词采购入库/入库单/送货单/到货单；表头 inbound_no(可选)/inbound_type/supplier_name/purchase_order_no(可选)/warehouse_name/receipt_date/handler/remark；明细 sku/product_name/spec/unit/quantity/unit_price/tax_rate/batch_no/production_date/expiry_date/remark；供应商/商品/仓库精确匹配、不自动创建主数据、未匹配 error 待确认；单位换算基本数量、整数/数量>0/单价必填、税率区间、原料限制、批次商品必填批次、采购订单存在/同供应商/明细匹配校验；入库单号重复与文件内重复行 error；dispatcher 创建真实 InboundOrder(status=draft) + InboundItem 快照，不调用 apply_stock_change、不写库存、不确认；提交抢占防并发重复；撤销草稿、重试失败/原文件/历史沿用现有任务体系。
- InboundOrder 无 inbound_type/handler 独立列：原文/任务号/文件名写 ocr_raw 留痕+预览 warning，created_by 为导入账号；location_id=None 确认时走现有默认库位。无单号时每次新生成 RK 单号，跨文件去重需填单号。
- 前端 documentImportContext：warehouse 上下文按 registry status 动态说明 inbound 可选，去“暂不支持”；新增 inbound/warehouse_inbound 上下文；moduleAvailability 增 document:import 精确原因；DocumentImport.vue 展示供应商/采购订单/仓库/批次日期等字段并明确“仅创建草稿，需现有确认入库流程”。

## 4. 自动化验证

- 前端生产构建（最终接入 13 子视图 + 同步 LRU 修复后）：PASS（vite 11.00s）。
- 后端 pytest：
  - `test_tabs_access.py` 6 passed
  - `test_creation_center_registry.py` 7 passed；联跑 pr09_permission_matrix + feature_parity 12 passed；联跑 access_control 14 passed
  - `test_document_import_inbound.py + test_document_import_global.py + test_document_import_bom.py + test_document_import.py` 27 passed
- 前端单测：`node --test tests/unit/*.test.mjs` 13 passed。
- 前端 E2E（真实后端+fresh SQLite，无 mock 业务 API）：
  - `uiux-tabs-permission.spec.js` 4 passed（七角色标签矩阵、账号切换无残留/历史注入过滤、撤销权限页签/缓存版本/内部标签自动切换、空菜单/失败态）
  - `creation-center.spec.js` 8 passed（最终扩展 22 动作/20 手动后复跑：admin/sales/purchaser/warehouse 操作员/仓库管理员/多角色+用户 grant/staff/生产人员/财务/390px+暗色+键盘）
  - `document-inbound.spec.js` 3 passed（真实 XLSX/CSV 上传→预览→确认草稿、库存不变、重复文件/单号拦截、无权限 403、篡改 module 403、上下文预选）
  - `uiux3-shell.spec.js` 6 passed、`uiux3-centers.spec.js` 6 passed（与权限/创建中心整合后复跑；更新旧测试以单一新建入口，LRU 同步修复后通过）
  - 集成合并运行 27 tests：26 passed（上述 22 早期通过 + 修复 LRU 后 targeted passed + creation follow-up 8 passed）。
- 截图 38 张在 `docs/qa/PERMISSION_AWARE_CREATION/`：tags-* 18 张（各角色标签、撤销、切换、空菜单/失败），creation-* 8 张（admin/sales/purchaser/warehouse 操作员/warehouse 管理员导入/多角色/grant/staff 隐藏），inbound-import-* 12 张（全局/上下文上传、预览、确认、草稿详情、重复拦截、无权限）。

## 5. 交付 PR 与残余

- PR 目标 main，**不自动合并、不更新安装包、不创建 Release、不执行 Win7/Chromium108 专项**；通用前端构建/后端/桌面配置保留（main 已移除 Win7 jobs）。
- 残余说明（如实）：
  1. `receivable_payment` 手动新建未接入创建中心（需 Receivables 独立客户选择器），系统原页面功能保留；`inventory_import` 仅导入无手动。
  2. 入库没有独立 approve/post 权限代码，inbound:manage 同时控制新建与确认入库；按任务要求复用既有模型未新增重复权限；若要“创建与过账严格分离”需业务/权限模型升级。
  3. 非容器型页内 el-tabs（QualityCenter/AiCenter 等页面内部子 tab）仍受页面路由权限控制，不在中心容器标签清单。
  4. 部分页面内动作按钮仍是挂载时 v-perm（热撤销依赖 API 403+入口/标签更新）；个别辅助数据加载（warehouse Inbound 页 suppliers/all）后端 403 拒绝并已在 E2E 白名单记录。
  5. erp.nav.recent/favorites 仍是全局 localStorage，但展示已按当前账号最终权限/菜单过滤；页签存储已按 user_id 隔离。
  6. 导入只创建草稿不改变库存；真实 LLM/视觉 Key、真实手机摄像头未验；既有 SQLite audit_logs append-only 触发器回写 hash 的基线审计问题不在本任务范围（接口仍成功，建议另开修复）。
- 分报告：`P0_TAGS_ACCOUNT_ISOLATION_REPORT.md`、`UNIFIED_CREATION_CENTER_REPORT.md`、`INBOUND_DOCUMENT_IMPORT_REPORT.md`、`CREATION_PERMISSION_MATRIX.md`。
