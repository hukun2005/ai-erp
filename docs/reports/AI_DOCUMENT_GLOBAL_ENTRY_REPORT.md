# AI 智能文档导入全局入口 / 业务中心上下文 / 单据入口 报告

分支：`feat/bom-customfields-doc-rbac`（工作树改动，未 commit/push；未改安装包、未删用户数据、未切分支）。

## 1. 已实现入口

### 1.1 全局顶部工具栏「智能文档导入」

- 位置：`frontend/src/layouts/MainLayout.vue` 顶栏搜索按钮之后、快捷新建之前（`data-testid="global-doc-import-entry"`）。
- 可见性：沿用 auth store 的最终有效权限集合（`document:view` + `document:import`），再用后端 `/api/document-import/status` 的 `modules[].allowed / supported` 判断是否存在**当前账号可导入且后端支持**的业务类型；后端确认没有任何可导入类型时隐藏（如财务角色 `fin01`）。
- 点击后打开全局抽屉 `GlobalDocumentImportDrawer.vue`，内部直接复用现有 `views/DocumentImport.vue`（`embedded` 模式），不是新造 OCR/导入流程。
- 抽屉首次打开时才挂载 `DocumentImport`，关闭即销毁；每次打开刷新一次 status（权限被回收时可即时反映）。

### 1.2 业务中心上下文入口（7 个中心）

`BusinessCenterTabs.vue` 的 PageHeader actions 中新增 `GlobalDocumentImportButton`，按 `workbenchKey` 读取 `utils/documentImportContext.js` 的 `DOC_IMPORT_CENTER_CONTEXTS`；`ProductionCenter.vue` 自带头部单独加入同一按钮。按钮的可用性/禁用原因全部来自后端 registry（`allowed` 为最终有效权限、`supported` 为是否支持导入），不伪造业务类型。

| 中心 | 路由 | 入口上下文 module | 说明 |
| --- | --- | --- | --- |
| 销售中心 | `/sales-center` | `sales_order`（销售管理） | 预选后仍可改选其他有权限类型或清空为自动识别 |
| 采购中心 | `/purchase-center` | `purchase_order`（采购管理） | 同上 |
| 库存中心 | `/inventory-center` | `inventory`（库存管理） | 同上 |
| 仓储中心 | `/warehouse-center` | `inventory`（库存管理） | 进入抽屉时同时展示 `inbound`（仓库管理-入库单）后端 `supported=false` 原因说明 |
| 生产中心 | `/production-center` | `bom`（生产管理（BOM）） | 复用 `ProductionCenter.vue` 头部按钮 |
| BOM 中心 | `/bom-center` | `bom`（生产管理（BOM）） | BOM 清单/BOM 工作台共用 |
| 财务中心 | `/finance-center` | `receivable`（财务管理（应收）） | 后端 `supported=false`，按钮禁用并展示后端原因；`payable`/`bank_statement` 同样不支持 |

点击可用入口后，抽屉打开：上下文横幅展示来源中心/当前单据/预选类型，「目标业务类型」`el-select` 自动带出对应 module，任务历史默认按该 module 过滤（可「查看全部历史」）。

### 1.3 单据页面入口（在已有 DocRecognize 附近，小增量）

- `frontend/src/views/warehouse/PurchaseOrderEntryWorkspace.vue`：`.purchase-tools` 中 `DocRecognize` 旁新增按钮，`module=purchase_order`、`doc-type=purchase_order`、`source=purchase-order-entry`，带当前单据 `record-id / record-no`；不替代原照片识别。
- `frontend/src/views/warehouse/SalesOrderEntryWorkspace.vue`：`.sales-tools` 同理，`module=sales_order`、`source=sales-order-entry`。
- `frontend/src/views/warehouse/InboundEntryWorkspace.vue`：`.inbound-tools` 中 `DocRecognize` 旁新增，上下文为当前单据类型 `inbound`；因 registry 中 `inbound.supported=false`，按钮禁用并显示后端原因「入库单必须关联采购订单或仓库库位，首期请使用入库单页面或照片识别建单」（原照片 DocRecognize 保留，不伪造批量入库导入）。
- **BomEntryWorkspace.vue 未改**（按 lead 要求避免与 bom-excel-views 冲突）。所需挂载片段见第 6 节，请 lead 整合。

### 1.4 复用的现有能力与新增体验

全部沿用现有 `DocumentImport.vue` + `documentImportApi` + 后端 `app/services/doc_import`：

- 上传：`el-upload` 拖拽/多文件/现有支持类型（`accept` 来自后端 `status.file_types`，默认 docx/doc/xlsx/xls/csv），前端做扩展名与大小预检（后端 `security.detect_type` 仍强制校验）；上传增加可选进度百分比 `el-progress`，错误在卡片内保留并可重试。
- 上传时可选「目标业务类型」：`module` 随 multipart 提交；后端 `tasks.create_task(..., target_module=...)` 在 `process_uploaded_task` 中将该类型作为人工指定的映射目标（`detection_source=manual`，解析出的 classification 被标记为 manual 并写入提示「已按入口上下文预选业务类型」）；**仍然完整执行解析、映射、匹配、校验、预览、人工确认**，不跳过任何校验。为空时保持原自动识别逻辑不变。
- 状态：沿用任务轮询（UPLOADED→PARSING→CLASSIFYING→MAPPING→PREVIEW_READY / FAILED 等）。修复了一个上下文过滤缺陷：上传瞬间任务 `module` 尚为空，如果立即按预选模块过滤列表会看不到新任务并停止轮询；现在上传成功后会清空列表筛选显示全部任务，让轮询接管。
- 预览/人工修正：预览表新增「匹配」列，展示后端 `match_json` 的往来单位（客户/供应商）、商品、成品、仓库匹配状态（已匹配/疑似/冲突/未匹配）与名称；状态列已有问题 popover；编辑行、排除/恢复行、字段映射（低置信度/未映射列汇总提示）；「问题与失败」页展示解析 warnings、校验问题、导入失败明细。
- 校验/提交：`提交导入` 弹窗保留人工确认与原有选项（主数据已存在 skip/update/new、库存 opening/stocktake、低置信度人工确认）；后端仍只创建**草稿**单据/BOM（销售草稿、采购草稿、BOM `status=inactive & audit_status=draft`），不直接过账；失败行展示，可「重试失败行」；仍支持撤销导入、取消任务、Excel 报告。
- 重复检查：沿用上传返回 duplicates 时「发现重复文件 / 仍然导入 / 查看历史」确认，以及列表「重复上传」标识与重复单号/BOM 号后端拦截。
- 原文件查看：新增后端 `GET /api/document-import/tasks/{task_id}/file`（`document:view` + 任务归属/管理员校验，仅返回任务原始文件，`Content-Disposition: inline`）；详情工具栏「原文件」打开对话框，CSV 内联预览，其他格式可下载或新标签页打开，并显示 SHA256。
- 映射模板复用：详情新增「映射模板」页签读取现有 `GET /api/document-import/mappings?module=...` 的服务端已学习公共规则（`verified / success_count / fail_count / last_used_at`），只读展示；后端在提交成功时已自动 `learn_mapping`，入口上传仍照常识别校验。未新增模板表。
- 本地偏好（仅 localStorage，按用户名隔离，不存业务数据）：记住上次使用/最近使用业务类型、收藏常用类型（`erp.docImport.prefs.<username>`）；用作「目标业务类型」预选/快捷 chip，不会绕过识别、校验或人工确认。
- 权限：前端仅展示后端 `allowed` 且 `supported` 的类型；提交/重试/撤销按钮在模块不可用时禁用并展示权限/不支持原因；后端在 `/status`、`/upload`（可选 module）、`/reclassify`、dispatcher `commit_task`/`undo_task`/`retry` 全链路用最终有效权限校验。

## 2. 权限相关后端修复（兼容增量）

- `routers/document_import.py` `/status`：`allowed` 原用静态 `has_permission(user.role, ...)`，会忽略角色模板、多角色、用户级 allow/deny。现改为 `access_control.effective_permissions(db, user)`（含通配与 deny 语义）计算。
- `routers/document_import.py` 新增 `_ensure_target_module(db, user, module)`：校验类型存在、`supported`、并调用 `access_control.has_permission(db, user, permission)` 校验目标模块最终权限（403 带权限键/模块标签）。用于 `/upload` 的 `module` 与 `/reclassify` 的 `module`；未传 module 的原调用保持兼容。
- `services/doc_import/dispatcher.py`：`_ensure_permission(db, user, module)` 改用 `access_control.has_permission(db, user, permission)`，`commit_task` / `undo_task` 传入 db；`retry_failed` 复用 `commit_task` 校验。修复「角色有 document:import 但被用户级 deny 某个模块权限时仍可提交/重试」的口子。
- `services/doc_import/tasks.py`：`create_task` 增加可选 `target_module` 参数存入 `options_json.target_module`；`process_uploaded_task` 在 classification 后仅当 `registry.is_supported(target_module)` 时按目标类型分组映射并置 `detection_source=manual`；不改变默认（空）流程。
- 新增 `GET /api/document-import/tasks/{task_id}/file` 原始文件读取（见 1.4）。

## 3. 新增/修改文件

### 新增
- `frontend/src/components/GlobalDocumentImportDrawer.vue`
- `frontend/src/components/GlobalDocumentImportButton.vue`
- `frontend/src/composables/useDocumentImportAccess.js`
- `frontend/src/utils/documentImportContext.js`
- `frontend/src/utils/documentImportUpload.js`
- `frontend/e2e/document-global.spec.js`
- `frontend/e2e/fixtures/document-global-bom.xlsx`
- `backend/tests/test_document_import_global.py`
- `docs/qa/AI_DOCUMENT_GLOBAL_ENTRY/*.png`（9 张，见第 4 节）
- `docs/reports/AI_DOCUMENT_GLOBAL_ENTRY_REPORT.md`（本报告）

### 修改
- `backend/app/routers/document_import.py`
- `backend/app/services/doc_import/tasks.py`
- `backend/app/services/doc_import/dispatcher.py`
- `frontend/src/layouts/MainLayout.vue`（只加顶栏按钮、挂载抽屉、权限刷新时刷新文档导入 status）
- `frontend/src/views/BusinessCenterTabs.vue`（只加 PageHeader actions 中的全局导入按钮）
- `frontend/src/views/ProductionCenter.vue`（只加头部上下文入口，保持原刷新按钮）
- `frontend/src/views/DocumentImport.vue`
- `frontend/src/views/warehouse/PurchaseOrderEntryWorkspace.vue`
- `frontend/src/views/warehouse/SalesOrderEntryWorkspace.vue`
- `frontend/src/views/warehouse/InboundEntryWorkspace.vue`

未修改：`frontend/src/api/index.js`、`router`、`routes`、`utils/nav.js`、`AccessControl.vue`、`SideNav.vue`、`BomEntryWorkspace.vue`、安装包/构建配置；未新增路由；未改 `SideNav`。

## 4. 测试命令与结果

> 为不污染现有开发库，E2E 使用临时隔离的 SQLite 数据目录（`AI_ERP_DATA_DIR=.tmp-docglobal-e2e/data`，`AI_ERP_SEED_DEMO=1`，`SCHEDULER_ENABLED=0`，`LLM_API_KEY=''`），隔离后端 8001 + Vite 5174（临时配置指向 8001）；测试用临时数据目录与临时配置在验证后已删除。默认 Playwright 配置/端口未改。

### Backend pytest
```
cd backend
python -m pytest tests/test_document_import.py tests/test_document_import_bom.py tests/test_document_import_global.py tests/test_document_recognize.py -q
```
结果：`42 passed in 416.80s`（含新增 `test_document_import_global.py` 3 个用例：最终有效权限 status/目标类型校验、用户级 deny 阻断 commit 与 reclassify 权限校验、原文件下载归属与 document:view 校验）。

### Frontend build
```
cd frontend
npm run build
```
结果：`✓ built in 22.52s`（2495 modules transformed；本机 esbuild 清理系统 Temp 偶发 ACCESS DENIED，设置工作区内 TMP/TEMP 后构建通过；产物为 gitignored dist）。

### 新增 E2E（真实后端，无 mock；模型未配置，走本地规则识别）
```
cd frontend
npx playwright test e2e/document-global.spec.js --config .tmp-docglobal-playwright.config.mjs --trace=off
```
结果：`4 passed (1.2m)`，覆盖：
1. 管理员全局入口可见 → 打开统一导入抽屉 → 销售中心上下文入口预选 `sales_order` → 上传真实销售订单 CSV（真实 `/api/document-import/upload`）→ 任务状态轮询至待确认（`detection_source=manual`）→ 预览（客户/商品匹配标签）→ 原文件接口返回原始字节 + UI 原文件对话框 CSV 预览 → 提交导入/人工确认 → 任务 COMPLETED、销售订单以 `status=draft` 创建（金额校验）→ 映射模板页签展示后端已验证规则 → 历史列表显示已完成。
2. 七个业务中心入口：sales/purchase/inventory/warehouse/production/bom 预选正确类型并可打开；finance 禁用并展示「应收…」原因；warehouse 抽屉展示 inbound 不支持说明；BOM 中心上传真实 `document-global-bom.xlsx` → 预览 → 提交生成 BOM 草稿（`inactive`/`draft`，成功 2 行）→ 重复上传（确认「仍然导入」）→ 提交后按 BOM 编号被拦截失败 2 行 → 删除草稿 BOM（真实 DELETE）→ 点击「重试失败行」成功 2 行（覆盖失败重试闭环）。
3. 采购订单录入工作区：现有 `DocRecognize` 保留，上下文入口预选 `purchase_order`；采购中心上下文上传采购订单 CSV → 匹配供应商/原料 → 提交为 `draft` 采购订单。
4. 权限：`sales01` 全局入口可见；`fin01` 因无可导入财务模块全局入口隐藏且财务中心入口禁用含原因；管理员通过真实 access API 给 `sales02` 设置用户级 deny `document:import` → 全局入口隐藏且直接上传 API 403；改为 deny `sales:manage` → 全局入口可见但销售中心入口禁用并展示 `sales:manage` 原因、`/status` 中 `sales_order.allowed=false`、`quotation/customer.allowed=true`、直接携带 `module=sales_order` 上传 403；测试结束恢复 grants。

### 现有 E2E 兼容性抽样（同一隔离数据库/服务）
```
npx playwright test e2e/role-nav.spec.js --config .tmp-docglobal-playwright.config.mjs --trace=off
→ 2 passed
npx playwright test e2e/navigation-centers.spec.js e2e/mobile-layout.spec.js e2e/hybrid-purchase.spec.js e2e/hybrid-inbound.spec.js --config .tmp-docglobal-playwright.config.mjs --trace=off
→ 8 passed (40.9s)
```
说明：
- `hybrid-sales.spec.js` 的失败是**基线已存在**的 strict mode 冲突：`getByRole('button', { name: '新建销售订单' })` 同时命中 PageHeader 的 `BusinessCenterTabs` action（baseline `SalesCenter.vue` 第 15 行）与 `SalesOrders.vue` 第 712 行自身按钮；这两个按钮在 HEAD 已同时存在，不是本次改动新增（本次只加「智能文档导入」）。未修改该测试或业务文件。
- 一次 `role-nav` 在 `--trace=retain-on-failure` 下出现 Playwright 清理 trace 资源 `ENOENT`（非断言失败），关闭 trace 后 2 passed；该问题与本改动无关。
- 另修复并复验了上下文筛选导致的「上传后任务列表看不到新任务/停止轮询」问题（见 1.4）。
- 未运行完整 43 条现有 E2E 全套（时间成本）；本任务新增 4 条 + 现有相关 10 条（2+8）通过。

### 截图（`docs/qa/AI_DOCUMENT_GLOBAL_ENTRY/`）
1. `01-global-entry.png` — 管理员顶栏全局入口「智能文档导入」
2. `02-business-center-context.png` — 销售中心上下文入口
3. `03-import-preview.png` — 预览数据、匹配标签（往来单位/商品已匹配）、原文件按钮、提交导入
4. `04-import-committed-template.png` — 提交完成后的映射模板（服务端已验证规则）
5. `05-finance-center-disabled-reason.png` — 财务中心入口禁用并显示后端原因
6. `06-warehouse-context-inbound-note.png` — 仓储中心上下文 + inbound 不支持说明
7. `07-bom-xlsx-preview.png` — BOM 上下文预选 + 真实 XLSX 预览
8. `08-purchase-entry-context.png` — 采购订单录入工作区上下文入口
9. `09-trimmed-account-disabled-context.png` — 用户级 deny `sales:manage` 后销售中心入口禁用原因

## 5. 未完成 / 已知限制（需 lead 协调）

1. **BomEntryWorkspace.vue 入口未改**（按 lead 指示）。请按下节片段整合；BOM 中心的全局上下文入口已可用。
2. `inbound` 在现有 registry 仍为不支持：入库单页面按钮按当前单据类型 `inbound` 显示禁用原因，不伪造批量入库导入；仓储中心主按钮用 `inventory` 并附 inbound 原因。若后续要让入库单批量导入，需要后端先提供支持（不在本次改动范围）。
3. 财务类模块（receivable/payable/bank_statement）后端均不支持直接导入：财务中心入口禁用展示原因，财务角色全局入口隐藏。
4. 生产角色 `production_manager` 虽有 `bom:manage` 但内置角色权限没有 `document:import`，因此其无法打开导入（按钮禁用并展示原因）；未改权限定义（rbac agent 负责）。
5. 现有照片识别 `DocRecognize` 保留，未改 OCR；文档导入用于 Word/Excel/CSV（doc 旧格式仍依赖 LibreOffice 转换器）。
6. 本地「常用模板/最近使用/收藏」是前端 localStorage 偏好（按用户名隔离）；服务端映射模板为已有 `document_import_mapping_rules`，未新增收藏/最近模板表，符合「模板可前端本地仅偏好」。
7. E2E 使用的临时配置/数据目录已删除；仅保留测试 spec、fixture、截图与报告。未 commit/push。

## 6. BomEntryWorkspace.vue 建议整合片段（请 lead/bom-excel-views 合入）

文件：`frontend/src/views/warehouse/BomEntryWorkspace.vue`

1) script 顶部 imports 增加：
```js
import GlobalDocumentImportButton from '../../components/GlobalDocumentImportButton.vue'
```

2) `<template #toolbar>` 中 `data-test="bom-column-settings"` 的按钮附近（例如其后）增加：
```vue
<GlobalDocumentImportButton
  v-if="editable"
  module="bom"
  doc-type="bom"
  center="BOM 工作台"
  source="bom-entry"
  :record-id="currentId || ''"
  :record-no="detail?.bom_no || ''"
  :show-reason="false"
  hide-when-unavailable
/>
```
（`GlobalDocumentImportButton` 会自动读取 `/document-import/status` 并对 `bom` 按最终权限/支持情况显示；它复用同一全局抽屉，无需在本页另挂抽屉。`editable`、`currentId`、`detail` 均已是该文件现有变量。）
