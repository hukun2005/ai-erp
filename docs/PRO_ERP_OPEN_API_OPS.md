# PRO ERP 开放 API 运维收尾验收报告（PR-22）

对应交付报告 §5 第 6 项：开放 API 管理界面、Webhook 异步投递、可插拔限流。

## 1. 交付内容

### 1.1 可插拔限流

`backend/app/services/rate_limit.py`：

- 统一接口 `get_limiter().hit(key, limit, window)`，超限统一 429；
- `memory`（默认）：进程内滑动窗口，零依赖，适合单实例桌面版；
- `redis`：配置 `API_RATE_LIMIT_BACKEND=redis` + `REDIS_URL` 后使用 Redis 固定窗口计数，
  多实例共享同一额度；
- Redis 连接失败自动降级为进程内限流并记录告警，不会因为限流组件故障放行全部请求；
- 开放 API 鉴权改为调用该抽象，桶键仍为密钥哈希（轮换不继承旧窗口）。

配置校验：`API_RATE_LIMIT_BACKEND` 只允许 `memory` / `redis`，写错启动即失败。

### 1.2 Webhook 异步投递队列

`backend/app/services/webhook_queue.py`：

- 业务事务只把投递记录写入 outbox 并入队，后台守护线程负责 HTTP 调用，
  订阅端响应慢不再拖慢建单接口；
- 队列只存投递 id，进程重启后由既有调度器 `deliver_pending` 继续推进；
- 队列满不阻塞业务，投递保持 `pending` 交给调度器；
- 投递失败仍走既有指数退避与死信逻辑，人工重放接口不变；
- 开关：`WEBHOOK_DELIVERY_MODE=async` 启用；默认 `sync` 保持旧行为（测试与桌面单机不受影响）；
- 运行时状态：`GET /api/open/runtime` 返回限流后端与队列长度/统计。

### 1.3 开放 API 管理中心（前端）

新增页面「系统设置 → 开放 API 中心」（`OpenApiCenter.vue`）：

- API 客户端：创建（Scope/限流/有效期/IP 白名单）、启用停用、密钥轮换，
  新密钥明文只在弹窗中展示一次；
- Webhook：创建订阅、启用停用、按状态查看投递记录、死信重放；
- 顶部实时展示限流后端、投递模式与队列占用。

菜单与路由成对登记：`nav.py::NAV_GROUPS` 与 `routes.js`（`open-api-center`，权限 `api:manage`）。

## 2. 验收证据

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr22_open_api_ops.py `
  tests/test_pr13_open_api.py tests/test_pr16_open_api_platform.py
# 14 passed

cd frontend
npm run build
# ✓ built
```

用例覆盖：
1. 配置 redis 但未提供 URL 时退回进程内；Redis 不可用时降级限流仍然生效；
2. `WEBHOOK_DELIVERY_MODE=async` 下事件只入队，后台线程完成投递并回写成功状态；
3. `/api/open/runtime` 返回限流与队列状态，非授权角色 403。

## 3. 未完成与边界（如实登记）

| # | 事项 | 现状 | 计划 |
|---|---|---|---|
| 1 | 默认投递模式 | 默认 `sync`（保持旧行为），异步需显式开启 | 单机版建议保持 sync；多订阅端生产环境开启 async |
| 2 | 队列持久化 | 队列本身在内存，但投递记录在 outbox，重启可由调度器补投 | 如需严格顺序与优先级，换消息队列 |
| 3 | Redis 未随安装包分发 | 启用 redis 后端需自行安装 `redis` 包与 Redis 服务 | 由部署方按需安装 |
| 4 | 写入 API 覆盖范围 | 仍只开放销售/采购订单草稿 | 见交付报告 §5 第 7 项 |
| 5 | 前端页面无端到端用例 | 仅构建通过，未加 Playwright 场景 | 与其他页面统一补 E2E |
