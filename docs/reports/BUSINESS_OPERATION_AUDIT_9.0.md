# AI-ERP 企业级业务操作效率专项 9.0 — 全仓业务操作审计

- 审计基线：`main` `fe689bb0218e3152e981f5e59b0fcf657acf7c69`
- 开发分支：`feature/business-operation-efficiency-9.0`
- 审计范围：全局导航、业务中心、销售/采购/库存/生产/财务单据、通用列表与录入组件、权限与操作反馈
- 审计原则：先确认已有能力，再决定修改位置；不新增业务中心、不新增员工任务工作台、不新增重复入口、不新增数据库表/API、不删除专业业务操作与业务字段。

## 1. 审计结论摘要

现有 AI-ERP 在 7.0 / 8.0 已具备较完整的业务能力：业务中心聚合页、工作台真实待办、单据工作区、`ProTable` 查询方案、`useLatestRequest` 竞态保护、全局 API 错误拦截、工作台分区重试等均已存在。本轮**不重复开发**这些能力，重点解决“已有能力之间没有串起来、离开页面状态丢失、反馈不明确、关联业务需要手工找单”的效率断点。

共确认 **8 项需要本轮修复的问题（P0 3 项、P1 5 项）** 和 **5 项记录留待后续治理的问题（P2）**。本轮修复全部集中在前端交互与路由层，不改动后端正式业务服务、审批规则、库存事务与财务过账逻辑。

## 2. 页面与业务流程清单

| 业务域 | 入口 / 页面 | 核心流程（创建→提交→审核→执行→关联） | 主要接口与权限 | 审计结论 |
| --- | --- | --- | --- | --- |
| 销售 | `SalesOrders.vue`、`SalesCenter.vue`、`Outbounds.vue`、`Returns.vue`、`Quotations.vue` | 报价→订单草稿→提交审批→财务/销售审批→确认→生成出库单→确认出库→退货 | `/sales-orders`、`/outbounds`、`/returns/sales`；`sales:manage/approve`、`outbound:manage`、`return:manage` | 订单与出库、退货之间缺少直达入口；批量部分失败不可定位 |
| 采购 | `PurchaseOrders.vue`、`PurchaseCenter.vue`、`Requisitions.vue`、`Inquiries.vue`、`Inbound.vue` | 申请→询价→采购订单→提交审批→审批通过→入库→到货进度→退货 | `/purchase-orders`、`/requisitions`、`/inquiries`、`/inbounds`；`purchase:manage/approve/receive` | 到货进度弹窗只能看到入库单号，不能直接进入入库单 |
| 库存仓储 | `Inbound.vue`、`Outbounds.vue`、`Transfers.vue`、`Stocktakes.vue`、`StockAdjustments.vue`、`InventoryCenter.vue` | 入库/出库/调拨/盘点/调整→正式过账→库存流水 | `/inbounds`、`/outbounds`、`/transfers`、`/stocktakes`、`/stock-adjustments`；`inbound/outbound/transfer/stocktake/inventory` 权限 | 列表筛选返回后丢失；入库/退货操作无防重复点击状态 |
| 生产 | `ProductionHub.vue`→`Production.vue`（工作区）、`ProductionCenter.vue`→`ProductionOrders.vue`（协同列表）、`BatchTrace.vue` | BOM→MRP→生产订单→下达→领料→报工→完工入库→批次追溯 | `/production-orders`、`/production-center`；`production:manage/issue` | 协同工单材料账本缺少待领数量；完工后无法一键带批次进入追溯 |
| 财务 | `FinanceCenter.vue`、`Receivables.vue`、`Payables.vue`、`Invoices.vue`、`Ledger.vue`、`BankReconciliation.vue` | 应收→收款→对账→发票→总账；应付→付款→采购结算→发票→总账 | `/receivables`、`/payables`、`/invoices`、`/ledger`、`/bank-reconciliation`；`finance:manage`、`payable:approve` | 现有金额复用、审批确认与提交状态已有保护；本轮不改财务规则，仅修复退货路由可达性 |
| 通用列表 | `ProTable.vue`、`TableToolbar.vue`、各列表页 | 搜索→高级筛选→分页→详情→返回 | 各业务列表接口 | 多数页面筛选/分页未持久化；`ProTable` 筛选条件折叠在高级面板内不够直观 |
| 通用录入 | `DocumentEntryWorkspace.vue`、`BusinessCreationCenter.vue`、`ReturnEntryWorkspace.vue` | 新建/编辑/草稿/正式提交 | 既有工作区与业务 API | 已有草稿与提交区分、校验定位、离开确认；本轮复用退货工作区增加原订单预选 |
| 工作台/首页 | `Dashboard.vue`、`CenterWorkbench.vue` | 经营指标、异常、待办、快捷入口 | 各业务真实统计/待办接口 | 已具备分区错误与单独重试、权限裁剪；不新增任务工作台，不重复造待办 |

## 3. 操作步骤统计（审计基线 vs 优化后）

统计口径：同一账号（admin 创建、fin01 审批以符合“申请人不能审批自己提交单据”的真实规则）、同一套种子数据与真实后端；点击次数包含打开详情、确认弹窗、切换标签和点击查询，不包含等待网络时间。

| 业务流程 | 基线点击/跳转/重复输入 | 优化后点击/跳转/重复输入 | 说明 |
| --- | --- | --- | --- |
| 销售订单生成出库单并进入出库列表 | 约 8 次点击、3 次页面/标签切换、需手工复制出库单号并重新搜索（1 个重复输入） | 约 4 次点击、1 次跳转、0 重复输入 | 详情内生成后直接“前往销售出库处理”，自动带 `keyword=出库单号` |
| 销售订单进入退货并定位原订单 | 约 6 次点击、2 次切换、需重新在下拉框查找原订单（1 个重复选择） | 约 2 次点击、1 次跳转、0 重复选择 | 订单详情“发起退货”携带 `kind=sales&order_id=`，退货工作区自动预选 |
| 采购订单查看到货进度并进入入库单 | 约 7 次点击、3 次切换、需手工复制入库单号并重新搜索（1 个重复输入） | 约 3 次点击、1 次跳转、0 重复输入 | 到货进度弹窗关联入库单行直接“查看入库单” |
| 采购订单进入采购退货 | 约 6 次点击、2 次切换、需重新选择原采购单（1 个重复选择） | 约 2 次点击、1 次跳转、0 重复选择 | 已入库采购单详情“发起退货”预选原单 |
| 生产协同工单查看待领并进入批次追溯 | 约 8 次点击、3 次切换、需人工计算待领数量并重新输入批次/工单号（1 个重复输入 + 人工判断） | 约 2 次点击、1 次跳转、0 重复输入 | 材料账本直接显示“待领数量”；“查看批次追溯”自动带批次/工单号并定位 `subtab=trace` |
| 列表筛选后进入详情/切换模块再返回 | 筛选词、状态、日期、金额、分页全部丢失，需重新输入 1–4 个条件并重新翻页 | 自动恢复筛选与分页，0 重复输入 | 覆盖销售/采购/出库/入库/退货/生产协同/申请/询价/调拨/盘点/调整 12 个列表 |
| 销售订单批量提交部分失败 | 仅提示“已提交 x/y 张”，需逐条查失败记录 | 明确成功/失败数量、弹窗列出失败单号与原因、失败行保持选中 | 不减少必要确认，只提升失败定位与恢复效率 |

> 未强行减少的步骤：审批确认、库存/财务过账确认、批量操作确认弹窗、退货资格校验、生产领料/完工确认均保留，属于业务规则与风险控制必需步骤。

## 4. 不必要跳转清单

| 编号 | 现状 | 代码证据 | 影响 | 处理 |
| --- | --- | --- | --- | --- |
| J1 | 销售订单生成出库单后只弹 toast，用户需自己关闭详情、切换到出库标签并搜索单号 | `SalesOrders.vue::createOutbound`（原仅 `ElMessage.success`）；详情出库明细表无关联入口 | 每单多 2–3 次切换与 1 次复制粘贴 | 新增详情提示条“前往销售出库处理”与出库明细行“查看出库单” |
| J2 | 采购到货进度弹窗展示关联入库单号，但无跳转按钮 | `PurchaseOrders.vue` 到货进度弹窗“关联入库单”表 | 多 2–3 次切换与重新搜索 | 新增“查看入库单”直达仓库中心入库标签并带单号 |
| J3 | 订单详情无法直接发起关联退货 | `SalesOrders.vue`、`PurchaseOrders.vue` 详情底部只有关闭/打印 | 需重新进入退货页并查找原单 | 新增“发起退货”，携带原单 ID 预选 |
| J4 | 生产协同工单完工后需手动切换生产协同追溯标签并输入批次 | `ProductionOrders.vue` 原仅有“全流程追溯”内部弹窗；`BatchTrace.vue` 不读取路由关键字 | 完工后追溯路径长 | 新增“查看批次追溯”，`ProductionCenter.vue` 支持 `subtab` 定位，`BatchTrace.vue` 接收路由 `keyword` |
| J5 | 业务中心共用路由下，一个标签的 `?keyword=` 会改写隐藏标签的查询条件 | `utils/routeQuery.js::useRouteKeyword` 只监听 `route.query.keyword`；`Outbounds.vue`/`Inbound.vue` 监听无标签判断 | 从出库返回订单时，订单搜索框被出库单号覆盖 | 按本页所属 `tab` 增加守卫，忽略其它标签的路由关键字变化 |

## 5. 重复录入清单

| 编号 | 重复输入内容 | 代码证据 | 处理 |
| --- | --- | --- | --- |
| D1 | 列表返回/刷新后重新输入关键词、状态、日期、金额并重新翻页 | 各列表页仅初始化 `query`，无持久化；`ProTable.vue` 只有手工“查询方案”，不自动恢复当前条件 | 新增 `useListViewState`，按账号+权限版本+路由+列表 key 保存会话状态，接入 12 个列表页 |
| D2 | 销售/采购退货需重新选择原订单 | `ReturnEntryWorkspace.vue` 仅有 `kind` prop，无原单参数 | 增加 `initialOrderId`，匹配可退订单后自动选中并加载明细 |
| D3 | 生成出库单后重新搜索出库单号 | `SalesOrders.vue` 仅 toast | 提示条/明细行直达并自动带单号 |
| D4 | 查看到货入库单后重新搜索入库单号 | `PurchaseOrders.vue` 到货弹窗无跳转 | 关联入库单行直达并自动带单号 |
| D5 | 生产协同工单人工计算“待领数量”并手工输入追溯批次 | `ProductionOrders.vue` 材料账本仅展示需求/已领/超领 | 新增待领数量列（需求 − 正常领料 − 超领发料，非负）；追溯自动带批次/工单号 |

## 6. 重复功能入口清单（审计确认，未新增重复入口）

| 编号 | 入口/能力 | 审计结论 | 处理 |
| --- | --- | --- | --- |
| R1 | 全局搜索 `CommandPalette` / 业务中心 `CenterQuickSearch` / 侧栏筛选 | 入口层级不同：命令面板面向单据号与跨模块跳转，中心搜索面向当前中心；无相同功能重复新增 | 保持现状；本轮仅修复路由关键字串页问题 |
| R2 | 顶栏“新建”与业务中心页内“新建” | 已有统一 `BusinessCreationCenter`，页内新建复用同一工作区 | 保持现状，不新增入口 |
| R3 | 生产订单：`Production.vue`（工作区）与 `ProductionCenter` 内 `ProductionOrders.vue`（协同列表） | 两者能力不同：前者是混合式单据工作区，后者是协同排程/材料账本入口；但列表与详情存在信息重叠 | 不删除任一专业入口；本轮仅增强协同列表待领与追溯；后续 P2 评估入口收敛 |
| R4 | 工作台待办：销售中心“待出库订单/出库草稿”、采购中心“待确认入库”、库存中心“待收货采购单” | 名称相近但动作对象不同（订单/出库单/入库单/采购单）；且工作台均来自真实业务接口并按权限裁剪 | 不合并、不重复造待办体系；后续 P2 可按角色收敛卡片 |
| R5 | 列表页仍有页面使用 `TableToolbar + el-table`，仅 4 处使用 `ProTable` | 不重复开发第二套表格系统；`ProTable` 能力已有查询方案、密度、列设置、批量栏 | 本轮在 `ProTable` 增加“当前筛选”条件芯片与单项移除/清空，不强制迁移存量页面 |

## 7. 现有组件可复用能力

| 组件/工具 | 已有能力 | 本轮复用方式 |
| --- | --- | --- |
| `TableToolbar.vue` | 搜索、回车查询、加载态、高级筛选、重置、导出/导入、刷新、更多 | 销售/采购/入库等页面继续复用，新增跳转后自动带入 `keyword` 触发既有搜索 |
| `ProTable.vue` | 列设置、密度、查询方案、批量操作栏、空态/错误态 | 新增当前筛选条件芯片、单项移除、清空全部，复用原有 `emitQuery/clearFilters` |
| `DocumentEntryWorkspace.vue` | 单据工作区统一头部、保存/提交/关闭、未保存确认 | 保持所有单据工作区现有能力，不改变草稿与正式提交语义 |
| `ReturnEntryWorkspace.vue` | 销售/采购退货共用工作区、原单明细加载、校验 | 增加 `initialOrderId`，不复制第二套退货表单 |
| `CenterWorkbench.vue` | 真实待办、权限过滤、分区重试、收起/刷新 | 保持现状，本轮未新增工作台 |
| `ProductionCenter.vue` / `BatchTrace.vue` | 16 个生产协同标签、批次追溯查询 | 支持 `subtab` 路由定位与路由关键字带入 |
| `useLatestRequest.js` | 列表请求竞态保护 | 所有新增列表状态恢复仍走原 `load()`，继续受竞态保护 |
| `ElMessageBox` / `ElMessage` | 统一确认与消息反馈 | 批量部分失败使用明细弹窗；各高风险操作保留确认 |
| `api/http.js` 拦截器 | 统一错误提示与 401 处理 | 不吞异常、不伪造成功；本轮仅避免重复点击并在成功后 `await load()` 刷新 |

## 8. 问题分级与代码证据

### P0（本轮已修复）

1. **P0-1 业务中心隐藏标签被其它标签的 `?keyword=` 污染，列表状态被覆盖**
   - 证据：`frontend/src/utils/routeQuery.js` 原 `watch(() => route.query.keyword)` 无标签判断；`Outbounds.vue`/`Inbound.vue` 监听路由 query 时未判断当前 `tab`；业务中心多标签共用路由名（如 `/sales-center`）。
   - 影响：从订单跳转出库后返回订单，订单搜索词被出库单号覆盖；E2E 实测复现。
   - 修复：记录组件初始化时的 `tab`，路由 query 变化仅在同标签时生效；`useListViewState` 按列表 key 隔离状态。

2. **P0-2 列表查询状态无法在返回/刷新/切换模块后恢复**
   - 证据：`SalesOrders.vue`、`PurchaseOrders.vue`、`Outbounds.vue`、`Inbound.vue`、`Returns.vue`、`ProductionOrders.vue`、`Requisitions.vue`、`Quotations.vue`、`Inquiries.vue`、`Transfers.vue`、`Stocktakes.vue`、`StockAdjustments.vue` 的 `query/page` 均为组件内存状态；无 sessionStorage/URL 恢复；`ProTable.vue` 只有手工查询方案。
   - 修复：新增 `composables/useListViewState.js`，按“租户/账号/权限版本/路由/列表 key”保存会话状态，支持账号/权限变化时隔离旧状态并重新加载；接入上述 12 个列表页。

3. **P0-3 关联业务断链，完成一项业务需要手工找单**
   - 证据：`SalesOrders.vue::createOutbound` 仅 toast；出库明细表无关联列；`PurchaseOrders.vue` 到货弹窗“关联入库单”无操作列；订单详情无退货入口；`ProductionOrders.vue` 无批次追溯直达；`BatchTrace.vue` 不读路由关键字。
   - 修复：见第 4、5 节 J1–J4、D2–D5；全部通过既有业务列表/工作区完成，不新增 API、不绕过审批与库存事务。

### P1（本轮已修复）

4. **P1-1 批量操作部分失败不可定位、失败行选择丢失**
   - 证据：`SalesOrders.vue::batchAction` 原 `catch {}` 仅统计 `success`，提示“已提交 x/y 张”，随后 `clearSelection()`。
   - 修复：记录失败行与错误原因，成功后刷新列表，失败记录重新选中并弹窗列出“单号：原因”，成功/失败/总数分别反馈。

5. **P1-2 入库、退货、采购、生产关键操作存在重复提交风险**
   - 证据：`Inbound.vue::confirmInbound/cancelInbound/remove`、`Returns.vue::changeStatus/remove`、`PurchaseOrders.vue::changeStatus/approveOrder/rejectOrder/remove` 无 busy 守卫；`ProductionOrders.vue` 报工/消耗/完工/部分完工无统一忙碌守卫。
   - 修复：增加 `busyId`/`busy` 守卫与按钮 loading；确认框取消不再抛出未处理异常；成功后 `await load()` 再释放忙碌状态，避免“前端显示成功但列表未刷新/重复创建”。

6. **P1-3 生产协同材料账本缺少“待领数量”，需人工判断缺料**
   - 证据：`ProductionOrders.vue` 材料账本仅展示 `required_qty/issued_qty/overissue_issued_qty`；`pendingIssueQty` 不存在。
   - 修复：新增“待领数量”列，按 `max(required − issued − overissue_issued, 0)` 展示，待领 > 0 标红；不改变后端领料规则与超领逻辑。

7. **P1-4 `ProTable` 筛选条件折叠，查询后不直观、清空成本高**
   - 证据：`ProTable.vue` 原只有高级筛选面板与“清空筛选”按钮，无当前条件汇总。
   - 修复：增加当前筛选芯片区（关键词 + 各筛选字段 + 日期/数值范围），支持单项移除与“清空全部”，复用原 `emitQuery/clearFilters`。

8. **P1-5 仅退货权限角色可能无法进入退货所在业务中心**
   - 证据：`frontend/src/router/routes.js` 销售中心 `permAny` 原为 `['quote:view','sales:view','outbound:view','return:view']`，缺少 `return:manage`；仅授予退货管理权限的角色会被中心路由拦截。
   - 修复：`permAny` 增加 `return:manage`；页面内部标签仍按原权限过滤，后端接口权限校验不变。

### P2（记录，后续治理）

| 编号 | 问题 | 证据 | 建议 |
| --- | --- | --- | --- |
| P2-1 | 销售订单仍保留旧版内联新建/编辑弹窗与工作区并存 | `SalesOrders.vue` 同时存在 `workspaceVisible` 与旧 `dialogVisible` 分支 | 后续确认无入口引用后收敛，保留全部字段与校验，不在本轮删除 |
| P2-2 | 多数列表页未迁移 `ProTable`，仅 4 处使用 | `grep -rl ProTable views` | 按页面复杂度增量迁移，不新建第二套表格 |
| P2-3 | 生产订单工作区与协同列表信息重叠 | `ProductionHub.vue` 与 `ProductionCenter.vue` | 后续统一“订单主档”数据口径，评估入口合并 |
| P2-4 | 工作台跨中心待办存在名称相近卡片 | `centerWorkbench.js` | 后续按角色/中心职责配置展示，避免重复阅读 |
| P2-5 | 退货原单预选仅对“可退订单列表”内订单生效 | `ReturnEntryWorkspace.vue` 需先加载可选订单 | 若业务要求支持任意历史订单直达，再评估后端按 ID 校验并加载，不绕过可退数量校验 |

## 9. 推荐修改方案与执行顺序

1. 先修复路由/状态层（P0-1、P0-2）：`useListViewState` + `useRouteKeyword` 标签隔离，避免后续关联跳转把状态污染。
2. 再打通关联业务（P0-3）：销售→出库/退货、采购→入库/退货、生产协同→批次追溯，统一使用既有路由与业务列表。
3. 补齐操作反馈（P1-1、P1-2）：批量部分失败明细与失败行保留、关键动作 busy 守卫与 loading、成功后重新加载。
4. 补齐信息可见性（P1-3、P1-4）：生产待领数量、`ProTable` 当前筛选芯片。
5. 最后修复权限入口（P1-5）并补充真实后端 E2E；所有优化保持既有权限、审批、库存事务与财务规则不变。

## 10. 明确保持原样的能力

- 客户订单必须由销售人员上传/创建并确认后才进入正式业务流程。
- 销售/采购审批人分离规则（申请人不能审批自己提交的单据）与多级审批。
- 采购审批、入库确认、超收策略、库存事务、生产 BOM/替代料/损耗/领退料/完工规则。
- 财务应收应付、发票、总账、银行对账、结账保护与正式过账规则。
- 全局导航、业务中心标签数量与专业能力、工作台真实待办接口、`DocumentEntryWorkspace` 录入工作区。
- 未新增业务中心、员工任务工作台、数据库表、后端 API 或重复功能入口。
