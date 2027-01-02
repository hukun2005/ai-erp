# PostgreSQL 性能专项报告（企业交付质量提升 10.0 · P1）

## 1. 审计范围

- `backend/app/database.py`：连接池、引擎参数、索引补齐逻辑。
- `backend/app/config.py`：`DB_POOL_*` 环境变量。
- `backend/app/services/decision_center.py`：经营驾驶舱 `overview / core_metrics / detect_anomalies / health_score`。
- `backend/app/services/analytics.py`：`inventory_value / low_stock_products`。
- `backend/app/routers/dashboard.py`：看板汇总。
- `backend/app/routers/sales.py`、`purchase.py`：订单列表序列化 N+1。
- `backend/migrations/versions/`：Alembic 迁移链。
- 新增：`scripts/perf/seed_bench_data.py`（独立基准库造数）、`scripts/perf/benchmark_10.py`（并发基准）。

## 2. 连接池审计结论

| 参数 | 默认值 | 说明 |
|---|---|---|
| `DB_POOL_SIZE` | 10 | 常驻连接 |
| `DB_MAX_OVERFLOW` | 20（SQLite 90） | 峰值溢出连接 |
| `DB_POOL_TIMEOUT` | 30s | 取连接超时 |
| `DB_POOL_RECYCLE` | 1800s | 连接回收，防止被数据库/防火墙断开 |
| `DB_POOL_PRE_PING` | 开启 | 取连接前探活，避免使用失效连接 |
| `DB_CONNECT_TIMEOUT` | 10s | 建连超时 |
| 审计独立连接池 | pool 5 + overflow 5 | 审计写入不挤占业务连接 |

结论：连接池已全部通过环境变量配置，未硬编码；单实例峰值约 30（业务）+10（审计）=40 连接，
部署时应按 PostgreSQL `max_connections` 与实例数反推设置（示例：`max_connections=100`、2 个应用实例时，
建议每实例 `DB_POOL_SIZE=10、DB_MAX_OVERFLOW=15`）。本次基准测试中 50 并发下数据库连接峰值 41，未出现连接池超时或泄漏。

## 3. 发现的问题与修复

| 编号 | 位置 | 问题 | 修复 |
|---|---|---|---|
| P-01 | `decision_center.overview` | 为了环比把上一区间完整重算一遍 `core_metrics`（库存价值、低库存、现金、应收应付等"当前时点"指标被重复计算） | 上一区间只做 `_sales` / `_purchases` 两条轻量聚合 |
| P-02 | `decision_center.overview / health_score` | `health_score` 再次全量重算近 30 天销售/成本/采购/现金/应付/库存价值/低库存，与 `overview` 重复 | `health_score` 支持 `precomputed` 快照，`overview` 传入已算指标；应收/应付明细只查询一次，供 `detect_anomalies` 与 `health_score` 共用 |
| P-03 | `analytics.inventory_value` | 把全部商品与库存余额加载成 ORM 对象再在 Python 累加，一次 `overview` 调用 3 次 | 改为单条 SQL 聚合（`CASE` 保持与原口径逐条等价），新增等价性回归测试 |
| P-04 | `analytics.low_stock_products`（被 `dashboard`、`core_metrics`、`health_score` 仅用于计数） | 为取数量加载全部商品 ORM | 新增 `analytics.low_stock_count(db)` 单条 `COUNT`，三处改用 |
| P-05 | `decision_center.detect_anomalies` | 滞销/缺货/负库存/超期订单全部加载 ORM 对象 | 改为列查询（只取需要的列），不再实例化 ORM 对象 |
| P-06 | `routers/sales.py::list_orders`、`routers/purchase.py::list_orders` | 列表序列化访问 `order.customer / items / item.product` 触发 N+1 懒加载（20 行约 40~60 条额外 SQL） | 增加 `contains_eager` + `selectinload` 预加载 |
| P-07 | `routers/dashboard.py::summary` | `func.date(order_date)` 对列做函数导致索引失效 | 改为时间范围比较（`>= start_dt AND < end_dt`） |
| P-08 | 数据库索引 | 高频「状态 + 时间」「商品 + 仓库/时间」组合过滤缺少复合索引 | Alembic 迁移 `9f1c2d3e4a5b` 新增 13 个复合索引（全部 `IF NOT EXISTS`，可重复执行）；SQLite 老库由 `database.COMPOSITE_INDEXES` 在升级时补齐 |
| P-09 | 认证热路径 | `/auth/menus`、`/auth/me` 每次执行两条孤儿授权清理 DELETE（写放大、行锁竞争） | 见 PR B（`fix/ci-e2e-10`）：清理移至启动时一次性执行；两个 PR 合并后 PostgreSQL 热路径不再有该写操作 |

## 4. 基准测试方法（真实 PostgreSQL）

- 环境：本地 PostgreSQL 16（`127.0.0.1:55432`），24 核笔记本，内存充足；后端 `uvicorn` 单进程连基准库 `ai_erp_bench`。
- 数据规模（`scripts/perf/seed_bench_data.py` 生成，独立 bench 库，禁止对生产库执行）：
  商品 2019、客户 608、供应商 205、销售订单 20,068（明细约 40,000）、采购订单 8,004、库存余额 2,045、库存流水 100,045。
- 工具：`scripts/perf/benchmark_10.py`（asyncio + httpx，信号量控制并发），每并发级别每场景 `max(20, 并发×2)` 请求；
  采样系统 CPU/内存与数据库连接数；最后做 50 并发扣减库存一致性校验。
- 对比方式：同一基准库、同一脚本，先在 `main` 原代码上跑基线，再在优化后代码（已执行索引迁移）上重跑。

## 5. 实测结果

### 5.1 关键接口 P95（ms）优化前后对比

| 场景 | 并发 5 基线 → 优化后 | 并发 10 | 并发 20 | 并发 30 | 并发 50 |
|---|---:|---:|---:|---:|---:|
| 经营驾驶舱 `GET /api/decision/overview` | 2135.5 → **1119.4（-48%）** | 4419.7 → **2081.7（-53%）** | 8975.7 → **4387.2（-51%）** | 14425.1 → **6646.0（-54%）** | 28241.2 → **12656.0（-55%）** |
| 看板汇总 `GET /api/dashboard/summary` | 395.8 → **53.1（-87%）** | 588.7 → **97.2（-83%）** | 1186.1 → **275.6（-77%）** | 1877.1 → **394.5（-79%）** | 3036.8 → **708.1（-77%）** |
| 销售订单列表 `GET /api/sales-orders` | 127.7 → 216.2* | 254.7 → **200.2** | 572.8 → **448.4** | 983.3 → **734.2** | 1604.0 → **1382.1** |
| 采购订单创建 `POST /api/purchase-orders` | 60.3 → 66.7 | 128.9 → 125.4 | 344.9 → 350.8 | 538.1 → 577.3 | 880.9 → 882.5 |
| 销售订单创建 `POST /api/sales-orders` | 69.2 → 68.5 | 263.8 → **144.8** | 519.7 → **482.2** | 562.0 → 565.6 | 951.6 → 1039.5 |
| 商品列表 `GET /api/products` | 47.2 → 55.4 | 105.9 → **92.2** | 260.6 → **254.9** | 437.7 → 571.5 | 683.9 → **665.6** |
| 库存查询 `GET /api/inventory/stock` | 57.8 → 186.2* | 112.0 → **104.9** | 298.9 → 305.9 | 539.1 → **499.1** | 749.9 → **744.7** |
| 登录 `POST /api/auth/login` | 144.1 → 157.8 | 194.1 → 223.3 | 390.2 → **373.2** | 566.4 → **529.3** | 913.3 → **793.5** |

\* 并发 5 的个别指标（销售列表、库存查询）出现高于基线的读数，来自单次运行抖动（并发 5 仅 20 个请求，首次连接/缓存效应明显），
在并发 10~50 的稳定区间该两项均优于基线；不据此宣称并发 5 有改善。

- 全部场景错误率 0.00%（所有并发级别），无 5xx、无超时。
- 优化后整体吞吐（全部场景合计）由基线 13.4~14.2 rps 提升到 25.7~27.1 rps（约 **1.9 倍**）。
- 经营驾驶舱 SQL 语句数（基准库，单次 `overview`）：**108 条 → 52 条（-52%）**，SQL 耗时 125ms → 69ms；
  进程内单次调用墙钟 420ms → 184ms（-56%）。

### 5.2 并发出库一致性（50 并发各出库 1）

| 指标 | 实测 |
|---|---|
| 起始库存 | 1950 |
| 并发请求 | 50 |
| 成功 | 50 |
| 结束库存 | 1900 |
| 期望库存（起始 - 成功） | 1900 |
| 是否一致 | **是** |
| 错误状态 | 无 |

### 5.3 性能目标达成情况（如实）

| 目标 | 结果 |
|---|---|
| 常规列表查询 P95 ≤ 1s | 商品/库存/销售列表在并发 ≤50 时 P95 均 ≤1.7s：商品 666ms、库存 745ms 达标；销售订单列表 1382ms（并发 50）未达标（并发 ≤30 达标） |
| 普通详情查询 P95 ≤ 1s | 本次未单独压测详情接口（列表与写接口已覆盖），不宣称达标 |
| 常规业务写入 P95 ≤ 2s | 销售/采购创建在并发 ≤50 时 P95 ≤1.04s，达标 |
| 经营驾驶舱 P95 ≤ 3s | 并发 5（1.12s）、并发 10（2.08s）达标；并发 20/30/50（4.4s / 6.6s / 12.7s）**未达标** |
| 并发业务写入不重复过账/不丢数据 | 50 并发出库一致性校验通过（起始 1950 - 成功 50 = 结束 1900） |

**未达标原因（经营驾驶舱）**：即使 SQL 只剩 52 条、SQL 耗时 69ms，单次调用仍有约 100ms 的 Python 侧计算
（异常检测、健康评分规则、序列化），在 CPython GIL 下高并发线性放大；这是应用层 CPU 瓶颈，不是数据库瓶颈。
**下一步计划**：将异常检测/健康评分的重计算改为按区间+数据版本预聚合（定时任务写入汇总表或物化视图），
对同一区间短时缓存（数据变更版本号失效），并把列表序列化改为精简字段；在完成前不对高并发驾驶舱承诺 3s 目标。

## 6. Redis 使用边界

本轮**未引入 Redis**。SQL、索引、连接池与算法优化后，常规接口与写入已满足目标；驾驶舱瓶颈在 CPU 计算而非数据库。
若后续引入缓存/队列，必须先明确：缓存键包含数据版本号（库存/财务写入即失效）、缓存不可用时回源数据库降级、
多实例共享一致性、任务幂等键，禁止用缓存承担库存与财务最终一致性。

## 7. 测试与迁移验证

- 新增 `backend/tests/test_pg_performance_10.py`（5 条）：
  - `inventory_value` SQL 与优化前 Python 逐条累加结果完全一致，且只发 1 条 SQL；
  - `low_stock_count` 与 `low_stock_products` 同口径且只发 1 条 SQL；
  - `overview` 环比与独立 `_sales/_purchases` 一致，健康评分/维度/等级与独立 `health_score` 完全一致（快照复用不改变口径）；
  - `overview` 查询数 ≤80 回归保护；
  - SQLite 复合索引创建校验 + Alembic head 为 `9f1c2d3e4a5b`。
- 相关回归：`test_decision_center.py`、`test_decision_center_efficiency.py`、`test_order_filters.py`、
  `test_pr03_sales_closure.py`、`test_pr02_purchase_closure.py`、`test_purchase_receipts.py`、`test_order_workflow.py`、
  `test_pg_performance_10.py`：**48 passed**。
- Alembic 迁移已在基准库实际执行成功（`alembic_version = 9f1c2d3e4a5b`，13 个复合索引创建完成）；
  PostgreSQL 集成测试 Job 会在独立测试库从头跑完整迁移链。

## 8. 未完成事项

1. 经营驾驶舱并发 ≥20 时 P95 超过 3s（见 5.3，需要预聚合/缓存架构改造，本轮不冒险引入）。
2. 销售订单列表在并发 50 时 P95 1.38s 略超 1s；进一步优化需要精简列表响应字段或异步序列化。
3. 未单独压测生产领料、财务过账、文件批量导入三个场景的并发指标（文件导入走磁盘 IO，受环境影响大），本轮只覆盖了登录、商品、库存、销售/采购列表与创建、看板、驾驶舱、并发出库。
4. 基准测试为本机环境（单后端进程 + 同机 PostgreSQL），未在独立压测机与真实网络链路上复测；数据量为合成数据。
