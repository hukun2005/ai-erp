# AI-ERP 1.4.1 P0：账号角色动态导航与细粒度权限报告

## 1. 审计结论

现有 RBAC 为代码内静态定义：

- `backend/app/permissions.py`：`ALL_PERMISSIONS`、`ROLE_DEFINITIONS`、`has_permission(role, perm)`；
- 前端 `stores/user.js` + `layouts/MainLayout.vue` + `utils/nav.js`：按权限裁剪菜单；
- `services/data_scope.py`、`field_guard.py`：数据范围与字段权限；
- 路由 `require_perm` 已覆盖多数接口。

缺口：角色不可编辑、无多角色、无用户级授权、无有效期、无权限版本、无后端菜单接口、前端菜单完全由本地缓存权限推导。

## 2. 本轮实现（复用原 RBAC，不建第二套）

### 2.1 数据模型

| 表 | 用途 |
|---|---|
| `role_templates` | 可编辑角色模板（名称/说明/权限/数据范围/启停） |
| `user_role_bindings` | 用户附加角色（主角色仍是 `users.role`） |
| `user_permission_grants` | 用户级 allow/deny、有效期、原因、授权人 |
| `permission_change_logs` | 权限变更留痕 |
| `users.perm_version` | 权限版本，任何角色/授权变更递增 |

`ensure_schema` 为老库补 `users.perm_version`；其余表由 `Base.metadata.create_all` 增量创建，无 Alembic 依赖。

### 2.2 有效权限解析

```
有效权限 = ∪(主角色 + 附加角色权限) ∪ 用户级 allow − 用户级 deny
```

- 用户级 deny 优先级最高，可收回角色自带权限；
- 过期授权自动失效（无定时任务）；
- 系统管理员 `*` 短路，保留全部权限；
- 未知角色失败关闭（无权限）。

`require_perm` / `require_any_perm` 每次请求从数据库解析有效权限，因此撤销后下一次请求立即 403，不依赖重新登录。

### 2.3 后端菜单

`backend/app/nav.py` 定义「一级菜单 → 页面（标签）→ 操作权限」，与前端 `router/routes.js` 的 `route.name / meta.perm` 一一对应。

- `GET /api/auth/menus`：按有效权限返回可访问菜单、操作权限与 `perm_version`；
- 无授权标签与页面不下发；
- 菜单权限（页面可见）与操作权限（新增/编辑/删除/审核/导出/打印）独立配置。

### 2.4 管理接口（均需 `user:manage`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/access/catalog` | 标签权限树 + 操作权限目录 |
| GET/POST | `/api/access/roles` | 角色模板列表 / 新建自定义角色 |
| PUT/DELETE | `/api/access/roles/{key}` | 修改/删除角色（系统角色保护） |
| GET | `/api/access/users/{id}` | 账号有效权限、角色、授权、菜单 |
| PUT | `/api/access/users/{id}/roles` | 多角色授权 |
| PUT | `/api/access/users/{id}/grants` | 单独授权/回收/临时授权 |
| GET | `/api/access/change-logs` | 权限变更记录 |

账号页同时复用 `PUT /api/users/{id}` 维护部门/岗位，并复用 `data-scope` 接口配置仓库/客户/供应商范围。

## 3. 初始角色模板（可编辑）

系统首次登录时把 15 类角色写入 `role_templates`：

系统管理员、企业负责人、销售经理、销售人员、采购经理、采购人员、仓库管理员、仓库操作员、生产经理、生产人员、质量经理、质检人员、财务经理、财务人员、普通员工。

- 模板只是初始配置，管理员可修改权限/数据范围/名称；
- 可新建自定义角色并分配；
- 系统管理员角色禁止停用、删除或移除 `*`，防止企业把自己锁在系统外；
- 使用中的自定义角色不能直接删除。

## 4. 前端

新增 `views/AccessControl.vue`（路由 `access-control`，`user:manage`）：

- 账号权限：用户搜索、部门/岗位、多角色、用户级授权（allow/deny/有效期/原因）、当前有效权限、数据范围概览；
- 标签权限：角色列表、权限树（一级菜单 → 页面 → 操作权限）、保存即生效、自定义角色新建/删除；
- 变更记录：角色与账号授权变更留痕。

导航链路：

- `stores/user.js` 持久化后端菜单与 `perm_version`；
- `MainLayout` 以后端菜单为权威过滤路由，并在窗口聚焦、权限变更事件、每 60 秒刷新权限；
- `router/index.js` 同时校验后端菜单与 `meta.perm`，直接输入 URL 也无法进入无权限页面；
- `api/http.js` 收到 403 时广播 `erp-perm-changed`，立即刷新菜单并复查当前页面。

## 5. 权限变更即时生效

1. 保存角色/授权 → 后端更新数据；
2. 受影响用户 `perm_version += 1`；
3. 写入 `permission_change_logs`；
4. 下一次 API 请求由 `require_perm` 读库判断，已撤销权限立即 403；
5. 前端收到 403 或轮询发现版本变化后重新拉取 `/auth/me` 与菜单，刷新侧边栏并跳离无权限页面。

不依赖退出重登，也不使用长时间权限缓存。

## 6. 安全控制覆盖

- 页面 API：`require_perm` 覆盖路由依赖；
- 新增/修改/删除/审核/导出/打印/打印字段：沿用原接口权限；
- AI 查询接口：沿用 `ai:*` 权限与数据范围；
- 数据范围：`data_scope.py` 在 SQL 层过滤，直接调用 API 无法绕过；
- 字段权限：`field_guard.py` 保持原逻辑；
- 未登录：401；权限不足：403。

## 7. 测试结果

后端：

```
pytest tests/test_access_control.py -q
6 passed
```

覆盖：
- 15 类角色模板存在且可编辑；
- 修改销售角色后，销售账号 `/auth/me` 权限、`/auth/menus` 菜单、`/api/sales-orders` 立即变化；
- 管理员/销售菜单差异（销售无财务、无系统设置）；
- 销售直接调用 `/api/access/*` 403；
- 用户级 deny 立即生效、过期临时授权不生效、清空后恢复；
- 多角色叠加扩展菜单与权限；
- 管理员角色不能自锁；自定义角色创建与分配、使用中不可删除。

Playwright：

```
npx playwright test e2e/role-nav.spec.js --reporter=list
2 passed
```

覆盖：管理员侧边栏含系统设置/财务；销售侧边栏不含；直接访问 `/#/access-control` 被拦截；销售调用管理/财务接口 403；`/api/auth/menus` 不返回财务与系统设置。

## 8. 已知限制

1. 角色权限采用进程内覆盖缓存供历史 `has_permission(role, perm)` 调用；缓存由登录/菜单/权限变更接口刷新，多实例部署时其他实例在下一次登录或菜单请求后同步。
2. 主角色权限与附加角色权限取并集，暂不支持角色优先级或互斥。
3. 数据范围仍只支持 all/own 的角色默认值，更细的部门/仓库/客户/供应商规则继续由 `data_scope_rules` 配置，两者组合使用。
4. 前端轮询间隔 60 秒；若管理员刚撤销权限且用户停留在无请求页面，最迟 60 秒或下一次接口 403 时刷新。

## 9. PR

- PR-B：https://github.com/hukun2005/ai-erp/pull/59
