# AI-ERP 页面故障修复与全系统功能整合验收报告

> 基线：最新 `main` `1168d2a`（2026-12-16）
> 本次工作分支：`fix/setup-center-blank`（PR #84）、`feat/navigation-centers`（PR #85）
> 结论：企业初始化向导主体空白已定位并修复；业务导航中 9 类重复入口已合并为业务中心，旧地址保留 redirect 兼容。
> 但**尚未达到任务书全部验收标准**：生产订单旧/新两套 API 服务仍未合并，AI 底层服务尚未统一，相关后端去重列入后续 PR；因此本专项不能标记为“全部完成”。

## 1. 企业初始化向导空白页

### 1.1 真实根因

`frontend/src/views/SetupCenter.vue` 在 `http` 拦截器已经返回 `response.data` 的情况下，又对返回值取了一次 `.data`：

```js
payload.value = (await setupApi.status()).data
```

`setupApi.status()` 返回的是初始化状态对象，不存在 `data` 字段，因此 `payload.value` 恒为 `undefined`。页面标题、`0%` 完成率、`0 / 22` 和“未启用”标签来自模板默认值；主体 `v-for="group in groups"` 遍历空数组，于是呈现为“顶部正常、主体空白”。

### 1.2 复现证据

- 浏览器请求 `/api/setup/status` 返回 HTTP 200，响应包含 `steps` 22 项。
- 修复前页面 DOM：`.el-card` 数量 0、`.step` 数量 0；控制台无错误、无 4xx/5xx。
- 修复后页面 DOM：8 个分组、22 个步骤；节点标题为“企业初始化向导”。
- 后端真实数据检查返回 22 步，`completion_percent` 来自真实步骤状态，而不是前端写死的 22。

### 1.3 页面修复内容

- 直接使用 `setupApi.status()` / `setupApi.markStep()` 返回的 payload。
- 对接口结构做校验：缺少 `steps` 数组时显示“初始化接口返回格式异常”，不再静默空白。
- 增加加载中骨架、接口失败提示与重试、网络中断提示、无任务空状态、保存中/保存成功/保存失败提示。
- 每个步骤展示：名称、说明、状态、必需标记、数据检查结果、完成条件、配置入口和操作按钮。
- 状态区分：已完成、未开始、待确认（人工步骤）、保存中、已跳过；异常由页面级错误状态承接。
- 后端禁止跳过期初库存、期初应收、期初应付和正式启用，避免通过“跳过”绕过启用门禁。
- 页面底部保留“检查全部配置”“完成初始化”；已完成的初始化显示“已正式启用”。

### 1.4 测试

| 测试 | 结果 |
|---|---|
| `python -m pytest -q tests/test_pr17_setup_center.py` | 6 passed |
| 初始化向导 Playwright：22 步渲染、保存后刷新恢复 | 通过 |
| 初始化向导 Playwright：API 500 错误提示与重试 | 通过 |
| 初始化向导 Playwright：网络中断与恢复 | 通过 |
| 初始化向导 Playwright：无 JS 异常、无关键 API 错误 | 通过 |

## 2. 全系统重复功能审计

### 2.1 前端导航口径

审计来源：`backend/app/nav.py`、`frontend/src/router/routes.js`、`frontend/src/utils/nav.js`、`frontend/src/layouts/MainLayout.vue`、全部 `frontend/src/views/*.vue`。

- 审计前：12 个一级分组、65 个页面入口。
- 审计后：12 个一级分组、35 个页面入口；9 个业务中心承接 39 个原页面入口。
- 左侧导航不再出现同一业务的多个并列入口。
- 旧路由全部保留为 `redirect`，不删除页面组件、不删除 API、不删除历史数据。
- 页面内部使用统一的小标签切换，不再制造多个一级菜单。

### 2.2 功能归属表

| 新中心 | 内部标签（原入口） | 权限处理 |
|---|---|---|
| 销售中心 `sales-center` | 销售报价、销售订单、销售出库、退货管理 | 标签分别按 `quote:view` / `sales:view` / `outbound:view` / `return:view` 过滤 |
| 采购中心 `purchase-center` | 采购申请、采购询价、采购订单、入库结算明细 | 标签分别按 `requisition:view` / `purchase:view` / `inbound:view` 过滤 |
| 客户与供应商中心 `partner-center` | 客户管理、供应商管理 | 客户、供应商标签分别过滤 |
| 库存中心 `inventory-center` | 库存总览、库存明细、库存预警、批次追溯 | 统一 `inventory:view` |
| 仓储中心 `warehouse-center` | 入库单、库存调拨、库存调整、库存盘点、仓库与库位 | 标签分别按入库/调拨/库存/盘点/仓库权限过滤 |
| BOM 中心 `bom-center` | BOM 清单、BOM 工作台 | 统一 `bom:view` |
| 生产中心 `production-center` | 生产订单、生产协同 | 统一 `production:view` |
| 财务中心 `finance-center` | 财务分析、应收与对账、应付与付款、对账总览、发票管理、发票三单匹配、总账与报表、税务报表、银行对账 | 各标签保留原查看权限 |
| AI 智能中心 `ai-hub` | AI 经营分析、AI 助手、AI 自动工作、AI 模型中心、风险预警、自动化规则、智能文档导入 | 各标签保留原 AI/自动化/文档权限 |

### 2.3 未合并、但保留独立流程的边界

以下内容属于不同业务规则，未合并为同一个业务操作：

- 库存调拨、库存调整、库存盘点、入库、销售出库保留为不同标签和不同操作。
- 采购退货、销售退货、采购入库、生产完工入库保留为不同业务。
- 应收、应付、收款、付款、发票、总账保持独立标签和独立权限。
- 质量检验、库存冻结、BOM 管理、生产工单保持独立业务。
- 审批、信用、用户/角色、数据范围仍在“系统设置”中独立维护。

### 2.4 后端/数据库/AI 审计结论

- **库存**：`inventory.py` 与 `pro_data.py` 的库存查询共享 `StockBalance` 等同一批模型；本次将展示入口合并，未发现需要保留的第二套库存余额表。
- **BOM**：`bom.py` 与 `pro_data.py` 的 BOM 主从查询共享 BOM 模型；本次合并展示入口，未删除 BOM API。
- **生产**：`/api/production-orders` 与 `/api/production-center/orders` 都操作 `ProductionOrder`，存在服务层重复；旧 API 仍承担工序扫码、生产费用等旧页面能力，因此未直接删除。本次仅合并入口并保留两套能力；**服务层统一列为后续 P0**。
- **财务**：`reconciliation` 是应收/应付汇总，`receivables`/`payables` 是收付款与对账单明细，业务粒度不同，保留为财务中心的独立标签。
- **AI**：`ai.py`、`autonomous.py`、`automations.py`、`ai_models.py`、`risk.py` 以及相关的 `customer_intel` / `supplier_intel` / `demand_forecast` 服务职责不同；本次合并入口并按标签权限过滤，**底层 AI 服务统一尚未完成**，列入后续 PR。
- **数据库**：本次没有删除表、字段、索引或历史数据；中心化改造只改导航、路由、权限展示和页面组件聚合，不涉及数据迁移。
- **权限**：后端 `NAV_GROUPS`、`PAGE_ACTIONS`、前端 `meta.perm/permAny`、页面标签 `perm/permsAny` 四处保持一致；直接访问旧 URL 仍经过路由守卫和后端接口权限。

## 3. 自动化测试与构建

| 检查 | 结果 |
|---|---|
| 后端 `test_access_control.py` | 7 passed |
| 后端 `test_pr17_setup_center.py` | 6 passed |
| 前端 `npm run build` | 通过 |
| Playwright 全量 E2E（导航分支） | 15 passed；与 PR #84 合并后为 18 passed |
| 导航整合 E2E：旧地址 redirect、内部标签、角色裁剪 | 2 passed |
| 初始化向导 E2E：22 步、API 500、网络中断 | 3 passed |

浏览器复测覆盖：管理员全部中心、仓库角色（仅保留其可见标签）、采购角色（供应商中心仅供应商）、销售角色（AI 中心仅授权标签）。

## 4. 未完成项与风险

1. **生产订单服务层未统一**：旧 `/api/production-orders` 与新 `/api/production-center/orders` 仍并存，旧页面保留工序扫码和生产费用能力，不能直接删除；需要单独 PR 将能力迁入权威服务并迁移调用方。
2. **AI 底层服务未统一**：AI 分析、助手、自动工作、模型、自动化各有独立服务；本次只完成入口与权限标签整合。
3. **未执行完整后端全量测试**：本地只执行了定向测试和 E2E；最终以后端 CI 全量结果为准，不以本地定向结果冒充全量。
4. **未做生产数据库备份/迁移压测**：本次无数据库结构/数据变更，但历史任务书要求的 10 万行压测仍未执行。
5. 按任务书要求：未自动合并 PR、未 force push、未删除分支、未更新安装包、未创建 Release。

## 5. PR 记录

| PR | 内容 | 状态 |
|---|---|---|
| #84 | 修复企业初始化向导主体空白 + 错误状态 + E2E | CI 全绿（含 Python 3.8 关键路径），未合并 |
| #85 | 全系统导航中心整合、旧 URL 兼容、按权限裁剪标签、审计报告 | 新建，未合并 |

后续 PR 建议：PR-A 统一生产订单服务（保留扫码/费用迁移），PR-B 统一 AI 服务入口与任务调度，PR-C 把剩余报表/决策/链路看板按业务中心补齐标签。

