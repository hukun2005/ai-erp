# AI-ERP 企业级规模与并发实测报告（PR-H1）

> 基线：`main` `1168d2a`
> 测试脚本：`backend/scripts/bench_enterprise_scale.py`
> 环境：Windows 11 / Python 3.13.15 / SQLite 临时库
> 日期：2026-12-16

## 1. 测试数据规模

`full` 档实际构造并验证：

| 数据 | 数量 |
|---|---:|
| 商品/物料 | 10,000 |
| 客户 | 5,000 |
| 供应商 | 5,000 |
| 库存余额 | 100,000 |
| 库存流水 | 100,000 |
| 销售订单 | 20,000 |
| 销售明细 | 40,000 |
| 采购订单 | 20,000 |
| 采购明细 | 40,000 |
| 生产订单 | 10,000 |
| 发票/财务记录 | 50,000 |
| **总业务行** | **400,000** |

- 数据构建耗时：**88.5 秒**
- 临时 SQLite 库大小：**71.5 MB**
- 数据使用真实关联：订单关联客户/供应商与商品，库存关联商品/仓库/库位/批次，生产订单关联商品与仓库。
- 数据写入临时目录，不污染业务库。

## 2. 连接池发现与修复

首次使用默认连接池跑 25/50/100 并发时失败：

```text
sqlalchemy.exc.TimeoutError: QueuePool limit of size 5 overflow 10 reached,
connection timed out, timeout 30.00
```

即 `main` 默认 `pool_size=5, max_overflow=10`，只能容纳 15 个连接；企业级并发开始排队超时。

修复：

- `DB_POOL_SIZE`、`DB_MAX_OVERFLOW`、`DB_POOL_TIMEOUT` 支持 `.env` 配置。
- SQLite 文件库默认 `10 + 90 = 100` 个连接；PostgreSQL 等共享数据库默认 `10 + 20`。
- `backend/app/database.py` 在非内存库上显式配置连接池；内存 SQLite 仍使用兼容的单线程池。
- `backend/tests/test_database_pool_config.py` 固化连接池配置。
- `bench_enterprise_scale.py` 使用同一组连接池配置。

## 3. 顺序查询结果（10 次采样）

| 接口 | HTTP | 中位 | P95 | P99 | 最大 | 目标 | 结果 |
|---|---|---:|---:|---:|---:|---|---|
| `/api/products` | 200 | 137.7 ms | 137.7 ms | 137.7 ms | 137.7 ms | ≤1s | 通过 |
| `/api/sales-orders` | 200 | 461.4 ms | 461.4 ms | 461.4 ms | 461.4 ms | ≤1s | 通过 |
| `/api/purchase-orders` | 200 | 237.0 ms | 237.0 ms | 237.0 ms | 237.0 ms | ≤1s | 通过 |
| `/api/production-center/orders` | 200 | 374.4 ms | 374.4 ms | 374.4 ms | 374.4 ms | ≤1s | 通过 |
| `/api/invoices` | 200 | 424.0 ms | 424.0 ms | 424.0 ms | 424.0 ms | ≤1s | 通过 |
| `/api/inventory/stock` | 200 | 59.2 ms | 59.2 ms | 59.2 ms | 59.2 ms | ≤1s | 通过 |
| `/api/inventory/logs` | 200 | 71.2 ms | 71.2 ms | 71.2 ms | 71.2 ms | ≤1s | 通过 |
| `/api/decision/overview` | 200 | 14,036.8 ms | 14,036.8 ms | 14,036.8 ms | 14,036.8 ms | ≤3s | **未通过** |

说明：10 个样本时 P95/P99 落在最大值上，不能当作稳定分位数；普通查询目标通过，复杂经营驾驶舱概览未通过。

## 4. 并发读结果（含 `/api/decision/overview`）

每并发档每 worker 2 个请求，请求在 8 个读接口间轮询：

| 并发用户 | 请求数 | 错误 | 错误率 | 平均 | P95 | P99 | 最大 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 20 | 0 | 0% | 3,103.7 ms | 25,082.1 ms | 28,307.8 ms | 28,307.8 ms |
| 25 | 50 | 0 | 0% | 12,906.9 ms | 102,849.5 ms | 104,260.5 ms | 104,260.5 ms |
| 50 | 100 | 0 | 0% | 29,287.6 ms | 230,034.8 ms | 236,332.3 ms | 236,776.9 ms |
| 100 | 200 | 0 | 0% | 71,030.1 ms | 539,906.8 ms | 549,012.8 ms | 550,078.4 ms |

结论：

- 连接池修复后，100 并发 **错误率为 0**；之前会因连接池耗尽直接抛异常。
- 但 P95 延迟严重超过目标；主要被 `/api/decision/overview` 的复杂计算拖垮，不能宣称“100 用户性能通过”。
- 该结果是 SQLite + 单进程 TestClient 的真实耗时，不是网络吞吐基准；不能直接等同于生产多实例吞吐。

## 5. 瓶颈定位

使用 cProfile 对 full 数据单独分析 `/api/decision/overview`：

- 修复前：`overview` 约 **12.7 秒**；其中 `core_metrics` 1.21s、`health_score` 6.61s、`detect_anomalies` 3.9s。
- 主要问题 1：`receivable_basis` / `payable_basis` 用 ORM 加载全部订单对象，一次概览内重复调用 5–8 次；profile 中出现约 **93,334 次 ORM 实例加载**。
- 主要问题 2：`health_score` 内部再次调用 `detect_anomalies`，而 `overview` 又调用一次，同一请求重复计算全部异常。
- 主要问题 3：full 数据产生 **84,902 条异常**（大量库存积压、长期未入库采购单、长期未完成订单），`overview` 只返回前 10 条却构造了全部异常字典。
- 主要问题 4：`detect_anomalies` 在 SQLite 上执行 141 次查询，其中部分是 Python 循环中的对象读取；异常数量放大后固定成本显著。

### 本轮已做的优化

1. `receivable_basis` 改为 `select(SalesOrder.id, order_no, customer_id, total_amount, order_date)` 列查询，不再加载 ORM 实体。
2. `payable_basis` 的历史订单回退分支也改为列查询，不再加载 `PurchaseOrder` ORM 实体。
3. `overview` 只计算一次异常，把结果传给 `health_score`；`health_score` 新增可选 `anomalies` 参数避免重复检测。
4. 新增回归测试 `test_decision_center_efficiency.py`，断言一次 overview 只调用 `detect_anomalies` 一次。
5. 财务/应收/应付与决策中心相关回归：18 passed（`test_decision_center.py`、`test_decision_center_efficiency.py`、`test_pr07_finance_precision.py`）。
6. 连接池配置回归：1 passed。

优化后同一 full 数据的目标函数耗时：

| 函数 | 优化前 | 优化后 |
|---|---:|---:|
| `overview` 直接调用 | 12.7 s | **7.5 s** |
| `core_metrics` | 1.21 s | 0.32 s |
| `health_score` | 6.61 s | 3.98 s |
| `detect_anomalies` | 3.9 s | 2.95 s |

优化后仍未达到 3 秒目标；完整 100 并发基准未在优化后重新跑完，本报告不把 7.5 秒包装成通过。

## 6. 目标达成情况

| 目标 | 结果 |
|---|---|
| 10 万级业务数据 | 已完成 full 数据构造，400,000 行，71.5 MB |
| 普通查询 P95 ≤1s | 7 个普通读接口通过；经营驾驶舱未通过 |
| 复杂报表 P95 ≤3s | **未通过**（概览 14.0s，优化后直接调用 7.5s） |
| 100 用户并发 | 连接池修复后 0 错误；延迟未通过 |
| 核心业务错误率 <0.1% | 本读基准 0 错误；不代表写并发通过 |
| 并发写/幂等/重复过账 | 已有 `test_concurrency.py`、`test_idempotency_flow.py` 等回归；本脚本未覆盖 100 并发写 |
| 多实例 / 数据库断开 / 任务恢复 | **未完成**，需独立环境与测试 |

## 7. 下一步优化建议

1. `detect_anomalies` 增加收集上限与计数分离：overview 只构造前 N 条异常，完整列表由独立分页接口返回；当前 84,902 条全部构造是关键浪费。
2. 对长期未完成订单、长期未入库采购、库存积压使用 SQL 聚合/窗口查询替代逐对象 Python 循环。
3. 经营驾驶舱的 AR/AP 汇总做请求级缓存，避免 `core_metrics`、`health_score`、`detect_anomalies` 重复读同一基数。
4. 为 `/api/decision/overview` 拆分“总览”和“异常列表”接口，避免总览承担全量异常扫描。
5. 增加并行的写并发基准（销售出库、生产领料、收款核销、重复提交）与 PostgreSQL/MySQL 实例验证。
6. 在 100 用户目标下，以真实 HTTP 服务 + 多实例 + 独立数据库再测，不以 SQLite TestClient 结果代替生产结论。

## 8. 本轮明确未完成

- 未执行 100 并发写压测。
- 未完成 PostgreSQL/MySQL 真实数据库集成测试。
- 未完成多实例权限/任务/缓存同步测试。
- 未完成服务重启、数据库断连、任务恢复测试。
- 未完成经营驾驶舱 3 秒目标；本 PR 为性能基线与第一阶段优化，不宣称企业级性能验收通过。
