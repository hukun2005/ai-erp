# AI-ERP 2.2 数据库迁移与兼容性说明

## 1. 迁移方式

系统没有 Alembic，统一在 `backend/app/database.py::ensure_schema` 启动时做幂等增量迁移：

1. 启动前 `backup_before_upgrade` 生成数据库备份；
2. `CREATE TABLE IF NOT EXISTS` 保证新表存在；
3. 通过 `PRAGMA table_info` 判断列是否存在，只对缺失列执行 `ALTER TABLE ADD COLUMN`；
4. 索引使用 `CREATE INDEX IF NOT EXISTS`；
5. 迁移完成后才对外提供接口。

所有 2.2 迁移都满足：**不删表、不删列、不改列类型、不重写历史行**。

## 2. 本次新增列

| 表 | 列 | 默认值 | 说明 |
|---|---|---|---|
| `boms` | bom_type / bom_group / customer_id / order_no | standard / '' / NULL / '' | BOM 单据主表 |
| `boms` | effective_date / expiry_date | NULL | 生效/失效 |
| `boms` | yield_rate / level_count | 100 / 1 | 成品率、层级 |
| `boms` | material_cost / labor_cost / energy_cost / manufacturing_cost / total_cost | 0 | 成本 |
| `boms` | cost_source / cost_calculated_at | 'none' / NULL | 成本来源与时间 |
| `boms` | audit_status / auditor / audited_at | 'draft' / '' / NULL | 审核 |
| `boms` | previous_bom_id / change_reason | NULL / '' | 版本链与变更原因 |
| `bom_items` | seq / unit / loss_rate / usage_ratio / is_customer_supplied | 0 / '' / 0 / 1 / 0 | 子件基础 |
| `bom_items` | customer_product_code / name / spec / process_name | '' | 客户料号与工序 |
| `bom_items` | unit_price / amount / tax_rate / tax_price / tax_amount / work_amount | 0 | 价格与金额 |
| `production_orders` | bom_snapshot | '' | 下达时 BOM 快照（JSON） |
| `stock_balances` | frozen_qty | 0 | 冻结数量 |

索引：`ix_boms_audit_status`、`ix_boms_bom_group`、`ix_boms_product_status`。

## 3. 老数据回填

- 只在 `audit_status` 列首次新增时执行一次：
  `UPDATE boms SET audit_status='approved', auditor=创建人或 system, audited_at=created_at, effective_date=created_at`；
- 老 BOM 因此保持「已审核、生效」状态，不会被新审核流阻断；
- `bom_items` 新列取默认值，不推测历史损耗率/税率；
- `stock_balances.frozen_qty` 默认 0，行为与 2.1 一致；
- `production_orders.bom_snapshot` 为空表示历史工单未固化快照，不回填虚假数据。

## 4. 回滚策略

| 变更 | 回滚方式 | 数据影响 |
|---|---|---|
| BOM 新列 | 回退代码，旧代码忽略新列 | 新列数据保留但不展示 |
| BOM 版本链 | 回退代码后仍可按普通 BOM 查询 | 新版本行保留，旧版本未删除 |
| bom_snapshot | 回退代码 | 字段保留 |
| frozen_qty | 回退代码后按现存扣减 | **冻结失效，必须先人工解冻或确认无冻结** |
| 库存实时口径 | 纯只读 | 无 |

回滚前必须使用启动备份或人工备份，禁止直接删列。

## 5. 运行环境兼容

- Python 3.8（Win7 受限环境）：新代码使用 `from __future__ import annotations`，
  未使用 3.9+ 运行时语法；`list/dict` 泛型仅出现在注解中；
- Pydantic v2：使用 `model_copy(update=...)`，与现有依赖一致；
- SQLite：`ALTER TABLE ADD COLUMN` 带常量默认值可用；`CREATE INDEX IF NOT EXISTS` 可用；
- Windows 7：未在实机运行，仅通过 CI 的 Chromium 108 前端构建与 Python 3.8 关键路径测试；
- 时间字段统一 `DateTime`（本地时间），不依赖时区库。

## 6. 分支合并顺序建议

1. **PR-F（幂等修复）先合并**：它是 main 上既有失败测试的最小修复，其他 PR 的 CI 依赖它转绿；
2. PR-C（BOM）与 PR-D（库存）涉及 `models.py` 不同区域，可并行；合并顺序不影响运行；
3. PR-E（采购）依赖 `inbounds.py`/`purchasing.py`，与 C/D 无冲突；
4. PR-B（首页）在 C/D 合并后补充「待审核 BOM」「冻结库存行」两个徽标（当前已注明）；
5. PR-A 与 PR-K 为文档，可最后合并。

冲突高发文件：`backend/app/models.py`（不同类区域）、`database.py`（不同 helper）、
`.github/workflows/ci.yml`（Win7 测试文件列表，按行追加即可）、`frontend/src/api/index.js`（不同导出块）。

## 7. 已知风险

- 冻结数量回滚会立即让冻结库存变为可出库，需人工确认；
- BOM 老数据统一视为已审核，若企业原本有未完成草稿，需要人工重新提交审核；
- 多分支同时修改 `ci.yml` 时容易产生文本冲突，但不影响测试逻辑。
