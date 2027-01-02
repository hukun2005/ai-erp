# AI-ERP 企业交付质量提升 10.0 · 审计报告

## 1. 审计基线

- 仓库：`hukun2005/ai-erp`，最新 `main`：`139bcc7`（PR #120 合并后）。
- 该提交的 GitHub Actions 运行 `53254317873`：5 个 Job 中仅「端到端验收（Playwright + 真实后端）」失败
  （125 passed / 2 failed / 2 skipped）；其余 4 个 Job 通过。
- 开放 PR：#83（`pro-erp-open-api-ops`，与本专项无关，未触碰）。
- 分支策略：按风险拆分 5 个代码/文档 PR（见 §4），均未自动合并、未更新 Release、未生成安装包。

## 2. 问题清单（审计发现 → 对应修复）

| 编号 | 级别 | 位置 | 问题 | 修复 PR |
|---|---|---|---|---|
| A-01 | P0 | `backend/app/main.py` | `/uploads` 整目录通过 `StaticFiles` 公开挂载，未登录可下载任意模板/生成单据/业务照片，无审计 | #122 |
| A-02 | P0 | `backend/app/services/access_control.py` | `ensure_templates` 在 `/auth/login`、`/auth/me`、`/auth/menus` 每次执行两条孤儿授权清理 DELETE，SQLite 下写锁风暴、PostgreSQL 写放大 | #121 |
| A-03 | P0 | `backend/app/audit.py` | 审计中间件在 async dispatch 中同步查库+写库（`BEGIN IMMEDIATE` 最长 30s），阻塞整个事件循环，导致全部请求悬挂 | #121 |
| A-04 | P1 | `backend/app/services/decision_center.py`、`analytics.py` | 经营驾驶舱重复计算 `core_metrics/health_score`，库存价值加载全部商品与余额 ORM 对象（108 条 SQL、420ms/次） | #123 |
| A-05 | P1 | `backend/app/routers/sales.py`、`purchase.py` | 订单列表序列化触发 N+1 懒加载（客户/明细/商品） | #123 |
| A-06 | P1 | `backend/app/routers/dashboard.py` | `func.date(order_date)` 使索引失效；低库存计数加载全部商品 ORM | #123 |
| A-07 | P1 | `backend/app/database.py`、迁移 | 缺少「状态+时间」「商品+仓库/时间」复合索引 | #123 |
| A-08 | P1 | `backend/app/services/money_guard.py` | 排除词用子串匹配，`discount_amount` 命中 `count`，销售订单/报价单折扣金额从未按分舍入 | #124 |
| A-09 | P1 | 全量金额列 | 金额列仍为 Float，未迁移 `NUMERIC(18,2)`（沿用 PR-15 应用层守卫方案） | 未完成，列入限制 |
| A-10 | P1 | 经营驾驶舱 | 高并发（≥20）P95 仍超 3s，CPU/GIL 计算瓶颈 | 未完成，列入限制 |
| A-11 | P1 | 七大岗位/质检 | 10.0 未重新完整执行浏览器级七大岗位与质检岗位模拟（沿用 PR #119 模拟资产与自动化回归） | 列入限制 |
| A-12 | P2 | 全局 UI/UX | 未做视觉重构；仅完成性能/错误反馈/会话体验相关收敛 | 部分完成 |

## 3. 验证方式

- 真实代码修改 + 自动化测试（新增 4 个测试文件共 30 条用例）。
- 本地与 GitHub Actions 真实运行（SQLite + PostgreSQL 集成 + Playwright Chromium）。
- 真实 PostgreSQL 16 基准库（合成数据：2019 商品 / 20068 销售单 / 100045 库存流水）并发压测前后对比。
- 真实浏览器探测文件访问 Cookie/鉴权/退出清理。

## 4. PR 清单与 CI 状态（截至本报告生成时）

| PR | 分支 | 内容 | 状态 |
|---|---|---|---|
| #121 | `fix/ci-e2e-10` | 认证热路径去写 + 审计移出事件循环（P0 CI/E2E） | **全部 5 个必需 Job 通过**（含 Playwright E2E 19m57s） |
| #122 | `feature/file-security-10` | 文件安全彻底加固（P0） | 已合入 #121 修复并重新触发 CI，等待结果 |
| #123 | `feature/pg-performance-10` | PostgreSQL 性能优化（P1） | 已修复 PG 测试兼容并合入 #121，等待 CI |
| #124 | `feature/decimal-precision-10` | 精度治理（P1） | 已合入 #121，等待 CI |
| 待创建 | `docs/quality-10-reports` | 本报告及其余 4 份报告 | 文档 PR |

## 5. 未完成与建议

见 `DELIVERY_QUALITY_10_FINAL_REPORT.md` §限制清单。建议按 #121 → #122 → #123 → #124 → 文档 PR 顺序合并，合并后再对 main 完整跑一次 CI 并补齐七大岗位/质检的浏览器级复测与金额列 NUMERIC 迁移立项。
