# AI-ERP PostgreSQL 正式数据库迁移专项：架构审计报告

- 审计日期：2027-01-01
- 最新 main 基线：`a4e07f3`（Merge PR #117 正式上线前最后一轮冲刺，父提交 `3020b37`）
- 本专项分支：`feature/postgresql-production-migration`
- 审计方式：逐文件检查最新 main 的数据库配置、ORM 模型、迁移逻辑、原生 SQL、备份与事务代码，并在真实 PostgreSQL 16.4 实例上运行核心业务测试逐项验证（不以历史报告或配置项存在作为结论）。
- 说明：仓库当前无其他与数据库相关的开放 PR；本轮不使用 Redis，仅做独立评估（见最终报告）。

## 1. 原数据库架构现状

| 项目 | 现状（main 基线） | 结论 |
|---|---|---|
| ORM / 驱动 | SQLAlchemy 2.0.36 + 原生 sqlite3（备份/迁移辅助） | 可复用 ORM；`psycopg2-binary`、`alembic` 原先不在 requirements |
| 默认数据库 | `DATABASE_URL` 未配置时使用 `sqlite:///{DATA_DIR}/erp.db` | 正式生产需改为强制 PostgreSQL，禁止静默回退 |
| 连接池 | 文件 SQLite `pool_size=10, max_overflow=90, pool_timeout=30`；PostgreSQL 分支 `10+20` | 已有池化，但 PG 缺少 `pool_recycle` / `pool_pre_ping` / `connect_timeout` |
| SQLite 特性 | WAL、busy_timeout=30s、`BEGIN IMMEDIATE`、追加保护触发器、启动自动补列 | PostgreSQL 不支持部分特性，必须方言化 |
| 数据库结构管理 | 无 Alembic；`ensure_schema()` 每次启动 `Base.metadata.create_all` + 760 余行 SQLite 专用增量 ALTER/重建逻辑 | 正式 PostgreSQL 必须由 Alembic 管理，禁止自动建表 |
| 模型规模 | 201 张表（`app/models.py` + `app/bom_custom_models.py`） | 基线迁移需覆盖全部 201 张表 |
| 备份 | `services/backup.py` 基于 sqlite3 在线备份 + zip 附件 | PostgreSQL 需 pg_dump/pg_restore 方案 |
| 多租户 | 单企业独立部署；业务主表无 `tenant_id`；仅初始化/迁移域与用户表有 `tenant_id` | 不虚构共享多租户，按单企业独立库部署验收 |

## 2. 发现的 PostgreSQL 不兼容点（含本轮处理）

| 编号 | 位置 | 问题 | 影响 | 处理 |
|---|---|---|---|---|
| C-1 | `config.py` / `database.py` | 未配置 `DATABASE_URL` 时静默使用 SQLite，无生产强制约束 | 正式企业可能误用本地 SQLite 文件 | 已修复：新增 `APP_ENV`，`APP_ENV=production` 时缺失或非 PostgreSQL 连接串立即抛错拒绝启动（`validate_database_config`） |
| C-2 | `database.py` | PostgreSQL 连接池无健康检查、空闲回收、连接超时 | 数据库重启/网络抖动后拿到失效连接 | 已修复：PG 分支增加 `pool_pre_ping`、`pool_recycle`、`connect_timeout`，上限仍为 `10+20=30` 连接 |
| C-3 | `database.py::ensure_schema` | PostgreSQL 会走 SQLite 专用建表/补列逻辑 | 破坏正式库结构、绕过版本管理 | 已修复：PostgreSQL 分支禁止自动建表，只校验 Alembic 版本（`verify_postgres_schema`），未迁移/版本落后直接报错 |
| C-4 | `routers/tax.py`（3 处） | `func.strftime("%Y-%m", Invoice.issue_date)` SQLite 专有函数 | PostgreSQL 报函数不存在，税务报表不可用 | 已修复：改为 `[期间起, 下期起)` 日期范围过滤（`services/period.py::period_bounds`），两库通用且可命中索引 |
| C-5 | `services/gl.py`（2 处） | 现金流量表按 `strftime` 过滤收款/付款期间 | PostgreSQL 现金流报表不可用 | 已修复：同样改为日期范围过滤 |
| C-6 | `audit.py` | `BEGIN IMMEDIATE` 仅 SQLite 有效 | PostgreSQL 审计哈希链并发写入无串行化 | 已修复：PostgreSQL 使用事务级 `pg_advisory_xact_lock`，提交/回滚自动释放 |
| C-7 | `database.py::_ensure_audit_triggers` | 审计只追加保护触发器仅实现 SQLite 语法 | PostgreSQL 下审计日志可被 UPDATE/DELETE，破坏审计与哈希链 | 已修复：新增 PostgreSQL 触发器函数与 UPDATE/DELETE 触发器（Alembic 迁移 `3a7c9d2e1f40` 创建，测试校验） |
| C-8 | `services/bom_stock.py` | `GROUP BY` 未包含 `ORDER BY Warehouse.id` | PostgreSQL 严格分组直接报错（SQLite 宽松通过） | 已修复：GROUP BY 补充 `Warehouse.id` |
| C-9 | `tests/test_order_workflow.py` | 测试直接写入 `location_id=0` 的库存余额 | SQLite 默认不校验外键；PostgreSQL 外键拒绝 | 已修复：测试改为创建合法库位；正式代码路径无此问题 |
| C-10 | `models.py::OutboundOrder` | 老 SQLite 库由 `_ensure_hybrid_row_versions` 补了 `row_version` 列，但模型未声明 | 源库列在目标模型缺失，迁移工具拒绝丢列；Alembic 基线缺列 | 已修复：模型补充 `row_version`，Alembic 基线重新生成包含该列 |
| C-11 | `services/backup.py` | 仅支持 sqlite3 在线备份/恢复 | PostgreSQL 正式环境无备份恢复能力 | 已新增：`services/pg_backup.py`（pg_dump 自定义格式 + 附件 zip + SHA-256 + 保留/镜像 + 恢复前安全备份 + 单事务恢复） |
| C-12 | 数据库结构管理 | 无 Alembic | 无法从零初始化 PostgreSQL、无法版本检查/回滚 | 已新增：`alembic.ini`、`migrations/`，基线迁移覆盖 201 张表 + 审计触发器迁移 |
| C-13 | 数据迁移 | 无 SQLite → PostgreSQL 工具 | 历史企业数据无法安全切换 | 已新增：`scripts/migrate_sqlite_to_postgres.py`（备份/完整性/依赖顺序/类型转换/序列同步/全量校验/报告/安全重试） |
| C-14 | 测试基础设施 | `conftest.py` 的 `api` 夹具只创建 SQLite | 业务测试无法在 PostgreSQL 上验收 | 已改造：`TEST_DATABASE_URL` 指向 PostgreSQL 时，会话级 Alembic 初始化测试库，按用例清理并跑全量业务测试 |

## 3. 兼容性确认（无需修改但需记录）

| 项目 | 审计结论 |
|---|---|
| `INSERT ... ON CONFLICT ... DO UPDATE`（`services/open_api.py` 限流计数） | PostgreSQL 与 SQLite 均支持，`RETURNING` 亦支持；PostgreSQL 全量测试通过验证 |
| 行锁模式（`services/stock.py::lock_product_rows`） | 通过固定顺序 `UPDATE products SET stock_qty = stock_qty` 取得商品行锁，PostgreSQL 下为真实行级排他锁，可防止并发出库丢更新；固定顺序避免死锁 |
| 条件更新幂等（`claim_status`、库存/单据状态流转） | 标准 `UPDATE ... WHERE status=...` + rowcount，PostgreSQL 同样原子生效 |
| 金额/数量类型 | 现有模型使用 `Float`（PostgreSQL `double precision`）；SQLite REAL 同为 IEEE-754 8 字节双精度，迁移逐值无损；应用层统一按 2 位小数四舍五入。**未改为 Numeric 是为避免在本次迁移中改变全部业务计算与历史数据精度语义**，列为后续优化项（P2） |
| 自增主键 | 整型单列主键，Alembic 在 PostgreSQL 生成 `serial` 序列；迁移工具逐表 `setval` 同步 |
| 布尔/时间/JSON | ORM `Boolean`→PG boolean、`DateTime`（naive）→PG `timestamp without time zone`、`JSON`（`role_templates.permissions`）→PG json；迁移工具按列类型转换（0/1→bool、ISO 字符串→datetime、JSON 文本→对象） |
| 部分唯一索引 | 3 个部分索引均同时声明 `sqlite_where` 与 `postgresql_where`，Alembic 基线正确生成 PostgreSQL 条件索引 |
| 唯一约束/外键 | 模型 `unique=True`/`ForeignKey` 在 PostgreSQL 基线完整生成；全量测试中 PostgreSQL 外键强制生效暴露了测试 C-9 并已修复 |
| 排序规则/分页 | 未使用 SQLite 专有 `COLLATE NOCASE`；分页为标准 `LIMIT/OFFSET` |
| 后台任务/异步 | 通过 `SessionLocal` 延迟获取会话；测试夹具同步替换 `app.database`/`audit`/`scheduler`/`main` 的会话工厂 |
| 多租户 | 单企业独立数据库部署，无行级租户字段；初始化/迁移域跨租户访问测试在 PostgreSQL 上继续通过 |

## 4. 风险清单

| 风险 | 等级 | 说明与缓解 |
|---|---|---|
| 历史 SQLite 企业库直接切换生产 | P0（流程风险） | 必须执行迁移工具并校验通过；工具只读源库并自动备份，校验失败非零退出中止切换 |
| 生产误配 SQLite | P0 | `APP_ENV=production` 强校验，缺失/非 PG 直接拒绝启动；CI 增加校验步骤 |
| 迁移后自增序列未同步导致主键冲突 | P0 | 工具逐表 `setval`，测试验证 `nextval > max(id)` |
| 审计日志追加保护缺失 | P1 | PostgreSQL 触发器由 Alembic 迁移创建并在测试中校验 |
| 并发死锁/序列化失败 | P1 | 库存固定顺序加锁；补充有限重试（死锁/序列化失败自动重试）与 PostgreSQL 并发测试（见最终报告） |
| 金额使用 double precision | P2 | 迁移无损；后续如需严格十进制会计精度，可专项迁移 Numeric |
| SQLite 专用备份服务在 PostgreSQL 下不可用 | P1 | 调度器按数据库方言分流到 `pg_backup`（见最终报告），原有 SQLite 备份保留用于开发/演示 |
| 现有桌面端单机演示仍默认 SQLite | 说明 | 非生产环境允许；正式企业部署文档要求 `APP_ENV=production` + PostgreSQL，部署检查清单会校验 |

## 5. 修改文件与迁移顺序

### 修改/新增文件

- 配置与数据库层：`backend/app/config.py`、`backend/app/database.py`、`backend/app/audit.py`、`backend/.env.example`、`backend/requirements.txt`
- SQL 兼容：`backend/app/services/period.py`、`backend/app/routers/tax.py`、`backend/app/services/gl.py`、`backend/app/services/bom_stock.py`、`backend/app/models.py`
- Alembic：`backend/alembic.ini`、`backend/migrations/env.py`、`backend/migrations/script.py.mako`、`backend/migrations/versions/2e367ef6b145_baseline_schema.py`、`backend/migrations/versions/3a7c9d2e1f40_postgres_audit_triggers.py`
- 数据迁移：`backend/scripts/migrate_sqlite_to_postgres.py`
- 备份恢复：`backend/app/services/pg_backup.py`（及调度器分流）
- 并发事务：`backend/app/services/stock.py`（PG 行锁/重试）、相关并发测试
- 测试：`backend/tests/conftest.py`、`backend/tests/test_postgresql_production.py`、`backend/tests/test_audit_center.py`、`backend/tests/test_order_workflow.py`、PostgreSQL 并发/压测脚本
- 部署与 CI：`docker-compose.postgres.yml`、`.github/workflows/ci.yml`（新增 PostgreSQL 全量测试任务）
- 报告：`docs/reports/POSTGRESQL_MIGRATION_REPORT.md`、数据迁移报告、压测与备份恢复证据

### 推荐迁移顺序（已按此实施）

1. 配置与连接池方言化 + 生产强制 PostgreSQL；
2. SQLite 专用 SQL/触发器/审计锁改造 + 模型漂移修复；
3. Alembic 基线与全新 PostgreSQL 初始化验证；
4. PostgreSQL 测试夹具与核心业务回归，修复真实不兼容；
5. SQLite → PostgreSQL 迁移工具与一致性校验；
6. 并发事务加固（行级锁、死锁重试）与 PostgreSQL 并发/性能测试；
7. PostgreSQL 备份恢复服务与真实恢复演练；
8. 部署配置、CI PostgreSQL 服务、Redis 评估、最终报告。
