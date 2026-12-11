# AI-ERP 2.0 E2E 测试报告

- 分支/版本：`test/e2e-perf-concurrency`（基于 `main` @ `41467fb`）
- 技术栈：Playwright `1.66.0` + Chromium Headless Shell `160.0.8195.19`
- 被测对象：真实 FastAPI 后端（uvicorn + SQLite，启动时写入演示数据）+ 真实 Vite 前端（`/#/...` 路由）
- 结论：**UI 端到端已真实跑通 2 项**（登录 → 驾驶舱渲染 → 情景切换；页面金额与接口数据一致性），**API 级端到端跑通 1 项完整业务链路**。未覆盖的 UI 场景在第四节如实列出，不伪造通过。

## 一、执行方式

```bash
cd frontend
npm run test:e2e        # 等价于 npx playwright test
```

`playwright.config.js` 通过 `webServer` 自动拉起：

| 服务 | 命令 | 就绪检查 |
|---|---|---|
| 后端 | `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000` | `http://127.0.0.1:8000/api/health` |
| 前端 | `npm run dev -- --port 5173 --strictPort` | `http://localhost:5173` |

不使用任何 Mock 接口，页面上的每个数字都来自真实数据库聚合。

## 二、UI E2E 用例与结果

| # | 用例 | 验证内容 | 结果 |
|---|---|---|---|
| 1 | 登录后进入经营驾驶舱 | 用户名/密码登录 → 跳转 `/#/dashboard` → 打开 `/#/decision-center`；页面出现「经营驾驶舱」「现金流预测」；A/B/C 三层资金标签可见；保守/基准/乐观情景可切换，切换后展示对应假设文案；期间无 `/api/decision/*` 4xx/5xx | 通过 |
| 2 | 页面金额与接口一致 | 用页面登录态 token 直接请求 `/api/decision/cashflow?days=30`，校验页面渲染的「当前资金」= 接口 `opening_balance`（¥ 千分位格式一致）；校验三情景期末资金排序 保守 ≤ 基准 ≤ 乐观；切换乐观后页面展示的期末资金 = 接口乐观情景值 | 通过 |

执行输出：

```text
Running 2 tests using 1 worker
  ok 1 e2e\decision-center.spec.js:21:1 › 登录后可以进入经营驾驶舱，现金流分层与情景可见 (2.3s)
  ok 2 e2e\decision-center.spec.js:53:1 › 页面金额与接口真实数据一致，不同情景期末资金不同 (2.2s)
  2 passed (10.1s)
```

## 三、API 级端到端（真实数据库）

`backend/tests/test_e2e_business_flow.py` 走真实 HTTP 路由完成一条业务主链路：

```text
登录 → /api/auth/me → 建商品 → 建客户 → 建销售订单(1000)
     → 确认订单 → 登记收款 400 并核销 → 应收余额 600
     → 现金流预测 B 类流入 600（单据可追溯）→ 客户分层成交额 1000 / 已收 400
     → AI 工具 search_customers 命中该客户 → 经营总览 200 → 订单列表 total=1 金额 1000
```

**这一条同时验证了「页面数据一致性」的核心口径**：同一笔业务在订单、应收、现金流、客户分析、AI 工具、列表接口中的金额完全一致。

## 四、未覆盖的 UI 场景（如实记录）

| 任务要求 | 现状 | 原因 / 后续 |
|---|---|---|
| 退出登录、不同角色菜单差异 | 未做 UI 自动化 | 角色权限已由 18 项 API 权限矩阵覆盖（`test_data_permission.py`）；UI 菜单差异需补充角色账号后可加 |
| 客户/供应商/库存/采购/销售/出入库/财务页面的逐页 UI 检查 | 仅覆盖驾驶舱 | 需为每个页面补数据夹具，工作量大，本次未做，不宣称通过 |
| 报表导出 | 未覆盖 | 需校验下载文件内容与权限，后续补 |
| 前端异常处理（超时、断网、空数据、权限不足、AI 不可用、大数据分页） | 未覆盖 | 仅人工确认「接口失败时不会静默显示 0」（页面使用统一错误提示）；无自动化证据 |
| 移动/窄屏适配 | 未覆盖 | 桌面端产品，非本次专项范围 |

## 五、CI 集成情况

- `npm run test:e2e` 已在 `package.json` 注册，**未加入 GitHub Actions**：CI 需要额外安装 Chromium（约 126MB）并拉起两个服务，会显著拉长流水线。
- 本次 E2E 是在本机真实执行的，命令与输出如上；如需纳入 CI，建议新增独立 `e2e` job，缓存 `~/.cache/ms-playwright` 后运行 `npx playwright install --with-deps chromium`。
