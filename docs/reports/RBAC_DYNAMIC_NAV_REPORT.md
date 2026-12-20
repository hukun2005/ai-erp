# P0 RBAC 动态导航与权限隔离审计 / 修复报告

- 工作树：`ai-erp-phase2`，分支 `feat/bom-customfields-doc-rbac`（未切分支、未 commit / push / 发布）。
- 范围：后端最终有效权限（多角色 + 用户级授权/限制 + 有效期）、动态导航、路由守卫、内联权限检查、数据范围、字段权限、权限只读预览与测试。
- 约束遵守：未编辑 `backend/app/models.py`、`database.py`、`main.py`、`schemas.py`、`backend/app/routers/bom.py`（BOM 路由由 bom-core 接入本报告第 2.7 节提供的 helper）；未放宽任何权限；未删除业务数据。E2E 使用系统临时目录下的独立 SQLite 演示库。

## 1. 现有机制与审计缺口

### 1.1 现有可复用机制（未另造模型）

| 能力 | 现有实现 | 结论 |
| --- | --- | --- |
| 角色模板 | `role_templates` + `access_control.role_permissions/role_scope`；`permissions.py` 的 `_ROLE_PERMISSION_OVERRIDES` 由 `refresh_overrides_if_changed` 跨实例刷新 | 可编辑、有 `is_active`、`data_scope` |
| 多角色 | `users.role`（主角色）+ `user_role_bindings`；`access_control.role_keys_for_user` | 已有，可并集 |
| 用户级授权 / 限制 | `user_permission_grants(permission, effect allow/deny, expires_at, reason, granted_by)` | 已有有效期字段，无需新增列/迁移 |
| 权限版本 | `users.perm_version`；角色模板/多角色/授权变更时递增 | 前端可据此判断是否需要刷新 |
| 导航 | `nav.NAV_GROUPS / PAGE_ACTIONS / menu_for`；`/api/auth/menus` 按有效权限裁剪菜单与空分组 | 已由后端权威下发 |
| 权限校验 | `deps.require_perm / require_any_perm` → `access_control.has_permission(db,user,perm)` | 已直读 DB，但存在大量内联 role 判定旁路（见下） |
| 数据范围 | `DataScopeRule` + `services/data_scope.py`（apply/ensure/warehouse_scope）+ `scoping.py`（owner 过滤） | 有执行点，但两套来源不一致 |
| 字段权限 | `field_registry.service.narrow_record/user_fields/caps_for`；旧 `field_guard.py`（商品/单据价格/导出） | 已执行，但只按主角色且缓存 30s |
| 动态导航前端 | `stores/user.js` 保存后端 menu/permissions；`utils/nav.js` 过滤路由；`SideNav.vue` 折叠/搜索/收藏/最近；`MainLayout.vue` 60s 刷新 + focus/visibility/403 事件刷新 | 已具备，但侧栏分组来自本地路由、守卫只读 localStorage 且不刷新 Pinia、到期时间未调度 |

### 1.2 发现并修复的缺口

1. **通配角色绕过用户级 deny**：`effective_permissions` 遇到任一角色 `"*"` 直接 `return ["*"]`，用户级 `deny` 对 admin / owner 等通配角色无效。
2. **两套数据范围**：`scoping.scope_owner/ensure_owner/own_scope(user.role)` 只认主角色 `permissions.data_scope`（内存覆盖表）；`services/data_scope.load_rule` 只按主角色查 `DataScopeRule`，且忽略多角色。结果 `/auth/me.data_scope`、菜单与真实 SQL 过滤可能不一致；多角色并集、用户级规则、到期/角色模板变更都不一致。
3. **内联权限判定绕过最终有效权限**：`permissions.has_permission(user.role, ...)` 散落在销售/采购/申请状态机、审批、质量、生产、决策、搜索、打印、数据交换、AI 工具、字段别名/视图/标签等约 50 处；用户级 deny 或附加角色在这些入口不生效（可绕过 `require_perm`）。
4. **字段权限按主角色判定且缓存较旧**：`caps_for` 的敏感字段基线 `sensitive_baseline_ok(user.role, ...)`、角色字段配置行、`module_access/modules_for_user`、`field_guard` 的基线与配置查询均只看主角色；`permission_rows` 缓存仅 TTL 30s，跨进程/直接改库不能及时生效。
5. **`update_role` 可把 `"*"` 赋给非管理员角色**：`create_role` 拒绝但 `update_role` 未拒绝，与 `validate_permissions` 文档约束不符。
6. **多角色绑定重新分配触发唯一约束**：`update_user_roles` 在同一事务里先 delete 再 add 同名 `(user_id, role_key)`，SQLAlchemy 可能先 INSERT 导致 500。
7. **BOM 数据范围/字段裁剪缺失**：BOM 不在 `data_scope.SUPPORTED_SCOPES`；BOM `tree/versions/impact/stock/stock-tree/requirements` 未做等价字段裁剪或仓库范围校验（由 bom-core 在 `bom.py` 完成接线，本报告第 2.7 节提供接口）。
8. **前端**：侧栏分组按本地路由 meta 生成，后端分组名/顺序未真正生效；路由守卫只读 localStorage，权限变更后不更新 Pinia，可能出现“守卫放行但侧栏仍旧/相反”；守卫没有立即同步 `/auth/menus` 的节流机制；`/auth/menus` 未返回最近授权到期时间，60s 轮询前临时授权到期不精准；AccessControl 未展示后端已返回的 `menu`，也没有独立只读预览接口。
9. **敏感订单金额在 pro_data 旧接口仍按主角色**（未改，见第 5 节风险）。

## 2. 实现细节

### 2.1 最终有效权限统一（`backend/app/services/access_control.py`、`backend/app/permissions.py`、`backend/app/deps.py`）

- 重写 `effective_permissions`：
  - 多角色非 `*` 权限并集 + 活跃（`expires_at is None or > now`）用户级 `allow` − 活跃 `deny`；`deny` 永远优先（`"*"` deny → `[]`）。
  - 通配角色：无 deny 时仍返回 `["*"]`（兼容既有调用）；有 deny 时枚举为 `sorted(set(ALL_PERMISSIONS) - deny)`，不再返回 `"*"` 绕过限制。
  - `effect` 只认 `allow`，其它值（含脏数据）按 deny 失败关闭；空 permission 忽略；`allow "*"` 视为通配再受 deny 约束。
  - 每次请求直读 DB 并按当前时间过滤过期授权，无进程内用户缓存 → 撤销/到期/新增下一次请求立即生效。
- 新增 `attach_effective_context(db, user)`：在 `get_current_user` 每次认证时把 `_effective_role_keys / _effective_permissions / _effective_data_scope` 挂到 User 实例（非持久化属性），供历史内联判断、字段基线、scope_owner 复用同一最终结果。
- `permissions.py` 新增：`user_permissions(user)`、`user_has_permission(user, perm)`（空权限=True）、`user_has_any_permission`、`effective_role_keys(user)`、`sensitive_baseline_ok_for_user(user, group)`。对未经 `get_current_user` 的直接服务调用回落到角色模板覆盖表，保持向后兼容。
- 新增 `next_grant_expiry(db, user_id)`：返回仍生效临时授权中最近的到期时间，供 `/auth/menus` 下发、前端定时刷新。

### 2.2 数据范围统一（`access_control.effective_resource_scope`、`services/data_scope.py`、`scoping.py`）

- 在 `access_control` 实现唯一权威 `effective_resource_scope(db, user, resource)`：
  - 优先级：**用户级规则**（显式覆盖） > **角色级规则**（多角色中取最宽松一条：all > department > warehouse/customer/supplier > own；与角色权限并集一致） > **角色模板 data_scope 默认值**（任一角色 all 即 all，否则 own）。
  - `bom` 未显式配置时默认 `all`（`RESOURCE_DEFAULT_SCOPE`），避免销售/生产等已有 `bom:view` 角色出现 BOM 突然不可见回归；配置 `DataScopeRule(resource="bom")` 后按规则收紧。
  - 非法 scope_type 失败关闭为 `own`（不落回 all）。
- `services/data_scope.load_rule` 改为委托 `access_control.effective_resource_scope`；`has_custom_rule` 以 `source != "default"` 判定；`RESOURCE_LABELS/SUPPORTED_SCOPES` 新增 `bom: ("all","own","department")`。
- 新增 `ensure_warehouse_access(db, user, warehouse_id, action="查看")`：未限制仓库原样返回；配置了仓库范围时要求显式传入且命中允许列表，否则 403（防止无参聚合绕过）；供 BOM 库存聚合等复用。
- `scoping.py` 新增 `user_scope(user)/is_own_scope(user)` 读取 `_effective_data_scope`，`scope_owner / ensure_owner / ensure_owner_or_public` 改用最终值；没有上下文的直接调用回落 `data_scope(role)`。把 `own_scope(user.role)` 的调用点（partners / sales / exchange / sales_orders / returns / search）改为 `is_own_scope(user)` 或 `scope_owner(user)`。
- `effective_data_scope(db, user)` 改为基于 `effective_resource_scope(..., "sales")` 折算 all/own，使 `/auth/me`、`/auth/menus` 与实际 SQL 过滤一致。

### 2.3 字段权限最终有效权限化（`services/field_registry/service.py`、`services/field_guard.py`）

- `caps_for`：
  - 敏感字段基线改用 `sensitive_baseline_ok_for_user(user, group)`（用户级 deny / 多角色授权同样影响敏感字段可见性）。
  - 多角色：逐角色以各自字段配置收紧后**取并集**（与角色权限并集一致）；再与用户级字段配置取交集（用户级只能再收紧）；`locked` 任一命中即锁定。
- `module_access/modules_for_user/set_alias` 的权限判断改用 `user_has_permission(user, ...)`（覆盖字段权限管理与视图配置管理）。
- `user_fields/modules_for_user` 进入时按需 `attach_effective_context`，保证 `narrow_record` 对未经认证依赖的 User 也使用最终有效权限。
- `permission_rows` 缓存键加入 `(count, max_id, max(updated_at))` 表签名 → 其它进程/直接 DB 修改字段权限行后下一次读取立即使旧缓存失效，不再等 30s TTL。
- `access.py` 所有角色/多角色/授权变更提交后调用 `field_service.invalidate_cache()`（本地立即失效）。
- `field_guard.py`：`_baseline_allow`、`_config_rows`（用户级优先，否则全部角色的配置行，任一禁止即禁止）、`can_view_field/can_export_field/can_view_order_price` 全部按 `effective_role_keys(user)` 多角色判定；单角色行为不变（保留既有仓库不可见成本的更严基线）。

### 2.4 内联权限检查收口 + 管理接口加固

- 将所有 `has_permission(user.role, ...)` / `own_scope(user.role)` 形式的**用户**内联检查替换为 `user_has_permission(user, ...)` / `is_own_scope(user)` 或 `access_control.has_permission(db,user,...)`；`approval_flow` 中委托人/其他审批人判定改用 `access_control.has_permission(db, other_user, perm)`；`risk._can`、AI 工具 `execute/run_approved`、待审批列表、`search` 类别过滤、`view_config`、`print_center`、`tags`、`quality`、`production_center`、`document_center`、`print_jobs`、`data_exchange`、`vision`、`decision`、`approvals`、销售/采购/申请状态机、`partners` 等一致收口。
- `routers/access.py`：
  - `update_role` 现在拒绝给非 `admin` 角色设置 `"*"`（400，与 `create_role` 一致）。
  - `update_user_roles` 删除旧绑定后 `db.flush()` 再插入新绑定，修复重新分配同名角色时的 UNIQUE 冲突 500。
  - 新增 `GET /api/access/users/{user_id}/preview`（路由级 `require_perm("user:manage")` 已覆盖）：只读返回该用户最终 `permissions/data_scope/menu/pages[allowed_actions]/grants/denied_permissions/expired_grants/next_expiry/perm_version`；**不签发 token、不切换身份、不绕过真实权限**。`preview:true, readonly:true, impersonation:false`。
- `routers/auth.py` `/auth/menus` 新增 `data_scope`、`next_expiry`（仍返回 `perm_version/menu/permissions`，向后兼容）。
- 路由审计脚本人工核对 789 条 API 路由中 41 条无 `require_perm` 依赖：均为公开/登录/API Key/自助接口或已有内联校验；未发现本次范围内新增的裸奔敏感 API。发现并修复 `purchase/requisitions/sales change_status`、`approvals._can_approve` 等内联校验绕过最终有效权限的问题。

### 2.5 管理端只读预览 UI（`frontend/src/views/AccessControl.vue`、`frontend/src/api/index.js`）

- `accessApi.previewUser(userId)` → `/access/preview`。
- 账号权限详情新增“菜单与动作预览（只读）”卡片：选择左侧用户后自动加载并可“刷新预览”；展示最终数据范围、分组数/页面数、已回收权限、最近授权到期、按后端 `menu` 分组展示页面及 `pages[].allowed_actions`（只显示该用户真正拥有的动作标签），明确“不切换当前登录身份，也不绕过真实接口校验”。仅管理员可进入该页面并调用接口（前后端双重）。

### 2.6 前端动态导航 / 路由守卫 / 缓存刷新

- `utils/nav.js` 新增 `buildNavGroupsFromMenu(menu, routes)`：分组名、顺序、页面标题来自 `/auth/menus`；只保留后端下发且本地路由表存在的页面；空分组自动丢弃；本地只提供 icon/desc/path。`MainLayout.vue` 的 `groups` 在后端 menu 非空时改用该函数（空时回退旧 `buildNavGroups`）。
- `stores/user.js` 新增 `applyMenuSnapshot(data)`（路由守卫/定时刷新共用），统一更新 `menu/permVersion/nextExpiryAt` 与 `user.permissions/data_scope/menu` 并写 localStorage；`refreshMenu()` 复用；`logout` 清理 `erp_next_expiry`。
- `router/index.js` 守卫：
  - 受保护路由每次导航 `await syncMenuSnapshot()`（节流 3s）调 `/auth/menus`，把最终有效权限写回 Pinia + localStorage，再判断 `allowed.has(to.name) || to.meta.legacy` 与 `canSeeRoute`；无权限时 `ElMessage` 提示并重定向到按后端菜单顺序的第一个可访问页面（不加载目标组件）。
  - 无任何后端菜单时失败关闭回登录，并避免与 `defaultPath()` 互相重定向；旧 `legacy` 地址仍可直达（须通过路由 meta 权限）。
  - `writeMenuSnapshot` 优先经 Pinia `applyMenuSnapshot`，Pinia 未激活时才退回直接写 localStorage。
- `MainLayout.vue`：`refreshPermissions()` 改为 `userStore.refreshMenu()`（与守卫同源），并按 `next_expiry` 调用 `scheduleExpiryRefresh()` 在临时授权到期后 1s 触发刷新；保留 60s 轮询 / focus / visibility / 403 `erp-perm-changed` 事件；无权限当前页即时重定向到首个可访问路由。`SideNav.vue` 导航项增加 `data-page` 便于 E2E/可访问性定位；折叠/搜索/收藏/最近逻辑复用未改。
- `/auth/menus` 返回的 `next_expiry` 由 `access_control.next_grant_expiry` 计算。

### 2.7 BOM 协作（bom-core 已接入，本 agent 未改 `routers/bom.py`）

提供给 bom-core 并已落地的接口：

- `data_scope_service.apply(db, user, "bom", stmt, owner_col=BillOfMaterials.created_by)`（列表 SQL 过滤；`bom` 默认 all，显式 user/role 规则可收紧为 own/department）。
- `data_scope_service.ensure(db, user, "bom", action="查看", owner=bom.created_by)`（`/api/boms/{id}`、`active/{product_id}`、`tree/versions/impact/stock/stock-tree/requirements/cost` 等入口统一校验）。
- `data_scope_service.warehouse_scope(db, user)` + `ensure_warehouse_access(db, user, warehouse_id)`（库存聚合/树/需求：设置仓库范围后无参或越权仓库返回 403；`bom_stock.py` 增 `warehouse_ids` 支持对允许仓库做 `in` 过滤）。
- 字段裁剪：`field_service.user_field_map(db, user, "bom")`（现已按最终有效权限计算）；BOM 嵌套结构（tree/impact/stock/requirements/versions.history）由 `bom.py` 内 `_narrow_*` 对注册字段逐一裁剪，等价于 `narrow_record`；`serialize_bom` 列表/详情继续走 `field_service.narrow_record`。
- 现状核对：`git diff` 确认 bom.py 已调用 `data_scope_service.ensure/apply/warehouse_scope/ensure_warehouse_access` 及 `_narrow_*`。

## 3. 修改文件

### 后端（由本 agent 修改）

- `backend/app/services/access_control.py`（有效权限/范围解析、预览快照支撑、到期时间）
- `backend/app/permissions.py`（用户级有效权限 helpers、敏感字段基线）
- `backend/app/deps.py`（get_current_user 附加有效上下文）
- `backend/app/scoping.py`（最终数据范围）
- `backend/app/services/data_scope.py`（委托统一解析、bom 资源、仓库校验 helper）
- `backend/app/services/field_guard.py`（多角色基线与配置）
- `backend/app/services/field_registry/service.py`（最终有效权限字段基线、多角色并集、缓存签名）
- `backend/app/routers/auth.py`、`backend/app/routers/access.py`（预览接口、`*` 约束、绑定 flush、缓存失效）
- 内联权限收口：`backend/app/routers/{approvals,data_exchange,decision,document_center,print_jobs,production_center,purchase,requisitions,sales,search,vision,partners}.py`；`backend/app/services/{approval_flow,exchange,quality,returns,risk,sales_orders,tags}.py`；`backend/app/services/print_center/service.py`；`backend/app/services/view_config/{service,recommend,ai_assist}.py`；`backend/app/ai/tools/{registry,queries}.py`

### 前端（由本 agent 修改）

- `frontend/src/utils/nav.js`、`frontend/src/stores/user.js`、`frontend/src/router/index.js`
- `frontend/src/layouts/MainLayout.vue`、`frontend/src/components/SideNav.vue`
- `frontend/src/views/AccessControl.vue`、`frontend/src/api/index.js`

### 新增测试 / 配置 / 证据

- `backend/tests/test_rbac_dynamic_nav.py`（8 个用例）
- `frontend/e2e/rbac-dynamic.spec.js`（7 个真实 E2E）
- `frontend/playwright.rbac.config.mjs`、`frontend/vite.rbac-e2e.config.mjs`（隔离端口 8010/5180 + 系统临时目录独立 SQLite，不污染开发库/其它并行 E2E）
- `docs/qa/RBAC_UPGRADE/01-sales-menu.png` … `08-deny-finance-redirect.png`（8 张真实截图）
- `docs/reports/RBAC_DYNAMIC_NAV_REPORT.md`（本报告）

## 4. 测试命令与结果

### 4.1 后端 pytest

- `python -m pytest tests/test_rbac_dynamic_nav.py -q`（在 `backend/`；本环境 `.venv` 无 pytest，使用全局 `python` 3.13 + fastapi 0.165 / sqlalchemy 2.0.36）→ **8 passed in 112.68s**。
- 回归子集：`python -m pytest tests/test_rbac_dynamic_nav.py tests/test_access_control.py tests/test_rbac_field_permission.py tests/test_dynamic_field_center.py tests/test_dynamic_view.py tests/test_pr09_permission_matrix.py tests/test_role_override_multi_instance.py -q` → **42 passed in 489.08s**。
- 早期基线（修改前）：`tests/test_access_control.py` 7 passed；修改后 7 passed；`tests/test_data_permission.py tests/test_permission_security.py tests/test_role_override_multi_instance.py tests/test_pr14_access_hardening.py` + 新用例 = 33 passed；`tests/test_access_control.py` 单独 7 passed。

新用例覆盖：
- admin 通配被用户级 deny 收回（`/auth/me` 不再 `["*"]`、决策驾驶舱菜单消失、`/api/decision/cashflow` 403，清空后恢复）。
- 用户级 allow + 有效期：授予 finance:view → 菜单/接口立即生效；直接改 DB 使 expires_at 过期 → 下一请求立即失效（不重启/不重登）。
- 内联状态机检查：主角色 quality + 附加 sales 的“多角色”可以提交销售订单；sales 用户被 deny `sales:manage` 后内联 `_require` 403（此前会绕过）。
- 多角色数据范围并集 + 用户级规则覆盖：sales + warehouse → data_scope=all 可见他人订单；用户级 sales own 规则重新收紧；伪造 `created_by` 参数不越权。
- BOM：默认 all；显式 user own 规则下 `data_scope.apply` SQL 只返回自己的 BOM、`ensure` 对他人 BOM 403；`ensure_warehouse_access` 无参/越权仓库 403、命中放行、未配置原样放行。
- 字段权限：sales 对 BOM 成本字段不可见（`user_fields`/`narrow_record` 都不含 `material_cost_total`、明细 `cost_price` 被剔除）；用户级 allow finance:view 后立即可见；用户级字段配置 `can_view=False` 对 admin 立即生效（新建行/改行均使缓存失效），恢复后重新可见。
- 预览接口：admin 200 且 `preview/readonly/impersonation=false`、无 `access_token/token`；权限/菜单/动作与 live `/auth/me`、`/auth/menus` 一致；授予 finance:view 后预览立即更新；sales 调用 403。
- 非 admin 角色编辑传 `["*"]` 被 400 拒绝且原权限不变。

### 4.2 前端构建

- `cd frontend && npm run build`（需将 `TMP/TEMP` 指向工作区内目录，系统临时目录 esbuild 临时文件在本机被拒）→ `✓ built in 12.75s`（最终代码）。
- 说明：首次直接 `npm run build` 遇到 `esbuild` 临时文件 `Access is denied`（环境/临时目录权限），改 TMP 到 `frontend/.tmp-build` 后通过；不是代码错误。

### 4.3 真实 E2E（真实后端 + 真实前端，无 mock）

命令：`cd frontend && npx playwright test -c playwright.rbac.config.mjs`

最终结果：**7 passed (36.6s)**（独立端口 8010 / 5180，独立临时 SQLite 演示库，自动创建/清理 4 个测试账号 `rbt_sales/rbt_wh/rbt_prod/rbt_multi`）。

用例：
1. RBAC-01 销售账号菜单（有销售中心/销售管理，无财务/系统设置/账号权限）且直接访问 `/#/finance-center`、`/#/access-control` 被拦截并提示。
2. RBAC-02 仓库账号（仓库中心/库存仓储可见；无客户与供应商、财务管理；无 partner-center/finance-center；直达 access-control/finance-center 被拦截）。
3. RBAC-03 生产账号（生产中心/BOM 中心/生产管理可见；无财务/系统管理；直达 finance-center 被拦截）。
4. RBAC-04 多角色（quality + warehouse）菜单/权限并集：API 与侧栏均含 quality、warehouse-center、quality:manage、inbound:manage，不含 finance。
5. RBAC-05 管理员在账号与标签权限页选中 `rbt_sales` 后预览卡片显示“销售中心 + sales:manage”、无财务管理/系统管理中心；普通用户调用预览接口 403。
6. RBAC-06 不退出登录：管理员 allow finance:view → 3.3s 后用户直接访问 `/#/finance-center` 成功且侧栏出现财务管理；改为 deny finance:view → 直接访问被拦截回退、侧栏财务入口消失、`/api/decision/cashflow` 返回 403；结束清空授权。
7. RBAC-07 由后端菜单驱动的侧栏仍支持筛选、收藏/取消收藏、收起/展开。

截图证据（`docs/qa/RBAC_UPGRADE/`）：`01-sales-menu.png`、`02-sales-direct-url-denied.png`、`03-warehouse-menu.png`、`04-production-menu.png`、`05-multirole-menu.png`、`06-admin-preview-sales.png`、`07-grant-finance-without-relogin.png`、`08-deny-finance-redirect.png`。

> 备注：首次尝试复用默认 8000/5173 端口时与另一并行 E2E 实例冲突（对方 Playwright 结束会关闭 webServer；其 e2e 临时目录还被 Vite watcher 扫描导致 EBUSY）。因此新增 `playwright.rbac.config.mjs` + `vite.rbac-e2e.config.mjs` 使用独立端口与临时库，并在 Vite 配置忽略 e2e 临时目录；默认 `playwright.config.js` 及测试未改。

## 5. 已知风险 / 未完成 / 后续建议

1. **`backend/app/services/pro_data.py` 旧接口仍按主角色字符串**：`inventory_lines/purchase_settlement/bom_master_detail/bom_master_compare/product_360` 内部 `can_view_cost(role)` / `has_permission(role, ...)` 接收 `role: str`（由 `routers/pro_data.py` 传 `user.role`）。用户级 deny 或多角色授权下这些金额/成本字段可见性可能与最终有效权限不一致。建议后续把这些函数改为接收 `user` 并用 `user_has_permission`。本轮未改以控制范围。
2. **`backend/app/routers/ai.py` 的 `insight_types_for(user.role)`** 仍只按主角色取 AI 洞察类型；数据范围已走最终 `scope_owner`。建议后续按 `_effective_role_keys` 合并 insight_types。
3. **`backend/app/services/doc_import/dispatcher.py` 第 142 行** `own_scope(task.role)` 使用角色字符串设置新客户 owner 默认值；不影响权限校验，仅默认归属可能用主角色。
4. **多角色显式 DataScopeRule 的合并语义**：选择“最宽松的一条”（排序 all > department > warehouse/customer/supplier > own），不是 SQL 集合的严格并集（例如 own ∪ warehouse 不是 OR 查询，而是取 warehouse）。这是本轮明确的折衷，已写入 `access_control._SCOPE_RANK` 注释；文档与 UI 仍需让管理员知晓。用户级规则仍绝对优先。
5. **`delete_user` 未清理孤儿 `user_role_bindings` / `user_permission_grants`**：E2E 清理删除临时用户后发现旧绑定残留（SQLite 复用 id 时导致重新分配同名角色 UNIQUE 冲突）。本轮在 `update_user_roles` 加 `db.flush()` 修复重新分配崩溃；建议在 `routers/users.py:delete_user` 同时删除绑定/授权，或加外键级联。（未改，避免超出本轮范围。）
6. **真实 SQLite 服务的审计日志 append-only 触发器与 `audit.record` 的 INSERT→UPDATE 冲突**：在独立 uvicorn 真实服务中每次 `audit.record` 都会因 `trg_audit_logs_append_only_update` 抛 `IntegrityError` 被 `record()` 捕获（日志刷栈，业务继续）。这不是本轮 RBAC 改动引入（E2E 初始即出现），但会影响审计留痕完整性，建议交给审计/数据库负责模块处理（例如改为一次 INSERT 带 hash 或触发器允许首次 hash 回填/调整写入顺序）。本轮未改 `audit.py` / `database.py`。
7. **`/auth/menus` 3s 守卫同步 + 60s 轮询是最终一致**：权限撤销后若用户一直停留在同一页面且不发请求、不切路由、不触发 focus/visibility，最迟 60s 才跳转；下一次 API 请求由后端立即 403，前端 403 事件会立即刷新。到期授权由 `next_expiry` 精确调度。
8. **E2E 测试账号/临时库**：使用系统临时目录 `ai-erp-rbac-e2e-data-<pid>-<ts>` 独立 SQLite（含演示种子），不会写入 `backend/erp.db`；每次运行临时目录保留，可定期清理。`frontend/playwright.rbac.config.mjs` 中测试专用端口 8010/5180 若被占用需换端口。

## 6. 结论

- 最终有效权限（多角色 + 用户级 allow/deny + 有效期）现在由 `access_control` 单一口径计算，并在 `require_perm`、内联业务判断、字段基线、数据范围、菜单接口与前端守卫/侧栏/按钮间保持一致。
- 管理端新增只读预览（接口 + UI），可核对任意账号的最终菜单与可执行动作，不冒充登录、不绕过真实权限。
- 后端新增 8 个 pytest 用例、前端新增 7 个真实 E2E 并产出 8 张截图；所有改动保留在工作树，未提交。
