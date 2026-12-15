# AI-ERP 1.4.1 角色动态导航 E2E 报告

## 1. 测试环境

- 后端：FastAPI + SQLite，真实演示账号 `admin/admin123`、`sales01/123456`；
- 前端：Vite + Element Plus，真实接口，无 mock；
- 浏览器：Playwright Chromium；
- 权限数据：首次登录自动初始化 15 类角色模板。

## 2. 后端测试

命令：

```
cd backend
.\.venv\Scripts\python.exe -m pytest tests/test_access_control.py -q
```

结果：

```
6 passed (52.27s)
```

| 用例 | 验证点 | 结果 |
|---|---|---|
| `test_role_templates_are_editable_and_revocation_is_immediate` | 15 类角色存在；修改销售角色权限后，`/auth/me`、`/auth/menus`、`/api/sales-orders` 立即变化（403） | PASS |
| `test_menu_is_returned_by_backend_per_role` | 管理员菜单含系统设置/财务/BOM；销售菜单不含财务/系统设置；销售调用 `/api/access/*` 403 | PASS |
| `test_user_level_grants_and_temporary_expiry` | 用户级 deny 立即生效；过期 allow 不生效；清空后恢复；变更记录可查 | PASS |
| `test_multi_role_binding_extends_navigation` | 销售附加仓库角色后获得 `inbound:view` 与入库菜单，主角色销售菜单保留 | PASS |
| `test_admin_role_cannot_lock_itself_out` | 管理员角色不能移除 `*`、不能停用 | PASS |
| `test_custom_role_can_be_created_and_assigned` | 自定义角色创建、绑定账号、有效权限正确、使用中不可删除 | PASS |

关联权限回归：

```
pytest tests/test_permission_security.py tests/test_data_permission.py tests/test_rbac_field_permission.py -q
全部通过
```

## 3. Playwright E2E

命令：

```
cd frontend
npx playwright test e2e/role-nav.spec.js --reporter=list
```

结果：

```
2 passed (3.1s / 1.5s)
```

| 用例 | 验证点 | 结果 |
|---|---|---|
| 管理员可见系统设置与财务，销售账号的菜单被后端裁剪 | 管理员侧边栏含「系统设置」「财务管理」；`/access-control` 页面加载，标签权限显示角色模板与销售经理；切换销售后侧边栏无系统设置/财务管理；直接访问 `/#/access-control` 被路由守卫拦走 | PASS |
| 未授权账号调用管理接口与财务接口均被服务端拒绝 | 销售令牌调用 `/api/access/roles` 403、`/api/access/users/1` 403、`/api/payables` 401/403；`/api/auth/menus` 不返回财务与系统设置且 `perm_version > 0` | PASS |

## 4. 既有 E2E 回归

```
npx playwright test e2e/core-modules.spec.js e2e/business-data.spec.js e2e/decision-center.spec.js --reporter=list
6 passed (32.0s)
```

其中 `销售角色无法直接调用财务敏感接口，管理员可以` 在动态权限改造后仍通过。

## 5. 安全覆盖清单

| 场景 | 预期 | 结果 |
|---|---|---|
| 未登录访问业务接口 | 401 | 通过 |
| 普通员工访问管理员页面 | 路由跳转 + 接口 403 | 通过 |
| 销售访问财务接口 | 403 | 通过 |
| 销售访问账号权限接口 | 403 | 通过 |
| 修改角色权限后旧令牌 | 下一次请求即 403 | 通过 |
| 过期临时授权 | 自动失效 | 通过 |
| 用户级 deny 覆盖角色 | 立即生效 | 通过 |
| 多角色叠加 | 权限并集、菜单扩展 | 通过 |

## 6. 未覆盖项

1. 多实例部署下其他进程的角色覆盖缓存刷新：需等待各实例下一次登录/菜单请求；数据库授权判断本身即时。
2. 真实企业 SSO/LDAP 账号同步未接入。
3. 字段权限与动态角色组合的 UI 级联未新增 E2E（沿用既有字段权限测试）。

## 7. 全量后端回归

- 结果：`511 用例，509 passed / 2 failed`；2 个失败已在本 PR 修复，`tests/test_dynamic_view.py` 定向复跑 `11 passed`；
- CI：https://github.com/hukun2005/ai-erp/pull/59/checks。

## 8. PR

- PR-B：https://github.com/hukun2005/ai-erp/pull/59
