# AI-ERP 现有权限与业务中心映射审计报告

> 任务：取消重复标签授权 + 动态菜单生成 + 动态业务中心标签 + 全账号权限同步
> 分支：`feat/permission-nav-auto-sync`（基于最新 `main` `3141744`）
> PR：https://github.com/hukun2005/ai-erp/pull/104 （目标 `main`，不自动合并）
> 原则：业务操作权限是唯一的业务授权依据；业务中心标签、左侧菜单与页面入口是系统根据最终有效权限自动生成的展示结果。

## 1. 最新仓库审计

### 1.1 仓库状态

- 基线 `main`：`3141744 Merge pull request #103 from hukun2005/feat/uiux-3-1-polish`（已 `git fetch origin main`，无落后提交）。
- 开放 PR：仅 `#83 feat/pro-erp-open-api-ops`（`mergeable=CONFLICTING`，与本次权限导航升级无关，未改动）。
- 本次不修改安装包、不创建 Release、不合并 PR、不直接提交 `main`。

### 1.2 前端权限体系（审计结论）

| 模块 | 现状 | 本次处理 |
|---|---|---|
| `frontend/src/layouts/MainLayout.vue` | 菜单由 `/api/auth/menus` 生成；监听 `erp-perm-changed`、窗口焦点（5s 节流）、60s 轮询与 `next_expiry` 定时刷新权限；按账号调用 `setNavStorageOwner` / `tabsStore.bindAccount` | 复用现有刷新与账号绑定机制，不新建实时通信系统 |
| `frontend/src/stores/user.js` | 保存 `user/menu/menuStatus/menuOwnerId/permVersion/nextExpiryAt`；`applyMenuSnapshot` 按账号写入并校验 epoch/seq | 增加 `centers` 状态并随 `/auth/menus` 快照保存（含触发权限、标签可见性） |
| `frontend/src/utils/centerPermissions.js` | 顶部页签/路由要求本地 meta 权限且后端菜单包含；内部标签要求显式 `perm/permsAny` | 路由权限在本地 meta 未命中时回退到后端自动生成的菜单快照（仍必须通过菜单白名单与快照可用性校验）；新增 `computeCenterVisibility` 与后端同口径 |
| `frontend/src/utils/nav.js` | 最近访问/收藏/展开分组按 `erp.nav.*.<userId>` 隔离存储；收藏过滤无权页面 | 复用，无需改动存储结构；权限撤销仅隐藏，不删除收藏数据 |
| `frontend/src/stores/tabs.js` | `erp.tabs.<userId>` 分账号存储；`bindAccount` 按权限 reconcile，撤销时 bump 版本销毁缓存 | 复用 |
| `frontend/src/views/AccessControl.vue` | 角色权限树含「菜单可见」子节点与操作节点；账号页预览有效权限 | 改为只列业务操作权限；新增业务中心自动显示状态面板、权限搜索、全选/清空；账号页预览展示自动计算结果 |
| 各业务中心视图 | 内部标签用 `perm: '<x>:view'` 等声明 | 扩展为 `permsAny`，包含同一业务中心映射的业务操作权限（例如采购订单：`purchase:view/manage/receive/approve`） |

### 1.3 后端权限体系（审计结论）

- `backend/app/permissions.py`：`ALL_PERMISSIONS` 共 92 项唯一权限；`ROLE_DEFINITIONS` 为 7 类内置兜底角色；`DEFAULT_ROLE_TEMPLATES` 为 15 类可编辑初始角色模板。
- `backend/app/services/access_control.py`：
  - 最终有效权限 = 多角色权限并集 + 用户级 allow − 用户级 deny（deny 优先，`*` 通配被 deny 时枚举全部已知权限再减去 deny）；每次请求直读数据库并过滤过期授权，无进程内用户缓存，撤销后下一次请求立即生效；
  - `bump_versions` 递增受影响用户 `perm_version`，`ensure_templates` / `refresh_overrides` 同步角色模板；
  - 已有 `effective_permissions`、`has_permission`、`menu_for_user`、`access_snapshot`、`next_grant_expiry`。
- `backend/app/deps.py`：`require_perm` / `require_any_perm` 每次请求校验身份、有效权限、数据范围；路由上保留 `required_perms` / `permission_mode` 供权限矩阵测试读取。
- `backend/app/nav.py`：`PERMISSION_LABELS`、`PAGE_ACTIONS`、`NAV_GROUPS`（菜单分组 → 页面 → 操作），旧页面可见性依赖 `perm` / `perms_any`（主要是 `*:view` 查看权限）。
- 数据范围：`data_scope_service` / `scoping` 独立于菜单可见性，继续在业务接口内生效。

### 1.4 旧「标签权限」查明结果

1. 业务中心标签没有单独的标签权限字段：旧「标签权限」即页面可见权限（`sales:view`、`purchase:view`、`inbound:view` 等）以及 `AccessControl.vue` 树中的「菜单可见：xxx」节点。
2. 左侧菜单由 `NAV_GROUPS` 页面的 `perm` / `perms_any` 决定；具体业务操作已存在细粒度权限（`PAGE_ACTIONS` 与路由内联校验，如 `purchase:receive`、`purchase:approve`、`purchase:manage`）。
3. 旧菜单/标签/操作之间没有统一映射：同一个中心标签由多个 `perms_any` 拼凑；跨中心查看权限（如 `inbound:view`）会让仓管账号看到采购中心「入库结算明细」；`inventory:view` 会让生产账号看到仓储中心「库存调整」。
4. 旧页面查看权限同时承担后端只读 API 校验职责（例如 `GET /api/purchase-orders` 要求 `purchase:view`），不能删除或直接废弃。
5. 管理员配置页需要同时勾选页面/标签可见权限与操作权限，存在重复配置。

## 2. 现有操作权限清单与业务中心权限映射表

统一映射位于 `backend/app/nav_mapping.py`：

- 映射项字段：`permission_key`、`center_key`、`route_key`、`menu_key`、`operation_type`、`enabled`，另含 `center_trigger` 表示是否触发所属业务中心/菜单显示。
- 覆盖审计结果：`ALL_PERMISSIONS` 92 项全部映射（未映射 0、未知权限 0、重复映射项 0），11 个业务中心、16 个独立页面导航单元、141 条映射项。
- 一个业务中心映射多项操作权限；一个权限原则上归属一个业务中心；跨中心公共权限显式配置（例如 `inbound:view/manage` 归属仓储中心，采购中心「入库结算明细」仅作为跨中心标签，不单独触发采购中心；`inventory:view/adjust` 归属库存中心，仓储中心「库存调整」不单独触发仓储中心；`dashboard:view` 归属经营看板；`document:view/import` 归属智能单据中心；`finance:view` 归属财务中心；`automation:view/manage` 显式同时服务 AI 智能中心「自动化规则」与系统管理中心「自动化管理」）。
- 未映射权限不会默默放行：`audit_mapping()` 在 `/api/access/catalog` 返回 `mapping_audit`，并由后端测试断言 `unmapped_permissions == []`。

| 权限标识 | 中文名称 | 操作类型 | 归属业务中心/页面 | 触发中心显示 |
|---|---|---|---|---|
| `dashboard:view` | 查看经营看板 | view | AI 智能中心（跨中心标签）、经营看板、业务流程总览 | 是 |
| `product:view` | 查看商品 | view | 商品管理、基础资料中心 | 是 |
| `product:manage` | 维护商品 | manage | 商品管理、基础资料中心 | 是 |
| `inventory:view` | 查看库存 | view | 库存中心、仓储中心（跨中心标签） | 是 |
| `inventory:adjust` | 库存调整/冻结 | adjust | 库存中心、仓储中心（跨中心标签） | 是 |
| `transfer:view` | 查看调拨 | view | 仓储中心 | 是 |
| `transfer:manage` | 调拨作业 | manage | 仓储中心 | 是 |
| `transfer:approve` | 审批库存调拨 | approve | 仓储中心 | 是 |
| `warehouse:manage` | 仓库与库位维护 | manage | 仓储中心 | 是 |
| `customer:view` | 查看客户 | view | 客户与供应商中心 | 是 |
| `customer:manage` | 维护客户 | manage | 客户与供应商中心 | 是 |
| `supplier:view` | 查看供应商 | view | 客户与供应商中心 | 是 |
| `supplier:manage` | 维护供应商 | manage | 客户与供应商中心 | 是 |
| `sales:view` | 查看销售订单 | view | 销售中心、链路看板 | 是 |
| `sales:manage` | 新建/修改销售订单 | manage | 销售中心 | 是 |
| `sales:approve` | 审核销售订单 | approve | 销售中心、待办审批 | 是 |
| `purchase:view` | 查看采购订单 | view | 采购中心 | 是 |
| `purchase:manage` | 新建/修改采购订单 | manage | 采购中心 | 是 |
| `purchase:receive` | 采购入库确认 | receive | 采购中心 | 是 |
| `purchase:approve` | 审核采购订单 | approve | 采购中心、待办审批 | 是 |
| `outbound:approve` | 审核出库 | approve | 销售中心 | 是 |
| `return:approve` | 审核退货 | approve | 销售中心 | 是 |
| `payable:approve` | 审核付款 | approve | 财务中心 | 是 |
| `requisition:approve` | 审核采购申请 | approve | 采购中心 | 是 |
| `stocktake:approve` | 审核盘点 | approve | 仓储中心 | 是 |
| `return:view` | 查看退货 | view | 销售中心 | 是 |
| `return:manage` | 处理退货 | manage | 销售中心 | 是 |
| `stocktake:view` | 查看盘点 | view | 仓储中心 | 是 |
| `stocktake:manage` | 盘点作业 | manage | 仓储中心 | 是 |
| `inbound:view` | 查看入库单 | view | 采购中心（跨中心标签）、仓储中心 | 是 |
| `inbound:manage` | 入库作业 | manage | 采购中心（跨中心标签）、仓储中心 | 是 |
| `outbound:view` | 查看出库单 | view | 销售中心 | 是 |
| `outbound:manage` | 出库作业 | manage | 销售中心 | 是 |
| `bom:view` | 查看 BOM | view | BOM 中心 | 是 |
| `bom:manage` | 维护/审核 BOM | manage | BOM 中心 | 是 |
| `production:view` | 查看生产 | view | 生产中心 | 是 |
| `production:manage` | 生产执行（领料/报工/完工） | manage | 生产中心 | 是 |
| `production:schedule` | 生产排程 | schedule | 生产中心 | 是 |
| `production:issue` | 生产领料 | issue | 生产中心 | 是 |
| `production:approve` | 生产审批 | approve | 生产中心 | 是 |
| `quote:view` | 查看报价 | view | 销售中心 | 是 |
| `quote:manage` | 维护报价 | manage | 销售中心 | 是 |
| `requisition:view` | 查看采购申请 | view | 采购中心 | 是 |
| `requisition:manage` | 提交采购申请 | manage | 采购中心 | 是 |
| `report:view` | 查看报表 | view | 报表中心、链路看板 | 是 |
| `template:view` | 查看单据模板 | view | 单据模板 | 是 |
| `template:manage` | 维护单据模板 | manage | 单据模板 | 是 |
| `document:view` | 查看智能单据 | view | AI 智能中心（跨中心标签）、业务追溯、智能单据中心 | 是 |
| `document:manage` | 维护智能单据 | manage | 智能单据中心 | 是 |
| `document:generate` | 生成单据 | generate | 智能单据中心 | 是 |
| `document:recognize` | 识别单据 | recognize | 智能单据中心 | 是 |
| `document:print` | 打印单据 | print | 智能单据中心 | 是 |
| `finance:view` | 查看财务分析 | view | 财务中心、系统管理中心（跨中心标签）、经营驾驶舱、数据交换 | 是 |
| `finance:manage` | 财务处理 | manage | 财务中心 | 是 |
| `ledger:view` | 查看总账 | view | 财务中心 | 是 |
| `ledger:manage` | 总账处理 | manage | 财务中心 | 是 |
| `payable:view` | 查看应付 | view | 财务中心 | 是 |
| `payable:manage` | 付款处理 | manage | 财务中心 | 是 |
| `invoice:view` | 查看发票 | view | 财务中心 | 是 |
| `invoice:manage` | 维护发票 | manage | 财务中心 | 是 |
| `bank:view` | 查看银行对账 | view | 财务中心 | 是 |
| `bank:manage` | 银行对账处理 | manage | 财务中心 | 是 |
| `period:manage` | 会计期间管理 | manage | 财务中心 | 是 |
| `backup:manage` | 数据备份 | manage | 系统管理中心 | 是 |
| `ai:assist` | AI 经营助手 | operate | AI 智能中心 | 是 |
| `ai:insight` | AI 智能分析 | operate | AI 智能中心 | 是 |
| `ai:replenish` | AI 补货建议 | operate | AI 智能中心 | 是 |
| `ai:forecast` | AI 需求预测 | operate | AI 智能中心 | 是 |
| `ai:model:view` | 查看 AI 模型 | view | AI 智能中心 | 是 |
| `ai:model:manage` | 配置 AI 模型 | manage | AI 智能中心 | 是 |
| `autonomous:view` | 查看自动工作中心 | view | AI 智能中心 | 是 |
| `autonomous:manage` | 配置自动工作中心 | manage | AI 智能中心 | 是 |
| `order:intake` | 客户订单接收 | intake | 销售中心 | 是 |
| `order:confirm` | 客户订单确认 | confirm | 销售中心 | 是 |
| `user:manage` | 用户与权限管理 | manage | 系统管理中心 | 是 |
| `audit:view` | 查看审计日志 | view | 系统管理中心 | 是 |
| `notify:manage` | 通知与系统设置 | manage | 系统管理中心 | 是 |
| `automation:view` | 查看自动化规则 | view | AI 智能中心、系统管理中心 | 是 |
| `automation:manage` | 维护自动化规则 | manage | AI 智能中心、系统管理中心 | 是 |
| `approval:manage` | 审批规则管理 | manage | 系统管理中心 | 是 |
| `credit:manage` | 信用管理 | manage | 系统管理中心 | 是 |
| `view:config:view` | 查看显示配置 | view | 个性化与显示配置 | 是 |
| `view:config:manage` | 维护显示配置 | manage | 个性化与显示配置 | 是 |
| `view:print` | 使用打印配置 | print | 个性化与显示配置 | 是 |
| `field:permission:manage` | 字段权限管理 | manage | 个性化与显示配置 | 是 |
| `document:view` | 查看智能单据 | view | AI 智能中心（跨中心标签）、业务追溯、智能单据中心 | 是 |
| `document:import` | 导入单据 | import | AI 智能中心（跨中心标签）、智能单据中心 | 是 |
| `consistency:view` | 查看数据一致性 | view | 数据一致性 | 是 |
| `consistency:manage` | 处理数据一致性 | manage | 数据一致性 | 是 |
| `quality:view` | 查看质量 | view | 质量管理 | 是 |
| `quality:manage` | 质量检验处理 | manage | 质量管理 | 是 |
| `quality:approve` | 质量审批/放行 | approve | 质量管理 | 是 |
| `api:manage` | 管理开放接口与系统配置 | manage | 系统管理中心 | 是 |

### 2.1 业务中心 → 内部标签（页面入口）映射

| 业务中心 | 菜单键 / 路由 | 内部标签与权限 |
|---|---|---|
| 销售中心 | `sales-center` | 销售报价（quote:view/manage）；销售订单（sales:view/manage/approve、order:intake/confirm）；销售出库（outbound:view/manage/approve）；退货管理（return:view/manage/approve） |
| 客户与供应商中心 | `partner-center` | 客户管理（customer:view/manage）；供应商管理（supplier:view/manage） |
| 采购中心 | `purchase-center` | 采购申请（requisition:view/manage/approve）；采购询价（purchase:view/manage）；采购订单（purchase:view/manage/receive/approve）；入库结算明细（inbound:view/manage，跨中心标签） |
| BOM 中心 | `bom-center` | BOM 清单 / BOM 工作台（bom:view/manage） |
| 生产中心 | `production-center` | 生产订单 / 生产协同（production:view/manage/schedule/issue/approve）；生产协同内部 16 个标签按既有细粒度权限逐项过滤 |
| 质量管理 | `quality` | 质量管理（quality:view/manage/approve） |
| 库存中心 | `inventory-center` | 库存总览 / 明细 / 预警 / 批次追溯（inventory:view/adjust） |
| 仓储中心 | `warehouse-center` | 入库单（inbound:view/manage）；库存调拨（transfer:view/manage/approve）；库存调整（inventory:view/adjust，跨中心标签）；库存盘点（stocktake:view/manage/approve）；仓库与库位（warehouse:manage） |
| 财务中心 | `finance-center` | 财务分析/应收/对账/税务（finance:view/manage/period:manage）；应付（payable:view/manage/approve）；发票/三单匹配（invoice:view/manage）；总账（ledger:view/manage）；银行对账（bank:view/manage、finance:view） |
| AI 智能中心 | `ai-hub` | AI 经营分析（ai:insight/replenish/forecast）；AI 助手（ai:assist）；自动工作（autonomous:view/manage）；模型中心（ai:model:view/manage）；风险预警（dashboard:view、ai:insight）；自动化规则（automation:view/manage）；智能文档导入（document:view/import，跨中心标签） |
| 系统管理中心 | `system-center` | 用户管理/角色权限/数据范围/初始化向导（user:manage）；审计日志（audit:view）；系统配置（notify:manage、api:manage）；自动化管理（automation:view/manage）；数据交换（finance:view，跨中心标签）；审批与信用（approval:manage、credit:manage）；备份与恢复（user:manage、backup:manage） |

## 3. 旧标签权限处理报告

1. **不删除**：未删除任何数据库字段、权限记录、角色模板或历史用户授权；本次没有任何数据库结构变更或数据迁移脚本。
2. **语义转换**：旧页面/标签可见权限（`*:view` 等）统一纳入业务操作权限映射表，作为导航展示的触发依据之一；业务中心标签不再是独立授权维度。
3. **仍保留业务控制**：旧查看权限继续用于后端只读 API 校验；同时为部分权限场景增加只读扩展——对 `*:view` 只读接口，拥有同一页面/路由映射的其它业务操作权限（如 `purchase:receive`）可读取完成授权操作所必需的只读数据；用户级显式 deny 优先于只读扩展，写接口仍严格校验各自操作权限。
4. **管理员入口收敛**：`AccessControl.vue` 角色权限树不再出现「菜单可见：xxx」子节点，只保留业务操作权限（含查看类权限，保留其原有业务含义）；业务中心是否显示由系统实时计算并展示「自动显示 / 触发权限 N 项 / 已授权操作 / 未授权操作 / 页面入口」。
5. **回滚方案**：本次为纯代码变更，回滚对应 PR 提交即可恢复旧菜单/标签计算逻辑；数据库与既有授权数据未改动，无需数据回滚。
6. **兼容说明**：`purchase:receive` 中文标签由「采购收货」细化为「采购入库确认」（权限标识不变、业务含义不变），与任务书表述一致。

## 4. 权限自动计算实现说明

### 4.1 后端

- `backend/app/nav_mapping.py`（新增）：
  - `CENTER_DEFINITIONS` / `STANDALONE_PAGES` 定义 11 个业务中心与 16 个独立页面导航单元；
  - `PERMISSION_CENTER_MAP` 由统一映射生成；
  - `permissions_for_menu(menu_key)` 仅返回 `center_trigger=True` 的映射权限，避免跨中心查看权限触发无关中心；
  - `center_visibility(has_perm)` 计算每个中心 `visible / trigger_permissions / granted_operations / granted_count / total_count / ungranted_operations / tabs`；
  - `related_read_permissions(view_permission)` 计算同路由只读扩展集合；
  - `audit_mapping(all_permissions)` 输出覆盖审计。
- `backend/app/nav.py`：菜单页面可见性改用 `permissions_for_menu`；下发页面带 `auto_visible=True`、`center_key`、`trigger_permissions`、`perms_any`（完整映射权限）；`catalog()` 页面节点带 `operations`（全部业务操作权限，含查看类）且不再生成「菜单可见」独立权限项。
- `backend/app/services/access_control.py`：新增 `centers_for_user`、`has_explicit_deny`；`access_snapshot` 增加 `centers`。
- `backend/app/routers/auth.py`：`/api/auth/menus` 增加 `centers` 自动计算结果。
- `backend/app/routers/access.py`：`/api/access/catalog` 增加 `centers`、`permission_map`、`mapping_audit`；`/users/{id}/preview` 增加 `centers`。
- `backend/app/deps.py`：`require_perm` / `require_any_perm` 增加 `*:view` 只读扩展（显式 deny 优先）；`required_perms` / `permission_mode` 元数据保持不变，后端仍独立校验身份、有效权限、数据范围、单据状态与业务规则。

### 4.2 前端

- `frontend/src/utils/centerPermissions.js`：`routePermissionAllowed` 在本地 meta 未命中时回退到后端成功菜单快照；新增 `computeCenterVisibility` 与后端同口径。
- `frontend/src/stores/user.js`：保存 `/auth/menus` 返回的 `centers`（随账号快照/登出清理）。
- 各业务中心视图（`SalesCenter.vue`、`PurchaseCenter.vue`、`WarehouseCenter.vue`、`InventoryCenter.vue`、`FinanceCenter.vue`、`ProductionHub.vue`、`PartnerCenter.vue`、`BomCenter.vue`、`AiHub.vue`、`SystemCenter.vue`）内部标签改为 `permsAny` 映射权限集合；`ProductionCenter.vue` 既有 16 个细粒度标签保持不变。
- `frontend/src/components/access/CenterAutoStatus.vue`（新增）：管理员配置页只读展示每个业务中心自动状态、触发权限、已授权/未授权操作数量与页面入口可见性。
- `frontend/src/views/AccessControl.vue`：权限树按业务中心/页面分组，仅列业务操作权限；支持权限搜索、全选/清空、保存后展示自动计算结果；账号页预览增加该账号自动计算状态；临时授权有效期与多角色合并后的最终有效权限继续由既有预览/授权表展示。

### 4.3 导航统一口径

左侧菜单、顶部业务中心标签、中心内部标签、最近访问、收藏、全局搜索、统一新建入口、首页业务入口全部基于同一份「后端最终有效菜单 + 前端权限判定」：

- 有任意映射有效权限 → 自动显示对应中心/菜单/标签；
- 无相关有效权限 → 自动隐藏；
- 部分权限 → 仅显示获准页面与操作入口；
- 撤销/过期 → 下一次刷新/请求重新计算并清理无效导航状态；
- 最近访问/收藏仅隐藏无权项，不删除用户收藏数据，权限恢复后自动恢复显示；
- 每个账号独立保存 `erp.tabs.<userId>`、`erp.nav.recent.<userId>`、`erp.nav.favorites.<userId>`、`erp.nav.openGroups.<userId>`，登录/切换账号时重新校验，旧账号内存状态清理，历史越权页签恢复时被过滤，KeepAlive 缓存按账号/权限版本隔离。

### 4.4 预期行为变化（均来自「一个权限明确归属业务中心」原则）

- 仓管角色模板没有采购业务权限：不再看到采购中心（即使拥有 `inbound:view` 用于仓储入库单），仅在获得 `purchase:receive` 等采购权限后自动显示采购中心。
- 生产人员仅有 `inventory:view`：显示库存中心，不再因此显示仓储中心；仅 `dashboard:view`/`document:view` 不再单独显示 AI 智能中心。
- 财务人员 `finance:view` 触发财务中心；系统管理中心「数据交换」标签不再单独触发系统中心，但「企业管理 → 数据交换」独立页面仍按 `finance:view` 可见，业务功能保留。

## 5. 自动化测试与验收结果

### 5.1 后端测试

- 新增 `backend/tests/test_center_auto_permissions.py`（9 项）：覆盖映射完整性、测试 A–H、只读扩展与显式 deny 优先。
- 定向运行结果：`python -m pytest tests/test_center_auto_permissions.py tests/test_rbac_dynamic_nav.py::test_wildcard_role_user_deny_overrides_wildcard tests/test_tabs_access.py::test_center_tab_permission_codes_exist_in_backend_catalog -q` → **11 passed**；`tests/test_tabs_access.py` 更新新映射期望后 **7 passed**。
- 全量后端测试：`python -m pytest tests -q -n 8 --dist loadfile` → **690 passed, 7 failed**；7 项失败全部集中在 `tests/test_order_intake.py`（3 项）与 `tests/test_order_workflow.py`（4 项），根因是测试样例交货日期 `2026-12-20` 在当前系统日期 `2026-12-21` 已过期，触发高风险审批/缺货路径导致销售订单为 `pending`；已在干净 `origin/main`（`3141744`）临时 worktree 上复现同样失败（`test_confirm_creates_confirmed_order_and_is_idempotent`、`test_sufficient_stock_creates_outbound_draft` 均失败），与本次权限导航改动无关。所有权限/菜单/访问控制相关后端测试（`test_center_auto_permissions.py`、`test_tabs_access.py`、`test_rbac_dynamic_nav.py`、`test_creation_center_registry.py`、`test_pr09_permission_matrix.py`）均通过。

### 5.2 前端构建与单元测试

- `npm run build`：成功（vite build，产物正常生成）。
- `npm run test:unit`：**17 passed**（含新增 `frontend/tests/unit/center-auto-permissions.test.mjs` 4 项：部分权限自动显示、无权限隐藏、通配全显示、路由回退后端自动菜单快照）。

### 5.3 权限与账号切换 E2E（真实 FastAPI + 真实前端 + fresh SQLite）

- 新增 `frontend/e2e/uiux-tabs-auto-center.spec.js`：**9 passed**（1.7m）
  - AUTO-01 管理员权限配置页自动状态、无「菜单可见」独立节点、权限搜索、账号预览自动状态；
  - AUTO-02 测试 A：无采购权限仓管账号不显示采购中心（菜单/标签/搜索/新建入口/URL/后端 API）；
  - AUTO-03 测试 B：仅授予采购入库确认后自动显示采购中心，仅开放获准页面，无权创建/编辑/审核/删除 API 被拒绝；
  - AUTO-04 测试 C：完整采购权限显示完整授权范围，未授权业务与 URL/API 不可访问；
  - AUTO-05 测试 D：撤销最后一项采购权限后菜单/顶部标签/最近/收藏自动隐藏，收藏数据保留，刷新/直达 URL/旧 API 无法恢复，权限恢复后收藏自动恢复；
  - AUTO-06 测试 E：仓管 + 采购多角色权限并集合并；
  - AUTO-07 测试 F：临时授权生效自动显示采购中心，到期后前端按 `next_expiry` 自动重新计算并隐藏，无需手动刷新；
  - AUTO-08 测试 G：同一浏览器切换管理员/仓管/销售/部分权限账号，无标签/最近/收藏/缓存串号；
  - AUTO-09 测试 H：只读所需信息不代替修改/审核，入库不代替出库，销售账号无采购权限。
- 既有 `frontend/e2e/uiux-tabs-permission.spec.js`（按新映射更新角色期望）：**4 passed**（2.6m）。
- 既有 `frontend/e2e/rbac-dynamic.spec.js`：**7 passed**（含用户级授权/回收无需退出登录、多角色并集、管理员预览；预览断言同步适配业务中心自动状态面板）。
- 既有 `frontend/e2e/role-nav.spec.js`：**2 passed**（管理员/销售菜单裁剪、未授权接口服务端拒绝）。

## 6. 截图清单（`docs/qa/PERMISSION_NAV_AUTO/`）

| 截图 | 说明 |
|---|---|
| `admin-access-control-auto-status.png` | 管理员权限配置页：业务操作权限树 + 业务中心自动显示状态 + 权限搜索 |
| `admin-user-preview-auto-centers.png` | 管理员账号权限页：预览账号最终有效权限自动计算的业务中心状态 |
| `nav-admin.png` | 管理员账号导航 |
| `nav-warehouse.png` | 仓管账号导航（无采购中心） |
| `nav-sales.png` | 销售账号导航 |
| `nav-partial-purchase-receive.png` | 部分权限账号导航（仅授予采购入库确认，采购中心自动显示且仅显示获准页面） |
| `nav-full-purchase.png` | 完整采购权限账号导航 |
| `nav-multi-role.png` | 多角色合并账号导航 |
| `nav-revoked-purchase-hidden.png` | 撤销最后一项采购权限后的导航状态 |

## 7. 修改文件清单

- 后端：`backend/app/nav_mapping.py`（新增）、`backend/app/nav.py`、`backend/app/services/access_control.py`、`backend/app/routers/auth.py`、`backend/app/routers/access.py`、`backend/app/deps.py`、`backend/tests/test_center_auto_permissions.py`（新增）
- 前端：`frontend/src/utils/centerPermissions.js`、`frontend/src/stores/user.js`、`frontend/src/views/AccessControl.vue`、`frontend/src/components/access/CenterAutoStatus.vue`（新增）、10 个业务中心视图内部标签权限、`frontend/tests/unit/center-auto-permissions.test.mjs`（新增）、`frontend/e2e/uiux-tabs-auto-center.spec.js`（新增）、`frontend/e2e/uiux-tabs-permission.spec.js`（按新映射更新角色期望）
- 文档：`docs/reports/PERMISSION_NAV_AUTO_MAPPING_REPORT.md`、`docs/qa/PERMISSION_NAV_AUTO/*.png`
