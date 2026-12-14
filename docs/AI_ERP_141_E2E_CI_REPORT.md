# AI-ERP 1.4.1 E2E 与 CI 门禁报告（PR-D）

## 结论
已将 Playwright E2E 从观察模式转为正式 CI 门禁，并保留失败证据。新增业务闭环 E2E 与 PostgreSQL 并发测试**未完成**。

## 1. 变更
- `.github/workflows/ci.yml` 的 `e2e` job 移除 `continue-on-error: true`，失败即阻断 CI。
- `frontend/playwright.config.js`：
  - `reporter` 增加 HTML 报告（`playwright-report`）；
  - `trace: 'retain-on-failure'`，配合 `screenshot: 'only-on-failure'`；
  - 后端 uvicorn 输出重定向到 `backend/uvicorn-e2e.log`。
- 失败时始终上传 `frontend/test-results`、`frontend/playwright-report`、`backend/uvicorn-e2e.log`。
- `.gitignore` 忽略本地 `uvicorn-e2e.log`。

## 2. 现有 E2E 覆盖（合并前已有）
`frontend/e2e/`：`decision-center`、`core-modules`、`business-data` 三个 spec，登录、导航、核心模块与业务数据。

## 3. 实测状态
- PR-A（#54）：E2E job **success**。
- PR-B（#55）：E2E job **success**。
- PR-D（#56）：触发后 e2e job 结果以 PR 页面为准；若失败将按 `uvicorn-e2e.log` 与 trace 修复，不删除用例。

## 4. 未完成项（明确标注）
- 未新增销售闭环（订单→出库→发票→应收→收款→核销）、采购闭环（申请→订单→收货→IQC→入库→发票→应付→付款）、生产闭环、质量闭环（OQC→NCR→审批→复检→关闭）、权限闭环 E2E。
- 未引入 PostgreSQL 集成测试环境（并发扣减/收货/付款/回滚/唯一约束/幂等/任务认领）。
- 未执行本地完整 Playwright（需浏览器与双服务），CI 结果为准。

## 5. 说明
移除 `continue-on-error` 后，任何 E2E 失败都会阻断 PR 通过。禁止通过删除失败用例获得绿色；修复方向为隔离测试数据、稳定选择器、等待真实状态。
