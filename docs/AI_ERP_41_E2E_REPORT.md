# AI-ERP 4.1 全业务 E2E 与安全验收报告（PR-G）

- 分支：`feat/41-g-e2e-acceptance`
- PR：**#51**（开放，未合并）
- 本地：后端幂等用例 4 个通过；Playwright 脚本仅做语法校验（本地未起双服务）
- CI：**6/6 全部 SUCCESS**，其中「端到端验收（Playwright + 真实后端）」实际执行通过
  （[运行记录](https://github.com/hukun2005/ai-erp/actions/runs/49279864616/job/151619574187)）

## 1. 目标

用可重复的测试证明：核心业务不因重复操作产生重复库存/付款/关联，核心页面展示的是真实接口数据，权限边界在后端有效。

## 2. 后端幂等验收（`tests/test_idempotency_flow.py`）

| 用例 | 断言 |
|---|---|
| 重复提交审批 | 第二次 400；`submit` 审批日志仅 1 条 |
| 重复审批通过 | 第二次 400；`approve` 日志仅 1 条 |
| 重复发货 | 第二次 400；`销售出库` 库存流水仅 1 条 |
| 重复作废收款 | 第二次 400 |

运行结果：`4 passed`。

## 3. Playwright E2E（新增 2 个 spec）

`frontend/e2e/core-modules.spec.js`
- 管理员登录后依次访问销售订单、采购订单、客户、库存、质量、审批页面；
- 断言对应真实接口（`/api/sales-orders`、`/api/purchase-orders`、`/api/customers`、`/api/inventory/stock`、`/api/quality/overview`、`/api/approvals/pending`）返回 2xx/3xx 且无 5xx；
- 断言无 `Failed to fetch` 控制台错误；
- 销售角色直接请求 `/api/payables` 返回 401/403，管理员返回 200。

`frontend/e2e/business-data.spec.js`
- 销售订单列表展示的单号必须等于接口返回的首条单号；无数据时展示空状态；
- 审批页面文本无 `NaN`，页面有真实渲染内容。

## 4. CI 接入

`.github/workflows/ci.yml` 新增 `e2e` job：
- 安装后端依赖、前端依赖、Playwright Chromium；
- 启动真实后端与真实前端（Playwright `webServer`）；
- 执行 `npx playwright test`，失败上传 `frontend/test-results`。

**当前以观察模式运行**（`continue-on-error: true`），避免新接入用例误伤既有 PR 合并判断；连续稳定后再去掉该开关转为强制门禁。

首次真实执行结果：**通过**（含后端测试、前端构建、Win7 兼容、桌面端配置、Playwright 端到端共 6 项）。

## 5. 未覆盖的场景（明确未完成）

| 任务书场景 | 覆盖情况 |
|---|---|
| 场景一 销售到收款 | 后端已有 `test_e2e_business_flow`；UI 级未覆盖 |
| 场景二 采购到付款（分次收货/多发票/分次付款） | 后端 `test_purchase_receipts` 覆盖部分；UI 级未覆盖 |
| 场景三 生产到完工 | 后端 `test_production_center` 覆盖；UI 级未覆盖 |
| 场景四 质量异常闭环 | 服务级测试覆盖；UI 级未覆盖 |
| 场景五 退货处理 | 后端 `test_sales_returns` 等覆盖；UI 级未覆盖 |
| 场景六 权限安全 | PR-B 后端用例 + PR-G E2E 角色边界 |
| 并发写（多线程） | **未覆盖**，SQLite 并发写易锁库，建议 PostgreSQL 环境补测 |

## 6. 测试数据管理

- 后端测试使用 `tmp_path` 独立 SQLite 库 + 每用例重置 schema，不污染开发库；
- Playwright 使用后端启动时 seeds 的演示数据（`admin/admin123`、`sales01/123456`），未建立独立测试租户；
- 大数据量、业务撤销、异常数据的 UI 级用例尚未编写。

## 7. 结论与风险

- 「重复操作不产生重复业务记录」在后端已被证明；
- 「页面展示真实数据」「权限边界」的 E2E 已在 CI 实际执行并通过（PR #51 的第 6 项检查）；
- 仍缺生产/质量/退货的 UI 级全链路 E2E、并发写与独立测试租户，见第 5、6 节；
- 本 PR **未合并**，等待人工审查。
