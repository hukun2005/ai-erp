# AI-ERP 1.4.1 BOM 库存联动 E2E 报告

## 1. 测试环境

- 后端：FastAPI + SQLite（临时库，真实演示数据 seed），`SCHEDULER_ENABLED=0`；
- 前端：Vite 开发服务 `http://localhost:5173`，真实接口，无 mock；
- 浏览器：Playwright Chromium（本地 Windows，CI Ubuntu）；
- 账号：`admin/admin123`。

## 2. 后端测试

命令：

```
cd backend
.\.venv\Scripts\python.exe -m pytest tests/test_bom_stock.py -q
```

结果：

```
5 passed
```

| 用例 | 验证点 | 结果 |
|---|---|---|
| `test_bom_stock_breakdown_and_warehouse_filter` | 成品库存、子件实际/预留/冻结、可用=实际−预留−冻结、理论需求含损耗、按仓库筛选、查看不扣库存 | PASS |
| `test_bom_requirements_reuse_mrp_and_shortage_list` | 复用 MRP、需求 21、缺口 16、建议采购、缺料清单、库存不变 | PASS |
| `test_bom_stock_tree_keeps_levels_separate` | 成品 L0 / 半成品 L1 需求 2 / 原料 L2 需求 6，层级不合并，逐层汇总 3 层 | PASS |
| `test_issue_preview_and_partial_issue_keeps_stock_consistent` | 需求 20、可用 15、缺料 5；部分领 6 后待领 14、可用 9；超领被 400 拒绝；库存余额不超扣 | PASS |
| `test_bom_stock_query_is_batched_for_large_bom` | 1000 子件返回 1000 行、SQL < 200 次、耗时 < 10s | PASS |

关联回归：

```
pytest tests/test_bom_management.py tests/test_mrp_available.py tests/test_unit_conversion.py -q
全部通过
```

## 3. Playwright E2E

命令：

```
cd frontend
npx playwright test e2e/bom-stock.spec.js --reporter=list
```

结果：

```
3 passed (5.9s / 1.7s / 0.03s)
```

| 用例 | 验证点 | 结果 |
|---|---|---|
| BOM 详情显示成品与子件实时库存 | 创建并审核真实 BOM → 经典视图搜索 → 详情抽屉显示实时库存、成品实际、可用、仓库分布、BOM 用量、理论需求；点击库存数字打开批次/库位/流水弹窗；需求与缺料弹窗显示建议采购与导出按钮；多级展开显示逐层汇总 | PASS |
| 生产工单领料预览 | 创建 BOM → 创建并下达生产订单 → `/issue-preview` 返回需求/待领/可用/缺料/批次数组 | PASS |
| 未登录访问 BOM 库存接口 | `/api/boms/1/stock` 返回 401/403 | PASS |

## 4. 既有 E2E 回归

```
npx playwright test e2e/core-modules.spec.js e2e/business-data.spec.js e2e/decision-center.spec.js --reporter=list
6 passed (32.0s)
```

确认 BOM 改动未破坏销售、采购、库存、质量、审批、驾驶舱等既有页面。

## 5. 全量后端回归

命令：

```
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

结果：见本文件末尾「全量回归结果」与 CI 的 `后端测试` Job。另已定向回归：

```
pytest tests/test_permission_security.py tests/test_data_permission.py tests/test_rbac_field_permission.py tests/test_schema_migration.py tests/test_py38_compat.py tests/test_bom_stock.py tests/test_access_control.py -q
44 passed (342.41s)
```

## 6. 未覆盖项

1. 并发真实多进程/多实例压测：本轮以既有 `test_concurrency.py` 与数据库行级条件更新为保障，未新增 1000 并发压测脚本。
2. 指定批次出库：当前批次按 FEFO 自动选择，未开放手工选批。
3. 多级展开超大 BOM（>2000 行）只验证截断提示，未做浏览器端虚拟滚动。

## 7. 全量回归结果

- 执行时间：本轮交付时执行；
- 结果：`511 用例，509 passed / 2 failed`。2 个失败均为 `test_dynamic_view.py` 财务角色缺少 `view:print` 的回归，已在 PR-B 修复；`pytest tests/test_dynamic_view.py -q` 定向复跑 `11 passed`；
- CI：https://github.com/hukun2005/ai-erp/pull/58/checks

## 8. PR

- PR-A：https://github.com/hukun2005/ai-erp/pull/58
