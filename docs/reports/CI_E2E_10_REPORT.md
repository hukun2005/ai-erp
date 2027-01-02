# CI / Playwright E2E 稳定性专项报告（企业交付质量提升 10.0）

## 1. 审计范围

- 最新 `main`：`139bcc7`（PR #120 合并后），对应 GitHub Actions 运行
  [53254317873](https://github.com/hukun2005/ai-erp/actions/runs/53254317873)。
- 该次运行 5 个 Job 结果：后端测试（SQLite）通过、后端测试（PostgreSQL）通过、前端构建通过、
  桌面端配置检查通过，仅 **端到端验收（Playwright + 真实后端）失败**（125 passed / 2 failed / 2 skipped）。
- 失败用例：
  1. `e2e/uiux-tabs-auto-center.spec.js:321` AUTO-04（采购角色访问财务中心未重定向）
  2. `e2e/uiux3-centers.spec.js:280`（权限收回后 `?tab=returns` 未归一为 `?tab=quotes`）
- 审计对象：`.github/workflows/ci.yml`、`frontend/e2e/*`、`backend/app/audit.py`、
  `backend/app/services/access_control.py`、`backend/app/routers/auth.py`、`backend/app/main.py`、
  `frontend/src/router/index.js`、`frontend/src/views/BusinessCenterTabs.vue`。

## 2. 证据采集（非猜测）

从失败运行下载并解析了 `playwright-report` 与 `backend-e2e-log` 两个 CI 产物：

### 2.1 浏览器 Trace

| 用例 | 现象 |
|---|---|
| AUTO-04 | 进入采购中心后约 4.8s 起，`/api/suppliers/all`、`/api/purchase-orders`、`/api/creation-center/actions`、`/api/auth/menus` 等全部请求挂起（`status=-1`，耗时 20s 超时）；随后 `PUT /api/access/users/8/grants` 耗时 **71s**，`/api/inbox/unread-count` 耗时 **90s** 才返回。路由守卫等待 `/api/auth/menus`，15s 内拿不到响应，URL 停留在 `/#/finance-center`。 |
| uiux3-centers | `PUT /api/access/users/1/grants` 成功后 0.1s 内，`/api/auth/menus`、`/api/sales-orders`、`/api/returns/sales` 全部挂起无响应；`availableTabs` 已正确收缩（页面标签已变成 3 项），但 `router.replace` 被守卫里的 `/api/auth/menus` 阻塞，URL 15s 内停留在 `?tab=returns`。 |

结论：两条失败都不是前端权限判断错误，而是 **E2E 后端在并发请求下整体卡死** 导致所有请求超时。

### 2.2 后端运行日志（`uvicorn-e2e.log`）

- 多次出现 `sqlite3.OperationalError: database is locked`，共 8 处。
- 审计中间件记录 403 越权时抛出：`写入审计日志失败：越权访问 ... [SQL: BEGIN IMMEDIATE] database is locked`。
- 认证接口直接 500：
  - `GET /api/auth/menus` → 500，SQL 为
    `DELETE FROM user_role_bindings WHERE user_role_bindings.user_id NOT IN (SELECT users.id FROM users)`
  - 同一次运行还有 `DELETE FROM user_permission_grants ...` 同样报 `database is locked`。

## 3. 根因

### 根因 1：认证读热路径每次都执行写清理

- 位置：`backend/app/services/access_control.py` 原 `ensure_templates()`（第 270-307 行）。
- 每次调用都无条件执行两条 `DELETE ... WHERE user_id NOT IN (SELECT id FROM users)`（清理历史孤儿授权）。
- 调用点：`routers/auth.py` 的 `/auth/login`、`/auth/me`、`/auth/menus`，以及用户/角色相关接口。
- 影响：前端每次登录、导航守卫、权限轮询、每 60s 定时刷新都会触发这两条 DELETE。
  SQLite 下每个读请求都去抢库级写锁；页面一次并发发出 10+ 请求时写锁排队，触发
  `busy_timeout=30000` 长时间等待甚至 `database is locked` 500。PostgreSQL 下同样是无意义写放大、
  行锁竞争与死元组来源（属于性能专项问题）。

### 根因 2：审计中间件在事件循环里同步写库

- 位置：`backend/app/audit.py` 原 `AuditMiddleware.dispatch()`。
- `dispatch` 是 `async`，却直接同步调用 `_identity()`（查库）和 `record()`（`BEGIN IMMEDIATE` + 插入审计 + 提交）。
- SQLite 等锁最坏 30s，期间 **整个 asyncio 事件循环被阻塞**，所有并发请求（包括与审计无关的 GET）一起挂起，
  与 Trace 中"全部请求同时挂起、随后一起恢复"完全吻合。

## 4. 修复内容

| 文件 | 修改 | 说明 |
|---|---|---|
| `backend/app/services/access_control.py` | 新增 `cleanup_orphan_grants(db)`；`ensure_templates()` 移除无条件 DELETE，仅保留只读查询与首次缺失模板补建 | 孤儿清理不再是请求热路径写操作 |
| `backend/app/main.py` | `lifespan` 启动时调用一次 `cleanup_orphan_grants(db)` 并提交 | 历史遗留孤儿授权仍在启动时清理；账号删除接口 `routers/users.py::delete_user` 已同步删除绑定与授权 |
| `backend/app/audit.py` | `AuditMiddleware` 把 `_identity` + `record` 放入 `run_in_threadpool`；SQLite 审计写入增加进程内锁 `_SQLITE_AUDIT_LOCK` 与有限重试（4 次，指数退避） | 单条 403 审计的等锁不再冻结事件循环；SQLite 多线程审计写入不再互相抢锁 |

未改动任何 E2E 用例断言、未删除测试、未使用 `continue-on-error`、未降低权限测试标准。

## 5. 测试方法

1. 新增后端回归测试 `backend/tests/test_hot_path_write_guard.py`（6 条）：
   - `/api/auth/menus`、`/api/auth/me` 初始化后再次请求必须 **零 DML**（用 SQLAlchemy `before_cursor_execute` 监听全部语句）；
   - `ensure_templates` 模板已存在时只读；
   - 孤儿授权清理只删无效 `user_id` 行，保留现存账号附加角色与用户级授权；
   - 403 时审计 `record` 必须在线程池执行（断言无运行中的事件循环）；
   - 模拟 SQLite `BEGIN IMMEDIATE` 首次锁冲突，审计写入重试成功且哈希链校验通过。
2. 本地复现与验证（与 CI 同构：全新 SQLite 库 + 真实 uvicorn 后端 + Vite 前端 + Playwright Chromium）：
   `npx playwright test e2e/uiux-tabs-auto-center.spec.js e2e/uiux3-centers.spec.js --reporter=line`
3. 检查该次运行的 `backend/uvicorn-e2e.log`：`database is locked`、`Exception in ASGI`、`500 Internal`、
   `写入审计日志失败` 计数必须为 0。

## 6. 测试结果

| 项目 | 结果 |
|---|---|
| `pytest tests/test_hot_path_write_guard.py tests/test_role_override_multi_instance.py tests/test_permission_security.py tests/test_access_control.py` | **23 passed** |
| 目标 E2E：`uiux-tabs-auto-center.spec.js`（AUTO-01 ~ AUTO-09）+ `uiux3-centers.spec.js`（5 条） | **15 passed（2.3m）**，含原失败用例 AUTO-04 与 uiux3-centers:280 |
| 该次 E2E 后端日志 | `database is locked`=0、`Exception in ASGI`=0、`500 Internal`=0、`403 Forbidden`=21、`写入审计日志失败`=0 |
| GitHub Actions 全量 CI（含全部 E2E） | 见本分支 PR 检查结果（提交后由 CI 实际运行，不预判） |

## 7. 失败项与未完成事项

- 本次只针对 CI 实际暴露的两个失败做了根因修复与验证；全量 E2E（约 127 条）依赖 PR 触发的 GitHub Actions 运行确认。
- E2E 用例中仍有 43 处 `waitForTimeout`（分布在 14 个 spec，主要是视觉/主题切换类断言），属于稳定性技术债，本轮未逐一改写。
- 仍有部分写操作在 GET 路径上（如业务接口内的自动状态同步），本轮只治理了认证热路径与审计阻塞，其余留待性能专项逐项审计。
- E2E 后端仍使用 SQLite（CI 既定配置），高并发写场景的最终形态是 PostgreSQL 集成测试 Job，两者均已保留。

## 8. 后续建议

1. 把"读接口不得产生写语句"的监听断言扩展到更多高频接口（工作台、业务中心列表、待办计数）。
2. 在 CI 中增加 E2E 后端日志扫描：出现 `database is locked` 或 500 时直接判失败，防止同类问题以"偶发超时"形式复发。
3. 逐步把纯视觉等待的 `waitForTimeout` 替换为可验证状态断言。
