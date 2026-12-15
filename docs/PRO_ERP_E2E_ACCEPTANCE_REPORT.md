# PRO ERP 端到端验收报告（E2E）

- 验收方式：Playwright + 真实后端（uvicorn + 临时 SQLite + 演示数据），**不使用 mock**
- 配置：[playwright.config.js](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/frontend/playwright.config.js)（Chromium 108 兼容构建、串行执行、失败截图与 trace）
- CI 任务：`端到端验收（Playwright + 真实后端）`

---

## 1. 用例清单与覆盖

| 用例文件 | 覆盖场景 | 关键断言 |
|---|---|---|
| `core-modules.spec.js` | 登录、主导航、库存、销售订单、采购订单、待办审批 | 页面标题、关键列表可见、无控制台致命错误 |
| `business-data.spec.js` | 主数据（商品/客户/供应商）、报表与工作台数据 | 真实接口返回渲染，空状态与有数据状态 |
| `bom-stock.spec.js` | BOM 与生产领料/库存联动 | 领料后库存变化、BOM 明细可见 |
| `decision-center.spec.js` | 决策中心/提醒 | 决策卡片加载与跳转 |
| `role-nav.spec.js` | 角色菜单裁剪 | 不同角色只看到有权限的菜单 |
| `mobile-layout.spec.js`（本次新增） | 手机端 390×844：底部快捷导航、页内标签、无横向溢出、导航抽屉 | 6 个高频入口、`/inventory` 与 `/approvals` 切换、`scrollWidth - innerWidth <= 1` |

---

## 2. 本轮执行证据

| 执行 | 结果 |
|---|---|
| PR-10 CI `端到端验收` | **pass**（含 `mobile-layout.spec.js`） |
| PR-10 本地 `npx playwright test e2e/mobile-layout.spec.js` | **2 passed** |
| PR-10 本地 `npx playwright test e2e/core-modules.spec.js` | **2 passed** |
| PR-11 CI `端到端验收` | **pass**（AI 助手新增「生成生产草稿」按钮不影响既有流程） |
| PR-12 CI `端到端验收` | **pass**（一致性中心新增 3 个模块标签） |
| 前端构建 | `npm run build` 成功（Win7/Chromium 108 构建任务同步通过） |

> 每个 PR 合并前的 CI 都要求 6 个 E2E 用例全部通过；任一失败不允许合并（分支保护 + 本报告记录）。

---

## 3. 人工验收路径（可在任意环境复现）

1. **销售闭环**：新建销售订单 → 提交审批 → 审批通过 → 出库 → 收款 → 核销 → 应收减少。
2. **采购闭环**：采购申请 → 转采购订单 → 入库（IQC hold）→ 质检放行 → 应付 → 付款核销。
3. **生产闭环**：BOM → 生产订单 → 领料（幂等）→ 报工 → 完工入库 → 成本结算。
4. **权限**：销售账号访问采购/财务菜单应被隐藏；直接调接口返回 403。
5. **AI**：销售账号问「应付账款」应被拒绝并在 AI 审计留痕；管理员可用补货建议生成采购单/生产草稿。
6. **手机端**：390×844 下底部导航可切换待办/审批/库存/领料/采购/销售。

---

## 4. 未覆盖与限制（如实登记）

| 事项 | 说明 |
|---|---|
| 仅 Chromium | 未跑 Firefox/WebKit；Win7 兼容构建只验证 Chromium 108 产物可构建 |
| 仅 390×844 一档手机 | 未覆盖平板横屏与小屏安卓（如 360×640） |
| 演示数据依赖 | E2E 使用 seed 数据；空库首启会先写演示数据，不代表生产数据 |
| 串行执行 | `workers:1` 避免共享 SQLite 冲突，整体耗时较长 |
| AI 对话链路 | 未接真实模型做对话级 E2E，仅验证工具层与按钮 |
| 打印实物 | 只验证生成 PDF/任务接口，不验证打印机硬件套打 |

> 结论：核心业务闭环、权限裁剪与手机端高频场景已有 E2E 证据；多浏览器、多机型与真实模型对话未覆盖，按上表登记。
