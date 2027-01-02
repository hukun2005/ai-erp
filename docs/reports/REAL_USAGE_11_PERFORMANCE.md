# REAL_USAGE_11 真实使用性能与多分辨率检查（Performance）

## 1. 测试环境

- 后端：本地 `uvicorn app.main:app --port 8000`（SQLite 演示库，`AI_ERP_SEED_DEMO=1`，单进程）；管理员账号真实登录获取 token。
- 方法：每个接口预热 1 次后串行 30 次采样，统计 P50 / P95 / max；并发场景使用线程池同时发起 N 个请求。
- 说明：演示数据规模远小于真实企业数据量；PostgreSQL 大表性能见 10.0 `POSTGRESQL_PERFORMANCE_10_REPORT.md`。本报告用于验证页面首屏与常规操作在本轮修改后的响应基线，未通过缓存掩盖一致性问题。

## 2. 接口响应基准（本机实测）

| 接口 | 状态 | P50 | P95 | max | 目标（P95 ≤ 1s 常规查询） |
|---|---|---:|---:|---:|---|
| `GET /api/dashboard/summary`（经营看板） | 200 | 16.7 ms | 39.3 ms | 43.7 ms | 达标 |
| `GET /api/workflow/overview`（业务流程总览/工作台待办） | 200 | 16.6 ms | 38.1 ms | 41.2 ms | 达标 |
| `GET /api/sales-orders?page=1&page_size=20` | 200 | 49.5 ms | 69.7 ms | 73.7 ms | 达标 |
| `GET /api/products?page=1&page_size=50` | 200 | 16.7 ms | 33.5 ms | 38.5 ms | 达标 |
| `GET /api/inventory/stock?page=1&page_size=50` | 200 | 16.3 ms | 33.9 ms | 35.1 ms | 达标 |
| `GET /api/receivables`（应收汇总） | 200 | 12.6 ms | 31.3 ms | 36.5 ms | 达标 |
| `GET /api/quality/overview`（质检总览） | 200 | 10.6 ms | 27.7 ms | 36.6 ms | 达标 |
| `GET /api/creation-center/actions`（创建中心） | 200 | 11.7 ms | 34.1 ms | 35.0 ms | 达标 |

## 3. 并发场景（本机实测）

| 场景 | 成功 | 总耗时 | P95 | max |
|---|---|---:|---:|---:|
| 10 并发 `dashboard/summary` | 10/10 | 167 ms | 148 ms | 150 ms |
| 10 并发 `sales-orders` 列表 | 10/10 | 453 ms | 446 ms | 447 ms |
| 20 并发 `products` 列表 | 20/20 | 303 ms | 290 ms | 291 ms |

- 未出现重复过账、数据丢失或 5xx；本机 SQLite 在「写授权 + 并发 403 审计写入」组合下的阻塞风险见数据一致性报告 P1-7（PostgreSQL 正式库不适用）。

## 4. 前端构建与加载

- `npm run build` 成功（24.25s），产物主要块：
  - `element-plus` 1,193.31 kB（gzip 381.73 kB）
  - `echarts` 1,034.92 kB（gzip 343.42 kB）
  - 主入口 `index-*.js` 309.42 kB（gzip 102.82 kB）
- 页面级懒加载（38 个视图组件），业务中心页签 KeepAlive 仅缓存最近 5 个标签，切回不重复请求。
- 经营看板单页首屏约 8 个并发请求（P2-2 保留项）：接口 P95 均在 40ms 内，当前体感正常；后续可合并接口或按需加载。

## 5. 多分辨率检查

| 分辨率 | 检查页面 | 结果 |
|---|---|---|
| 1366×768 | 经营看板 / 销售中心 / 采购中心 / 仓储中心 / 质量管理 | 无页面级横向溢出，侧边栏与顶栏可见，关键按钮可点击 |
| 1440×900 | 同上 | 无横向溢出 |
| 1920×1080 | 同上 | 无横向溢出 |
| 2560×1440 | 同上 | 无横向溢出 |

- 证据：`frontend/e2e/real-usage-11.spec.js` 用例 6（真实浏览器逐分辨率设置 viewport 并断言 `document.documentElement.scrollWidth <= innerWidth + 2`）。
- 既有 `visual-responsive.spec.js` 覆盖 1920×1080 / 1440×900 / 1366×768 / 768×1024 / 390×844 的截图级布局检查（CI 通过）；本轮补齐 2560×1440。

## 6. 明暗主题

- 本轮新增/修改组件（业务中心页签提示与缓存顺序、工作台质检待办、登记收款客户选择器）全部使用语义 CSS 变量/Element Plus 主题变量，未硬编码颜色；明暗主题一致。
- 既有暗色主题 E2E（uiux3-shell / visual-responsive）在 CI 通过。

## 7. 性能结论

- 本轮修改未引入额外接口或全量加载；常规查询 P95 均远低于 1s 目标，并发无错误。
- 保留优化项：看板首屏并发请求合并（P2-2）、生产/财务中心页签分组后的按需加载（P2-1）。
