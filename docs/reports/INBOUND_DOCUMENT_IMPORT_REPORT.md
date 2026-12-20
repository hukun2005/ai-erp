# 入库单智能文档导入（P0）与文档导入深度整合审计报告

分支：`feat/permission-aware-tabs-creation-center`（基线 `1aa64a6`，共享工作树；未 commit/push/切分支，未改安装包/Release）。

## 1. 审计结论

### 1.1 原有 `doc_import` registry（改动前）

| module | 标签 | supported | 所需权限 | 写入/校验逻辑（原有） |
| --- | --- | --- | --- | --- |
| customer | 客户管理 | true | customer:manage | 主数据新增/跳过/更新；按名称/电话匹配 |
| supplier | 供应商管理 | true | supplier:manage | 主数据新增/跳过/更新；按名称/电话匹配 |
| product | 商品管理 | true | product:manage | 主数据；`opening_stock` 会经 `apply_stock_change` 写期初库存 |
| inventory | 库存管理 | true | inventory:adjust | 逐行 `apply_stock_change` 写库存流水（期初/盘点），直接改库存；商品必须已存在 |
| purchase_order / sales_order / quotation | 采购/销售/报价 | true | 对应 manage | 按单号分组创建草稿单据；供应商/客户与商品必须已匹配；成品/原料方向校验；金额=数量×单价 |
| bom | 生产管理（BOM） | true | bom:manage | 按成品+BOM 号分组；创建 `inactive`+`audit_status=draft` 的 BOM；子件缺主数据时会自动建原料（既有行为） |
| outbound | 仓库管理（出库单） | false | outbound:manage | 原因：必须关联销售订单并校验库存，使用销售出库页面 |
| return | 退货管理 | false | return:manage | 原因：必须关联原订单行并冲减应收/应付 |
| receivable / payable / bank_statement | 财务 | false | finance:manage / payable:manage / bank:manage | 原因：由订单/核销推导或需专用银行对账导入 |
| employee | 人员管理 | false | user:manage | 原因：没有员工主数据模块 |
| **inbound** | **仓库管理（入库单）** | **false** | inbound:manage | 原原因：「入库单必须关联采购订单或仓库库位，首期请使用入库单页面或照片识别建单」；`fields={}` |

`_ensure_permission` / `/status.allowed` 已是最终有效权限口径（角色模板+多角色+用户级 allow/deny，`access_control.effective_permissions` / `has_permission`）；`/upload?module=` 与 `/reclassify` 通过 `_ensure_target_module` 检查 supported + 模块权限；`supported=false` 时 dispatcher 直接 `DispatchError`。分类器 `CLASSIFY_KEYWORDS["inbound"]` 原本只有「入库单/入库/收货单/到货单」，且 `_structure_score` 没有 inbound 分支（只有通用 +0.1），在含供应商、数量、单价的常见表格中会输给 product / purchase_order；`送货单` 原在 outbound 关键词里。前端 `documentImportContext.warehouse.noteModules=['inbound']`，`DocumentImport.vue` 对 `!supported` 的 note 展示「暂不支持…」；`DOC_IMPORT_CENTER_CONTEXTS` 没有可预选 `inbound` 的上下文；`moduleAvailability` 只检查模块 `allowed`，没有同时要求 `document:import`。

### 1.2 Inbound 模型 / 路由 / 服务的真实字段与规则

- `InboundOrder`：`inbound_no`(unique)、`purchase_order_id`(**可空**)、`supplier_id`、`warehouse_id`(**必填**)、`location_id`(**可空**)、`status`(draft/confirmed/cancelled)、`receipt_date`、`total_amount`、`remark`、`photo_path/photo_name/photo_paths`、`ocr_status`、`ocr_raw`、`created_by`(数据归属：`apply_owner_scope` / `ensure_owner`)、`confirmed_at`、`cancelled_at`。
- **没有** `inbound_type` 列，也**没有** `handler/经办人` 列；`created_by` 是当前登录账号并参与数据范围/归属校验，不能用文件里的经办人覆盖。
- `InboundItem`：`product_id`、`quantity`(基本单位整数)、`transaction_qty`、`unit`、`unit_factor`、`unit_price`、`amount`、`tax_rate`、`batch_no`、`production_date`、`expiry_date`、`remark`。
- `POST /api/inbounds`（`inbound:manage`）：供应商必须存在；`_validate_purchase_link` 在关联采购订单时校验订单存在/未取消、供应商一致、所有商品在订单明细内；`_build_items` 要求至少一行、商品必须是 `raw_material`、启用批次管理的商品必须填批次号、`units.to_base` 做交易单位→基本单位换算（换算后必须整数，否则拒绝）；`amount=round(transaction_qty*unit_price,2)`，`receipt_date` 缺省为当前时间；新建固定 `status=draft`，**不写库存**。
- `POST /api/inbounds/{id}/status`（`inbound:manage`）：只有 draft 可 confirm；confirm 时才逐行 `apply_stock_change(..., "in", item.quantity, ...)`、写 `confirmed_at`、建采购追溯链接和 IQC；inbound 不改采购订单状态（由 receipt status 汇总）；取消已确认单才反向冲库存。`DELETE` 只允许 draft。
- 因此：入库单具备「安全的草稿创建入口」，可复用现有模型、单位换算、采购关联校验与草稿生命周期，无需改 Inbound API 或入库核心规则。

## 2. 本次实现

### 2.1 后端 `doc_import`

- `registry.py`
  - `inbound`：`label="入库单"`、`supported=True`、`permission="inbound:manage"`、`entity="InboundOrder"`，清空 reason。
  - 表头字段（信息区「标签：值」，除备注外也允许作为平铺 CSV 的列）：`inbound_no`(入库单号可选)、`inbound_type`(入库类型)、`supplier_name`、`purchase_order_no`(关联采购订单可选)、`warehouse_name`、`receipt_date`、`handler`(经办人)、`remark`(单据备注，`context_only`)。
  - 明细字段（`item=true`）：`item.sku`、`item.product_name`、`item.spec`、`item.unit`、`item.quantity`(number, 必填)、`item.unit_price`(float, 必填)、`item.tax_rate`、`item.batch_no`、`item.production_date`、`item.expiry_date`、`item.remark`（明细备注最多 200 字符，`normalize.py` 补充）。
  - `ALIASES`：inbound 表头与明细的中英文别名（入库数量/实收数量/批次/批号/生产日期/有效期至/进项税率等）；`CONTEXT_ALIASES["inbound"]` 复用同一套表头别名；表内「备注」列归 `item.remark`，信息区「备注」归单据备注。
  - `CLASSIFY_KEYWORDS["inbound"]` 增加「采购入库 / 送货 / 收料单 / 入库通知单」等；`outbound` 移除「送货单」（入库单据语义）。
- `classifier.py`：新增 inbound 结构打分（明细列 + 入库/收货/到货/送货/收料 + 供应商 + 采购单引用；盘点/销售订单为负向）；与 product/purchase_order 分数接近时，带入库特征优先 inbound；现有 customer/supplier/product 平局逻辑保持在其后，不影响原先可识别类型。
- `matching.py`：`apply_match("inbound")` 返回 `partner`（复用 `match_supplier`）、`product`（复用 `match_product`，sku/name/spec/unit）、`warehouse`（复用 `match_warehouse`，名称或编码精确匹配，返回 entity_id/name/code/is_active）、`purchase_order`（新增 `match_purchase_order`，按采购订单号精确匹配）。**不创建任何主数据**。
- `validation.py`：`validate_row` 增加 inbound 分支 `_validate_inbound`：
  - 供应商/商品必须 `matched`（冲突/未匹配为 error，提示不会自动创建）；商品必须是原料；启用批次管理的商品必须有批次号；
  - 入库仓库必填、存在且启用（停用/不存在均 error）；
  - 数量必填且 >0，`units.to_base` 校验单位属于该商品单位组/未配置单位组只能用基本单位/换算后基本单位数量必须为整数；单价必填且 ≥0；税率 0~100；
  - 有效期早于生产日期/入库日期给 warning；
  - 关联采购订单时必须存在、未取消、供应商与订单一致、商品在订单明细中（与 `_validate_purchase_link` 同口径）；
  - 入库单号 ≤40 字符且不得与已有 `InboundOrder.inbound_no` 重复（error）；
  - `inbound_type`/`handler` 存在时给出一条 warning，明确「模型无独立字段，按原文留存在识别信息，不改变状态/创建人/库存」；
  - `duplicate_key("inbound")` = `入库单号|SKU或名称|批次号`，同一文件内重复行 error。
- `tasks.py`：`_build_rows` 对 inbound 做同入库单号分组的表头一致性校验（同一单号下供应商/仓库/关联采购订单/入库日期不一致 → error，提示拆单号）。`_map_context` 走 `CONTEXT_ALIASES["inbound"]`。其余解析、分类、预览、任务快照、原文件、报告、重试、`process_task_by_id` 完全沿用。
- `dispatcher.py`：
  - `_group_inbound_rows(task)`：按 `inbound_no` 分组成草稿，未填单号的整个任务作为一张入库单（一张送货单多行明细 → 一张草稿）。
  - `_commit_inbound_group`：校验供应商/仓库/停用/采购订单关联（同 `_validate_purchase_link`），显式入库单号存在 → `DispatchError("入库单号 ... 已存在")`，未填则 `gen_order_no(db, InboundOrder, "RK", field="inbound_no")`；按现有 `units.to_base` 换算，`amount=round(transaction_qty*unit_price,2)`、`total_amount=round(sum,2)`；创建 `InboundOrder(status="draft", created_by=task.username, location_id=None, purchase_order_id=已匹配订单id或None, receipt_date=..., remark=..., ocr_status="manual", ocr_raw=来源任务/文件名+入库类型+经办人)` 与 `InboundItem` 快照（quantity 基本单位整数、transaction_qty、unit、unit_factor、unit_price、amount、tax_rate、batch_no、production_date、expiry_date、remark）。
  - **不调用 `apply_stock_change`、不写 StockLog/StockBalance、不调用 confirm、不改采购订单状态**；`location_id=None` 与手工新建接口一致（确认时按现有服务默认库位）。
  - 行结果 `entity_type="InboundOrder"`、`entity_id`、`entity_no=inbound_no`、`action="create_draft"`；多行明细共用同一草稿的实体链接。
  - `commit_task` 新增 inbound 分组分支（按入库单 savepoint，一张失败不影响其他单）；`undo_task` 支持 `InboundOrder create_draft`，并修复多行共用草稿撤销时后续行仍停在 imported 的问题（同一草稿只删一次，其余行同步 skipped）；
  - 幂等/防重：保留「COMPLETED/PARTIALLY_COMPLETED 不再提交、IMPORTING 拒绝、重复文件按 SHA256 提示」；在 `commit_task` 增加原子状态抢占 `UPDATE document_import_tasks SET status='IMPORTING' WHERE id=? AND status IN ('PREVIEW_READY','FAILED')`，并发/陈旧读到的第二次提交被拒绝，不会重复建草稿；显式入库单号同时受唯一索引保护；预览阶段已拦截重复单号。
- `routers/document_import.py`：无需新增接口；`/status` 自动返回 inbound 字段/权限/allowed；`/upload`、`/reclassify`、`/commit`、`/retry`、`/undo` 的最终权限检查对 inbound 直接生效（未修改本文件）。

### 2.2 前端

- `utils/documentImportContext.js`：`warehouse` 上下文保留库存管理预选与 `noteModules:['inbound']`（不破坏原仓储中心入口与既有测试），note 文案由 `DocumentImport.vue` 按后端 `supported/allowed` 动态生成；新增 `inbound`（`center=入库单, module=inbound, source=inbound-entry`）与 `warehouse_inbound`（`center=仓储中心, module=inbound, source=warehouse-inbound`）两个预选 `inbound` 的上下文。创建中心 `BusinessCreationCenter.openImportDrawer` 现在可直接传 `module=inbound`（action.importModuleDocType）打开同一抽屉。
- `composables/useDocumentImportAccess.js`：`moduleAvailability` 增加 `document:import` 最终权限检查，无该权限时禁用上下文按钮并给出明确原因（此前仓管角色有 inbound:manage 但无 document:import 时按钮仍显示可点）。
- `views/DocumentImport.vue`：`contextNotes` 改为按 `status.supported/allowed` 生成（支持且允许 → 「也支持文档导入，可在目标业务类型中选择」；支持但无权限 → 缺少权限原因；不支持 → 原原因）；入库单匹配标签显示「供应商」而非「往来单位」，并展示仓库编码与「采购订单：已匹配/未匹配」；提交导入弹窗对 inbound 增加醒目提示「只创建入库单草稿，不确认、不入库、不改库存…」（`data-testid="document-import-inbound-draft-hint"`）；副标题补充入库单。
- `GlobalDocumentImportButton.vue` / `GlobalDocumentImportDrawer.vue`：无需修改（自动按 status 决定 inbound 可用并复用上传/预览/提交全流程）。`MainLayout` / `BusinessCenterTabs` / 创建中心文件均未改。

## 3. 修改 / 新增文件

修改：
- `backend/app/services/doc_import/registry.py`
- `backend/app/services/doc_import/classifier.py`
- `backend/app/services/doc_import/matching.py`
- `backend/app/services/doc_import/validation.py`
- `backend/app/services/doc_import/normalize.py`
- `backend/app/services/doc_import/tasks.py`
- `backend/app/services/doc_import/dispatcher.py`
- `backend/tests/test_document_import_global.py`（原「入库单不支持→400」断言改为：入库单已支持，但无 inbound:manage 的销售账号指定 module=inbound → 403 且 detail 含 inbound:manage）
- `frontend/src/utils/documentImportContext.js`
- `frontend/src/composables/useDocumentImportAccess.js`
- `frontend/src/views/DocumentImport.vue`

新增：
- `backend/tests/test_document_import_inbound.py`（9 个用例）
- `frontend/e2e/document-inbound.spec.js`（3 个用例）
- `frontend/e2e/fixtures/document-inbound.xlsx`（真实 XLSX 测试夹具）
- `docs/qa/PERMISSION_AWARE_CREATION/inbound-import-*.png`（12 张截图）
- `docs/reports/INBOUND_DOCUMENT_IMPORT_REPORT.md`（本报告）

未修改：`routers/document_import.py`、`routers/inbounds.py`、`services/stock.py`、Inbound 模型/schema、`access_control.py`/`permissions.py`、`MainLayout`/tabs/nav、`BusinessCenterTabs`、创建中心组件、`GlobalDocumentImportButton.vue`、`GlobalDocumentImportDrawer.vue`、安装包/Release。

## 4. 验证

### 4.1 Backend pytest（真实 CSV + openpyxl 生成 XLSX；临时 SQLite；无 LLM）

```
cd backend
python -m pytest tests/test_document_import_inbound.py tests/test_document_import_global.py tests/test_document_import_bom.py tests/test_document_import.py -q
```

结果：`27 passed in 219.32s`（9 个新增 inbound 用例 + 原 document_import / bom / global 回归）。另跑 `tests/test_creation_center_registry.py`：`7 passed`（inbound `importSupported=True` 后，创建中心的 inbound `import_allowed` 仍与最终有效权限一致）。

`test_document_import_inbound.py` 覆盖：
1. 分类：`入库单/采购入库单/送货单/到货单` 的 inbound 优先（不被 product/purchase_order 抢走）；outbound 不再含送货单。
2. XLSX 全链路：自动分类 `inbound` → 表头信息/明细映射 → 供应商/原料/仓库匹配 → 校验 → 人工确认（warning 行）→ 真实 `InboundOrder` 草稿（status=draft/confirmed_at=None、inbound_no、日期、remark、ocr_raw 来源、total_amount=462、item 基本单位/交易单位/批次/日期/备注、行→草稿 entity 关联）→ **StockBalance/Product.stock_qty/StockLog 前后完全一致** → `/api/inbounds/{id}` 详情与列表可查 → 重复提交 400「已经导入完成」且无第二张 → 原文件/报告可用 → 同文件再次上传返回 `duplicates`（不悄悄新建）→ 允许重复后预览「入库单号 ... 已存在」标错、提交被拦截、库存/草稿不变。
3. CSV 多行：真实 CSV（单格「标签：值」表头 + 明细）→ 自动分类 inbound → 两行同单号合成一张草稿（2 条明细、B01/B02 批次、total 308、库存不变）→ undo 删除草稿（两行都 skipped、任务 CANCELLED）。
4. 未匹配主数据：不存在供应商/商品/仓库 → 预览 error + 提交 0 成功 → Supplier/Product/Warehouse 数量不变（**不自动创建**）；补齐主数据后 `/validate` → 可提交草稿。
5. 采购订单关联：存在且匹配 → 草稿 `purchase_order_id` 写入、采购订单仍 draft/明细不变；订单不存在/已取消/供应商不一致/商品不在订单明细 → 各自 error，不建草稿。
6. 数量/单位/批次/物料类型校验：数量 ≤0、缺单价、成品入库、未配置单位组用「箱」、批次管理商品缺批次、换算后基本单位非整数 → 逐条 error，直接提交不建单。
7. 同入库单号两个任务：先提交成功，后提交按单号存在失败 → 删除首张草稿（真实 DELETE API）→ 重试失败行成功（复用 validate_again + retry）。
8. 最终权限：warehouse 角色有 inbound:manage+document:import → status.allowed=True、上传/提交成功（created_by=wh_inbound）；sales 角色无 inbound:manage → status.allowed=False、module=inbound 上传 403（detail 含 inbound:manage）、不传 module 自动识别后提交仍 403、把客户任务 reclassify→inbound 403 且模块不变；用户级 allow inbound:manage 生效；先上传后用户级 deny inbound:manage → 提交 403 且无草稿；用户级 deny document:import → 上传 403。
9. 幂等：脱离会话的旧 PREVIEW_READY 对象在另一会话成功提交后，再次 `commit_task` 被原子状态抢占拒绝（「请勿重复提交」），草稿仍只有 1 张。

### 4.2 Frontend E2E（真实后端 + 真实 Vite，无 mock；临时隔离 SQLite + 端口 8018/5188；Playwright trace off）

临时配置（`frontend/.tmp-inbound-playwright.config.mjs` / `.tmp-inbound-vite.config.mjs`，验证后删除）使用全新临时 `AI_ERP_DATA_DIR`、`AI_ERP_SEED_DEMO=1`、`SCHEDULER_ENABLED=0`、`LLM_API_KEY=''`。

```
cd frontend
npx playwright test --config .tmp-inbound-playwright.config.mjs --trace=off
→ 3 passed (52.9s)
```

用例：
1. **全局入口选入库单（XLSX）**：admin 顶栏「智能文档导入」→ 目标业务类型选「入库单」→ 上传真实 `document-inbound.xlsx`（两行 RM-1001/RM-2001）→ 自动解析/预览（供应商/商品/仓库已匹配、入库单号/供应商/仓库可见）→ 「提交导入」弹窗有草稿提示 → 人工确认 → 任务 COMPLETED（成功 2）；API 验证 `/api/inbounds` 出现唯一草稿：status=draft、confirmed_at=null、purchase_order_id=null、total=710、两条明细及批次/日期、ocr_raw 含入库类型/经办人；RM-1001/RM-2001 的 stock_qty 前后不变；入库单页面搜索并打开「详情」可查草稿明细与「确认入库」按钮；再次上传同一文件 → 「发现重复文件」弹窗（截图）→ 点「仍然导入」→ 预览两行均因「入库单号 RK-E2E-INB-001 已存在」标错、提交按钮禁用、入库单仍只有 1 张。
2. **上下文预选 `module=inbound`（CSV）**：仓储中心入口仍可用且 note 显示「入库单也支持文档导入，可在目标业务类型中选择」（不再出现「暂不支持」）；模拟 `GlobalDocumentImportButton module="inbound"` 触发 `erp:document-import-open` → 抽屉预选入库单 → 上传真实 CSV（带时间戳单号）→ 预览匹配 → 确认草稿 → 草稿详情（1 条明细、数量 3、金额 126）→ 库存不变。
3. **权限**：`sales01`（有 document:import、无 inbound:manage）→ `/status` inbound supported=true/allowed=false；打开目标下拉不含入库单（截图）；页面内直传 `module=inbound` → 403 且 detail 含 inbound:manage/入库单；`wh01`（warehouse 模板无 document:import）→ 顶栏全局入口隐藏，派发打开事件不会显示抽屉，直传上传 403 且 detail 含 document:import。

现有全局 E2E 兼容抽样（同一临时隔离后端/前端配置，未改 `document-global.spec.js`）：

```
npx playwright test e2e/document-global.spec.js --config .tmp-inbound-playwright.config.mjs --trace=off -g "七个业务中心上下文入口"
→ 1 passed (44.4s)
```

说明：该旧用例跑完会重拍 `docs/qa/AI_DOCUMENT_GLOBAL_ENTRY/` 下的 05/06/07 三张旧截图（数值/时间戳变化），为保持共享工作树只含本任务改动，已用 `git checkout --` 恢复这三张旧截图到基线；旧截图 `06-warehouse-context-inbound-note.png` 仍描述旧的「inbound 不支持」状态，需 lead 决定是否让旧 E2E 负责人重拍。

### 4.3 截图（`docs/qa/PERMISSION_AWARE_CREATION/`）

- `inbound-import-01-global-select-inbound.png` — 全局抽屉目标类型下拉：入库单可选/已选
- `inbound-import-02-preview.png` — XLSX 预览：供应商/商品/仓库匹配、明细列
- `inbound-import-03-confirm-dialog.png` — 提交导入弹窗：只创建草稿、不确认/不入库/不改库存提示
- `inbound-import-04-committed.png` — 提交成功后：成功 2 行、已导入 2
- `inbound-import-05-draft-detail.png` — 入库单页面草稿详情：草稿、两条明细、确认入库按钮
- `inbound-import-06-duplicate-file-dialog.png` — 重复文件「发现重复文件」弹窗
- `inbound-import-07-duplicate-inbound-blocked.png` — 重复入库单号：两行错误、提交按钮禁用
- `inbound-import-08-csv-preview.png` — 上下文预选 inbound 的 CSV 预览（供应商/商品/仓库已匹配）
- `inbound-import-08b-csv-confirm-dialog.png` — CSV 的提交确认弹窗（草稿提示）
- `inbound-import-09-csv-committed.png` — CSV 提交完成
- `inbound-import-10-sales-no-inbound-option.png` — sales01 目标下拉不含入库单
- `inbound-import-11-wh01-entry-hidden.png` — wh01 无 document:import：全局入口隐藏

## 5. 已知限制（如实说明）

1. **入库类型 / 经办人不落独立列**：`InboundOrder` 没有这两个字段。本次仅按原文写入 `ocr_raw`（「来源：智能文档导入（任务…，文件…）/ 入库类型：… / 经办人：…」）并在预览给 warning；不参与业务逻辑、不改变状态/库存，`created_by` 始终是导入账号（数据归属安全，避免文件伪造归属）。`ocr_status="manual"`（入库页面「识别方式」显示手工录入；原照片识别链路未改）。
2. **库位不参与映射**：`location_id=None`，与手工新建 API 的默认一致；确认入库时由现有入库服务按仓库默认库位落账。若要指定库位，需另加库位字段与校验（本次未做）。
3. **未匹配主数据不自动创建**：供应商/商品/仓库必须已存在且匹配；未匹配行是 error，不可提交；需先导入/新建主数据，再编辑行或重新校验。与 BOM 的自动建原料不同（入库口径更严）。
4. **单号策略**：不填入库单号时每次提交按现有 `gen_order_no` 生成新的 RK 单号（不同文件/不同任务无法靠单号去重）；需要业务去重时请保留文件中的入库单号（显式单号重复会在预览和提交双重拦截）。重复文件检测沿用「同用户 + 同 SHA256 + 非 CANCELLED 任务」提示。
5. **确认/过账边界**：导入只创建 draft；超收策略、IQC、库存过账、采购收货状态、批次/效期校验都在原 `POST /api/inbounds/{id}/status` confirm 链路（本次未改）。导入时的采购关联校验只做草稿安全约束（与新建接口相同），不做 confirm 时的超收拦截。
6. **多组混合导入**：同一任务按入库单号分组，每张入库单一个 savepoint；一组失败只影响该组行；`retry` 走现有 `validate_again` + `commit_task`（会先重匹配再提交）；已成功行的重试只针对失败行。
7. **审计日志（既有问题，非本次引入）**：真实 SQLite 启动时 `database.py` 会创建 audit_logs「禁止 UPDATE/DELETE」触发器，而 `audit.record()` 先 `db.flush()` 插入再回写 hash → SQLAlchemy 发出 UPDATE 被触发器拒绝（uvicorn 日志出现「写入审计日志失败」，`record()` 捕获异常不影响业务响应）。`audit.py` / `database.py` 不在本次允许修改范围且为基线问题，未改；建议 lead 另开修复（插入前计算 hash 或同一 INSERT 写入 hash）。本次入库导入提交/重试路由仍照常调用 `record()`，未绕过现有审计调用。
8. **旧截图/旧测试**：`frontend/e2e/document-global.spec.js` 未改（不在允许编辑清单）；其 warehouse 断言依赖的 note 文本现在由动态状态生成，仍含「入库单」且仍匹配 `toContainText('入库单')`，不会出现「暂不支持」；但该旧用例会把旧目录 `docs/qa/AI_DOCUMENT_GLOBAL_ENTRY/06-warehouse-context-inbound-note.png` 重拍为新的正向提示，本次未重跑/未替换旧截图（旧截图内容已过时，请 lead 决定是否重拍）。`backend/tests/test_document_import_global.py` 已按新行为更新（403 权限拒绝），其余回归未改。
9. 前端 `DocumentImport.vue` 的预览列较多时（入库单表头字段多）会出现横向滚动，属现有表格布局行为，未改布局。

## 6. 备注

- 验证用的临时 Playwright/Vite 配置、测试日志与临时数据目录已清理，不进入工作树交付。
- E2E 运行时同时存在其他 agent 对共享工作树（创建中心/tabs 等）的修改；本次 3 条 E2E 与 backend 回归在该共享工作树通过。
