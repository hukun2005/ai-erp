# AI-ERP 企业级混合式交互架构审计

审计日期：2026-12-18
审计基线：`origin/main` = `9ae173e0315357947e45d1683887f46af9a13ee3`
独立开发分支：`feat/hybrid-erp-interaction`（从最新 main 新建 worktree，不改动 UI/UX 2.0 分支）

## 1. GitHub 与开放 PR 审计

| PR | 分支 | 目标 / 状态 | CI | 与本次工作的关系 |
|---|---|---|---|---|
| #96 | `feat/ui-ux-2.0-phase2-workspaces` | `main` / OPEN / MERGEABLE / UNSTABLE | 部分检查进行中，部分已通过 | 上一轮 UI/UX 2.0 收尾；修改了 ProTable、工作台与多个页面。不能在其上覆盖修改，不在本次分支复用其未合并代码 |
| #95 | `feat/ui-ux-2.0-ai-center-resilience` | `main` / OPEN / MERGEABLE / UNSTABLE | 后端测试 FAILURE，其他检查通过 | AI 中心韧性；依赖链仍开放，不合并或关闭 |
| #83 | `feat/pro-erp-open-api-ops` | `main` / OPEN / MERGEABLE / CLEAN | 全部通过 | OpenAPI/Webhook 中心；与本次先做的调拨闭环无直接文件交集 |

审计结论：

- 最新 main 不含 PR #96 的 ProTable 高级筛选/虚拟滚动和统一中心工作台；不能假设那些能力已存在。
- 本次从 main 新建独立 worktree 与分支，先做不依赖未合并 PR 的公共网格，并选择 PR #96 未修改的库存调拨页面做首个真实闭环。
- 所有开放 PR 保持原状态；不强制推送、不关闭、不合并。

## 2. 现有组件与能力审计

| 能力 | 位置 | 审计结论 | 本次策略 |
|---|---|---|---|
| ProTable | `frontend/src/components/ProTable.vue` | 只读数据表：服务端分页、列显示/顺序/固定、排序、密度、批量选择、动态视图中心；main 版本没有单元格编辑、多行粘贴、键盘导航、撤销或虚拟滚动 | 保留用于列表查询；新增专用编辑网格，不把 ProTable 改成可写表格 |
| BusinessCenterTabs | `frontend/src/views/BusinessCenterTabs.vue` | 标签路由容器，按权限过滤；仓库中心聚合入库/调拨/调整/盘点/仓库 | 继续复用；调拨列表仍在此中心内 |
| DynamicTableView | `frontend/src/components/DynamicTableView.vue` | 动态字段只读视图，带字段裁剪和 XLSX 导出 | 仅用于列表/导出；启用列仍需走服务端字段配置 |
| 表单与弹窗 | 各业务视图 | 现有业务多数使用 `el-dialog/el-drawer` + `el-table` 与行内 `el-input` / `el-select` / `el-input-number` | 保留现有弹窗用于简单流程，首个调拨闭环新增全屏工作空间 |
| 行内可编辑样例 | `Stocktakes.vue`、`Production.vue` | 盘点实盘数、生产领料数量已有局部可编辑表格；字段、保存接口和校验各自内嵌页面 | 不复用页面内嵌逻辑；把这些行为抽象到公共网格，再在调拨页验证 |
| 导入导出 | `DocumentImport.vue`、`DataExchange.vue`、`DynamicTableView.vue`、后端 `services/importer.py`、`document_import.py` | 已有 Excel/CSV 上传、规则识别、字段映射、预览、校验、提交、错误报告；已有按模块的 XLSX 导出；后端有 openpyxl/xlrd/pypdf 等 | 复用后端导入导出与权限；本次不重复造导入后端，首轮先完成剪贴板粘贴与导出入口评估 |
| 单据识别/OCR | `DocRecognize.vue`、`views/document-center/RecognitionPanel.vue`、`visionApi`、后端 `services/vision.py`、`routers/vision.py`、`document_import` | 已有照片、扫描 PDF、Office 文件识别任务；有引擎元数据和人工映射面板 | 识别结果只能进入草稿/待确认；本次首轮不新建模型服务，后续接入识别结果到网格 |
| 扫码 | `ScanInput.vue`、`outboundApi.scan`、`productionApi.scanProcess`、`productApi.scan` | 已有扫码枪输入（回车触发、按条码查询物料），出库/生产已有业务扫码接口；尚无通用网格扫码联动 | 复用 `ScanInput` 与 `productApi.scan`，在调拨网格中按源仓库存定位/填充并防止重复扫码 |
| 权限与字段安全 | Pinia `stores/user.js`、后端 `deps.py`/`access_control.py`/数据范围服务 | 菜单、路由、按钮和后端接口有权限校验；字段级敏感数据由后端字段权限/scope 控制 | 网格列只作为显示/录入配置，不把前端列配置当权限边界；最终保存仍走后端现有接口与权限 |
| API 层 | `frontend/src/api/http.js`、`api/index.js` | Axios 统一鉴权、错误提示、blob 下载；调拨已有真实 API | 新页面复用 `transferApi`/`warehouseApi`，不新增另一套数据源 |
| 前端 XLSX 解析依赖 | `frontend/package.json` | 无 SheetJS/ExcelJS；导入主要在后端完成；本任务不为了首轮粘贴功能引入重型依赖 | 复制粘贴使用浏览器 Clipboard/Text 解析，不依赖外部库 |
| UI 设计系统 | `styles`/`StatusTag`/`PageHeader`等 | 已有卡片、色板、状态标签；无电子表格样式/组件 | 新增高密度网格样式但沿用现有 CSS 变量 |

## 3. 业务模块审计

> “当前录入”记录的是 main 审计时的实际实现；未写出的能力不假设存在。

| 模块 | 当前单据结构与录入 | 已有批量/导入/校验 | 后端保存与状态 | 库存/审批/权限与首轮结论 |
|---|---|---|---|---|
| 销售中心 `SalesOrders.vue` | 订单头客户、日期、备注；弹窗明细商品/数量/单价/金额；`el-table` + 弹窗 | 商品选择自动带价；后端校验金额/订单状态；动态视图导出；OCR 识别导入到草稿 | `salesApi.create/update/changeStatus`；状态 draft→pending→confirmed→completed/cancelled；审批由后端流 | 销售确认后才生效；不允许识别后直接生效。权限 `sales:manage` 等。首轮不改造销售页，后续映射到公共网格 |
| 采购中心 `PurchaseOrders.vue` | 订单头供应商/日期/备注；明细商品/数量/单价/金额；弹窗 | 行内计算金额、到货进度、历史价格辅助可在后续扩展；采购入库关联 | `purchaseApi.create/update/changeStatus`；draft→pending→ordered→received/cancelled | 入库时点由入库/采购服务掌握；审批规则可配置。首轮不改造 |
| 仓储中心 `Inbound.vue` | 入库头供应商/仓库/日期；明细商品、数量、单价、批次、效期、税率、备注；弹窗；已有照片识别入口 | 合计金额；批次/效期字段；编辑草稿调 `update`；状态确认入库 | `inboundApi.create/update/changeStatus`；`draft→confirmed/cancelled` | 入库确认过账并写库存流水；权限 `inbound:manage`。与 PR #96 修改的库存/出库页有部分交集，首轮暂不选它 |
| 出库 `Outbounds.vue` | 列表和详情为主；由销售发货/扫码驱动；没有完整可编辑明细弹窗 | 有扫码、出库进度、批量发货；权限和状态由后端 | `outboundApi.create/update/changeStatus/scan`；status draft/pending/shipped/signed/cancelled | 出库发生点由原服务控制；PR #96 已修改此页，首轮保持不动 |
| 库存调整 `StockAdjustments.vue` | 弹窗选择仓库/类型/原因 + 商品数量；列表有金额影响和状态 | 提交后服务端按盘盈亏过账；有草稿/过账/取消 | `adjustmentApi.create/changeStatus`；`draft/posted/cancelled` | 过账才改库存；权限 `inventory:adjust`。后续接入网格，首轮只保留现状 |
| 库存盘点 `Stocktakes.vue` | 列表 + 生成/新建弹窗 + 明细抽屉；抽屉里直接编辑 `actual_qty` 并保存 | `stocktakeApi.saveItems`；按范围生成；差异计算；草稿可编辑 | `stocktakeApi.create/generate/saveItems/changeStatus/generateAdjustment`；`draft/pending/completed/cancelled` | 审核/生成调整才影响库存；权限 `stocktake:manage`/`stocktake:approve`。后续优先接入公共网格 |
| BOM 工程 `Bom.vue` | BOM 列表，弹窗/抽屉编辑 BOM 头与明细（子件、用量、损耗率、替代料等）；已支持经典/DynamicTableView | 已有版本复制/升版、审核、成本/影响分析、BOM 树、缺料/库存联动；没有剪贴板批量粘贴 | `bomApi.create/update/audit/copy/newVersion`；draft/pending/approved/rejected/obsolete | 审核和版本规则必须保留；首轮不改 BOM |
| 生产中心 `Production.vue` | 生产订单列表；新建/详情抽屉；领料预览已有可编辑数量表格；报工/工序在 MES 页面 | 领料按 BOM 需求、可用库存、已领/待领；报工过程扫码接口存在；没有通用网格 | `productionApi.create/changeStatus/issue/issuePreview/scanProcess`；状态 draft/released/in_progress/completed/cancelled | 不能把计划数量当实际完成；库存扣减只在领料/报工既定服务时点；首轮不改 |
| 质量中心 `QualityCenter.vue` | 多标签页：检验单、NCR、CAPA、标准库、追溯；详情有检验明细与判定弹窗 | 已有真实质量概览、标准版本、NCR 处置、授权放行、CAPA；没有通用检验批量粘贴 | `qualityApi.submitInspection/disposeNcr/waiveInspection/...` | 不合格处置/放行必须走后端审批权限；后续映射网格 |
| 财务明细 `Finance.vue`、`Invoices.vue`、`BankReconciliation.vue`、`ThreeWayMatch.vue`、`Ledger.vue` | 应收/应付/账龄等管理列表；发票、银行流水、三单匹配已有各自弹窗/导入导出 | 发票有批量更新/导出/复核、模板与导入；银行对账有 XLSX 导入和匹配建议；三单匹配为只读分析 | 记账/过账必须走 `ledgerApi`/发票状态/`bankApi.applyMatch` 等原服务；不能前端直接改账 | 金额/税额/借贷方向必须后端校验；首轮只记录审计，不触碰财务逻辑 |

## 4. 首个闭环选择与依赖判断

### 选择：库存调拨单（`Transfers.vue` → 新 `TransferEntryWorkspace`）

选择理由：

1. `transfers.py` 已有完整真实状态机与库存时点：草稿→（审批可选）→发出（源仓库位扣减，在途）→到达确认（目标仓库位入库）→完成；取消在途会按原库位退回。
2. `source-stock` 给出真实“商品 × 源库位 × 可用数量”，`TransferIn` 要求 `product_id`、`quantity`、`from_location_id`、`to_location_id`；可直接做自动补全与即时校验。
3. `Transfers.vue` 在 main 中仍是普通弹窗表单，且 PR #96 未修改该文件；可独立接入公共网格而避免冲突。
4. 调拨不改变商品总库存，只改变仓库/库位分布，便于用前后库存和流水验证无误。

### 必须在首轮闭环中保留/补齐的约束

- 服务器权限：`transfer:view`/`transfer:manage`/`transfer:approve`；调拨审批规则启用时不允许直接发；审批通过后系统自动发出。
- 数量必须为大于 0 的整数且不超过所选源商品×库位的真实可用量；源仓/目标仓不能相同；库位必须属于对应仓库。
- 只有草稿可被发出/删除；在途取消按原源库位退回；重复提交不能重复扣库存。
- 后端 `TransferIn.items` 最多 50 行、当前 API 无草稿更新（PUT）接口；因此“草稿”分两层：
  - 浏览器本地草稿（自动保存/手动保存/离开提醒/恢复/清除）用于尚未提交的编辑；
  - 点击“保存草稿”创建真实后端草稿单，随后按现有状态机提交/发出。后端草稿的再次编辑受现有 API 限制，需在报告标记 BLOCKED 或后续增加兼容的更新接口。
- 不在前端直接修改库存；所有发出/到达/取消都调用现有 `transferApi.changeStatus`。
- 所有物料/库存查询使用现有 `warehouseApi.options` 与 `transferApi.sourceStock`；自动补全只填有权限且真实存在的数据。

## 5. 公共网格架构设计（首轮）

新增目录 `frontend/src/components/spreadsheet/`：

- `EnterpriseSpreadsheetGrid.vue`：配置化编辑网格，列 schema、行模型、活动单元格、选区、键盘导航、粘贴解析、校验、撤销重做、自动补全事件和渲染。
- `clipboard.js`：纯函数解析 TSV/CSV/多行多列剪贴板文本、Normalize 换行；不把解析结果当可信数据。
- 业务接入：`frontend/src/views/warehouse/TransferEntryWorkspace.vue` 使用 `DocumentEntryWorkspace` 或直接组合公共网格。
- `DocumentEntryWorkspace.vue`：通用工具栏 + 头部插槽 + 网格 + 汇总/侧栏插槽，按状态/权限控制按钮。

首轮网格能力目标（全部以真实交互/E2E 验收）：

- 单击选中、双击/键入进入编辑；Enter 下移、Tab 右移、Shift+Tab 左移、方向键移动；Esc 取消；Delete 清空；多行多列选区。
- Ctrl/Cmd+C 复制选区为 TSV；Ctrl/Cmd+V 按当前左上角解析多行多列；单元格包含换行时保持引用/文本；空单元格保留；错误定位行/列。
- Ctrl/Cmd+Z/Y 本地撤销重做（仅编辑草稿；已保存/已过账不能前端撤销）。
- 列定义：key/label/type/width/required/readonly/editable/searchable/autocomplete/validators/exportable/hideable/fixed/sortable 等元数据；列配置不是后端权限边界。
- 编辑触发自动补全（产品编码/名称、仓库、库位等由业务 adapter 提供真实候选）；不明确时显示候选列表由员工选择；不覆盖已明确修改的未确认值。
- 校验分 error/warning/info；错误定位到单元格并可点击错误列表；提交前再次校验，后端仍最终校验。
- 本地草稿 localStorage（租户/用户/业务/单据类型隔离）自动保存 + 手动保存 + 恢复 + 离开提醒；不自动创建正式单据/过账。

## 6. 实施顺序（按实际依赖）

1. 公共网格 + clipboard 工具 + 单元/E2E 覆盖（本 PR 首批）。
2. 调拨录入工作空间：仓库/库位头部、真实 source-stock 自动补全、粘贴多行、数量/库位校验、本地草稿恢复、保存草稿、按状态发送/审批/完成、扫码联动。
3. 验证库存与流水、权限（无 transfer:manage 不能新建/保存/发出；无 transfer:approve 不能审批）以及重复提交幂等。
4. 接入下一个单据：盘点或入库（它们已有 `update` 与保存明细 API），再逐批推广到采购/销售/BOM/生产/质量/财务。
5. Excel 导入导出复用现有后端服务并做字段映射；AI 识别与扫码结果只进入本地草稿，再由后端校验/审批。
6. 性能基准 100/500/1,000/5,000 行与虚拟渲染策略；最终报告区分 COMPLETED / PARTIAL / BLOCKED。

## 7. 已知缺口与阻塞（初始审计）

| 项 | 状态 | 说明 |
|---|---|---|
| 通用可编辑网格/剪贴板/撤销/自动补全 | 本轮待实现 | main 中无此组件；现有表格是只读或页面内零散编辑 |
| 调拨后端草稿更新及并发版本 | BLOCKED | `transfers.py` 无 PUT 更新草稿接口、TransferOrder 无版本字段/If-Match；首轮通过本地草稿与现有 create/state 接口完成闭环，不伪造并发覆盖保护 |
| 通用导入任务对调拨单的直接支持 | 待核验 | `document-import` 支持若干模块，是否支持 transfer 需读取模块注册表；首轮先做浏览器多行粘贴，Excel 文件导入复用现有后端能力另行接入 |
| 识别字段置信度 | 部分已有 | vision/document-import 有识别结果/人工映射；需检查是否逐字段携带 confidence。首轮不新增模型服务 |
| 浏览器/摄像头扫码 | 部分已有 | ScanInput 是扫码枪/手输条码；摄像头扫码/移动设备权限未确认，首轮复用扫码枪与条码查询 |
| 并发编辑、自动保存到服务器 | 待后续 | 当前调拨 API 没有草稿并发令牌；本地草稿可恢复，服务端并发保护不得声称已完成 |

## 8. 实施后进展（2026-12-18 第二阶段追加）

以上第 1–7 节保留为实施前审计基线；实际交付进展以 `docs/reports/HYBRID_ERP_FINAL_REPORT.md` 为准：

- 公共 `EnterpriseSpreadsheetGrid` 与 `DocumentEntryWorkspace` 已落地，库存调拨真实闭环已完成。
- 第二阶段已将库存盘点接入同一网格/工作空间：服务器草稿可重复编辑保存、实盘单列多行粘贴、SKU/名称/库位自动补全定位、扫码 +1、本地草稿恢复、实盘非负整数即时校验、完成盘点 -> 待审批 -> 通过差异 -> 库存调整/调整单真实闭环。
- 盘点的库存调整仍只由后端 `_apply_diffs` 在复核通过后执行；盘点后端同样没有版本令牌，并发编辑保护仍为 BLOCKED。
- 第三阶段已将入库单接入同一网格/工作空间：真实供应商/仓库/库位、原料自动补全、多列粘贴、单价/金额/税率/批次/生产日期/效期校验、本地草稿恢复、`POST /inbounds` 新建与 `PUT /inbounds/{id}` 更新、确认入库增加库存及流水验证；OCR 入口保留但未做真实模型端到端。
- 第四阶段已将库存调整单接入：盘盈/盘亏/成本调整切换列、商品自动补全、行粘贴、即时金额影响、本地草稿恢复、真实草稿创建与过账库存/成本闭环。仓储中心四类单据均已接入；调整单后端无草稿更新，保存后只读。
- 第五阶段已将采购订单接入：真实供应商/日期/税率、原料自动补全、三列粘贴、草稿新建与 PUT 更新、本地草稿恢复、提交审批、财务跨角色审批、确认入库增加库存及流水验证；列表/动态视图/详情/打印/到货进度保留。OCR 入口保留未做真实模型端到端。
- 第六阶段已将销售订单接入：真实客户/日期/税率/优惠、成品自动补全、三列粘贴、草稿新建与 PUT 更新、本地草稿恢复、提交审批、财务跨角色审批、默认出库模式占用库存、完成订单；真实出库扣库存/流水仍待销售出库模块。
- 第七阶段已将销售出库接入新网格工作空间：按销售订单未发数量分批创建出库草稿、确认出库真实扣库存并写销售出库流水（MAIN SKU-1001 -2）、签收不重复扣库存、超发即时校验；销售订单→出库→真实库存流水闭环已打通。
- 第八阶段已将销售退货与采购退货接入同一网格工作空间：按原订单可退数量加载、网格填写本次退货数量、草稿不影响库存、确认后销售退货入退货仓/写销售退货入库流水、采购退货扣 MAIN 库存/写采购退货出库流水；保留审批/取消入口。
- 第九阶段已将 BOM 主从管理接入：成品/版本/基础数量与子件单位用量/损耗率/工序网格、草稿新建与 PUT、提交审核与审核通过生效、已审核修改后端自动新版本；库存/成本/需求缺料等既有联动接口仅保留查询。
- 第十阶段已将生产订单执行接入：BOM 计划用料预览、草稿、下达展开用料/工序、网格部分领料真实扣库存/流水、幂等键、工序报工下一步并触发 IPQC；并修复公共网格动态列集合切换时的列宽同步。
- 第十一阶段已将质量检验登记接入：既有检验单（自动 IQC 等）只读信息、表格录入整单抽检/合格/不合格/备注/不合格原因、后端判定部分合格并自动生成 NCR/冻结隔离；原质量中心其他功能保留。
- 第十二阶段已将财务总账手工凭证接入：真实会计科目补全、借贷分录网格、借贷平衡即时提示与前端拦截、既有总账服务过账 posted、作废留痕；应收/应付/发票/银行/税务等其他财务子模块仍为原页面。
- 第十三阶段已将摄像头/移动扫码接入公共 ScanInput：真实 getUserMedia 后置摄像头 + 原生 BarcodeDetector，识别后走真实商品查询回填调拨网格（E2E 假媒体流/假解码器验证接口接线并验证能力不足降级）；扫码枪/手输保持可用。
- 第十四阶段已将服务器草稿乐观锁接入五类单据（销售/采购/入库/盘点/出库）：数据库 row_version（老库补列默认1）、请求 expected_version、过期 409 不覆盖、成功+1、前端新草稿工作空间带令牌并保留冲突本地输入；旧调用方不带令牌仍兼容，调拨无 PUT 等仍未覆盖。
- 第十五阶段已将真实 XLSX 文件导入导出映射接入：后端 openpyxl `/api/spreadsheet-io/parse|export`，公共 SpreadsheetFileIo 上传→自定义表头映射→TSV 走真实网格自动补全/校验→后端保存；导出 XLSX 用后端重新解析验证；已放采购/销售工作空间入口，其他模块未全部加按钮。
- 第十六阶段已将 AI 识别逐行启发式置信度接入采购/销售网格：后端 vision confidence（候选匹配分 + uncertain 标记 + 字段/推导状态，heuristic_v1 非校准概率），前端只读综合/匹配分列、<60 黄色警告与 aside 警告明细、不阻止保存；测试有后端 helper 单测4条与识别 API 拦截 E2E1条；真实视觉 Key 未验证。
- 第十七阶段已将公共网格大规模数据虚拟滚动接入：默认>120行窗口化渲染+上下真实高度占位，滚动/键盘移动确保活动行在窗口内仍可编辑/粘贴/撤销真实model行；5000行 DOM cells 216 vs30000，E2E与显式基准通过；未做动态行高/列虚拟化。
- 其余业务模块、Excel 文件导入映射、AI 识别到网格、摄像头扫码与虚拟滚动仍待后续阶段。
