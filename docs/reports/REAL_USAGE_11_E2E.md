# REAL_USAGE_11 自动化真实体验测试（E2E）

## 1. 测试资产

- 前端 E2E 规格：48 个 `frontend/e2e/*.spec.js`（真实后端 + 真实 Vite，不 mock 业务接口；测试账号经真实管理员 API 创建，测试数据走真实业务接口）。
- 本轮新增：`frontend/e2e/real-usage-11.spec.js`（6 个岗位级用例）。
- 后端测试：118 个 `backend/tests/test_*.py`。
- 未删除任何失败测试、未放宽权限断言、未通过延长等待掩盖问题（除本机 SQLite 锁竞争环境问题，见第 4 节）。

## 2. 新增岗位级用例（真实业务结果断言）

| 用例 | 验证内容 | 本地结果 |
|---|---|---|
| 业务中心默认展示主业务页签 | 管理员/销售进入销售中心默认「销售订单」（`data-active-tab=orders`）、采购中心默认「采购订单」、仓储中心默认「入库单」；销售工作台「新建销售订单」可达 | passed |
| 仓库岗位工作台 | `wh01` 工作台「采购到货入库」→ 仓储中心 `?tab=inbounds` 入库单列表与「登记入库」按钮可见，且不出现「入库结算明细」；「销售出库发货」→ 销售中心 `?tab=outbounds` 销售出库页签 | passed |
| 质检岗位工作台 | 临时创建真实质检账号 `ru11_quality`：工作台显示「待检任务」「不合格品处理」；待办数量与真实 `/api/quality/overview` 的 `pending_inspections`/`open_ncrs` 一致；点击「待检任务」→ `/quality?tab=inspections&inspection_result=pending`，检验单页签激活且结果筛选显示「待检」 | passed |
| 待办审批菜单权限 | 临时创建 `ru11_whm`（warehouse_manager，仅有 `stocktake:approve`）：菜单含 `approvals` 且可打开待办审批；`wh01` 菜单不含 `approvals` | passed |
| 财务收款登记 | `fin01` 访问 `/finance-center?tab=receivables&new=1` 自动打开登记收款弹窗；独立选择客户后标题变为「登记收款 · 客户名」；有未收余额客户自动带出金额 > 0 | passed |
| 多分辨率 | 1366×768 / 1440×900 / 1920×1080 / 2560×1440 下经营看板、销售/采购/仓储中心、质量管理无页面级横向溢出 | passed |

本地结果：**6 passed (25.7s)**。

## 3. 既有回归用例（本地执行记录）

| 规格 | 本地结果 | 说明 |
|---|---|---|
| `real-usage-11.spec.js` + `navigation-centers.spec.js` | 11 passed | 导航整合与角色裁剪标签保持通过 |
| `creation-center.spec.js` | 10 passed，1 例本机环境阻塞（多角色 `ccx_multi` 二次登录） | 阻塞根因为本机 SQLite 锁竞争（见第 4 节），非断言问题；该用例在 CI（#125）通过 |
| `uiux3-centers.spec.js` | 前 2 例通过；「权限收回归一」用例本机因同一 SQLite 锁竞争在 URL 归一时阻塞 | 断言已按 11.0 新默认页签更新（`tab=orders`、缓存顺序 `quotes,orders`），未放宽强度；CI 验证 |
| 后端一致性/并发/幂等/财务/质量 7 个文件 | 28 passed | 见数据一致性报告 |
| 后端创建中心/权限/权限矩阵 3 个文件 | 19 passed | 覆盖 `receivable_payment` 新能力与权限矩阵 |
| 后端全量 `pytest -q` | 本机因 SQLite 演示环境锁等待长时间未结束（已终止），以 CI 全量为准 | 合并 10.0 后本地执行；CI 在干净环境运行 SQLite 与 PostgreSQL 全量 pytest |
| CI Playwright（10.0 系列 PR） | 134 passed（#123 曾 1 例 `hybrid-excel-io` 超时，已重跑） | 真实后端 + 全新 SQLite |

## 4. 测试断言变更说明（均未降低强度）

| 文件 | 变更 | 原因 |
|---|---|---|
| `frontend/e2e/creation-center.spec.js` | 管理端/财务端可用动作包含 `receivable_payment`；财务动作集合由 3 个变为 4 个；新增「创建中心 → 收款登记 → 打开弹窗并可选择客户」断言 | 本轮补齐收款登记手动入口（真实能力新增） |
| `frontend/e2e/uiux3-centers.spec.js` | 权限收回后 URL/激活页签由 `quotes` 改为新默认 `orders`；缓存顺序由 `orders,quotes` 改为 LRU 语义 `quotes,orders` | 销售中心默认页签按 11.0 调整，断言强度不变 |
| `backend/tests/test_creation_center_registry.py` | `receivable_payment` 纳入全部真实动作集合，并断言 `manual_allowed=True`、`manualRoute=/receivables`、`query={new:1}` | 同上 |

## 5. 环境限制说明

- 本机（Windows + Python 3.13 + 长期运行的 SQLite WAL 演示库）在「写授权 + 并发 403 审计写入 + 页面并发请求」时偶发 30s 锁等待，导致个别用例本机超时；回退全部前端改动仍可复现，属 main 既有问题，已记录为 P1-7。
- 未执行 Windows 7 / Chromium 108 专项（按约束跳过）；保留 Windows 10/11 与通用前端、后端、API、E2E、安全、视觉测试。
- 未使用生产数据库；未生成安装包、未更新 Release。
