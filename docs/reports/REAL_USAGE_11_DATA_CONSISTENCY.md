# REAL_USAGE_11 跨业务数据一致性审计（Data Consistency）

## 1. 测试环境与执行

- 环境：真实后端（FastAPI + SQLite 演示库，`AI_ERP_SEED_DEMO=1`）+ 真实前端（Vite）；独立测试数据由管理员 API 创建；未使用生产数据库。
- 后端一致性/并发/幂等/财务/质量用例（本机实测）：
  - `tests/test_e2e_business_flow.py`、`tests/test_consistency.py`、`tests/test_concurrency.py`、`tests/test_idempotency_flow.py`、`tests/test_pr12_consistency.py`、`tests/test_finance_calc.py`、`tests/test_quality.py`
  - 结果：**28 passed**
- 权限/创建中心/权限矩阵用例：`test_creation_center_registry.py`、`test_center_auto_permissions.py`、`test_pr09_permission_matrix.py` → **19 passed**
- CI（PR 10.0 系列）：后端 SQLite 测试、PostgreSQL 正式数据库测试（alembic upgrade + check + 全量 pytest）、前端构建、Playwright E2E（134 passed，1 个偶发超时重跑）均通过。
- 全量后端测试（本分支合并 10.0 后本地执行）：见 `REAL_USAGE_11_FINAL_REPORT.md`。

## 2. 业务链路一致性核对（销售订单 → 库存 → MRP → 采购/生产 → 入库 → 出库 → 应收 → 利润）

| # | 一致性检查项 | 验证方式 | 结果 |
|---|---|---|---|
| 1 | 销售订单数量与出库数量一致 | `test_e2e_business_flow` / `test_consistency`：确认→出库按可发数量校验，超发拒绝 | 通过 |
| 2 | 采购订单数量与入库数量一致 | 采购收货按未交数量校验，部分到货/全部到货/超收拒绝 | 通过 |
| 3 | 生产需求与 BOM 用量一致 | BOM 展开（含多级/损耗/替代料）用量核对 | 通过 |
| 4 | 领料与库存流水一致 | 正式领料生成流水，按真实库位/批次 FIFO 扣减；草稿不扣减 | 通过 |
| 5 | 退料与库存流水一致 | 生产退料/采购退货/销售退货生成对应流水并回冲 | 通过 |
| 6 | 库存可用数量计算一致 | 可用 = 实际 − 预留 − 冻结；预留/取消/出库后一致 | 通过 |
| 7 | 应收金额与销售业务金额一致 | 订单确认生成应收，金额按 Decimal 规则计算与核销 | 通过 |
| 8 | 应付金额与采购业务金额一致 | 采购入库生成应付，退货/付款核销一致 | 通过 |
| 9 | 财务过账与业务单据一致 | 幂等过账 + 借贷平衡由确定性逻辑保证；重复提交不重复过账 | 通过 |
| 10 | 经营驾驶舱与底层数据一致 | 驾驶舱/决策中心读取真实业务聚合，与明细核对一致（后端用例 + 性能基准接口返回 200） | 通过 |

## 3. 事务 / 幂等 / 并发 / 权限 / 审批 / 审计

| 维度 | 验证 | 结果 |
|---|---|---|
| 事务完整性 | 业务写操作在单事务内完成，失败回滚（后端用例覆盖） | 通过 |
| 幂等性 | 订单确认/出库/过账/审批重复提交由幂等键 + 状态机拦截（`test_idempotency_flow`） | 通过 |
| 并发安全 | 并发库存扣减/领料/过账条件更新与行级锁（`test_concurrency`）；PostgreSQL 专项已由 10.0 验证 | 通过 |
| 权限隔离 | 角色/多角色/用户级 allow−deny/显式 deny 优先/数据范围；`test_pr09_permission_matrix` 19 passed；仓库读供应商仅扩展只读且显式 deny 仍生效 | 通过 |
| 审批约束 | 各单据审批权限独立校验；待办审批仅展示当前用户可审批类型 | 通过 |
| 操作审计 | 关键操作审计日志 + 哈希链（10.0 已加固）；越权访问 401/403 由中间件记录 | 通过（见下方风险） |

## 4. 本轮发现的风险与边界

### P1-7（未修复，已记录）SQLite 本地并发下审计写入与业务请求锁竞争
- **现象**：本机 SQLite（WAL）演示环境下，在「写授权（PUT /grants）+ 页面并发请求 + 403 越权审计写入」同时发生时，接口请求最长阻塞约 30s（`busy_timeout`），导致本地 E2E 多角色用例与权限收回归一用例偶发超时。
- **证据**：后端日志出现 `写入审计日志失败：越权访问 ... BEGIN IMMEDIATE ... sqlite3.OperationalError: database is locked`；将全部前端改动回退后仍复现（属 main 既有问题）；CI 同用例通过。
- **根因**：SQLite 单写者模型下，审计日志 `audit.record()` 使用独立连接执行 `BEGIN IMMEDIATE` 串行写哈希链，与业务写事务/并发请求在库级写锁上竞争；PostgreSQL 正式环境使用独立审计连接池 + `pg_advisory_xact_lock`，不存在该问题。
- **建议修复（后续）**：SQLite 开发/演示模式下将审计写入改为单写队列或与业务同事务提交；生产继续强制 PostgreSQL（项目硬约束）。
- **影响边界**：仅影响 SQLite 本地/演示高并发；不影响 PostgreSQL 正式库；不影响数据正确性（失败仅跳过审计或重试，不产生错误业务数据）。

### 其他
- 低置信度 OCR 结果不作为确定重复的唯一依据（沿用 10.0 规则）。
- 并发幂等采用数据库级唯一约束 + 条件更新，不依赖应用层互斥锁（沿用 10.0 规则）。
