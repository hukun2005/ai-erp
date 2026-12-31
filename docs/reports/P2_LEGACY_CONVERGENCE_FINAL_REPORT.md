# AI-ERP P2 遗留问题专项收敛最终报告（9.1）

## 1. 最新 main 分支 SHA

- `76cf1d7ecb845b99f1a1afde16400ba893a7f188`
- 提交：`Merge pull request #114 from hukun2005/feature/business-operation-efficiency-9.0`

## 2. 审计的开放 PR 和 CI 状态

- 开放 PR：`#83 feat(open-api): 可插拔限流、Webhook 异步队列与管理中心页面（PR-22）`
  - 与本次五项 P2 问题无关，未发现其他已处理本次问题的开放 PR。
  - 其 CI 检查：后端测试、后端测试（Python 3.8 / Win7 兼容关键路径）、前端构建（Win7 / Chromium 108）、桌面端配置检查、前端构建、端到端验收均为 `SUCCESS`。
- 本次专项分支：`fix/p2-legacy-issues-convergence`，基于上述 main 创建。
- 本次 PR 创建后的 CI 状态见第 13 节（不自动合并）。

## 3. 五项 P2 问题的原始实现情况

1. **销售订单重复入口**：`SalesOrders.vue` 同时保留旧 `el-drawer` 新建/编辑弹窗与 `SalesOrderEntryWorkspace` 工作区，`copyOrder` 仍走旧弹窗；旧弹窗内复制了一套 OCR、快捷客户/商品、明细校验与离开保护逻辑。
2. **生产订单与生产协同信息重叠**：`Production.vue`（生产订单工作区）与 `ProductionOrders.vue`（生产协同内工单列表）均展示生产单号、成品、数量、状态、进度等；协同中心副标题仍描述订单驱动全流程，两页无直接跳转与关键字定位。
3. **工作台重复待办**：采购中心“已下单待收货”与库存中心“待收货采购单”、采购中心“待确认入库单”与仓储中心“待确认入库”是同一业务任务的不同中心入口，但无统一业务身份与关联来源；`CenterWorkbench` 仅按配置 key 渲染。
4. **ProTable 未全面统一**：ProTable 仅覆盖主数据、BOM、库存、采购结算等页面；询价、报价仍使用普通表格与自定义筛选/分页；ProTable 无高级筛选初值回填能力。其他多数列表为业务专用表格。
5. **退货原单预选范围受限**：`ReturnEntryWorkspace.vue` 仅当 `initialOrderId` 存在于已加载的可退订单列表（最多前 200 条）时才预选并加载可退明细；后端创建退货未按商品聚合校验剩余可退数量，销售退货确认未受已发货数量上限约束，可退明细接口未返回不可退原因。

## 4. 每项问题的最终处理结果

| P2 遗留问题 | 最终状态 | 代码依据 / 测试结果 / 保留理由 |
|---|---|---|
| 销售订单重复入口 | 已修复 | `SalesOrders.vue` 删除旧内联新建/编辑抽屉及 OCR/快捷商品/客户/旧校验死代码；新建、编辑、复制统一进入 `SalesOrderEntryWorkspace`；`copyFromId` 模板复制并清空原单状态/本地草稿；`uiux3-tables` 销售复制用例、`hybrid-sales`、`business-efficiency` 通过。 |
| 生产订单与生产协同信息重叠 | 已修复（职责统一，合理保留双入口） | 生产协同副标题明确协同职责并提供“生产订单工作区”入口；生产订单详情新增“查看生产协同”并携带工单号定位 `subtab=orders&keyword=`；`ProductionOrders.vue` 支持路由关键字同步并回跳工作区；`p2-convergence` 双向直达、`hybrid-production`、`uiux3-centers` 通过。两个页面业务对象不同，保留专业能力，不合并页面。 |
| 工作台重复待办 | 已修复 | 新增 `utils/workbenchTasks.js`：`workbenchTaskIdentity` 优先 `dedupeKey`，否则由 `objectType:objectId:taskType:status:action:node` 组成稳定身份；`dedupeWorkbenchTasks` 聚合相同身份并合并 `relatedSources/sourceKeys`；`centerWorkbench.js` 为两组跨中心任务补充身份与来源；`CenterWorkbench.vue` 在权限裁剪后聚合、显示“关联来源”；单测 3 条 + `p2-convergence` 工作台用例通过，不同状态/动作/审批节点/订单不合并。 |
| ProTable 选择性升级 | 部分完成（合理保留 el-table） | `ProTable.vue` 增加 `initialFilters` 回填高级筛选；`Inquiries.vue`、`Quotations.vue` 迁移 ProTable，支持搜索、高级筛选、筛选芯片、列设置、密度、分页、列表状态恢复；`p2-convergence` 验证搜索/筛选芯片/分页，`phase2-workspace`、`pro-table-performance`、`uiux3-tables` 通过。未强制迁移专业表格，保留清单见第 8 节。 |
| 退货原单预选范围 | 已修复 | `ReturnEntryWorkspace.vue` 新增 `loadPresetOrder`：原单不在列表时直接调用可退明细接口；`applyAvailable` 根据 `returnable/blocked_reason` 展示明确原因或加载可退明细；后端创建销售/采购退货按商品聚合校验剩余可退数量，销售退货确认在 `outbound` 模式下受已发货数量上限约束；可退明细接口返回 `returnable/blocked_reason`；`test_p2_returns_validation.py` 8 项（含采购）与 `p2-convergence`、`hybrid-return` 通过。 |

## 5. 修改文件清单

### 后端
- `backend/app/routers/returns.py`
- `backend/app/services/returns.py`
- 新增：`backend/tests/test_p2_returns_validation.py`

### 前端
- `frontend/src/views/SalesOrders.vue`
- `frontend/src/views/warehouse/SalesOrderEntryWorkspace.vue`
- `frontend/src/views/warehouse/ReturnEntryWorkspace.vue`
- `frontend/src/views/Production.vue`
- `frontend/src/views/ProductionCenter.vue`
- `frontend/src/views/production-center/ProductionOrders.vue`
- `frontend/src/components/CenterWorkbench.vue`
- `frontend/src/config/centerWorkbench.js`
- `frontend/src/components/ProTable.vue`
- `frontend/src/views/Inquiries.vue`
- `frontend/src/views/Quotations.vue`
- `frontend/vite.config.js`
- 新增：`frontend/src/utils/workbenchTasks.js`
- 新增：`frontend/tests/unit/workbench-tasks.test.mjs`
- 新增：`frontend/e2e/p2-convergence.spec.js`
- `frontend/e2e/uiux3-tables.spec.js`
- 文档：`docs/reports/P2_LEGACY_ISSUES_AUDIT_9.1.md`、`docs/reports/P2_LEGACY_CONVERGENCE_FINAL_REPORT.md`

## 6. 新增和删除的组件清单

- 新增组件：无。
- 新增工具模块：`frontend/src/utils/workbenchTasks.js`（待办稳定身份与聚合）。
- 删除组件/弹窗：无独立组件文件删除；`SalesOrders.vue` 移除旧内联新建/编辑抽屉模板及其 `QuickProductDialog`、`QuickPartnerDialog`、`DocRecognize` 引用与旧表单状态/校验/离开保护代码。相关能力由 `SalesOrderEntryWorkspace.vue` 统一承载（OCR 识别、快捷新建客户/商品、明细网格校验、本地草稿、离开确认、保存失败保留输入、loading）。
- 修改 `frontend/vite.config.js`：开发服务器 watch 忽略 `test-results/**`、`playwright-report/**`，避免 Playwright 测试产物触发整页刷新导致 E2E 偶发失败。

## 7. ProTable 实际迁移页面清单

本次新增迁移：
- `frontend/src/views/Inquiries.vue`：采购询价列表，支持关键词搜索、状态高级筛选、筛选芯片、分页、列设置/密度、`useListViewState` 恢复。
- `frontend/src/views/Quotations.vue`：销售报价列表，支持关键词搜索、状态高级筛选、筛选芯片、分页、列设置/密度、`useListViewState` 恢复。

已在使用 ProTable（保持并复用）：
- `frontend/src/views/MasterDataCenter.vue`
- `frontend/src/views/ProBom.vue`
- `frontend/src/views/ProInventory.vue`
- `frontend/src/views/ProPurchaseSettlement.vue`

## 8. 保留 el-table 的页面及理由

| 页面 / 区域 | 保留理由 |
|---|---|
| `SalesOrders.vue`、`PurchaseOrders.vue` | 订单列表包含审批生命周期、批量操作、打印/导出、详情抽屉、出库/退货/入库关联等专业操作，已有统一工具栏与筛选；本次重点收敛销售入口，不强行替换复杂表格。 |
| `Inventory.vue`、`Inbound.vue`、`Outbounds.vue`、`Returns.vue`、`StockAdjustments.vue`、`Stocktakes.vue`、`Transfers.vue` | 库存/批次/库位/盘点/调拨/退货专业表格，列与行操作强依赖业务状态与库存流水，迁移收益低且风险高。 |
| `Production.vue`、`ProductionCenter.vue`、`production-center/ProductionOrders.vue` 及协同子标签 | 生产订单/BOM/工序/领料/报工/异常/追溯等专业操作复杂，保留现有表格与工作区。 |
| `Finance.vue`、`Invoices.vue`、`Payables.vue`、`Receivables.vue`、`Reconciliation.vue`、`ThreeWayMatch.vue`、`TaxReport.vue`、`BankReconciliation.vue` | 财务多标签、过账/核销/账龄/匹配流程，字段与权限敏感，不改变现有 API 与数据结构。 |
| `Customers.vue`、`Suppliers.vue`、`Products.vue`、`Warehouses.vue` | 主数据列表以简单展示与轻量编辑为主，已有统一工具栏/分页，无需增加 ProTable 复杂度。 |
| `DocumentImport.vue`、`DocumentTrace.vue`、`document-center/*` | 智能单据识别/导入/模板/打印面板为专用编辑与预览表格，不适用通用列表 ProTable。 |
| `QualityCenter.vue`、`EquipmentMaintenance.vue`、`BatchTrace.vue`、`KnowledgeCenter.vue`、`AccessControl.vue`、`ApprovalSettings.vue`、`AuditLogs.vue`、`Users.vue` 等 | 配置型/多标签/明细型表格，低频或专业操作，保留现有组件并复用统一工具栏、状态标签、空/加载/错误态。 |

结论：不强制覆盖率，ProTable 用于真正需要搜索、高级筛选、列配置、密度、排序、分页的高频复杂列表；简单/专业表格继续使用 `el-table`，共享筛选、分页、加载、空状态与权限口径。

## 9. 退货关联逻辑修改说明

- 前端 `ReturnEntryWorkspace.vue`：
  - 新增 `loadPresetOrder(orderId)`：原单不在可退订单列表时，直接调用 `returnsApi.salesAvailable/purchaseAvailable(orderId)`，由后端校验权限、状态、商品与剩余可退数量。
  - 新增 `applyAvailable(data)`：过滤 `remaining_qty > 0` 的行；将原单摘要补入 `orders` 供下拉显示；当 `returnable === false` 或无剩余可退时设置 `headerError = blocked_reason`，明确展示原因而不是静默失败。
  - `onMounted` 若预选原单在列表中走 `onOrderChange`，否则走 `loadPresetOrder`；`onOrderChange` 同样复用 `applyAvailable`。
- 后端 `returns.py` 路由：
  - 销售可退明细接口返回 `returnable` 与 `blocked_reason`：非 `confirmed/completed` → “只有已确认/已完成的销售订单可以退货”；无剩余 → “该销售订单没有可退数量（尚未出库或已全部退货）”。
  - 采购可退明细接口返回 `returnable` 与 `blocked_reason`：非 `received` → “只有已入库的采购订单可以退货”；无剩余 → “该采购订单没有可退数量（已全部退货）”。
- 后端 `services/returns.py`：
  - `build_sales_return` / `build_purchase_return` 在创建前按 `product_id` 聚合请求数量，校验商品属于原单、数量 > 0、`本次数量 <= 剩余可退数量`，超额返回 400 并带商品名、可退数量、本次数量。
  - `confirm_sales_return` 在 `SALES_SHIPPING_MODE=outbound` 时调用 `outbound_service.shipped_by_product`，可退上限取 `min(订单数量, 已发货数量) - 已确认退货数量`，防止未出库或超额确认。
  - 保留原 `ensure_owner` 权限校验、状态规则、库存流水与单据关联；草稿/待处理退货按现有规则占用剩余可退数量（测试已按实际规则断言）。
- 无数据库结构变更、无迁移脚本；接口向后兼容，新增字段为追加字段。

## 10. 待办去重规则及边界说明

- 身份优先级：
  1. 显式 `dedupeKey`（跨中心同一业务任务使用同一 key）；
  2. 否则 `objectType:objectId:taskType:status:action:node`（缺省字段为空字符串，`taskType` 缺省回退 `key`）。
- 聚合规则：同一稳定身份合并为一条，合并 `relatedSources`、`sourceKeys`，计数取较大值兜底；UI 展示“关联来源：采购中心 / 库存中心”。
- 不合并边界：
  - 同一客户的不同销售订单：`objectId` 不同；
  - 同一采购订单的不同审批节点：`node` / `action` 不同；
  - 同一生产订单的不同工单：`objectId` / `taskType` 不同；
  - 同一业务对象的不同待办动作：`action` 不同；
  - 不同人员分别承担的独立审批任务：权限裁剪与任务来源不同，不跨用户合并；
  - 不同状态（如 `ordered` vs `received`）不合并。
- 权限边界：先按 `canAccess` 权限裁剪，再聚合；无权用户看不到任务与关联来源。
- 统计与跳转：`taskCount` 基于聚合后的任务数；每条任务保留自身 `to/query` 跳转，点击进入对应业务页面。

## 11. 前后端测试结果

### 后端
- `python -m pytest tests/test_p2_returns_validation.py tests/test_document_link_completion.py -q`：**8 passed**（59.41s，含 Pydantic 既有警告 1 条）。
- 新增 `backend/tests/test_p2_returns_validation.py` 覆盖：
  - 销售退货：草稿订单不可退原因、出库后 `returnable=true` 剩余 3、超额 4 返回 400、拆两行各 2 仍 400、退 2 确认后剩余 1、再退 2 返回 400、退 1 后无剩余原因；
  - 采购退货：审批入库后剩余 5、退 6 返回 400、退 3 确认后剩余 2、再退 3 返回 400。
- 后端全量 `python -m pytest -q`：PR CI「后端测试」全量通过（9m51s，含依赖一致性、依赖漏洞、迁移与灾备/一致性质量门禁、API 权限与 AI 安全门禁、全量测试）。

### 前端质量门禁
- `npm run lint`：通过（ESLint 9）。
- `npm run typecheck`：通过（vue-tsc）。
- `npm run test:unit`：**21 passed**（新增 3 条待办身份/聚合单测）。
- `npm run build`：通过（Vite 5，2521 modules）。

### E2E（Playwright + 真实后端）
- 新增 `e2e/p2-convergence.spec.js`：**4 passed**（退货原单预选/非法原因/超额拦截、生产双向直达、工作台待办身份与来源、ProTable 搜索/筛选芯片/分页）。
- `e2e/uiux3-tables.spec.js`：**7/7 通过**（首轮 6 通过；旧销售弹窗用例重写后定向通过：复制进入统一工作区、字段/明细带入、必填提示、保存失败保留输入、loading、离开未保存保护）。
- 相关回归：`business-efficiency`、`hybrid-sales`、`hybrid-production`、`hybrid-return`、`core-modules`、`pro-table-performance` 合计 **11 passed, 1 skipped**。
- 中心/工作台/权限回归：`uiux3-centers`、`navigation-centers`、`phase2-workspace`、`uiux-tabs-auto-center`、`uiux-tabs-permission` 合计 **26 passed**。
- 既有偶发说明：历史已知 `uiux3-centers` LRU 顺序、`document-global`/`document-dedup` 随机时间戳末两位碰撞可能偶发；本次相关用例均通过，不伪造结果。

## 12. E2E 测试结果

覆盖重点：
1. 创建销售订单并进入工作区（`hybrid-sales`、`uiux3-tables`）。
2. 从生产订单进入生产协同（`p2-convergence`、`hybrid-production`、`uiux3-centers`）。
3. 同一业务任务跨中心待办（`p2-convergence`）。
4. 工作台相同待办身份与来源、不同任务独立（`p2-convergence` + 单测）。
5. 主要业务列表搜索、筛选、分页（`p2-convergence`、`phase2-workspace`、`pro-table-performance`）。
6. 从销售订单详情/出库单进入退货并预选原单（`p2-convergence`、`hybrid-return`、`business-efficiency`）。
7. 合法部分退货与超额拦截（`p2-convergence`、`hybrid-return`、后端单测）。
8. 权限与中心入口回归（`uiux-tabs-auto-center`、`uiux-tabs-permission`、`navigation-centers`、`core-modules`）。

## 13. 构建和 CI 结果

- 本地：前端 lint/typecheck/unit/build 全通过；后端定向测试通过；上述 E2E 全通过。
- PR CI（PR #115，run 52977533847，commit `0e3e3b0`）：四项全部通过
  - 后端测试：pass（9m51s）
  - 前端构建（含 ESLint、vue-tsc、单测、生产构建）：pass（55s）
  - 端到端验收（Playwright + 真实后端）：pass（19m16s）
  - 桌面端配置检查：pass（12s）
- **不自动合并 PR**，未更新 Release、未生成安装包。
- 本次不执行 Windows 7 专项测试，不执行 Chromium 108 专项兼容测试，不新增 Win7 兼容代码，不降级依赖。

## 14. 数据库变更及回滚说明

- 本次无数据库结构变更、无 Alembic 迁移、无数据回填。
- 若需回滚：
  - 前端回滚对应提交即可恢复旧入口/页面；
  - 后端回滚 `returns.py` 路由与服务改动即可恢复原退货校验逻辑；
  - 新增字段均为响应追加字段，不影响历史客户端；无数据迁移需要回滚。
- 业务数据兼容：不改历史销售/采购/生产/退货单据结构与状态；不删除业务数据。

## 15. PR 链接

- 分支：`fix/p2-legacy-issues-convergence`
- 标题：`AI-ERP: Resolve P2 Legacy UI and Workflow Issues`
- PR 链接：https://github.com/hukun2005/ai-erp/pull/115 （不自动合并）

## 16. 尚未解决的问题和下一阶段建议

- ProTable 未全面覆盖所有列表是刻意选择：`SalesOrders`/`PurchaseOrders`、库存/生产/财务/单据中心等专业表格保留 `el-table`，避免大规模替换风险；后续可按“高频且筛选需求明确”的页面逐页评估迁移，不在本次强推。
- 退货草稿/待处理是否占用剩余可退数量沿用现有业务规则；若后续希望草稿不占用，需要调整 `sales_returnable_items/purchase_returnable_items` 统计口径并补充并发/库存流水测试，属于业务规则变更，建议单独立项。
- 工作台跨中心待办目前通过统一身份、关联来源与权限裁剪实现“可识别、可追溯”；如需在单一全局视图合并展示所有中心待办，需新增全局聚合接口/视图，超出本次“不新增员工任务工作台/不重复开发”的范围。
- 既有历史 E2E 偶发（`document-global`/`document-dedup` 时间戳碰撞、`uiux3-centers` LRU 顺序）建议后续单独治理测试数据隔离，不弱化业务断言。
