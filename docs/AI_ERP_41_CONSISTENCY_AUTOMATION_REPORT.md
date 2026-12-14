# AI-ERP 4.1 数据一致性自动化报告（PR-E）

- 分支：`feat/41-e-consistency-async`
- PR：**#50**（开放，未合并）
- 本地测试：新增 2 用例 + 一致性/迁移回归通过
- CI：以后端/前端流水线结果为准

## 1. 目标

把同步全表扫描改成「异步、可观测、可重试、防重复」的后台任务，并支持定时全量检测。

## 2. 修改文件

| 文件 | 变更 |
|---|---|
| `backend/app/models.py` | `consistency_checks` 增加 `progress`、`retry_count` |
| `backend/app/database.py` | 老库补列并回填历史任务进度 |
| `backend/app/services/consistency.py` | 异步执行、去重、超时、重试 |
| `backend/app/routers/consistency.py` | 运行/进度/重试接口 |
| `backend/app/config.py`、`scheduler.py` | 定时一致性检测（`CONSISTENCY_SCAN_MINUTES`，默认 0） |
| `backend/tests/test_consistency_async.py` | 新增 2 用例 |

## 3. 运行机制

1. `POST /api/consistency/runs` 落库任务（`queued`）后立即返回，后台线程使用**独立会话**执行。
2. 逐模块推进：库存 → 采购 → 生产 → 财务 → 单据关联。每完成一个模块写一次 `progress`、`checked_count`、`issue_count`、`modules_done`。
3. 完成后按既有 fingerprint 去重写入异常，写 `high/medium/low` 计数、耗时与分模块统计。
4. **去重**：同范围已有 `queued/running` 任务时直接复用，避免重复全表扫描。
5. **超时**：默认 600 秒（接口可配 30–3600），超时落 `failed` 并记录已完成模块数。
6. **重试**：只有 `failed/cancelled` 可重试，生成新任务，`retry_count` 递增。
7. **定时**：`CONSISTENCY_SCAN_MINUTES>0` 时调度器周期性发起全量异步检测；默认关闭，避免小库空转。

## 4. 接口

```
POST /api/consistency/runs                 # {scope_type, scope_key, timeout_seconds}
GET  /api/consistency/runs/{id}            # 进度/结果
POST /api/consistency/runs/{id}/retry      # 失败任务重试
POST /api/consistency/checks               # 原有同步检测（保留兼容）
```

## 5. 安全与数据约束

- 检测只读，不修改库存与财务底层数据；异常修复仍走既有处理接口。
- 任务使用独立会话，不与请求事务共享连接。
- 权限：创建/重试 `consistency:manage`，查看 `consistency:view`。
- 数据库只做 ADD COLUMN，历史记录可回滚（删列不影响业务表）。

## 6. 测试结果（本地）

```
tests/test_consistency_async.py     2 passed
tests/test_consistency.py          通过
tests/test_schema_migration.py     通过
```

覆盖：异步任务从 queued→running→completed、progress=100、同范围去重、成功任务不可重试（400）、失败任务重试 retry_count=1。

## 7. 未完成项与风险

1. **细粒度分批未实现**：当前是「模块级分批」，每个 checker 内部仍是全表扫描；大库需要按主键/时间窗口分页扫描。
2. 增量检测（`updated_at` 水位）未实现，仍是全量。
3. 异常修复工作流（预览、审批、执行、复检）沿用既有接口，未新增自动化修复与复检闭环。
4. 前端进度面板未实现。
5. 多实例部署下线程模型不共享任务锁，建议在 PostgreSQL + 任务队列环境改造。
6. 本 PR **未合并**，等待人工审查。
