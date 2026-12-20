# P0 统一业务创建中心 · 创建权限矩阵 · 仓库入库权限审计报告

> 工作树：`ai-erp-phase2` 分支 `feat/permission-aware-tabs-creation-center`（基线 main `1aa64a6`）。
> 未 commit / push / 切换分支，未改安装包 / Release。
> 共享工作树并发说明：`MainLayout.vue`、`stores/user.js`、`BusinessCenterTabs.vue`、`utils/nav.js`、`doc_import`、`DocumentImport*` 由其他 agent 修改；本任务未编辑这些文件。
> 后续授权补充（集成验收后）：lead 授权把已有真实新建表单的业务子视图做最小增量接入 `?new=1`；本轮修改了 13 个业务视图（仅加 `useQuickCreate` / Returns 的 `kind` 选择），仍未改 `MainLayout.vue`、`stores/tabs.js`、`BusinessCenterTabs.vue`、`ProductionCenter.vue`。

## 1. 交付物

| 类型 | 文件 | 说明 |
|---|---|---|
| 后端服务 | `backend/app/services/creation_center.py` | 真实创建动作注册表；按最终有效权限计算手动/导入可用性与拒绝原因；权限矩阵生成器（`python -m app.services.creation_center --write`） |
| 后端接口 | `backend/app/routers/creation_center.py` | `GET /api/creation-center/actions`，只返回 `allowed=True` 的动作 |
| 路由挂载 | `backend/app/main.py` | 仅新增 `creation_center` import 与 `app.include_router(creation_center.router)`（2 行，见 `git diff backend/app/main.py`） |
| 前端主组件 | `frontend/src/components/creation/BusinessCreationCenter.vue` | 自包含：顶栏唯一「新建」触发按钮 + 统一创建对话框（已由 p0-tabs-access 挂载到 MainLayout `.topbar-center`，替换旧快捷新建下拉） |
| 前端 helper | `frontend/src/utils/creationCenter.js` | 按 `user_id` 隔离的 localStorage 偏好（最近使用 / 常用置顶 / 记住常用方式）、搜索过滤、分组、`openBusinessCreationCenter(key)` 轻量集成入口 |
| 前端 API | `frontend/src/api/index.js` | 仅在文件末尾新增 `creationCenterApi.actions()`（4 行） |
| 业务视图接入（后续增补） | `Production.vue`、`Quotations.vue`、`Outbounds.vue`、`Returns.vue`、`Transfers.vue`、`Stocktakes.vue`、`StockAdjustments.vue`、`Inquiries.vue`、`Bom.vue`、`Suppliers.vue`、`Invoices.vue`、`Payables.vue`、`Ledger.vue` | 各在现有 `openCreate` 后加 `useQuickCreate(openCreate)`；`Returns.vue` 另加 `openCreateFromQuick` 按 `query.kind=sales/purchase` 切换退货类型；`Payables.vue` 复用 `openPay()`（无行时也带供应商选择）；每文件 +2~13 行，未改业务逻辑与原按钮 |
| 后端测试 | `backend/tests/test_creation_center_registry.py` | 7 个 pytest：注册表字段/过滤、仓库两角色、入库真实新建、审批/过账独立、多角色并集、通配账号被 deny 收回、doc_import registry 实时值、矩阵生成 |
| 前端 E2E | `frontend/e2e/creation-center.spec.js` | 8 个真实后端多账号场景（不 mock），自动创建/清理 `ccx_` 测试账号 |
| 权限矩阵（实际计算） | `docs/reports/CREATION_PERMISSION_MATRIX.md` | 15 个初始角色模板 + 多角色 + 用户级 grant/deny 共 18 个账号场景，由真实 `effective_permissions()` 计算生成 |
| 截图 | `docs/qa/PERMISSION_AWARE_CREATION/creation-*.png` | 8 张关键账号截图（见 §7） |

**未改动的关键文件（审计结论）**：`backend/app/permissions.py`、`backend/app/services/access_control.py`、`backend/app/routers/inbounds.py`、`frontend/src/layouts/MainLayout.vue`、`frontend/src/stores/tabs.js`、`frontend/src/views/ProductionCenter.vue` / `BusinessCenterTabs.vue`、`frontend/src/views/DocumentImport.vue`、`DocumentImport*`、`doc_import` 后端服务。

## 2. 真实创建流程与权限审计（未虚构业务）

审计方法：逐一核对 (a) 后端 router 的真实 POST/状态接口及其 `require_perm`；(b) 前端业务页 `v-perm` / `hasPerm` 按钮与 `useQuickCreate` 是否消费 `?new=1`；(c) `doc_import.registry.MODULES` 的 `supported/permission`；(d) `DEFAULT_ROLE_TEMPLATES` 与 `effective_permissions` 实际结果。

### 2.1 现有创建动作（22 个真实业务）

> 覆盖更新：按 lead 后续授权，给已有真实新建表单的 13 个业务子视图补了 `useQuickCreate(openCreate)`；当前 22 个真实动作中 **20 个支持手动新建（全部由 `?new=1` 打开原表单/工作区）**、1 个仅支持智能导入（`inventory_import`）、1 个暂未接入手动（`receivable_payment`，登记收款弹窗只能从应收客户行进入）。

| 业务（key） | 创建接口权限 | 目标页面/访问权限 | 现有 `?new=1` 打开原表单 | 智能导入模块/权限（实时） | 审批权限 | 过账/确认权限 |
|---|---|---|---|---|---|---|
| 销售订单 `sales_order` | `sales:manage` | `/sales-orders` → `sales-center?tab=orders`，`sales:view` | ✅（`useQuickCreate` → 销售订单表格录入工作区） | `sales_order` / `sales:manage` | `sales:approve` | `sales:approve`（确认订单/库存） |
| 销售报价 `quotation` | `quote:manage` | `/quotations` → `sales-center?tab=quotes`，`quote:view` | ✅（`Quotations.vue` → 原报价弹窗） | `quotation` / `quote:manage` | — | — |
| 销售退货 `sales_return` | `return:manage` | `/returns` → `sales-center?tab=returns`，`return:view` + `sales:view` | ✅（`Returns.vue` → 原退货工作区；`kind=sales` 默认） | `return`（暂不支持） | `return:approve` | `return:manage` |
| 采购订单 `purchase_order` | `purchase:manage` | `/purchase-orders` → `purchase-center?tab=orders`，`purchase:view` | ✅（→ 采购订单表格录入工作区） | `purchase_order` / `purchase:manage` | `purchase:approve` | `purchase:receive`（确认入库） |
| 采购退货 `purchase_return` | `return:manage` | `/returns`，`return:view` + `purchase:view` | ✅（`?new=1&kind=purchase` → 退货工作区切到采购退货） | `return`（暂不支持） | `return:approve` | `return:manage` |
| 采购申请 `requisition` | `requisition:manage` | `/requisitions` → `purchase-center?tab=requisitions`，`requisition:view` | ✅ | 无导入通道 | `requisition:approve` | — |
| 采购询价 `inquiry` | `purchase:manage` | `/inquiries` → `purchase-center?tab=inquiries`，`purchase:view` | ✅（`Inquiries.vue` → 原询价弹窗） | 无导入通道 | — | — |
| 入库单 `inbound` | `inbound:manage` | `/inbounds` → `warehouse-center?tab=inbounds`，`inbound:view` | ✅（→ 入库单表格录入工作区） | `inbound` / `inbound:manage`（由 doc_import agent 启用，实时读取） | —（无审批环节） | `inbound:manage`（确认入库，现有 API 语义） |
| 销售出库单 `outbound` | `outbound:manage` | `/outbounds` → `sales-center?tab=outbounds`，`outbound:view` | ✅（`Outbounds.vue` → 出库单工作区） | `outbound`（暂不支持） | `outbound:approve` | `outbound:manage` |
| 库存调拨 `transfer` | `transfer:manage` | `/transfers` → `warehouse-center?tab=transfers`，`transfer:view` | ✅（`Transfers.vue` → 调拨单工作区） | 无 | `transfer:approve` | `transfer:manage` |
| 库存盘点 `stocktake` | `stocktake:manage` | `/stocktakes` → `warehouse-center?tab=stocktakes`，`stocktake:view` | ✅（`Stocktakes.vue` → 原新建盘点弹窗） | 无 | `stocktake:approve`（差异审批，带审批规则时） | `stocktake:manage` |
| 库存调整 `stock_adjustment` | `inventory:adjust` | `/stock-adjustments` → `warehouse-center?tab=adjustments`，`inventory:view` | ✅（`StockAdjustments.vue` → 调整单工作区） | 无 | — | `inventory:adjust` |
| 库存期初/库存导入 `inventory_import` | —（仅导入） | `/inventory` → `inventory-center`，`inventory:view` | — | `inventory` / `inventory:adjust` | — | — |
| 生产订单 `production_order` | `production:manage` | `/production` → `production-center?tab=orders`，`production:view` | ✅（`Production.vue` → 生产订单执行工作区） | 无 | — | `production:manage`（下达/领料/完工） |
| BOM `bom` | `bom:manage` | `/boms` → `bom-center?tab=list`，`bom:view` | ✅（`Bom.vue` → BOM 主从工作区） | `bom` / `bom:manage` | `bom:manage`（提交/审核通过） | — |
| 商品档案 `product` | `product:manage` | `/products`，`product:view` | ✅ | `product` / `product:manage` | — | — |
| 客户档案 `customer` | `customer:manage` | `/customers` → `partner-center?tab=customers`，`customer:view` | ✅ | `customer` / `customer:manage` | — | — |
| 供应商档案 `supplier` | `supplier:manage` | `/suppliers` → `partner-center?tab=suppliers`，`supplier:view` | ✅（`Suppliers.vue` → 原供应商弹窗） | `supplier` / `supplier:manage` | — | — |
| 发票登记 `invoice` | `invoice:manage` | `/invoices` → `finance-center?tab=invoices`，`invoice:view` | ✅（`Invoices.vue` → 原「登记发票」弹窗） | 无 | — | — |
| 收款登记 `receivable_payment` | `finance:manage` | `/receivables` → `finance-center?tab=receivables`，`finance:view` | ❌ 未接入（弹窗无独立客户选择器，仅从应收客户行进入） | 无 | `payable:approve`（现有收款审核接口使用该键） | `finance:manage` |
| 付款登记 `payable_payment` | `payable:manage` | `/payables` → `finance-center?tab=payables`，`payable:view` | ✅（`Payables.vue::openPay()` → 原「登记付款」弹窗） | 无 | `payable:approve` | `payable:manage` |
| 手工凭证 `voucher` | `ledger:manage` | `/ledger` → `finance-center?tab=ledger`，`ledger:view` | ✅（`Ledger.vue::openVoucherWorkspace` → 手工记账凭证工作区） | 无 | — | `ledger:manage` |

说明：
- 「生产费用」没有独立的新建入口/单据类型，只存在于生产订单详情内（`POST /production-orders/{id}/expenses`，`production:manage`），因此不虚构「费用单」动作；财务凭证登记为真实存在的 `voucher`。
- 审批与过账列是现有后端真实权限键（来自 `approval_flow.DEFAULT_PERMISSIONS` / 各 router 检查）；`—` 表示该业务当前没有该环节或未声明独立权限。完整 22 行动作定义见 `docs/reports/CREATION_PERMISSION_MATRIX.md` §2。

### 2.2 仓库入库权限不一致审计与根因

**审计事实（逐层核对）**

1. 后端：`POST /api/inbounds`、`PUT /api/inbounds/{id}`、`POST /api/inbounds/{id}/status`（confirm/cancel）、`DELETE /api/inbounds/{id}` 均为 `require_perm("inbound:manage")`；`GET /api/inbounds`、详情、打印为 `require_perm("inbound:view")`（`backend/app/routers/inbounds.py`）。
2. 角色模板：`services/access_control.py::DEFAULT_ROLE_TEMPLATES["warehouse"]` 与 `["warehouse_manager"]` 均含 `inbound:view` + `inbound:manage`（`warehouse_manager` 由 `ROLE_DEFINITIONS["warehouse"]["permissions"]` 并集而来）；`ROLE_DEFINITIONS["warehouse"]` 同样含 `inbound:manage`。
3. 页面/按钮：`views/Inbound.vue` 的「新建入库单」为 `v-perm="'inbound:manage'"`；`InboundEntryWorkspace.vue` 的 `canManage = hasPerm('inbound:manage')`、保存草稿/确认入库按钮同口径；`WarehouseCenter.vue` 的「登记入库」动作与 `nav.QUICK_ACTIONS` 也是 `inbound:manage`。
4. 因此，**仓库操作员（warehouse）与仓库管理员（warehouse_manager）的手动入库新建入口与后端权限在当前代码中是一致的**（本任务用 pytest 锁定，并用 E2E 以真实 `warehouse` 角色点开创建中心「手动新建入库单」→ 打开真实入库工作区）。未发现需要修改默认权限键的「新建入口有、API 无权限」缺陷；**未修改 `permissions.py` / `access_control.py`**（避免与 tabs agent 并发修改冲突）。
5. 审计发现的真实差异/风险点：
   - **智能文档导入的默认权限差异**：`warehouse_manager` 模板包含 `document:import` + `document:view`，`warehouse`（仓库操作员）模板只有 `document:view`、没有 `document:import`。当 doc_import agent 启用 `inbound` 导入后，仓库管理员可见「入库单：手动新建 + 智能文档导入」；仓库操作员只有手动新建，创建中心对其智能导入卡显示禁用原因「当前账号无智能文档导入权限（document:import）」。本次未擅自扩大仓库操作员默认权限（与最小权限及「采购人员不得获得采购管理外权限」一致）；管理员可在「角色权限」中按需授予 `document:import`。
   - **入库没有独立审批/过账权限键**：现有 `inbound:manage` 同时控制新建、修改、确认入库（过账）与取消。因 `inbounds.py` 属于其他 agent 负责的 inbound API 且任务明确不编辑，本任务**没有新增 `inbound:approve`/`inbound:post` 或修改状态机**；创建中心把 `requiresConfirm=true`、`postPermission="inbound:manage"` 如实标注，不把创建权限伪装成独立过账权限。其他业务（采购订单 `purchase:manage` vs `purchase:approve` vs `purchase:receive`、销售订单 `sales:manage` vs `sales:approve`、调拨 `transfer:manage` vs `transfer:approve`、盘点 `stocktake:manage` vs `stocktake:approve`、库存调整 `inventory:view` vs `inventory:adjust`）已用 pytest 证明「有创建/提交权限但没有审批/过账权限时 403」。
   - **入库导入与手动新建在注册表中分别计算**：`inbound` 动作 `manual_allowed` 只取决于 `inbound:manage` + `inbound:view`；`import_allowed` 取决于 doc_import registry 的 `supported`/`permission` + `document:view` + `document:import`。仓库操作员不会因为启用导入而丢失手动新建，仓库管理员在导入临时关闭时仍保留手动新建并看到真实关闭原因（pytest 用 monkeypatch registry 验证）。
   - **`?new=1` 接入范围（集成验收后已按 lead 授权补齐）**：最初全仓库只有 6 个视图（`SalesOrders`/`PurchaseOrders`/`Requisitions`/`Products`/`Customers`/`Inbound`）消费 `?new=1`；本轮给 13 个业务子视图的现有 `openCreate` 函数补了 `useQuickCreate`（`Returns.vue` 通过 `query.kind=sales|purchase` 切到正确的退货工作区；`Payables.vue` 的 `openPay()` 无行时也有独立供应商选择；`Ledger.vue` 打开的是现有手工记账凭证工作区）。现在 22 个真实动作中 **20 个手动新建可经 `?new=1` 打开原表单/工作区**、1 个仅导入（`inventory_import`）、唯一未接入手动的是 `receivable_payment`（登记收款弹窗需要从应收客户行带入客户与余额，没有独立客户选择器，不能安全用空客户表单伪造入口，故 `manualSupported=false` 并在报告保留原因）。未接入的业务不会显示假「新建」入口。

### 2.3 最终有效权限与拒绝原因计算（唯一权威在后端）

`services/creation_center.build_payload(db, user)`：

1. `effective = access_control.effective_permissions(db, user)` —— 主角色 + `UserRoleBinding` 角色权限并集 + 未过期用户级 allow − 用户级 deny；deny 优先（含通配角色，存在 deny 时枚举 `ALL_PERMISSIONS - deny`）。
2. 手动：`manual_allowed = manualSupported && has(manualPermission) && all(accessPermissions)`；拒绝原因逐项给出（缺创建权限 / 缺目标业务页面访问权限 / 未接入 `?new=1`）。
3. 导入：从 `doc_import.registry.module_meta(module)` **每次请求实时读取** `supported`、`permission`、`reason`；`import_allowed = supported && has(permission) && has(document:view) && has(document:import)`；拒绝原因按「缺全局导入权限 / registry 未支持或关闭原因 / 缺模块权限」优先级返回。
4. 动作级 `allowed = manual_allowed || import_allowed`；`denied_reason` 仅在不可用时非空。接口只返回 `allowed=True` 的动作，**无权业务类型不返回、搜索无从暴露**。
5. 每个返回项含：`key,label,icon,center,group,description,manualRoute,query,manualPermission,accessPermissions,draftSupported,requiresApproval,requiresConfirm,quickCreate,approvePermission,postPermission,manualSupported,manual_allowed,manual_denied_reason,manualPermissionLabel,importSupported,importModuleDocType,importPermission,import_module_label,import_allowed,import_denied_reason,import_reason,allowed,denied_reason`。
6. 路由声明：`GET /api/creation-center/actions` 使用 `require_any_perm(*CREATION_CENTER_ENTRY_PERMISSIONS)`（由 `ACTIONS` 的手动权限 + `doc_import.registry.MODULES` 的模块权限 + `document:view` 动态汇总的现有权限键）通过 `test_pr09_permission_matrix.py` 的声明式权限门禁；它只作为入口门槛，实际返回哪些动作仍由 `build_payload` 按最终有效权限逐项过滤。默认 15 个角色模板与普通员工（有 `document:view`）均可获得 200（无动作时为 `[]`）。

## 3. 前端 `BusinessCreationCenter`

- **单一入口**：组件自包含顶栏主按钮「新建」（`data-testid="creation-center-trigger"`，`aria-label="新建"`、`aria-haspopup="dialog"`）；旧 topbar 快捷新建下拉与移动端工具菜单中的快捷新建项由 tabs agent 移除。窄屏（≤768px）按钮变为仅图标，仍可用。
- **触发显隐**：需同时满足 (a) `userStore.menuUsable`（后端 `/auth/menus` 最终菜单快照就绪，tabs agent 的 `centerPermissions.isMenuUsable`）；(b) 后端返回至少一个当前可用动作：手动动作需 `canAccessLocation(userStore, manualRoute)` 命中菜单白名单，导入动作需 `action.import_allowed` 且 `canAccessLocation(userStore, '/document-import')`（与 MainLayout 顶栏导入按钮同口径）——空菜单快照 `menu: []` 会 fail-closed 隐藏入口；否则完全不渲染入口（当前 `quality`/`quality_manager`/`staff` 为 0 动作 → 隐藏，不泄露无权类型）。账号/令牌/权限版本/菜单变化会清空旧列表并重新拉取，过期响应丢弃。
- **统一对话框**：`el-dialog`（`class="creation-center-dialog"`，宽度 `min(1060px, 95vw)`，top 5vh）；左侧搜索 + 按 7 个领域（销售/采购/仓储/库存/生产/基础资料/其他）分组列表；右侧当前业务详情 + 手动新建 / 智能文档导入两张模式卡（A/B）。每项显示 `手动`/`导入` 标签；不可用模式显示禁用按钮与后端返回的原因/所需权限。
- **搜索**：同时支持业务名称/分组/说明/key 与关键词「智能文档导入 / 导入 / import」；空白分词 AND 匹配；搜索「智能文档导入」只匹配当前账号可见动作中 `importSupported || import_allowed` 为真者（有导入通道/权限；仅手动或无导入通道的动作如销售退货/调拨不会误命中；无权动作永远不会被搜索命中）。无结果给出空状态。
- **手动新建**：点击后记录偏好并 `router.push({ path: action.manualRoute, query: action.query })`（`?new=1`，由原业务页 `useQuickCreate` 消费并打开原表单，随后清理 query 中 `new`）。现有 query 例如 `/sales-orders?new=1` → `/sales-center?tab=orders&new=1`，`/inbounds?new=1` → `/warehouse-center?tab=inbounds&new=1` 等；E2E 通过 history 拦截证明中间 URL 含正确 `tab` + `new=1`，最终 URL 去掉 `new` 且真实表单可见。
- **智能文档导入**：点击后记录偏好、关闭创建对话框、通过现有 `openDocumentImport({ module, docType, center, label, source:'creation-center' })` 派发 `erp:document-import-open`；`GlobalDocumentImportDrawer` 打开现有 PR99 抽屉并预选 module/docType，带「仓储中心」等上下文标签；未改动 `DocumentImport*`/`documentImportContext.js`。仅当后端 `import_allowed=true` 时才可点击。
- **偏好（localStorage，仅偏好、不存业务数据）**：key 为 `erp.creationCenter.prefs.<user.id>`（仅后端 user_id；无 id 时 anonymous）；内容 `{ lastActionKey, recent[≤8], favorites[≤12], preferredModes{key: 'manual'|'import'} }`。支持最近使用、常用置顶（星标）、记住上次方式（详情模式卡「上次使用」并优先排序）、无偏好时全量分组 / 有常用时其余低频动作折叠在「展开全部业务类型（N）」按钮后；搜索时忽略折叠。E2E 验证：授权员工置顶/使用销售订单后，切到多角色账号看不到其常用记录；两账号偏好分别存于各自 key；清登录态不清偏好时仍按 user_id 隔离。
- **键盘/主题/窄屏**：对话框打开后搜索框自动聚焦；Enter 选中首个匹配，Tab 可逐项导航，Esc 关闭；明暗主题全部使用 `--erp-*` token（`data-theme=dark` 下验证通过）；390px 宽度下弹层宽度 ≤390px 且可选择动作（E2E 覆盖）。
- **页面内接入点 / 后续**：
  - 任意业务中心页/页头按钮可调用 `openBusinessCreationCenter(actionKey)`（来自 `frontend/src/utils/creationCenter.js`）打开全局中心并预选业务，或直接读取 `creationCenterApi.actions()` 的 `manual_allowed` / `import_allowed` 自行渲染「手动 / 导入」下拉项；`action.centerPermissions` 由后端计算，前端不要重新用权限键推断。
  - 已接入的 13 个业务子视图见 §1；剩余只有 `Receivables.vue` 的「登记收款」弹窗没有独立客户选择器（仅从应收客户行进入），要接入需为它加客户选择器/独立 `openCreate`，本轮未强行伪造。`ProductionCenter.vue` 的生产协同 tab 另有自己的协同新建交互，本轮未改；创建中心的「生产订单」走 `/production` → `ProductionHub` 的 `orders` tab（`Production.vue` 的真实生产订单执行工作区）。
  - 若后续要让仓库操作员使用智能导入：在角色模板为 `warehouse` 授予 `document:import`（或给用户级 allow）；创建中心无需改代码，`import_allowed` 会随最终有效权限/registry 自动变化。

## 4. 测试与证据

### 4.1 后端 pytest

命令：`cd backend && python -m pytest tests/test_creation_center_registry.py -q`

最近一次结果：**7 passed**（53.46s；含真实 TestClient + 临时 SQLite + 登录 API）。另与既有 `test_pr09_permission_matrix.py`、`test_feature_parity.py` 联跑通过（12 passed）。

覆盖：
1. admin 注册表只返回允许动作、必填字段齐全：22 个真实动作中 21 个可见（仅 `receivable_payment` 无手动入口且无导入通道）；`quotation`/`purchase_return`/`transfer`/`stock_adjustment`/`production_order`/`voucher` 等全部已接入手动并返回；`quotation` 手动+导入均可用；`purchase_return` 的 query 含 `kind=purchase`；`inventory_import` 仅导入；`inbound` 与 doc_import registry 实时 supported 一致。
2. 普通员工注册表为空；直接 `POST /api/inbounds` 403；用户级 grant `sales:view/sales:manage/document:import` 不重新登录立即出现 `sales_order`（手动+导入）；再 deny `sales:manage`（allow 与 deny 同时存在）立即消失且创建 API 403。
3. 仓库两角色：路由依赖 `POST /api/inbounds` 与 `/status`=`inbound:manage`、`GET /api/inbounds`=`inbound:view`；两类模板均含 `inbound:view+manage`；采购模板不含 `inbound:manage`/`purchase:receive`/`purchase:approve`；真实 `warehouse` 与 `warehouse_manager` 令牌均成功新建入库草稿；用户级 deny `inbound:manage` 后注册表消失 + API 403，allow 恢复。
4. 创建/审批/过账独立：`purchaser` 可创建、提交采购订单，但 `approve` 403；`quality` 只有 `inventory:view`，对管理员创建的库存调整单 `post` 403。
5. 多角色（`quality` + 绑定 `warehouse`）权限并集：出现 `inbound`（仅手动，因两角色都无 `document:import`）；`sales:view` 不带来 `sales_order` 新建；新建的 admin 角色账号被用户级 deny `inbound:manage` 后动作消失且入库 API 403，但 `sales_order` 等其他动作仍在（deny 精确收回，不破坏通配）。
6. monkeypatch `doc_import.registry.MODULES["inbound"].supported=False` + reason：入库手动仍可用，导入关闭并原样返回 reason；恢复 supported 后导入恢复。
7. `build_matrix_markdown(api.session())` 输出包含真实角色/多角色/用户级 grant/deny 行。

### 4.2 前端 E2E（真实后端 + 真实 Vite 前端，无 mock）

命令（本次为隔离临时 SQLite + 独立端口 5191/8011，临时 Playwright/Vite 配置未写入工作树，运行后已删除）：
`cd frontend && npx playwright test -c <临时隔离配置>`
结果：**8 passed**（扩展接入后最近一次约 1.0m，8 passed）。同一 spec 可直接以项目默认 `npx playwright test e2e/creation-center.spec.js` 方式运行（测试使用独立 `ccx_` 账号并在 afterAll 清理；本次未在共享 dev DB 上重复跑）。

覆盖：
1. admin：顶栏仅一个 `creation-center-trigger`，无旧 `topbar-quick-create`/`.create-btn`；UI 动作 key 与后端 API 完全一致（21 个；仅 `receivable_payment` 不在内）；7 个领域分组（含「其他」）标题可见；sales_order 手动+导入按钮；搜索「智能文档导入」结果=当前账号 `importSupported` 动作集合；搜索「入库」命中入库（并命中采购订单说明）；无结果空态。
2. 销售（`ccx_sales`, role sales）：后端/UI 为 `customer/quotation/sales_order/sales_return`；搜索「入库/采购」空态且无 inbound DOM；搜索「智能文档导入」仅 `customer/quotation/sales_order`（销售退货退货导入暂不支持，不会误命中）；`quotation` 手动+导入均可用；`sales_return` 手动可用、导入禁用且原因含「退货」；`customer` 手动+导入；点击 `sales_order` 手动 → history 记录 `/sales-center?tab=orders&new=1` → 最终无 `new` 且真实「销售订单」表格录入工作区可见（保存草稿/客户字段）；星标 + 使用后重开中心「常用与最近」「置顶」「上次使用」生效，localStorage 偏好含 favorites/recent/preferredModes。
3. 采购（`ccx_buyer`, role purchaser）：`inquiry/purchase_order/purchase_return/requisition/supplier` 五个手动动作可用（采购订单/供应商还带导入）；inbound/sales_order/product 不在列表；搜索「入库」不出现 inbound 且仅命中采购订单说明；搜索「调拨」空态；`supplier` 手动+导入均可用；`inquiry` 手动可用+无导入通道；`purchase_return` 手动可用+退货导入不支持；手动 `purchase_order` → history 含 `purchase-center?tab=orders&new=1`，真实「采购订单」工作区打开。
4. 仓库操作员（`ccx_wh`, role warehouse）：`inbound/outbound/stocktake/transfer` 四个手动动作；选中入库单时手动启用、导入禁用且原因含 `document:import`；手动入库 → history 含 `warehouse-center?tab=inbounds&new=1`，真实入库工作区（`data-test="save-inbound"` 保存草稿）打开，query 清理。
5. 仓库管理员（`ccx_whm`, role warehouse_manager）：`inbound` 手动+导入均可用；点击智能导入 → `.global-doc-import-drawer` 打开，标题「智能文档导入」，嵌入上下文标签含「仓储中心」；关闭后管理员 API 写用户级 deny `inbound:manage`，页面 focus 触发权限刷新，打开创建中心后 `inbound` 立即消失（`inventory_import`/`transfer` 等其他已授权动作仍在），API 也不含 inbound；清 deny 后入库手动+导入恢复。
6. 多角色（quality + warehouse binding）：权限并集后为 `inbound/outbound/stocktake/transfer` 四个手动动作；导入禁用原因 `document:import`；用户级 grant 员工（staff + allow sales:view/sales:manage/document:import）：仅 `sales_order` 手动+导入；置顶/使用后切换多角色账号（只清登录态保留偏好）看不到 grant 的「常用与最近」，localStorage 中 `prefs.<grantId>` 与 `prefs.<multiId>` 分别保存、grant 有 `sales_order` 收藏、multi 收藏仅 `inbound`。
7. 普通员工 / 生产人员（production_staff）/ 财务（finance）：普通员工后端动作 `[]` → 无 `creation-center-trigger`，直接 `POST /api/inbounds` 403；生产人员后端仅为 `production_order`（手动可用；导入禁用+「暂无智能文档导入通道」），点击手动 → history 含 `production-center?tab=orders&new=1`，真实「生产订单执行」工作区打开（`data-test="create-production"` 保存生产订单草稿可见），query 清理；财务后端为 `invoice/payable_payment/voucher`，分别手动 → history 含 `finance-center?tab=invoices|payables|ledger` + `new=1`，真实「登记发票」弹窗、「登记付款」弹窗（含供应商选择）、「手工记账凭证」工作区打开。
8. 弹层/主题/键盘/窄屏：admin 点击主题切暗色（`html data-theme=dark`）打开中心、搜索框自动聚焦、输入「入库」可用、Esc 关闭；切回浅色并设 390×844 后入口仍唯一可见、弹层宽度 ≤390、搜索「销售订单」可选并看到手动+导入按钮。

### 4.3 前端构建

- 组件挂载后由 p0-tabs-access 运行 `npm run build` 通过（其工作区 TEMP 规避 esbuild 临时锁）。
- 本任务另以 `npx vite build --outDir .tmp-creation-build --emptyOutDir`（TEMP 指向工作区临时目录）转换 2514 个模块并构建成功（临时产物已删除）；13 个业务视图接入后再次构建成功。

## 5. 权限矩阵（实际数据）

- 生成：`cd backend && python -m app.services.creation_center --write` → `docs/reports/CREATION_PERMISSION_MATRIX.md`（可重复生成，无手写权限）。
- 覆盖 15 个初始角色模板：admin、owner、sales_manager、sales、purchase_manager、purchaser、warehouse_manager、warehouse、production_manager、production_staff、quality_manager、quality、finance_manager、finance、staff；另加 3 个场景：多角色（quality+warehouse）、用户级 grant（staff + allow sales:view/sales:manage/document:import）、用户级 deny（sales + deny sales:manage/inbound:manage）——共 18 行场景。
- 关键结果：
  - admin/owner 通配：手动 20 项（销售订单、销售报价、销售退货、采购订单、采购退货、采购申请、采购询价、入库单、销售出库单、库存调拨、库存盘点、库存调整单、生产订单、BOM、商品、客户、供应商、发票、付款、手工凭证）+ 导入 9 项（销售订单、报价、采购订单、入库单、库存导入、BOM、商品、客户、供应商）；唯一不出现的是 `receivable_payment`（未接入），其余假入口不再存在。
  - sales：手动 销售订单、销售报价、销售退货、客户档案；导入 销售订单、销售报价、客户档案；无采购/入库/生产/财务。
  - purchaser：手动 采购订单、采购退货、采购申请、采购询价、供应商档案；导入 采购订单、供应商档案；无入库（且模板无 `inbound:manage`/`purchase:receive`/`purchase:approve`）。
  - warehouse_manager：手动 采购退货、入库单、销售出库单、库存调拨、库存盘点、库存调整单、生产订单；导入 入库单+库存导入；`warehouse`（操作员）：手动 入库单、销售出库单、库存调拨、库存盘点，导入 0。
  - production_manager：手动 生产订单、BOM 物料清单；production_staff：手动 生产订单 1 项；quality/quality_manager/staff：0 个创建动作（顶栏隐藏，非删除业务权限）。
  - finance / finance_manager：手动 发票登记、付款登记、手工凭证 3 项；无导入通道；不把审批/过账权限误当成创建权限；`receivable_payment` 未接入。
  - 多角色（quality+warehouse）：手动 入库单、销售出库单、库存调拨、库存盘点 4 项，导入 0（无 `document:import`）；用户级 grant：仅销售订单（手动+导入）；用户级 deny：销售订单消失，销售报价/销售退货/客户手动及报价/客户导入仍在（`quote:manage`/`customer:manage`/`return:manage` 未被 deny）。

## 6. 残余风险 / 后续接入点

1. **仍未接入手动新建的 1 个动作：`receivable_payment`（登记收款）**：`Receivables.vue` 的收款弹窗由应收客户行 `openPay(row)` 带入客户、余额与订单，没有独立客户选择器；若仅加 `useQuickCreate` 会是空客户表单，故保持 `manualSupported=false` 并在 `_manual_state` 返回专门原因。后续接入点：给 `Receivables.vue` 新增独立 `openCreate()`（在弹窗内补客户选择并加载 `openReceivables(customer_id)`），再 `useQuickCreate(openCreate)` + 注册表 `manualSupported=true`。`inventory_import` 没有手动表单，仅导入。`ProductionCenter.vue` 的生产协同 tab 有自己独立的协同新建交互，本轮未改（生产订单创建中心走 `Production.vue` 的 orders 工作区）。
2. **入库审批/过账拆分未做**：`inbound:manage` 同时含新建与确认入库；如需「创建与过账分离」需改 `inbounds.py` 状态机并新增权限键（不在本任务可改文件范围，且会牵动 `Inbound.vue`/工作区按钮权限，须由 inbound owner 联合评审）；本任务未新增重复权限体系。
3. **仓库操作员无 `document:import`**：属默认模板差异，已按最小权限保留并在 UI 解释；需要导入时给角色/账号授权即可。
4. **旧 E2E 断言**：`frontend/e2e/uiux3-shell.spec.js` 移动端更多工具菜单旧断言已由 p0-tabs-access 在 tabs 工作中同步更新（本轮未改该文件）。
5. **并发修改**：其他 agent 仍在改 `MainLayout.vue`、`stores/user.js`、`doc_import`、`documentImportContext.js` 等；本次测试基于当时工作树快照；若这些文件后续变化，需重跑 `pytest tests/test_creation_center_registry.py` 与 `creation-center.spec.js`。特别地，`doc_import.registry.MODULES["inbound"].supported` 是实时读取的，导入支持/原因会随其变更自动更新。

## 7. 截图（8 张）

| 文件 | 账号/场景 | 说明 |
|---|---|---|
| `docs/qa/PERMISSION_AWARE_CREATION/creation-admin-center.png` | admin | 搜索「智能文档导入」9 项匹配，选中销售订单，手动+导入均可用 |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-sales-center.png` | 销售（sales） | `customer/quotation/sales_order/sales_return`；选中销售订单，手动+导入可用 |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-purchaser-center.png` | 采购（purchaser） | `inquiry/purchase_order/purchase_return/requisition/supplier`；无入库等越权入口 |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-warehouse-operator-center.png` | 仓库操作员（warehouse） | 入库单/销售出库单/库存调拨/库存盘点；选中入库单：手动可用，导入禁用并显示 `document:import` 原因 |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-warehouse-manager-import.png` | 仓库管理员（warehouse_manager） | 入库单手动+智能导入均可用 |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-multi-role-center.png` | 多角色（quality + warehouse） | 入库单/销售出库单/库存调拨/库存盘点手动可用；入库导入因缺 `document:import` 禁用 |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-user-grant-center.png` | 用户级 grant 员工 | 仅销售订单（手动+导入），来自用户级 allow |
| `docs/qa/PERMISSION_AWARE_CREATION/creation-staff-hidden.png` | 普通员工（staff） | 无任何有权创建动作 → 顶栏不显示「新建」入口 |
