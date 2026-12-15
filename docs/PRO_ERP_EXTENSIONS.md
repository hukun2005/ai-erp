# PRO ERP 扩展能力（PR-13 / 分批交付）

- 分支：`feat/pro-erp-extensions`
- 任务书扩展项：HR、资产、预算、项目、多币种、开放 API（P2，可分批）
- 本批交付：**开放 API（只读 v1 + 客户端密钥管理）**；其余扩展项如实登记为未实现

---

## 1. 本批已实现：开放 API

### 1.1 数据模型

`api_clients`（`models.ApiClient`）：

| 字段 | 说明 |
|---|---|
| `name` | 客户端名称，唯一 |
| `key_prefix` | 密钥前 12 位，便于人工识别，不用于鉴权 |
| `key_hash` | SHA-256 哈希，**明文不落库** |
| `scopes` | 逗号分隔，支持 `stock:read`、`orders:read` |
| `rate_limit_per_min` | 每分钟调用上限（1–6000） |
| `is_active` | 停用后立即失效 |
| `last_used_at` | 最近调用时间 |

表由 `Base.metadata.create_all` 自动创建，旧库升级不需要手工 DDL。

### 1.2 管理接口（登录态 + `api:manage`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/open/clients` | 列表（永不返回密钥） |
| POST | `/api/open/clients` | 创建，**明文密钥只返回一次** |
| PATCH | `/api/open/clients/{id}` | 启停、调整 scope / 限流 |
| POST | `/api/open/clients/{id}/rotate` | 轮换密钥，旧密钥立即失效 |

创建、调整、轮换都写通用审计（谁、何时、改了什么）。

### 1.3 只读 v1 接口（`X-API-Key` + scope）

| 方法 | 路径 | scope | 返回 |
|---|---|---|---|
| GET | `/api/open/v1/stock` | `stock:read` | SKU、名称、单位、现存量、安全库存（不含成本价） |
| GET | `/api/open/v1/orders/sales` | `orders:read` | 单号、日期、客户、状态、金额 |
| GET | `/api/open/v1/orders/purchase` | `orders:read` | 单号、日期、供应商、状态、金额 |

调用示例：

```bash
curl -H "X-API-Key: erp_xxx" "http://127.0.0.1:8000/api/open/v1/stock?limit=20"
curl -H "X-API-Key: erp_xxx" "http://127.0.0.1:8000/api/open/v1/orders/sales?status=confirmed"
```

### 1.4 安全与限流

- 缺少/错误/停用密钥 → 401；scope 不足 → 403；超频 → 429；
- 密钥比对走 SHA-256 哈希，数据库泄露无法直接还原明文；
- 限流为**进程内滑动窗口**（单实例精确）；多实例部署需网关限流或 Redis，已在 §3 登记；
- v1 只读，不提供写接口，避免绕过审批与权限体系。

---

## 2. 验收证据

| 用例 | 结论 |
|---|---|
| `test_open_api_stock_requires_valid_key` | 无 key / 错 key 均 401；正确 key 返回库存且不含 `cost_price` |
| `test_open_api_scope_is_enforced` | 仅 `stock:read` 的 key 调订单接口 403；`orders:read` 可查采购订单 |
| `test_open_api_client_can_be_disabled_and_rotated` | 停用后 401；轮换后旧 key 401、新 key 200 |
| `test_open_api_rate_limit` | 限流 1 次/分钟：第一次 200，第二次 429 |
| `test_open_api_management_requires_permission` | 销售角色创建/查看客户端均 403 |

执行：
- `pytest -q tests/test_pr13_open_api.py tests/test_pr09_permission_matrix.py` → **8 passed**
- 权限矩阵测试已把 3 个 v1 端点登记为「API Key + scope」鉴权，新增未登记 API 仍会失败。

---

## 3. 未实现扩展项（如实登记，不声称已完成）

| 扩展项 | 现状 | 说明 / 建议 |
|---|---|---|
| HR 人事 | 未实现 | 需组织、员工、考勤、薪酬模型；薪酬涉及敏感字段权限，建议单独 PR |
| 固定资产 | 未实现 | 建议先做资产台账 + 月度折旧，再接入财务凭证 |
| 预算管理 | 未实现 | 需部门/科目/期间维度；执行率要能钩稽到真实单据，避免做“摆设预算” |
| 项目管理 | 未实现 | 与销售/采购/生产单据挂接，需先定义项目维度与分摊规则 |
| 多币种 | 部分基础 | 订单已有 `currency` 字段，但无币种表、汇率与折算规则；需独立迁移与报表改造 |
| 开放 API 写接口 | 未实现 | 写操作须走审批与幂等，建议后续按「下单/回款」两个场景单独设计 |
| 开放 API 管理界面 | 未实现 | 当前通过管理接口（curl/Swagger）操作；前端页面待补 |
| 多实例限流 | 未实现 | 当前进程内限流，多实例需 Redis/网关 |

> 结论：PR-13 按「可分批」交付开放 API 只读能力；其余扩展项未实现，已列明原因与后续拆分，不计入本 PR 完成项。
