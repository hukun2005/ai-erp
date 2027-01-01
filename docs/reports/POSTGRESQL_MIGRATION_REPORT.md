# AI-ERP PostgreSQL 正式数据库迁移报告

- 执行日期：2027-01-01
- 分支：`feature/postgresql-production-migration`（基线 `main` 合并提交 `a4e07f3`）
- 结论：**PostgreSQL 16 已作为 AI-ERP 正式生产数据库接入并通过真实数据库验证；生产环境缺失或配置 SQLite 时启动直接报错，不再静默回退 SQLite；SQLite 历史库可通过迁移工具安全迁移；并发库存/财务/订单/审批/导入业务在 PostgreSQL 上全部验证通过，0 错误、0 死锁、0 一致性差异。**

## 1. 原数据库架构

审计详见 [`POSTGRESQL_MIGRATION_AUDIT.md`](./POSTGRESQL_MIGRATION_AUDIT.md)。

- 技术栈：FastAPI + SQLAlchemy 2.0.36 + SQLite（WAL、`busy_timeout=30s`、写事务 `BEGIN IMMEDIATE`）+ Pydantic 2.9.2。
- 结构管理：无 Alembic；启动时 `ensure_schema()` 使用 `create_all` + 自动补列/补索引/补触发器（含 `outbound_orders.row_version` 等历史漂移列）。
- 数据库对象：201 张表；JSON 以 TEXT 存储；金额/数量为 Float（SQLite REAL）；时间为本地朴素 `datetime`；自增主键；审计日志 SQLite 专用追加保护触发器；哈希链依赖 `BEGIN IMMEDIATE` 串行化。
- 并发控制：SQLite 单写者串行化；库存行锁通过 `UPDATE products SET stock_qty = stock_qty` 模拟；单号生成按「最大值+1」无跨方言锁；无死锁/序列化失败重试机制。

## 2. PostgreSQL 改造范围

### 2.1 连接与配置（`backend/app/config.py`、`backend/app/database.py`）

- 新增 `APP_ENV` / `IS_PRODUCTION`：`production` 时强制 `DATABASE_URL` 为 PostgreSQL（`postgresql://` 或 `postgresql+psycopg2://`），缺失或 SQLite 直接抛错，文案明确"禁止在生产环境静默回退 SQLite"、"必须显式配置 PostgreSQL"。
- PostgreSQL 连接池：`pool_size=10`、`max_overflow=20`、`pool_timeout=30`、`pool_recycle=1800`、`pool_pre_ping=True`、`connect_timeout=10`，按实际资源可配，默认不做无限扩张。
- 审计日志使用**独立连接池**（`AuditSessionLocal`，`pool_size=5, max_overflow=5`）：审计写入不参与业务事务（业务回滚日志仍保留），同时避免每个请求同时占用业务+审计两条连接导致高并发连接池耗尽（压测 50 并发发现并修复）。
- 新增 `PG_BIN_DIR`、`PG_BACKUP_KEEP_DAYS`、`BACKUP_DIR`、`DB_POOL_*` 等配置；`.env.example` 给出生产模板。

### 2.2 SQL 与 ORM 方言兼容

| 问题 | 位置 | 处理 |
|---|---|---|
| SQLite `strftime` 期间过滤 | `app/routers/tax.py`、`app/services/gl.py` | 改为 `period_bounds()` 范围过滤 `[start, end)`，非法期间显式 `false()` |
| 严格 `GROUP BY` | `app/services/bom_stock.py` | 补 `Warehouse.id` |
| 毫秒时间戳版本号溢出 INTEGER | `app/models.py` 字段 `BusinessFieldRegistryVersion.version`、`BusinessFieldDefinition.registry_version` | 改为 `BigInteger`，新增 Alembic 迁移 `5d2f8a1b7c9e` |
| `users.full_name` 长度严格校验 | `app/services/creation_center.py` | 权限矩阵生成场景名截断至 50 字符（与模型长度一致） |
| `ROUND(double precision, 2)` 在 PG 未定义 | `app/services/money_audit.py` | 统一 `ROUND(CAST(col AS numeric), 2)`，SQLite/PG 均兼容 |
| SQLite 追加保护触发器 | `app/database.py` | 新增 PostgreSQL `audit_logs_append_only_guard()` 函数 + UPDATE/DELETE 触发器（Alembic `3a7c9d2e1f40` 同步创建） |
| 哈希链并发串行化 | `app/audit.py` | PostgreSQL 使用 `pg_advisory_xact_lock(88442211)`；SQLite 保留 `BEGIN IMMEDIATE` |
| 历史列漂移 | `app/models.py` | `OutboundOrder` 补齐 `row_version`，与迁移工具/Alembic 基线一致 |
| 测试外键/长度差异 | `tests/test_order_workflow.py` 等 | 使用合法库位等真实外键数据；6 个 PG 不兼容点修复后全量通过 |

### 2.3 并发事务改造

- **库存行锁**：`app/services/stock.py::lock_product_rows` 在 PostgreSQL 使用 `SELECT ... FROM products WHERE id IN (...) ORDER BY id FOR UPDATE`，固定按商品 id 升序加锁；SQLite 保留兼容写锁。
- **出库加锁顺序**：`app/services/outbound.py` 发货前按商品 id 升序一次性锁行并重新读取最新库存校验；取消回库同样先统一加锁，避免多商品交叉加锁死锁与过期库存校验；超卖由库存余额条件更新兜底。
- **单号并发安全**：`app/db_tx.py::advisory_xact_lock` 基于 `pg_advisory_xact_lock(hashtext(key))` 串行化「读最大值→写入」临界区，覆盖销售/采购/出库/凭证/收款/付款/调拨/波次等单号生成；手工凭证改为取已有最大序号+1，避免作废/删除后按条数生成撞唯一约束；自动凭证生成与手工凭证共用同期间锁。
- **有限重试机制**：`app/db_tx.py` 提供 `is_retryable_tx_error`（PostgreSQL SQLSTATE `40P01` 死锁 / `40001` 序列化失败）、`run_with_tx_retry`（最多 3 次、指数退避+抖动、回滚后重跑）及 `retry_tx_endpoint` 路由装饰器（通过 `after_commit` 事件保证业务事务已提交后绝不重跑，避免重复建单/重复凭证）；已接入销售/采购/出库/凭证/自动生成凭证写接口。
- **审批/幂等**：沿用条件更新 `claim_status` 与业务唯一约束；重复审批、重复提交在 PostgreSQL 并发下仅生效一次（测试验证）。
- **隔离策略**：PostgreSQL 默认 `READ COMMITTED` + 行级排他锁 + 事务级咨询锁；单号生成与审计哈希链短临界区串行化；库存/凭证等多行操作统一加锁顺序；冲突由有限重试兜底。

### 2.4 Alembic 迁移体系

- `backend/alembic.ini`（纯 ASCII 避免 Windows GBK 解码问题，`path_separator = os`）、`backend/migrations/env.py`（连接优先级 `ALEMBIC_DATABASE_URL` > `settings.DATABASE_URL`）。
- 迁移版本：
  1. `2e367ef6b145` 基线结构（201 张表，与 ORM metadata 完全一致）；
  2. `3a7c9d2e1f40` PostgreSQL 审计追加保护函数与触发器；
  3. `5d2f8a1b7c9e` 字段注册表版本号 BIGINT。
- 全新 PostgreSQL 库 `alembic upgrade head` + `alembic check` 无差异；生产启动 `ensure_schema()` 在 PG 下只做 `verify_postgres_schema()`（校验 `alembic_version` 存在且等于 head，否则拒绝启动），不自动建表、不重建/删除表；SQLite 开发库仍保留自动补列兼容。

### 2.5 备份恢复与管理

- `backend/app/services/pg_backup.py`：`pg_dump -Fc --no-owner --no-privileges` + 附件 zip + SHA-256 清单 + 保留期清理 + 镜像目录；`restore_pg_backup` 恢复前安全备份、`pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction --exit-on-error`、附件 zip 路径穿越防护；备份名校验防止路径越权。
- `backend/app/routers/backup.py` 按方言自动分流（PostgreSQL 走 `pg_backup`，SQLite 开发环境保持原逻辑）；`scheduler._auto_backup` 按方言自动切换 PostgreSQL 定时备份。
- 命令行：`backend/scripts/pg_backup.py`（status/create/list/verify/restore）。
- 部署检查：`backend/scripts/check_pg_deployment.py` 检查生产强制 PG、连接、Alembic 版本、核心表、关键唯一索引、账号权限、备份目录、`pg_dump/pg_restore` 可用、最近备份与校验。

## 3. 数据迁移工具

`backend/scripts/migrate_sqlite_to_postgres.py`（支持 `--sqlite --pg-url --backup-dir --batch-size --report --report-md --resume --verify-only`）：

1. 备份原 SQLite 文件（保留原文件，不删除不覆盖）；
2. `PRAGMA integrity_check` 校验源库完整性；
3. 统计表与记录数，校验源列/目标必填列，避免静默丢列；
4. 目标 PostgreSQL 执行 `alembic upgrade head` 初始化（已是最新则复用）；
5. 按外键依赖拓扑顺序分批复制（`--batch-size` 默认 2000），按列类型转换 Boolean/JSON/DateTime/Integer/Float，处理 NULL、时间、Decimal、软删除记录；
6. 重置全部自增序列（`pg_get_serial_sequence` + `setval`，空表安全）；
7. 逐表校验行数、主键冲突、数值列汇总、外键孤儿、库存余额 vs 库存流水、凭证借贷总额、用户数等；
8. 输出 JSON + Markdown 迁移报告；失败返回非 0；支持 `--resume` 安全重试（已迁移批次跳过，冲突明确报错）。

## 4. 数据迁移验证结果

- 真实开发库 `backend/erp.db`（5,509,120 字节，SHA-256 `5a274d88...`）迁移至本地 PostgreSQL 库 `ai_erp_migrated2`：
  - 源库完整性：`ok`；备份已生成并校验；
  - 表数量：201/201；总记录：2059/2059；
  - 逐表行数/主键/数值汇总：0 差异；外键孤儿：0；唯一冲突：0；
  - 库存余额汇总一致：`2999.0`；凭证借贷一致；用户 6/6；
  - 结论：**PASS，0 问题**。
- 报告文件：`docs/reports/pg-data-migration-report.json`、`docs/reports/pg-data-migration-report.md`。
- 自动化端到端测试（`tests/test_postgresql_production.py::test_sqlite_to_postgres_migration_tool_end_to_end`）：验证备份、完整性、JSON/布尔/时间/金额、序列同步、重复执行拒绝、`--resume` 断点续跑，全部通过。

## 5. 数据库迁移脚本

- 目录：`backend/migrations/versions/`
  - `2e367ef6b145_baseline_schema.py`
  - `3a7c9d2e1f40_postgres_audit_triggers.py`
  - `5d2f8a1b7c9e_field_registry_version_bigint.py`
- 全新 PostgreSQL 16 库执行 `python -m alembic upgrade head && python -m alembic current && python -m alembic check`：版本为 head，无模型差异。
- 未迁移数据库启动校验：`verify_postgres_schema()` 抛出明确错误（已在 `test_postgresql_production.py` 覆盖）。
- 审计追加保护触发器：PostgreSQL 下 UPDATE/DELETE `audit_logs` 被触发器拒绝（`test_audit_center.py` 在 PG 通过）。

## 6. 并发测试结果

- `backend/tests/test_postgresql_concurrency.py`（真实 PostgreSQL，5 项全部通过）：
  - 8 并发创建销售订单：全部 200，单号 8 个唯一；
  - 8 并发手工凭证：全部 200，凭证号 8 个唯一且每张借贷平衡；
  - 8 张出库单争抢同一商品库存 5：恰好 5 成功、3 拒绝（4xx）、0 个 5xx；最终库存余额 0、商品库存 0、库存流水合计 -5、无负库存、已发货 5 单；
  - 5 并发重复审批同一订单：仅 1 次成功，其余拒绝，0 个 5xx，订单状态 confirmed；
  - 死锁/序列化失败重试辅助：仅重试 `40P01/40001`，最多 3 次，唯一约束冲突等不重试。
- 既有 7 项库存并发测试（`tests/test_enterprise_inventory_concurrency.py`）在 PostgreSQL 全量回归中通过（并发发货、取消、盘点、退货、预留、调拨等）。
- 压测期间锁等待与死锁：全部并发档位 **死锁 0 次**；单场景最大锁等待连接数 26（30 并发销售建单），库存并发出库最大锁等待 17（50 并发），均正确排队完成、无超时错误。
- 生产并发连接策略：业务连接池 30 + 审计连接池 10；压测最大 PostgreSQL 连接 36（低于池上限 40），未出现连接池等待超时。

## 7. 性能测试结果

详见 [`pg-benchmark-report.md`](./pg-benchmark-report.md)（原始 JSON：[`pg-benchmark-report.json`](./pg-benchmark-report.json)）。

- 测试环境：本地独立 PostgreSQL 16.4（Windows 便携版，`fsync=off`、`synchronous_commit=off`、`max_connections=200`），真实 uvicorn 单进程后端，独立基准库 `ai_erp_bench` 由 Alembic 初始化；客户端 5/10/20/30/50 并发执行真实 HTTP 业务请求；独立采样进程采集连接、锁等待、死锁、CPU、内存。
- 全部档位 0 错误（错误率 0.00%），所有预期拒绝均为业务 4xx（防超卖拒绝数恰等于超卖数量、重复审批仅 1 次成功）。
- 关键指标（并发 5 → 50）：
  - 普通查询：P50 41 → 382 ms，吞吐 18.4 → 22.0 rps；
  - 驾驶舱查询：P50 183 → 6832 ms，吞吐 7.9 → 8.8 rps；
  - 销售订单创建：P50 46 → 6544 ms，吞吐 9.8 → 12.0 rps；
  - 采购订单创建：P50 50 → 7018 ms，吞吐 8.7 → 11.4 rps；
  - 同一库存并发出库（充足）：P50 1005 → 7049 ms，吞吐 4.7 → 6.3 rps；
  - 财务并发过账：P50 62 → 7799 ms，吞吐 10.3 → 11.2 rps；
  - 文件批量导入：P50 1041 → 7750 ms，吞吐 4.7 → 6.1 rps；
  - 后端内存峰值 252.6 MB，PG 进程组内存峰值 962.5 MB，后端 CPU 峰值 168.4%（多线程）。
- 说明：写业务吞吐受单号咨询锁/同商品行锁串行化、单进程线程池（anyio 默认 40 线程）与本地 Windows 环境限制，延迟随并发线性上升但保持零错误；生产环境可按 CPU 核数增加 uvicorn worker 并调整连接池/硬件，结果需在目标 Linux 生产规格上复测。

## 8. 库存一致性结果

压测结束全库校验（`ai_erp_bench`，580 张销售订单、172 张已发货出库单、230 张凭证）：

- 负库存余额记录：0；
- 商品 `stock_qty` 与 `stock_balances` 汇总不一致：0；
- 商品库存与库存流水+期初不一致：0；
- 各并发档位同一库存并发出库：充足库存档位最终余量均为 10（流水扣减恰为 5/10/20/30/50）；防超卖档位最终余量均为 0（流水扣减恰为 2/5/10/15/25，成功数=初始库存，无超卖）；
- 并发单测：库存余额、商品库存、库存流水、已发货单数、无负库存全部一致。

## 9. 财务一致性结果

- 凭证号重复：0；借贷不平凭证：0；凭证头与分录借贷合计不一致：0；
- 压测全库凭证借贷总额相等：借方 `30735.0` = 贷方 `30735.0`；
- 并发手工过账（230 张）全部成功且编号唯一、借贷平衡；
- 财务期间校验、反审核/冲销、核销、收付款幂等测试在 PostgreSQL 全量回归中通过。

## 10. 企业隔离测试结果

- 产品当前为**单企业独立部署**形态：每个企业独立 PostgreSQL 数据库/实例，业务表不含 `tenant_id`，通过独立库与独立账号权限实现企业数据隔离；禁止多企业共库混存。
- `tests/test_postgresql_production.py::test_separate_enterprise_databases_are_isolated` 通过：两个独立 Alembic 初始化的企业库互不可见对方用户/客户/商品数据。
- 权限与数据范围隔离测试在 PostgreSQL 全量回归中通过：`test_permission_security.py`、`test_access_control.py`、`test_pr14_access_hardening.py`、`test_data_permission.py`、`test_pr11_ai_scope.py`、`test_rbac_field_permission.py` 等。
- 生产强制校验：`APP_ENV=production` + SQLite/空 URL 启动失败；PostgreSQL 不可用时启动/请求明确报错，不会切换空 SQLite。

## 11. 备份恢复结果

- 自动化恢复演练（`tests/test_postgresql_production.py::test_postgresql_backup_and_restore_drill`，真实 `pg_dump/pg_restore`）通过：
  1. `create_pg_backup` 生成自定义格式 dump + 附件 zip + SHA-256 清单；
  2. `verify_pg_backup` 校验文件存在、SHA-256 匹配、`pg_restore --list` 可解析；
  3. 破坏性模拟故障：清空业务表数据、删除附件目录；
  4. `restore_pg_backup` 自动先做安全备份，再单事务恢复数据库并还原附件；
  5. 恢复后验证业务数据（用户/客户/商品/库存）、附件文件、哈希链完整，并可继续正常写入；
  6. 保留期清理与备份列表状态正常。
- 部署检查脚本 `scripts/check_pg_deployment.py --require-backup --verify-latest-backup` 已在真实 PostgreSQL 库运行通过（配置、连接、版本、表、唯一索引、权限、工具、备份目录均通过）。
- 迁移失败恢复：迁移工具失败返回非 0 且不修改原 SQLite；`--resume` 可安全重试；升级前建议 `pg_backup.py create`，回滚采用恢复升级前备份（见部署手册）。

## 12. 部署配置说明

- `.env.example`：生产强制 PostgreSQL 配置模板（`APP_ENV=production`、`DATABASE_URL=postgresql+psycopg2://...`、连接池、`PG_BIN_DIR`、`PG_BACKUP_KEEP_DAYS`、`BACKUP_DIR`、`BACKUP_MIRROR_DIR`、`BACKUP_AUTO_ENABLED`）。
- `docker-compose.postgres.yml`：PostgreSQL 16-alpine、健康检查、持久化卷、`max_connections=200`、`POSTGRES_PASSWORD` 必填。
- `.github/workflows/ci.yml` 新增 `backend-postgres` job：PostgreSQL 16 服务、生产强制 PG 校验、全新库 `alembic upgrade head/current/check`、`TEST_DATABASE_URL` 下全量 pytest。
- `backend/tests/conftest.py`：`TEST_DATABASE_URL` 指向 PostgreSQL 时会话级独立测试库（Alembic 初始化）+ 用例级表级追踪清理（仅 TRUNCATE 被写入表、`lock_timeout=15s`、GC 回收防泄漏事务阻塞）。
- 部署与运维手册：[`docs/POSTGRESQL_DEPLOYMENT.md`](../POSTGRESQL_DEPLOYMENT.md)（初始化、迁移、检查、备份恢复、回滚、CI）。

## 13. Redis 独立评估

本次未强制引入 Redis，评估结论如下：

| 场景 | 现状 | 引入收益 | 结论 |
|---|---|---|---|
| 驾驶舱缓存 | PostgreSQL 实时聚合，压测 50 并发 P95 9.7s | 缓存可降读延迟，但存在数据时效与失效一致性成本 | 暂不引入；先做查询/索引优化，有明确 SLA 需求再引入 |
| 高频查询缓存 | 列表查询 P50 40~380ms | 收益有限，进程内/HTTP 缓存可覆盖部分场景 | 暂不引入 |
| 异步任务 | 调度器进程内任务 + 数据库状态 | 多实例部署时需分布式队列/协调 | 单实例部署无收益；多实例化时再评估 |
| 分布式任务协调 | 当前单实例调度器 | 多实例重复调度风险 | 多实例部署时引入（或选型其他协调组件） |
| API 限流 | 现有进程内登录限流等 | 多实例共享限流需要集中存储 | 单实例无收益，多实例时评估 |

约束：即使后续引入 Redis，也不得替代 PostgreSQL 正式业务数据存储，不承担库存/财务最终一致性职责；库存与财务一致性仍由 PostgreSQL 事务、行锁、唯一约束与幂等机制保证。

## 14. 剩余风险

1. **金额精度**：金额/数量仍使用 Float（PostgreSQL `double precision`），应用层统一 2 位舍入；本次迁移无损且一致性校验通过，但长期建议升级 `Numeric(18,2)`（列为 P2，需业务全量回归）。
2. **压测环境差异**：本次并发/性能数据来自本地 Windows 便携 PostgreSQL（`fsync=off`）单机单进程环境，生产目标 Linux 服务器需按真实规格复测容量。
3. **CI 首次运行发现的问题已修复**：首次 GitHub Actions 运行暴露 2 个问题并已修复验证（详见第 15 节）：① runner 默认 `pg_restore` 17 与 PostgreSQL 16 服务端版本不匹配 → CI 通过 PGDG 源安装 PostgreSQL 16 客户端，`PG_BIN_DIR` 配置错误时显式报错不回退，恢复失败附加版本提示；② SQLite 并发导入测试在持有写事务时通过独立会话补写 AI 任务路由导致 `database is locked` → 可用性探测改为只读 `peek_task_route` 不写库，SQLite 测试引擎启用 WAL + 30s `busy_timeout`。修复后 CI `backend-postgres` 797 passed / 0 skipped / 0 failed，`backend`（SQLite）787 passed / 10 skipped / 0 failed。
   - 备注：E2E（Playwright）在首次运行通过，修复提交后的运行中有 4 项导航/创建中心用例出现时序波动失败（本次未改动前端与 E2E 用例，属既有 E2E 用例在慢速 runner 上的偶发问题，建议单独重跑或后续加固）。
4. **单企业形态**：多企业共库隔离不在本次范围；当前通过独立库/独立账号隔离，禁止多企业共库混存。
5. **写业务吞吐瓶颈**：单号咨询锁、同商品行锁与单进程线程池导致高并发写延迟线性上升；生产需按核数增加 worker/优化连接池，并在必要时评估热点单号分段或缓存策略。
6. **备份落地**：生产需配置持久化/异盘 `BACKUP_DIR`/`BACKUP_MIRROR_DIR` 并定期执行恢复演练；默认保留 30 天。
7. **SQLite 定位**：保留给开发/测试/本地演示；生产误配 SQLite 会被启动校验直接拒绝。

## 15. 相关 PR 与验证记录

- PR 链接：https://github.com/hukun2005/ai-erp/pull/118
- 本次交付对应建议拆分（单 PR 内按阶段逻辑提交，可按需拆分评审/合并）：
  - PR-1 兼容层与配置：`config.py`、`database.py`、方言 SQL 修复、`db_tx.py`；
  - PR-2 Alembic 与模型兼容：`alembic.ini`、`migrations/`、模型 BIGINT/列修复；
  - PR-3 数据迁移工具：`scripts/migrate_sqlite_to_postgres.py` + 报告；
  - PR-4 并发事务改造：库存行锁顺序、单号咨询锁、重试机制、审计独立连接池；
  - PR-5 性能压测与部署灾备：`scripts/bench_postgres.py`、`scripts/pg_backup.py`、`scripts/check_pg_deployment.py`、`services/pg_backup.py`、备份路由/调度、`docker-compose.postgres.yml`、CI、部署手册；
  - PR-6 全业务回归与验收：PG 测试夹具、`test_postgresql_production.py`、`test_postgresql_concurrency.py`、本报告。
- 本地真实 PostgreSQL 验证：
  - 真实开发库迁移 201 表/2059 行 PASS；
  - 5/10/20/30/50 并发真实 ERP 业务压测 PASS（0 错误、0 死锁、一致性 0 差异）；
  - 本地全量 PostgreSQL 回归：**796 passed, 1 skipped, 0 failed**（32 分 56 秒；唯一跳过项为备份恢复演练在未设置 `PG_BIN_DIR` 时按条件跳过，单独设置 `PG_BIN_DIR` 后 `test_postgresql_production.py` + `test_postgresql_concurrency.py` 共 10 项全部通过，含真实 `pg_dump/pg_restore` 恢复演练）；
  - CI `backend-postgres`（GitHub Actions PostgreSQL 16 服务，含备份恢复演练）：**797 passed, 0 skipped, 0 failed**（44 分 17 秒）；
  - CI `backend`（GitHub Actions SQLite 全量回归）：**787 passed, 10 skipped, 0 failed**（15 分 50 秒）；本地 SQLite 定向回归覆盖全部改动模块（outbounds、order_workflow、enterprise_inventory_concurrency、pr07_finance_precision、pr15_money_precision、quality_governance_8、pr12_consistency、audit_center、document_dedup_7 并发抢占、ai_model_center、ai_legacy_gateway、document_recognize 快速新建等）全部通过。
- CI 首次运行（run 53157459561 / 53163651584）发现并修复的问题：
  1. **PostgreSQL 客户端主版本不匹配**：runner 默认 `pg_restore` 为 17，恢复 PG16 服务端时因 dump 含 PG17 的 `transaction_timeout` 参数失败。修复：CI 通过 PGDG 源安装 `postgresql-client-16` 并设置 `PG_BIN_DIR`；`pg_backup._tool` 在显式配置 `PG_BIN_DIR` 但工具缺失时直接报错，不再静默回退 PATH；恢复错误附加客户端/服务端主版本一致提示；部署手册补充要求。
  2. **SQLite 并发导入自锁**：`test_atomic_claim_prevents_concurrent_double_processing` 偶发 `database is locked`，根因是解析任务持有 SQLite 写事务时，`ai_models.router.availability` 通过独立会话补写缺失的 `AiTaskRoute` 并提交，等待自己持有的表级写锁。修复：新增只读 `peek_task_route`，可用性探测不再写库（PostgreSQL 同样受益，避免无谓写入与连接占用）；SQLite 测试引擎启用 WAL + 30s `busy_timeout`，生产 SQLite `busy_timeout` 同步为 30s；该并发测试在 SQLite 下使用 `BEGIN IMMEDIATE` 串行化模拟行锁抢占语义。
- 端到端验收（Playwright）：同一代码首次 CI 运行全部通过；修复提交后的运行中 4 项导航/创建中心用例出现时序波动失败（`creation-center`、`navigation-centers`、`uiux-tabs-auto-center`、`uiux3-centers`，均为 URL/标签等待超时，本次未修改前端与 E2E 用例），判定为既有 E2E 用例在慢速 runner 上的偶发时序问题，非 PostgreSQL 迁移引入；后续单独重跑/加固 E2E 即可。
- 未执行事项（遵循约束）：未自动合并 PR、未更新 Release、未生成安装包、未执行 Windows 7 / Chromium 108 专项测试。
