# Windows 数据库迁移与备份恢复测试

> 目标：Windows 7 / 10 / 11 使用**同一套数据库结构**，升级前自动备份，失败可恢复，
> 卸载不删用户数据。

## 1. 数据结构一致性

| 项目 | 说明 |
|---|---|
| 模型定义 | 唯一来源 `backend/app/models.py`，两个运行环境共用 |
| 建表 | `Base.metadata.create_all()` |
| 老库升级 | `ensure_schema()` 中显式 `ALTER TABLE ... ADD COLUMN` / `CREATE INDEX IF NOT EXISTS` |
| 数据库文件 | `%APPDATA%\AI-ERP\data\erp.db` |
| 日志模式 | SQLite WAL（`journal_mode=WAL`、`synchronous=NORMAL`、`busy_timeout=5000`） |
| 并发 | 后台调度线程 + HTTP 请求同时读写，依赖 WAL 与 busy_timeout 避免 `database is locked` |

Win7 兼容版**不会**修改任何业务字段；它只是换运行环境，读取同一份数据库。

## 2. 本次新增：升级前自动备份

新增 `database.backup_before_upgrade(version)`，在 `lifespan` 中紧挨 `ensure_schema()` 之前调用：

```python
backup = backup_before_upgrade(settings.VERSION)   # 版本变化时生成 data/backups/erp-preupgrade-*.db
ensure_schema()                                    # 之后才做结构补齐
```

设计要点：

| 关注点 | 处理 |
|---|---|
| 触发时机 | 仅当 `.schema-version` 与当前 `settings.VERSION` 不同（即版本升级后的首次启动） |
| 备份方式 | SQLite 在线备份 API（`Connection.backup`），WAL 模式下也能得到一致快照 |
| 备份位置 | `%APPDATA%\AI-ERP\data\backups\erp-preupgrade-<version>-<时间>.db` |
| 失败处理 | 备份异常只记录日志，不阻断启动（避免磁盘临时不可写导致系统起不来） |
| 重复启动 | 同一版本不会重复备份，避免磁盘膨胀 |

### 自动化测试（已通过）

`backend/tests/test_upgrade_backup.py`：

| 用例 | 断言 |
|---|---|
| 版本变化时备份 | 生成 `backups/*.db`，且备份内数据行数与原库一致（不是空文件） |
| 同版本再次启动 | 不新增备份，目录内仍只有 1 个文件 |
| 数据库不存在 | 不创建 `backups` 目录，返回 `None` |

`backend/tests/test_schema_migration.py`（新增）：

| 用例 | 断言 |
|---|---|
| 老库升级 | 用 1.0 时代的最小表结构建库，调用 `ensure_schema()` 后：批次库存数据保留、`batch_no`/`unit_cost` 补齐、用户/商品/订单新列补齐 |
| 索引重建 | legacy `stock_balances` 的索引在表重建后仍存在（锁定“先删旧表、再建索引”的顺序，防止后续改动回退） |
| 幂等性 | 连续执行两次 `ensure_schema()` 不报错、不丢数据 |

## 3. 现有迁移能力（审计）

`ensure_schema()` 已覆盖的历史迁移包括：

- `stock_balances` 批次结构重建（`ALTER TABLE ... RENAME` + 新表）；
- `users.phone` 补列 + 唯一索引；
- `products.product_type` / `avg_cost` / `batch_managed` 补列与回填；
- `stock_balances.unit_cost`、`outbound_items.unit_cost/cost_amount` 补列；
- `alert_rules.expiry_*`、`inbound_items.expiry_date`、`stock_logs.batch_no` 等；
- 台账类表高频过滤列索引补齐（12 张表）。

这些迁移在两个运行环境执行的是**同一段代码**，因此结构不会分叉。

## 4. 测试矩阵

| 场景 | Win10/11 | Win7 | 说明 |
|---|---|---|---|
| 新库初始化 | ✅ 自动化 | ❌ 待真机 | `create_all` + seed |
| 老库升级（1.0.x → 1.2.0） | ✅ 迁移用例（`test_schema_migration.py` + `test_v108_features.py`） | ❌ 待真机 | 同一段代码 |
| 升级前自动备份 | ✅ 新增用例通过 | ❌ 待真机 | 见第 2 节 |
| 备份文件可用性 | ✅ 用例校验行数 | ❌ 待真机 | SQLite 备份 API |
| 卸载保留数据 | ✅ 配置级（`deleteAppDataOnUninstall=false`） | ❌ 待真机 | 见安装测试 |
| 大数据量备份 | ⚠️ 未执行 | ⚠️ 未执行 | 需按 10 万行级数据压测 |
| 并发写入（调度器 + 请求） | ✅ 既有并发测试 | ❌ 待真机 | WAL |
| 断电/异常退出恢复 | ⚠️ 未执行 | ⚠️ 未执行 | 依赖 WAL + 备份 |

## 5. 恢复流程（已文档化，待演练）

```text
1. 关闭 AI-ERP
2. 进入 %APPDATA%\AI-ERP\data
3. 把 erp.db / erp.db-wal / erp.db-shm 改名保留
4. 从 backups\ 选择目标备份复制为 erp.db
5. 删除 .schema-version（可选：让下次启动重新备份）
6. 启动 AI-ERP，用「数据 → 备份数据」再做一次备份验证
```

## 6. 未解决

1. 未在 Windows 7 真机执行迁移（同上）；
2. 未做 10 万行级数据库的备份/迁移压测；
3. `ensure_schema` 仍是"启动时补齐"模式，没有版本号驱动的迁移框架；
   本次只补了"升级前备份"，未引入 Alembic（避免在兼容专项中重构）。
