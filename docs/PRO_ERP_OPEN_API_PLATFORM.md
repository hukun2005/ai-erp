# PRO ERP 开放 API 平台与 Webhook（PR-16）

- 分支：`feat/pro-erp-open-platform`
- 对应任务书：§11.1 API 管理中心、§11.2 API 能力（写入复用校验/幂等/审计）、§11.3 Webhook、§11.4 多实例
- 在 PR-13（只读 v1 + 客户端密钥）基础上继续开发

---

## 1. API 管理中心（§11.1）

`api_clients` 新增列（老库由 `ensure_schema` 幂等补列，新库由 `create_all` 建齐）：

| 列 | 说明 |
|---|---|
| `expires_at` | 有效期；过期后鉴权直接 401 |
| `ip_allowlist` | 逗号分隔来源 IP；为空表示不限制，配置后非白名单 403 |
| `call_count` | 成功调用次数 |
| `error_count` | 越权 / 超频 / IP 拒绝次数 |

管理接口（登录态 + `api:manage`）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/open/clients` | 列表（含有效期、白名单、调用统计，永不返回密钥） |
| POST | `/api/open/clients` | 创建，明文密钥只返回一次 |
| PATCH | `/api/open/clients/{id}` | 启停 / scope / 限流 / 有效期 / IP 白名单 |
| POST | `/api/open/clients/{id}/rotate` | 轮换密钥，旧密钥立即失效 |

## 2. 写入 API（§11.2）

新增 scope `orders:write`，两个写接口：

| 方法 | 路径 | scope | 说明 |
|---|---|---|---|
| POST | `/api/open/v1/orders/sales` | `orders:write` | 建**销售订单草稿** |
| POST | `/api/open/v1/orders/purchase` | `orders:write` | 建**采购订单草稿** |

写入约束（不绕过内部规则）：

1. **只落草稿**：审批、预留、扣库存、打印仍走内部流程，外部系统无法直接过账；
2. **业务校验复用**：客户/供应商、商品必须存在且启用，数量 > 0，单价不得为负；未给单价时回落到商品档案价（销售价 / 成本价）；
3. **金额统一口径**：合计走 `services.finance_calc.order_totals`（Decimal + 按分舍入），与内部建单一致；
4. **幂等**：`Idempotency-Key` 请求头 + `api_idempotency_keys` 表（客户端 + 键唯一），重复提交返回首次响应，不会重复建单；
5. **审计**：建单写通用审计（`username=api:<客户端名>`、单据类型/单号/金额），可追溯到具体客户端；
6. **数据范围**：开放 API 以客户端身份建单，`created_by=api:<客户端名>`，后续在内部列表里与人工单据同样受数据范围约束。

请求示例：

```bash
curl -X POST http://127.0.0.1:8000/api/open/v1/orders/sales \
  -H "X-API-Key: erp_xxx" \
  -H "Idempotency-Key: 20261216-0001" \
  -H "Content-Type: application/json" \
  -d '{"customer_id": 1, "tax_rate": 13, "items": [{"sku": "SKU-1001", "quantity": 2}]}'
```

## 3. Webhook（§11.3）

数据模型：

- `webhook_endpoints`：url、secret、events（逗号分隔，`*` 表示全部）、is_active、failure_count、last_success_at；
- `webhook_deliveries`：事件、去重键、原始报文、状态（pending/retrying/success/dead）、尝试次数、响应码、最后错误、下次重试时间。

支持事件：`sales_order.created`、`sales_order.status`、`purchase_order.created`、`purchase_order.status`、`inbound.confirmed`、`outbound.shipped`、`production.completed`、`payment.received`。

投递机制：

1. **签名**：`X-ERP-Signature: sha256=<HMAC-SHA256(secret, raw_body)>`，接收方用原始报文校验，避免代理改写 body 后误判；
2. **头信息**：`X-ERP-Event` 事件名、`X-ERP-Delivery` 投递 ID，便于幂等与排查；
3. **失败重试**：按 1 / 5 / 15 / 60 / 180 分钟退避，超过 6 次进入死信（status=dead），死信保留原始报文；
4. **调度推进**：`scheduler` 每分钟执行 `deliver_pending`，进程重启后继续推进（状态全部落库）；
5. **人工重放**：`POST /api/open/webhooks/deliveries/{id}/retry`；
6. **投递日志**：`GET /api/open/webhooks/deliveries?status=dead` 可按状态查询。

事件已接入：内部销售/采购建单与状态变更、入库确认、出库发货、收款登记、开放 API 建单。生产完工事件常量已登记，待生产闭环补齐后接入（见 §6）。

## 4. 验收证据

`pytest -q tests/test_pr16_open_api_platform.py` → **6 passed**

| 用例 | 结论 |
|---|---|
| `test_write_api_creates_draft_and_is_idempotent` | 建单返回 `draft`、金额 300；同幂等键二次提交返回同一单号，库中仅 1 单；`created_by` 以 `api:` 开头 |
| `test_write_api_requires_write_scope` | 仅 `stock:read` 的 key 调用写接口 403 |
| `test_client_expiry_and_ip_allowlist` | 过期 key 401（提示「已过期」）；白名单外 403；`error_count` 自增 |
| `test_webhook_signature_and_success` | 建单触发 webhook，`X-ERP-Event` 正确，签名与 `signature(secret, body)` 一致，投递状态 success |
| `test_webhook_retry_then_dead_letter` | 网络异常 → retrying（attempts=1，记录 RuntimeError）→ 多轮推进后 dead，订阅端 failure_count 递增 |
| `test_webhook_management_requires_permission` | 销售角色访问 Webhook 管理 403 |

回归：`pytest -q tests/test_pr13_open_api.py tests/test_pr09_permission_matrix.py` 通过；新增两个 v1 写端点已在权限矩阵白名单登记鉴权方式。

## 5. 未完成与边界（如实登记）

| # | 事项 | 现状 | 建议 |
|---|---|---|---|
| 1 | Webhook 即时投递在请求线程内同步执行（5s 超时） | 订阅端慢时会拖慢建单响应 | 改为独立队列/线程池，业务事务只写 outbox |
| 2 | 生产完工事件未接入 | `production.completed` 已登记但无触发点 | 生产闭环补齐后接入 `production.change_status` |
| 3 | 限流仍是进程内滑动窗口 | 多实例各自计数，额度被放大 | 需 Redis/网关限流（§11.4） |
| 4 | 写入 API 仅覆盖销售/采购订单草稿 | 出入库、生产工单、应收应付写入未开放 | 按场景逐个评估，必须复用审批与幂等 |
| 5 | 管理界面 | 本次仅提供后端接口；前端「开放 API 中心」页面未做 | 单独 PR 补前端页面（客户端/Webhook/投递日志） |
| 6 | IP 白名单不做 CIDR | 仅精确匹配单个 IP | 需要网段时再引入 CIDR 解析 |
| 7 | 密钥轮换无宽限期 | 轮换后旧密钥立即失效 | 如需平滑切换，可支持「双密钥并存 N 分钟」 |
