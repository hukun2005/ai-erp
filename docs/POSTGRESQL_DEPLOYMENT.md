# AI-ERP PostgreSQL 生产部署与运维手册

## 1. 数据库决策

- **正式生产数据库：PostgreSQL 16**（`APP_ENV=production` 时强制要求 `DATABASE_URL` 为 PostgreSQL）。
- **SQLite**：仅保留给开发、测试与本地演示（`APP_ENV=development` / `test`），不再作为正式生产默认数据库。
- **生产启动保护**：`APP_ENV=production` 且 `DATABASE_URL` 缺失或为 SQLite 时，应用启动直接抛错（提示"禁止在生产环境静默回退 SQLite"），不会自动创建空 SQLite 继续运行；PostgreSQL 连接失败同样明确报错。
- **表结构管理**：统一由 Alembic 管理；生产环境启动只校验 `alembic_version` 是否等于代码 head，不自动建表、不重建表、不删表。

## 2. 环境要求

- PostgreSQL 16（推荐），UTF8 编码；客户端工具 `pg_dump` / `pg_restore` / `psql` 可用（或配置 `PG_BIN_DIR`）。**客户端主版本必须与服务端一致**（如 PG16 服务端配套 PG16 的 `pg_dump/pg_restore`），否则高版本客户端生成的 dump 可能包含低版本服务端不识别的参数（例如 PG17 的 `transaction_timeout`）导致恢复失败；`PG_BIN_DIR` 显式配置但缺少工具时应用会直接报错，不会静默回退到 PATH 中版本不匹配的客户端。
- Python 3.11+，`backend/requirements.txt` 已包含 `psycopg2-binary` 与 `alembic`。
- 数据库连接池默认：`DB_POOL_SIZE=10`、`DB_MAX_OVERFLOW=20`、`DB_POOL_TIMEOUT=30`、`DB_POOL_RECYCLE=1800`、`DB_POOL_PRE_PING=1`、`DB_CONNECT_TIMEOUT=10`。按数据库 `max_connections` 与实例数量调整，禁止无限放大连接数。

## 3. 首次部署

### 3.1 启动 PostgreSQL

使用 Docker Compose（需设置强密码）：

```bash
POSTGRES_PASSWORD='请替换为强密码' docker compose -f docker-compose.postgres.yml up -d
```

或使用已有 PostgreSQL 实例，手工创建数据库与最小权限账号：

```sql
CREATE ROLE erp LOGIN PASSWORD '请替换为强密码';
CREATE DATABASE ai_erp OWNER erp ENCODING 'UTF8';
```

### 3.2 配置环境变量

复制 `backend/.env.example` 为 `backend/.env`，至少确认：

```dotenv
APP_ENV=production
SECRET_KEY=<足够长的随机字符串>
DATABASE_URL=postgresql+psycopg2://erp:密码@127.0.0.1:5432/ai_erp
PG_BIN_DIR=/usr/lib/postgresql/16/bin   # 或留空从 PATH 查找
PG_BACKUP_KEEP_DAYS=30
BACKUP_AUTO_ENABLED=1
BACKUP_MIRROR_DIR=/mnt/backup-mirror    # 可选：异盘/异地镜像
```

### 3.3 初始化数据库结构

```bash
cd backend
python -m alembic upgrade head      # 全新库从零初始化（含审计日志追加保护触发器）
python -m alembic current           # 应显示 head 版本
python -m alembic check             # 应输出 No new upgrade operations detected
```

> 生产启动时不会自动建表；未执行迁移的数据库启动会被拒绝并提示先执行 `alembic upgrade head`。

### 3.4 部署前检查

```bash
cd backend
APP_ENV=production DATABASE_URL=postgresql+psycopg2://... \
  python scripts/check_pg_deployment.py --require-backup --verify-latest-backup
```

检查项：生产强制 PostgreSQL、连接可用性、Alembic 版本、核心表与关键唯一索引、账号读写权限、备份目录可写、`pg_dump`/`pg_restore` 可用、最近备份是否在保留期内且校验通过。退出码 0 表示全部通过。

### 3.5 启动应用

```bash
cd backend
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

健康检查：`GET /api/health` 返回 `status=ok`。

## 4. 从 SQLite 历史库迁移

迁移工具：`backend/scripts/migrate_sqlite_to_postgres.py`

```bash
cd backend
# 1) 只检查源库与生成迁移计划（不写目标库）
python scripts/migrate_sqlite_to_postgres.py \
  --sqlite ./erp.db \
  --pg-url postgresql+psycopg2://erp:密码@127.0.0.1:5432/ai_erp \
  --verify-only

# 2) 正式迁移（自动备份 SQLite、校验完整性、Alembic 初始化目标库、按依赖顺序分批复制、
#    同步自增序列、逐表数量/主键/金额/外键/库存余额/财务借贷校验并输出报告）
python scripts/migrate_sqlite_to_postgres.py \
  --sqlite ./erp.db \
  --pg-url postgresql+psycopg2://erp:密码@127.0.0.1:5432/ai_erp \
  --backup-dir ./backups/sqlite-pre-migration \
  --batch-size 2000 \
  --report ../docs/reports/pg-data-migration-report.json \
  --report-md ../docs/reports/pg-data-migration-report.md
```

- 迁移失败可用 `--resume` 断点续跑（已成功批次跳过）；目标库存在冲突数据时明确报错，不静默覆盖。
- 迁移校验未通过前，工具**不会删除、覆盖或修改原 SQLite 数据库**。
- 校验项不通过时退出码非 0，必须中止切换并排查。

## 5. 备份与恢复

### 5.1 自动备份

`SCHEDULER_ENABLED=1` 且 `BACKUP_AUTO_ENABLED=1` 时，调度器按 `BACKUP_AUTO_INTERVAL_HOURS` 周期执行 `pg_dump -Fc --no-owner --no-privileges`，同时打包附件目录并生成 SHA-256 清单；按 `PG_BACKUP_KEEP_DAYS` 自动清理过期备份，配置 `BACKUP_MIRROR_DIR` 时同步复制到镜像目录。

### 5.2 手工备份 / 恢复 CLI

```bash
cd backend
python scripts/pg_backup.py status
python scripts/pg_backup.py create --note "发布前备份"
python scripts/pg_backup.py verify pg-backup-20270101-120000-000000
python scripts/pg_backup.py restore pg-backup-20270101-120000-000000
```

管理接口（管理员权限）：`GET /api/backups`、`POST /api/backups`、`GET /api/backups/status`、`GET /api/backups/{name}/verify`、`GET /api/backups/{name}/download`、`POST /api/backups/{name}/restore`（需 `{"confirm": true}`）、`DELETE /api/backups/{name}`。

### 5.3 恢复流程

1. 恢复前自动生成一份安全备份（`create_safety_backup=True`）；
2. 校验目标备份 SHA-256 与 `pg_restore --list` 可解析；
3. `pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction --exit-on-error` 恢复数据库（失败自动回滚，不破坏现库）；
4. 按清单恢复附件 zip（带路径穿越防护）；
5. 恢复后执行 `scripts/check_pg_deployment.py` 与核心业务验证（登录、查询订单/库存/财务）。

## 6. 数据库版本回滚方案

- **应用版本回滚**：优先回滚应用代码到上一稳定版本；若表结构未发生不兼容变更可直接运行。
- **表结构回滚**：Alembic 基线迁移的 `downgrade` 会删除全部业务表，**禁止在生产直接执行**。生产回滚统一采用「恢复升级前安全备份」：先 `scripts/pg_backup.py create --note "升级前备份"`，回滚时用对应备份 `restore`，再启动旧版本应用。
- 所有升级脚本必须保证向后兼容（先加列/表，再切代码，最后清理），避免要求数据库回滚。

## 7. 迁移失败恢复与演练

- SQLite 迁移失败：保留原 SQLite 文件与自动备份，修复问题后使用 `--resume` 重跑或重建目标库重跑。
- 独立恢复演练：在独立 PostgreSQL 库执行备份→校验→恢复→业务写入验证，记录在 `docs/reports/POSTGRESQL_MIGRATION_REPORT.md`。

## 8. CI 数据库服务

`.github/workflows/ci.yml` 新增 `backend-postgres` job：启动 `postgres:16-alpine` 服务，校验生产环境强制 PostgreSQL、全新库 `alembic upgrade head` + `alembic check`，并设置 `TEST_DATABASE_URL` 在 PostgreSQL 上运行全部后端业务测试（与 SQLite 测试相互独立）。

## 9. 多企业部署说明

当前产品形态为**单企业独立部署**：每个企业使用独立数据库实例/库，业务表不含 `tenant_id`，企业隔离通过独立数据库与账号权限实现。多企业场景下禁止多个企业共用一个库混存业务数据。
