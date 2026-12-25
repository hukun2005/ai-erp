# 权限安全与数据隔离审计

基线 `1539fd6`，2026-12-25。本轮以静态检查既有 RBAC/数据范围实现和测试为主，未进行真实外部渗透、DNS/代理/桌面分发验收，未访问生产数据。

## 1. 权限体系

- 认证：`app/deps.py::get_current_user` 校验 Bearer JWT、用户存在且启用；每次请求重新读取用户有效权限和数据范围，`versioning` 之外的权限撤销不依赖用户重新登录。JWT 默认 HS256，过期时间来自 `ACCESS_TOKEN_EXPIRE_MINUTES`。
- 权限模型：`permissions.py` 的 `resource:action`；角色模板、多角色、用户级 allow/deny、过期时间由 `services/access_control.py` 合并，deny 优先，用户级 `*` 回收会枚举除 deny 之外的权限。`require_perm`/`require_any_perm` 是后端声明式入口。
- 路由门禁：`test_pr09_permission_matrix.py` 要求未声明权限的 `/api` 路由必须登记并写复核理由；`test_permission_security.py` 覆盖未登录拒绝、字段脱敏、数据范围及导出裁剪；`test_pr14_access_hardening.py` 覆盖文档关联写权限、报表 own 范围、采购价/销售价脱敏。
- 菜单/前端：后端返回按权限裁剪的 menu/centers；前端 `tests/unit/*.test.mjs` 本轮 18/18 通过，覆盖无权限隐藏、空菜单 fail-closed、页签权限、撤销后刷新。前端隐藏不是安全边界，关键操作仍由后端验证。

## 2. 本轮已确认的防护

- 未发现已有动态测试中跨用户访问销售订单详情/客户列表/库存范围成功的绕过；`test_permission_security.py` 中跨负责人销售订单返回 403，仓库 own scope 隐藏非授权库存，销售/仓库导出删除成本/价格字段。
- 多角色权限取并集、deny 可覆盖通配角色；临时授权 `expires_at` 到期后下一次请求即失效的逻辑在 `access_control._active_grants/effective_permissions`。
- 库存/采购/销售写接口均有 `require_perm` 或在路由函数内明确 `user_has_permission`；业务类的打印/附件部分仍有下述残余风险。

## 3. 未解决的 P1/P2 风险

1. **附件公开读取（P1）**：`backend/app/main.py:149-150` 直接挂载 `/uploads` 为 StaticFiles，无认证/权限依赖；`services/files.py` 生成的 URL 可被任何持有者访问。随机 UUID 仅降低猜名概率，不构成访问控制。打印/导出/图片/模板附件需要统一授权下载入口（按业务单据权限和数据范围），并补未授权 GET 回归。
2. **生产默认密钥/远程 TLS（P1）**：`config.py:33,185-190` 仅打印告警，允许内置 `dev-secret-key-please-change-in-production` 使用；`.env.example` 的 `change-me-to-a-random-string` 也不被默认值检查覆盖。CI 设置 `JWT_SECRET` 但代码读 `SECRET_KEY`，会导致测试/部署误以为已配置。远程桌面/局域网无强制 TLS，Bearer token 存前端 localStorage；不可直接暴露给不可信网络。
3. **没有真实多租户/组织隔离（P1 交付边界）**：模型无 tenant/organization 表；`users.tenant_id` 等是后续补的字段/默认值，不构成企业隔离。`DataScopeRule` 支持 own/department/warehouse/customer/supplier 等，但属于单租户下的数据范围，不能承诺多个企业共享库/附件存储时的隔离。
4. **登录/发送验证码频控不足（P1/P2）**：`routers/auth.py:42-55` 登录失败只审计，没有按账号/IP 的速率限制/锁定；公开注册发码依赖 `phone_verify` 既有频控（需在目标部署验证）。应作为公网/不可信局域网阻断项，试运行仅本机/受信内网。
5. **审计可信代理与监控（P2）**：`audit.py` 的客户端来源读取方式需要可信代理白名单；`/api/health` 不检查数据库/磁盘/备份；日志写盘、轮转、错误告警、指标未达到企业生产标准。
6. **权限覆盖仍需专项验证（P2）**：对详情、搜索、报表、导出、打印、后台任务和附件逐项做 IDOR 测试；本轮未完成全路由动态越权矩阵。特别是任何 `get_current_user` 路由（仅登录不校验具体权限）与菜单只读扩展相关映射，应做角色×接口回归。

## 4. 交付建议

- B 级试运行只允许单组织、本机/受信内网、普通权限账号；管理员/财务/库存关键权限由企业指定人员持有，开启审计复核。
- 正式交付前：强制随机 SECRET_KEY，HTTPS/反代/可信代理配置，登录限速与验证码频控验证，附件授权下载，诊断包脱敏并禁止默认携带业务库/密钥，完成角色×接口×数据范围越权矩阵和渗透复测。
- 不应把前端按钮隐藏、JWT 有效、菜单裁剪或前端本地权限缓存当作后端授权替代。
