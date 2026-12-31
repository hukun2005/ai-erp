# AI-ERP P2 遗留问题专项审计报告（9.1）

## 一、审计基线

- 仓库：`hukun2005/ai-erp`
- 审计基线：`main` @ `76cf1d7ecb845b99f1a1afde16400ba893a7f188`（`Merge pull request #114 ...`）
- 工作分支：`fix/p2-legacy-issues-convergence`
- 开放 PR：`#83 feat(open-api): 可插拔限流、Webhook 异步队列与管理中心页面（PR-22）`，与本次五项 P2 问题无关；其 CI 检查（后端测试、前端构建、E2E、桌面端配置检查）均为 SUCCESS。
- 未发现其他开放 PR 或未合并提交已经处理本次五项问题。
- 本次审计基于最新代码与现有测试实际运行结果，未直接依据历史报告或截图修改代码。

## 二、五项 P2 问题审计结论

### 1. 销售订单旧版内联弹窗与新版工作区并存

- 涉及页面/组件：`frontend/src/views/SalesOrders.vue`、`frontend/src/views/warehouse/SalesOrderEntryWorkspace.vue`、`frontend/src/components/DocumentEntryWorkspace.vue`。
- 原实现：
  - `SalesOrders.vue` 同时保留 `workspaceVisible + SalesOrderEntryWorkspace` 与旧 `el-drawer` 新建/编辑弹窗。
  - `openCreate/openEdit/copyOrder` 分别走两套入口，旧弹窗内还保留 OCR、快捷商品/客户、明细校验、离开保护等逻辑。
  - 列表“更多 → 复制为新订单”调用旧 `copyOrder`，只打开内联弹窗。
- 是否真实缺陷：是。新建、编辑、复制存在两套入口，维护与交互不一致；复制入口仍停留在旧弹窗。
- 用户影响：用户从不同按钮进入不同表单，编辑/OCR/校验/离开保护行为不一致，存在重复录入与功能分叉风险。
- 权限与数据安全：旧弹窗调用同一 `salesApi`，未绕过后端权限与审批；但旧弹窗缺少新版工作区的本地草稿、识别警告、明细网格、状态操作与统一离开保护。
- 推荐修复：以 `SalesOrderEntryWorkspace` 为唯一新建/编辑/复制入口；为工作区增加 `copyFromId` 模板复制能力；删除旧弹窗及死代码，保留原状态流转、审批与权限。
- 修改范围：`SalesOrders.vue`、`SalesOrderEntryWorkspace.vue`。
- 回归范围：销售订单新建/编辑/复制/保存/提交/审批/取消/完成，列表筛选恢复，出库与退货跳转，旧路由 `?new=1` 兼容，`uiux3-tables` 与 `hybrid-sales`、`business-efficiency`。

### 2. 生产订单工作区与生产协同列表信息重叠

- 涉及页面/组件：`frontend/src/views/Production.vue`（生产订单工作区）、`frontend/src/views/ProductionCenter.vue`（生产协同）、`frontend/src/views/production-center/ProductionOrders.vue`（协同内生产工单列表）。
- 原实现：
  - 两个页面都展示生产单号、成品、数量、状态、工序/进度等字段。
  - 协同中心副标题仍描述“销售驱动 → 齐套 → 排程 → 领料/报工入库”，与生产订单工作区职责边界不清。
  - 两个页面之间没有直接跳转；从协同列表定位到生产订单工作区、从生产订单详情查看协同进度均需手动搜索。
- 是否真实缺陷：部分属于职责边界与入口体验问题。两个入口均具有专业价值，不应合并或删除任一页面。
- 用户影响：用户不确定应该在哪处理生产订单主档/状态流转，也不便从订单详情直接定位协同异常与工单执行信息。
- 权限与数据安全：两页分别调用 `productionApi` 与 `productionCenterApi`，均受 `production:view/manage` 等权限控制；本次不改接口语义。
- 推荐修复：
  - 明确生产订单工作区负责订单主档、创建、详情、状态、BOM/工单关联与业务操作；
  - 生产协同中心负责齐套/缺料、排程、异常、批次追溯、成本与跨流程协同；
  - 双方保留必要摘要，提供双向直达；协同工单列表按 `subtab=orders&keyword=` 定位。
- 修改范围：`Production.vue`、`ProductionCenter.vue`、`ProductionOrders.vue`。
- 回归范围：生产订单新建/下达/领料/报工/完工、生产协同 16 个标签、双向跳转与关键字定位，`hybrid-production`、`uiux3-centers`、`business-efficiency`。

### 3. 工作台跨中心重复待办卡片

- 涉及页面/组件/配置：`frontend/src/components/CenterWorkbench.vue`、`frontend/src/config/centerWorkbench.js`、`frontend/src/views/BusinessCenterTabs.vue`、`frontend/src/views/Dashboard.vue`。
- 原实现：
  - 采购中心“已下单待收货”与库存中心“待收货采购单”对应同一采购订单待收货任务，但缺少统一业务身份与关联来源。
  - 采购中心“待确认入库单”与仓储中心“待确认入库”对应同一入库草稿任务，同样缺少统一身份。
  - 工作台任务渲染只按配置 key 区分，未对相同业务身份做聚合。
- 是否真实缺陷：是。跨中心名称相近的同一任务缺少统一识别，后续新增入口时容易重复计数或重复展示。
- 用户影响：不同中心看到相近但名称不同的待办，无法确认是否为同一业务任务，也无法看到关联来源。
- 权限与数据安全：任务仍按 `canAccess` 权限裁剪；聚合在权限裁剪之后执行，不向无权用户暴露任务。
- 推荐修复：
  - 建立稳定待办身份：优先 `dedupeKey`，否则由 `objectType/objectId/taskType/status/action/node` 组成；
  - 同身份任务聚合，合并 `relatedSources/sourceKeys`，保留不同状态、动作、审批节点、订单的独立展示；
  - 界面展示“关联来源”，保留各自跳转与权限边界。
- 修改范围：新增 `frontend/src/utils/workbenchTasks.js`；修改 `CenterWorkbench.vue`、`centerWorkbench.js`；新增单测与 E2E。
- 回归范围：各中心工作台任务数量与跳转、权限裁剪、`uiux3-centers`、`phase2-workspace`、`uiux-tabs-auto-center`、`uiux-tabs-permission`。

### 4. 表格组件与 ProTable 选择性升级

- 涉及页面：全局业务列表；重点为 `Inquiries.vue`、`Quotations.vue`、`MasterDataCenter.vue`、`ProBom.vue`、`ProInventory.vue`、`ProPurchaseSettlement.vue`、`SalesOrders.vue`、`PurchaseOrders.vue` 等。
- 原实现：
  - ProTable 已用于主数据、BOM、库存、采购结算等复杂列表；询价、报价仍使用普通表格 + 自定义筛选/分页。
  - ProTable 支持搜索、高级筛选、筛选芯片、列设置、密度、分页、导出、排序等，但缺少从列表状态恢复时回填高级筛选初值的统一入口。
  - 其他大量列表为业务专用表格（明细网格、批次/库位、财务过账、审批生命周期等）。
- 是否真实缺陷：部分是体验不一致，不是所有列表都必须迁移 ProTable。
- 用户影响：询价/报价列表缺少统一的搜索、高级筛选、筛选芯片、列设置与分页体验；不同页面筛选参数和分页结构不一致。
- 权限与数据安全：ProTable 只负责展示与参数收集，查询仍走原后端接口与权限校验。
- 推荐修复：
  - 将高频、筛选/列配置需求明确的询价、报价列表迁移到 ProTable；
  - 为 ProTable 增加 `initialFilters` 回填能力，复用 `useListViewState` 恢复筛选与分页；
  - 其余专业列表保留 `el-table`，统一工具栏/空状态/加载状态/分页/权限口径，不做无收益的大规模替换。
- 修改范围：`ProTable.vue`、`Inquiries.vue`、`Quotations.vue`。
- 回归范围：`p2-convergence`、`phase2-workspace`、`pro-table-performance`、`uiux3-tables`、`uiux3-centers`。

### 5. 退货原单预选仅对可退订单列表内订单生效

- 涉及页面/服务/接口：
  - 前端：`frontend/src/views/warehouse/ReturnEntryWorkspace.vue`、`frontend/src/views/Returns.vue`、`SalesOrders.vue`、`Outbounds.vue`。
  - 后端：`backend/app/routers/returns.py`、`backend/app/services/returns.py`。
  - 接口：`GET /api/returns/sales/order/{order_id}/items`、`GET /api/returns/purchase/order/{order_id}/items`、`POST /api/returns/sales`、`POST /api/returns/purchase`、`POST /api/returns/{sales|purchase}/{id}/status`。
- 原实现：
  - 退货工作区 `onMounted` 仅在 `orders` 列表（最多前 200 条可退订单）中找到 `initialOrderId` 时才调用可退明细接口；否则不预选、不展示原因。
  - 创建退货服务未按商品聚合校验“本次退货数量 ≤ 剩余可退数量”，超额主要依赖前端；并发/重复提交存在超额风险。
  - 销售退货确认时按原订单数量减已退数量，未在 `SALES_SHIPPING_MODE=outbound` 下限制为已发货数量。
  - 可退明细接口未返回 `returnable/blocked_reason`，非法原单只能静默无数据。
- 是否真实缺陷：是。从销售订单详情、出库单、客户详情等入口传入合法原单 ID 时，若不在当前列表页内就无法预选；超额退货缺少服务端最终校验。
- 用户影响：合法原单无法预选；已完成/已关闭/无出库/已全部退货的订单没有明确原因；超额退货可能被后端接受。
- 权限与数据安全：涉及数据范围、原单归属、状态、商品一致性、剩余可退数量、并发与库存流水一致性；必须以服务端校验为最终依据。
- 推荐修复：
  - 前端按原单 ID 直接调用可退明细接口，不再依赖列表是否包含该订单；接口返回 `returnable/blocked_reason` 并展示明确原因；
  - 后端创建销售/采购退货时按商品聚合校验剩余可退数量；确认销售退货时在出库模式下受已发货数量上限约束；
  - 保留原权限校验（`ensure_owner`）、审批/状态规则、库存流水与单据关联，不新增数据库字段或迁移。
- 修改范围：`ReturnEntryWorkspace.vue`、`backend/app/routers/returns.py`、`backend/app/services/returns.py`；新增后端测试 `test_p2_returns_validation.py`。
- 回归范围：销售/采购退货草稿/确认、部分退货、多次退货、超额拦截、出库上限、权限隔离、库存流水与单据关联，`hybrid-return`、`document_link_completion`、`p2-convergence`。

## 三、文件级影响清单

### 后端
- 修改：`backend/app/routers/returns.py`、`backend/app/services/returns.py`
- 新增测试：`backend/tests/test_p2_returns_validation.py`

### 前端源码
- 修改：`frontend/src/views/SalesOrders.vue`、`frontend/src/views/warehouse/SalesOrderEntryWorkspace.vue`、`frontend/src/views/warehouse/ReturnEntryWorkspace.vue`
- 修改：`frontend/src/views/Production.vue`、`frontend/src/views/ProductionCenter.vue`、`frontend/src/views/production-center/ProductionOrders.vue`
- 修改：`frontend/src/components/CenterWorkbench.vue`、`frontend/src/config/centerWorkbench.js`
- 修改：`frontend/src/components/ProTable.vue`、`frontend/src/views/Inquiries.vue`、`frontend/src/views/Quotations.vue`
- 新增：`frontend/src/utils/workbenchTasks.js`
- 修改：`frontend/vite.config.js`（忽略 `test-results/playwright-report` 避免 E2E 产物触发开发服务器整页刷新）

### 前端测试
- 新增：`frontend/tests/unit/workbench-tasks.test.mjs`
- 新增：`frontend/e2e/p2-convergence.spec.js`
- 修改：`frontend/e2e/uiux3-tables.spec.js`（旧销售内联弹窗用例改为统一工作区复制用例）

## 四、兼容性与风险结论

- 无数据库结构变更，无需迁移与回滚脚本。
- 不修改销售订单/生产/退货状态流转、审批与权限语义；不绕过库存流水与财务过账。
- 保留历史路由与参数：销售 `?new=1`、生产中心 `tab/subtab/keyword`、退货 `kind/order_id` 均兼容。
- 旧销售内联弹窗能力由工作区覆盖：OCR、快捷新建客户/商品、明细网格校验、本地草稿、离开确认、保存失败保留输入、加载状态。
- 主要风险：工作区复制需避免把原单状态/审批记录带入新草稿（已通过 `applyCopyTemplate` 清空 `detail/currentId` 与本地草稿候选）；退货草稿占用剩余可退数量（按现有业务规则，测试已按该规则断言）。
