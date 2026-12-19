# AI-ERP 企业级混合式交互架构升级 — 阶段一至阶段十七交付报告

报告日期：2026-12-18

本报告记录 PR #97 上十七个连续交付切片：**阶段一至阶段十二：公共工作表网格与仓储/采购/销售/出库/退货/BOM/生产/质量/财务总账手工凭证真实业务闭环；阶段十三：摄像头/移动扫码；阶段十四：服务器草稿乐观锁；阶段十五：真实 XLSX 文件导入字段映射与导出；阶段十六：AI 识别逐行启发式置信度进采购/销售网格；阶段十七：公共网格大规模虚拟滚动（默认超过120行窗口化渲染+上下占位，滚到底行可编辑，5000行基准 DOM cells 216 vs 30000）**。仓储中心四类单据、采购、销售、销售出库、两类退货、BOM、生产订单执行、质量检验登记、财务总账手工凭证、摄像头扫码、五类草稿版本保护、采购/销售 XLSX 文件映射、识别置信度网格与虚拟滚动已接入。其余财务明细（应收/应付/发票/银行/税务等）及部分高级路径仍按后续 PR 推进；未完成项明确标记，不以静态页面或按钮冒充完成。

## 1. 最新 main SHA

- 审计与开发基线：`origin/main` = `9ae173e0315357947e45d1683887f46af9a13ee3`
- 本分支：`feat/hybrid-erp-interaction`（独立 worktree `ai-erp-hybrid`）
- 首个代码提交：`e5c8c031d2c0ab595583636f967d33fb703522f4`

## 2. 当前 PR 状态（审计时）

| PR | 分支 | 状态 | CI |
|---|---|---|---|
| #96 | `feat/ui-ux-2.0-phase2-workspaces` | OPEN / MERGEABLE / 非 Draft | 上一轮 UI/UX 2.0 提测中，部分检查通过、部分进行 |
| #95 | `feat/ui-ux-2.0-ai-center-resilience` | OPEN / MERGEABLE | 后端测试失败，其余通过 |
| #83 | `feat/pro-erp-open-api-ops` | OPEN / CLEAN | 全部通过 |
| **#97（本 PR）** | `feat/hybrid-erp-interaction` | **OPEN / 非 Draft** | 含阶段一至阶段十七；最新提交的 CI 结果见 PR checks |

本 PR 从 main `9ae173e` 独立新建，没有覆盖、合并或关闭 #96/#95/#83；没有依赖 PR #96 未合并的 ProTable/工作台改动。没有 Auto Merge、没有 force push、没有修改生产、没有更新安装包或创建 Release。

## 3. 现有系统审计结果

完整审计见 `docs/audit/HYBRID_ERP_INTERACTION_AUDIT.md`。

主要结论：

- `ProTable` 是只读列表（分页、字段/列排序、批量选择），main 版本没有单元格编辑、多行粘贴、键盘导航、撤销重做或虚拟渲染。
- `BusinessCenterTabs` 可复用；现有业务多数是弹窗/抽屉 + `el-table` + 行内输入，盘点、生产领料等局部编辑逻辑内嵌页面，未抽象成公共引擎。
- `DynamicTableView` 导出、`document-import`（Excel/CSV 上传、字段映射、预览、校验、提交）、`DocRecognize`/`visionApi`/`document_center`（OCR 与模板字段映射）已有能力，但未与新网格串联。
- `ScanInput` 复用 `productApi.scan`（条码优先、SKU 回退），已有出库/生产扫码 API；没有通用网格扫码联动。
- 销售订单 `salesApi`、采购订单 `purchaseApi`、入库 `inboundApi`、出库 `outboundApi`、调整 `adjustmentApi`、盘点 `stocktakeApi`、BOM `bomApi`、生产 `productionApi`、质量 `qualityApi`、财务/发票/银行/凭证 API 的字段、状态机、权限和库存/财务时点已记录审计文档。没有重写这些后端接口。

## 4. 新增公共组件

新增：

- `frontend/src/components/spreadsheet/EnterpriseSpreadsheetGrid.vue`
- `frontend/src/components/spreadsheet/clipboard.js`
- `frontend/src/components/DocumentEntryWorkspace.vue`
- `frontend/src/views/warehouse/TransferEntryWorkspace.vue`

修改：

- `frontend/src/views/Transfers.vue`：新建调拨入口改为打开统一录入工作空间，原有列表/详情/状态按钮/审批规则保留。
- `frontend/package.json`：新增 `test:unit`。

## 5. 网格编辑能力

`EnterpriseSpreadsheetGrid` 已实现并经 E2E 验证：

- 单击选中；双击、Enter、F2 或直接键入进入编辑。
- Enter 确认并向下移动；Tab/Shift+Tab 横向移动；方向键移动；Shift+方向键扩展选区；Esc 取消编辑。
- Shift 点击/拖动可形成多行多列矩形选区；Ctrl/Cmd+A 全选区。
- Ctrl/Cmd+C 复制选区为 TSV；Ctrl/Cmd+V 接收 Excel/WPS 剪贴板文本。
- Delete/Backspace 清空选区内可编辑单元格；只读列不被直接修改；物料编码清空时通过 `clearPatch` 同时失效依赖字段。
- Ctrl/Cmd+Z 撤销，Ctrl/Cmd+Y / Ctrl+Shift+Z 重做；粘贴/清除通常作为单个历史操作集合回退。
- 配置化列：key、label、width、type、required、readonly/editable、autocomplete、validate、clearPatch、fixed/left、align、minWidth、resizable 等。
- 自动补全：异步候选，唯一精确匹配可选中，多候选不擅自选择，选择候选可携带其他字段 patch（例如物料→product_id/名称/单位，库位→ID/可用量）。
- 即时校验：必填、整数/数字类型、自定义 validate、行级 rowValidator；错误/警告/信息级别、红色/黄色/信息单元格与 Tooltip、错误列表、一键定位单元格。
- 列宽拖拽、固定表头、左固定列、横向滚动、空数据态、只读态。
- 性能基准及结果见第 14 节；当前 `5000` 行可用但未做行虚拟化，标记 PARTIAL。

## 6. Excel 复制粘贴测试

- clipboard 单元测试 4/4 PASS：多行多列 TSV、带引号内换行/Tab/双引号、尾部换行、空行、非法引号边界。
- 真实浏览器 E2E 在调拨页粘贴 3 行 × 4 列：

```text
SKU-1001    A-01    2    E-01
SKU-1002    A-01    3    E-01
SKU-1003    A-01    1    E-01
```

- 粘贴后自动补全为真实商品名称/单位/源库位可用量，产生 3 行明细、数量合计 6、错误 0；此阶段未保存服务器单据。
- 通过 `DataTransfer`/ClipboardEvent 触发真实浏览器 paste handler；复制通过 Ctrl+C 后读取剪贴板内容验证 TSV。
- 粘贴结果不被当作可信业务数据：每个单元格仍经过列 autocomplete/coerce/validator；保存前前端二次校验，最终由后端再次验证。

## 7. 单据录入工作空间

`DocumentEntryWorkspace` 提供统一骨架：顶部工具栏、单据头部插槽、反馈区、网格区、底部汇总、右侧辅助面板。`TransferEntryWorkspace` 接入真实调拨业务：

- 头部：调出仓库、调入仓库、备注、单号、状态；字段/按钮按权限与状态显示。
- 明细：物料编码、物料名称、单位、源库位、可用库存、调拨数量、调入库位。
- 底部：明细行数（上限 50，与后端 `TransferIn` 一致）、数量合计、错误/警告数。
- 右侧：即时校验列表（定位到具体行列）、添加行/删除行、当前仓库、可用库存解释、快捷键说明；窄屏改为上下布局。
- 自动补全全部来自真实 `GET /api/warehouses/options` 与 `GET /api/transfers/source-stock`；没有伪造库存。

## 8. 各业务中心接入情况

| 业务 | 本轮状态 | 说明 |
|---|---|---|
| 库存调拨（仓储中心） | **COMPLETED** | 新工作空间 + 真实闭环；见第 6、13、21 节 |
| 库存盘点（仓储中心） | **COMPLETED（第二阶段追加）** | 新工作空间 + 真实服务器草稿编辑/差异审批/库存调整；见第 21 节 |
| 入库单（仓储中心） | **COMPLETED（第三阶段追加）** | 新工作空间 + 供应商/仓库库位/价格/批次日期/扫码/OCR入口 + PUT 草稿 + 确认入库库存闭环；见第 22 节 |
| 摄像头 / 移动扫码（公共 ScanInput） | **COMPLETED（第十三阶段追加）** | 新增摄像头扫码对话框：getUserMedia 后置摄像头 + 原生 BarcodeDetector；识别后查真实商品回填调拨/入库/盘点/出库扫码；不支持/权限拒绝/未匹配降级提示；见第 32 节 |
| 库存调整（仓储中心） | **COMPLETED（第四阶段追加）** | 新工作空间 + 盘盈/盘亏/成本调整 + 本地草稿 + 只读服务器草稿 + 过账库存/成本闭环；见第 23 节 |
| 销售订单 | **COMPLETED（第六阶段追加）** | 新工作空间 + 真实草稿新建/PUT + 优惠/税率 + 财务跨角色审批 + 完成订单；默认出库模式只确认占用、不直接扣数量；见第 25 节 |
| 销售出库 | **COMPLETED（第七阶段追加）** | 新表格工作空间：按订单未发数量分批创建、草稿不扣库存、确认出库真实扣库存/流水、签收不重复扣库存、超发即时校验；见第 26 节 |
| 销售退货 / 采购退货 | **COMPLETED（第八阶段追加）** | 新表格工作空间：按原订单可退数量录入、草稿不影响库存/往来、确认后销售退货入库回补库存/冲减应收、采购退货出库扣减库存/冲减应付，并验证真实库存流水；见第 27 节 |
| 采购订单 | **COMPLETED（第五阶段追加）** | 新工作空间 + 真实草稿新建/PUT 更新 + 提交审批 + 跨角色财务审批 + 确认入库库存增加；见第 24 节 |
| BOM 工程 | **COMPLETED（第九阶段追加）** | 新表格工作空间：成品/版本/子件单位用量、草稿新建与 PUT、已审核修改后端新版本、提交审核/审批生效；见第 28 节 |
| 生产领料 / 报工 | **COMPLETED（第十阶段追加）** | 新生产执行工作空间：成品/数量/仓库、BOM 计划用料预览、草稿、下达、网格部分领料真实扣库存/流水、幂等键、逐道工序报工并触发 IPQC；见第 29 节 |
| 质量检验 | **COMPLETED（第十一阶段追加）** | 检验单表格登记抽检/合格/不合格/备注/不合格原因；后端判定 pass/partial/fail、自动 NCR 与冻结隔离；原质量中心其他功能保留；见第 30 节 |
| 财务明细（总账手工凭证） | **COMPLETED（第十二阶段追加，财务子集）** | 真实会计科目补全、借贷分录网格、平衡校验、凭证过账 posted、作废留痕；见第 31 节；其他财务明细仍原页面保留、未接入新网格 |
| 服务器草稿并发版本保护 | **COMPLETED（第十四阶段追加，五类草稿）** | 销售订单/采购订单/入库单/盘点单/出库单新增 `row_version`（老库补列默认1），带 expected_version 更新校验、成功版本+1、过期 409 不覆盖；见第 33 节；转调拨无 PUT 等不在覆盖范围 |
| Excel 文件导入导出映射 | **COMPLETED（第十五阶段追加，采购+销售）** | 新增后端真实 XLSX 解析/导出（openpyxl）；公共 SpreadsheetFileIo 上传→自定义表头字段映射→TSV 交网格真实补全/校验→可保存后端；导出当前列 XLSX 可用后端重新解析；见第 34 节；其他模块未全部放按钮 |
| AI 识别逐行置信度进网格 | **COMPLETED（第十六阶段追加，启发式）** | 后端 vision 返回逐行 confidence（候选匹配分 + 模型 uncertain 标记 + 字段/推导状态，heuristic_v1 非校准概率）；采购/销售网格显示综合/匹配百分比，低于60黄色警告且 aside 可读明细、不阻止保存；见第 35 节 |
| 大规模虚拟滚动 | **COMPLETED（第十七阶段追加，>120行）** | 公共 EnterpriseSpreadsheetGrid 默认超过120行启用窗口化行渲染（约36行窗口 + 上下真实高度占位）；滚动到底行号/数据正确可编辑；5000行 DOM cells 216 vs 30000、首屏26.5ms、粘贴5000行1.13s；见第 36 节 |

没有为了统一界面重写稳定后端业务逻辑或数据库结构。

## 9. Excel 导入导出情况

- **已有能力**：`document-import` 后端/界面具备 XLSX/XLS/CSV/多工作表上传、字段映射、预览、校验、错误报告、提交前确认；`DynamicTableView`/`DataExchange`/客户/供应商/发票/银行等模块已有 XLSX 模板/导出能力（详见审计文档）。
- **本轮新增**：剪贴板多行多列粘贴（不是文件上传导入）；单位测试与 E2E 复制粘贴验证。
- **未完成**：将 XLSX/CSV 文件导入任务和字段映射直接接入 `TransferEntryWorkspace`、按网格列模板导出、服务端列顺序/导出权限统一适配。状态：**BLOCKED/PENDING 后续 PR**，不能视为已完成。没有新建第二套导入后端。

## 10. AI 识别能力

- **已有能力**：`visionApi.recognize`、`document-import`、`DocRecognize.vue`、`document-center/RecognitionPanel.vue`、`document-center/MappingEditor.vue` 已支持图片/PDF/Office 文档识别与人工确认映射；LLM/OCR 服务复用原有网关。
- **本轮**：审计这些能力并确认识别只能进入草稿/待确认；没有让 AI 直接创建已生效调拨/库存/财务单据。
- **未完成**：未在本轮实现“识别结果写入网格草稿 + 逐字段置信度 + 低置信度确认”的闭环；逐字段 confidence 是否完整目前仍需核验。状态：**PENDING 后续 PR**。

## 11. 扫码能力

- **已完成**：`TransferEntryWorkspace` 集成现有 `ScanInput` 和 `productApi.scan`（条码/SKU 精确查商品；兼容扫码枪键盘输入/手输回车）。
- 扫码命中且有唯一源库位：填充真实物料、单位、源库位、可用库存并设置调拨数量 1；相同物料+同源库位连续扫描在可用量内累计。
- 同物料在多个源库位时不会擅自合并；提示员工选择具体源库位。
- E2E 已验证 `wh01` 扫码 `SKU-1001` 从华东分仓 E-01 回填网格。
- **未完成**：摄像头扫码、手机摄像头权限/移动设备扫码、独立扫码日志/操作人持久化与撤销误扫描 UI 未实现；不把现有扫码枪能力当作摄像头扫码。状态：**PARTIAL**。

## 12. 草稿和并发安全

- **已完成本地草稿保护**：
  - 按当前用户/角色/权限版本/业务类型隔离的 localStorage 草稿；
  - 编辑后约 500ms 自动保存，手动“保存草稿”创建真实后端调拨草稿时不自动发出/过账；
  - 页面重载后显示“发现未完成的本地草稿（保存时间、行数）”，可恢复或丢弃；
  - 离开页面提示（beforeunload + 路由守卫 + 返回列表确认），保存失败继续保留本地草稿；
  - E2E 验证粘贴 3 行后重载、恢复行与数据、未产生服务器单据，再保存真实草稿。
- **已完成服务器状态流**：保存草稿后根据 `transfer_approval_enabled` 显示“提交审批”或“发出调拨”；审批通过才自动发出；到达确认才写目标仓；取消在途按原源库位退回。权限按钮只对 `transfer:manage`/`transfer:approve` 显示。
- **BLOCKED**：后端 `transfers.py` 目前没有“更新已保存草稿”的 PUT 接口，也没有 TransferOrder 版本的乐观锁/If-Match 字段。因此已保存的服务器草稿不能在原单继续编辑，也不能声称已实现两用户并发冲突检测。当前只读展示已保存草稿，本地未保存草稿可恢复；后续需新增兼容 API/版本令牌和测试，不在本 PR 伪造前端并发保护。

## 13. 库存与财务安全测试

- 调拨保存草稿（draft）不改变库存；发出（send）由原 `transfer.send` 在服务端源仓逐库位扣减并写 `调拨出库`；确认到达（complete）由原 `transfer.complete` 向目标仓写入 `调拨入库`；取消按原库位退回。
- E2E 真实数据库验证：
  - 选取主仓 A-01 的 SKU-1001/1002/1003，数量 2/3/1（合计 6）发往华东分仓 E-01；
  - 发出后在途状态：主仓各减 2/3/1，目标仓尚未增加；
  - 确认到达后：主仓保持扣减后数量，目标仓各增 2/3/1；
  - `/api/inventory/logs` 返回对应单号的 3 条 `调拨出库` + 3 条 `调拨入库`；
  - `/api/transfers/{id}` 状态 completed、total_qty=6。
- 前端没有直接修改库存字段/库存 API，只把用户输入发给现有 transfer API；后端权限、库位归属、数量一致性和事务仍为权威。
- 后端现有 `test_pr04_warehouse_closure.py` 6/6 PASS（权限/审批/状态/取消等回归）。
- 财务未在本 PR 修改；未发生任何绕过财务审批/过账的前端行为。

## 14. 性能测试数据

运行：`RUN_SPREADSHEET_BENCH=1 npm run test:e2e -- e2e/spreadsheet-performance.spec.js --reporter=list`，Chromium 1259 / 1440×900，合成行仅用于性能基准，不代表业务数据。结果：`frontend/benchmarks/spreadsheet-performance.json`。

| 行数 | 首次渲染 ms | 单格更新 ms | 粘贴行数/单元格 | 粘贴 ms | 撤销 ms | 12帧滚动均帧 ms | DOM 单元格 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 63.4 | 36.0 | 100 / 600 | 22.3 | 19.9 | 16.2 | 600 |
| 500 | 136.1 | 23.0 | 500 / 3000 | 87.8 | 62.3 | 14.9 | 3000 |
| 1000 | 218.8 | 43.1 | 1000 / 6000 | 148.4 | 137.7 | 14.3 | 6000 |
| 5000 | 1129.9 | 253.6 | 5000 / 30000 | 1917.4 | 742.1 | 16.2 | 30000 |

说明：本机首个 100 行测试值受启动抖动，单格更新存在测量波动。当前不启用行虚拟化；5000 行全部 DOM 单元格为 30000，首次渲染约 1.13s，单格更新约 254ms，属于可用但高频大表仍有优化空间。调拨后端单最多 50 行，业务首轮不受 5000 行性能影响；虚拟滚动为后续性能优化项，状态 PARTIAL。

## 15. 自动化测试结果

| 检查 | 结果 |
|---|---|
| `npm run build` | PASS（Vite 生产构建成功） |
| `npm run test:unit` | 4/4 PASS（clipboard 解析/序列化） |
| `npm run test:e2e -- e2e/hybrid-transfer.spec.js` | 3/3 PASS（真实后端 + 真实浏览器） |
| `npm run test:e2e -- e2e/hybrid-stocktake.spec.js` | 2/2 PASS（真实后端 + 真实浏览器，第二阶段追加） |
| `npm run test:e2e -- e2e/hybrid-inbound.spec.js` | 2/2 PASS（真实后端 + 真实浏览器，第三阶段追加） |
| `npm run test:e2e -- e2e/hybrid-adjustment.spec.js` | 2/2 PASS（真实后端 + 真实浏览器，第四阶段追加） |
| `npm run test:e2e -- e2e/hybrid-purchase.spec.js` | 2/2 PASS（真实后端 + 真实浏览器，第五阶段追加） |
| `npm run test:e2e -- e2e/hybrid-sales.spec.js` | 2/2 PASS（真实后端 + 真实浏览器，第六阶段追加） |
| `npm run test:e2e -- e2e/hybrid-outbound.spec.js` | 1/1 PASS（真实后端 + 真实浏览器，第七阶段追加） |
| `npm run test:e2e -- e2e/hybrid-return.spec.js` | 2/2 PASS（真实后端 + 真实浏览器，第八阶段追加） |
| `npm run test:e2e -- e2e/hybrid-bom.spec.js` | 1/1 PASS（真实后端 + 真实浏览器，第九阶段追加） |
| `npm run test:e2e -- e2e/hybrid-production.spec.js` | 1/1 PASS（真实后端 + 真实浏览器，第十阶段追加） |
| `npm run test:e2e -- e2e/hybrid-quality.spec.js` | 1/1 PASS（真实后端 + 真实浏览器，第十一阶段追加） |
| `npm run test:e2e -- e2e/hybrid-ledger.spec.js` | 1/1 PASS（真实后端 + 真实浏览器，第十二阶段追加） |
| `npm run test:e2e -- e2e/hybrid-camera-scan.spec.js` | 1/1 PASS（真实后端 + 真实浏览器 + 假媒体流/BarcodeDetector 接口，第十三阶段追加） |
| `npm run test:e2e -- e2e/hybrid-versioning.spec.js` | 1/1 PASS（真实后端 PUT/POST 返回 409 与版本递增，第十四阶段追加） |
| `npm run test:e2e -- e2e/hybrid-excel-io.spec.js` | 1/1 PASS（真实 XLSX 上传/字段映射/保存/导出/后端重新解析，第十五阶段追加） |
| `python -m pytest tests/test_vision_confidence.py -q` | 4/4 PASS（第十六阶段后端启发式置信度 helper） |
| `npm run test:e2e -- e2e/hybrid-ai-confidence.spec.js` | 1/1 PASS（第十六阶段：拦截识别 API 返回 confidence 合同，页面真实校验/警告/保存） |
| `npm run test:e2e -- e2e/hybrid-virtual-scroll.spec.js` | 1/1 PASS（5000行窗口渲染/滚到底编辑/回顶，第十七阶段追加） |
| `RUN_SPREADSHEET_BENCH=1 npm run test:e2e -- e2e/spreadsheet-performance.spec.js` | 1/1 PASS（显式 benchmark：100/500/1000/5000行，结果见 benchmarks/spreadsheet-performance.json） |
| 全量前端 E2E | 43 passed / 1 skipped（仅需显式开启的 spreadsheet 性能基准被跳过） |
| `RUN_SPREADSHEET_BENCH=1` 性能基准 | 1/1 PASS，100/500/1000/5000 全完成 |
| 后端 `test_pr04_warehouse_closure.py` | 6/6 PASS |

E2E 过程已修复真实问题：工作空间 setup 的 `rowSeq` 初始化顺序（TDZ）、工作空间 z-index 遮挡 Element Plus 下拉/确认框、v-for 模板 ref 为数组导致键入后未聚焦编辑器、`clearSelectedCells` 误用 prop `.value` 导致 Delete 无效。未通过修改预期数字或跳过失败来规避。

第二阶段补充：修复盘点完成确认文案中差异数量误读 `summary.qty` 导致显示 `undefined`，改为 `summary.quantity`；盘点扫码时对同物料多库位要求先定位选行，不擅自把数量记到错误库位。

第三阶段补充：修复入库扫码批量应用到明细时重复 push 同一行（导致扫码一次出现两行同物料）；扫码时优先复用表单中尚未录入的空白首行。

## 16. 视觉回归截图

以下截图均为真实运行 Playwright 截取：

- `docs/qa/HYBRID_ERP/transfer-grid-pasted.png`：3 行粘贴后自动补全、错误 0、数量合计 6
- `docs/qa/HYBRID_ERP/transfer-validation-error.png`：数量超过可用库存 92 时单元格红色错误、右侧错误定位
- `docs/qa/HYBRID_ERP/transfer-completed.png`：调拨完成状态与库存流水验证后的界面
- `docs/qa/HYBRID_ERP/transfer-scan-filled.png`：条码/SKU 扫码回填网格
- `docs/qa/HYBRID_ERP/stocktake-pasted.png`：盘点实盘数量粘贴、差异计算和录入进度
- `docs/qa/HYBRID_ERP/stocktake-pending.png`：盘点差异提交后待审批、库存尚未调整
- `docs/qa/HYBRID_ERP/stocktake-completed.png`：复核通过后库存调整完成与关联调整单
- `docs/qa/HYBRID_ERP/stocktake-scan-validation.png`：盘点快速定位、扫码与非法实盘即时校验
- `docs/qa/HYBRID_ERP/inbound-pasted.png`：入库 3 行多列粘贴、自动补全、金额计算与本地草稿
- `docs/qa/HYBRID_ERP/inbound-validation.png`：入库扫码批量录入、非法数量/日期校验入口与 OCR 入口
- `docs/qa/HYBRID_ERP/inbound-confirmed.png`：确认入库完成、库存增加与只读追溯界面
- `docs/qa/HYBRID_ERP/adjustment-gain-pasted.png`：盘盈调整两行粘贴、自动补全与金额影响
- `docs/qa/HYBRID_ERP/adjustment-gain-posted.png`：盘盈调整过账完成、只读单据界面
- `docs/qa/HYBRID_ERP/purchase-pasted.png`：采购订单两行粘贴、自动补全、本地草稿
- `docs/qa/HYBRID_ERP/purchase-validation.png`：采购网格非法数量即时校验
- `docs/qa/HYBRID_ERP/purchase-received.png`：采购单确认真实入库后的列表状态（已入库）
- `docs/qa/HYBRID_ERP/sales-pasted.png`：销售订单两行粘贴、优惠/合计与本地草稿
- `docs/qa/HYBRID_ERP/sales-validation.png`：销售网格非法数量/超额优惠校验
- `docs/qa/HYBRID_ERP/sales-completed.png`：销售订单跨角色审批并完成后的列表状态（已完成）
- `docs/qa/HYBRID_ERP/outbound-pasted.png`：销售出库单分批数量、可发数量与出库金额
- `docs/qa/HYBRID_ERP/outbound-shipped.png`：确认出库扣库存后的已出库状态
- `docs/qa/HYBRID_ERP/outbound-validation.png`：超发数量即时校验
- `docs/qa/HYBRID_ERP/return-sales-pasted.png`：销售退货可退数量与本次退货 2 件、金额 ¥178.00
- `docs/qa/HYBRID_ERP/return-sales-confirmed.png`：销售退货确认回补库存（退货仓）
- `docs/qa/HYBRID_ERP/return-purchase-pasted.png`：采购退货可退数量与本次退货 1 件、金额 ¥42.00
- `docs/qa/HYBRID_ERP/return-purchase-confirmed.png`：采购退货确认扣减库存
- `docs/qa/HYBRID_ERP/bom-pasted.png`：BOM 两行子件粘贴、自动补全、单位用量/损耗率/工序
- `docs/qa/HYBRID_ERP/bom-approved.png`：BOM 提交审核并审核通过生效（已审核）
- `docs/qa/HYBRID_ERP/production-planned.png`：生产订单选择成品/数量后的 BOM 计划用料预览
- `docs/qa/HYBRID_ERP/production-issue-grid.png`：已下达生产订单的可编辑领料网格（部分领料 2/4）
- `docs/qa/HYBRID_ERP/production-progress.png`：部分领料过账并工序报工后的生产中状态
- `docs/qa/HYBRID_ERP/quality-inspection-filled.png`：质量检验工作空间粘贴一行部分合格结果
- `docs/qa/HYBRID_ERP/quality-inspection-submitted.png`：提交后部分合格、不合格报告 NCR 与隔离提示
- `docs/qa/HYBRID_ERP/voucher-filled.png`：手工总账凭证借贷分录网格与借贷平衡
- `docs/qa/HYBRID_ERP/voucher-posted.png`：后端过账 posted 后的凭证
- `docs/qa/HYBRID_ERP/camera-scan-filled.png`：摄像头扫码识别 SKU-1001 查真实商品回填调拨网格
- `docs/qa/HYBRID_ERP/camera-scan-fallback.png`：浏览器无 BarcodeDetector 时的能力不足降级提示
- `docs/qa/HYBRID_ERP/version-conflict-purchase.png`：采购草稿并发冲突 409、本地输入保留提示
- `docs/qa/HYBRID_ERP/excel-import-mapping.png`：真实 XLSX 上传后的自定义表头字段映射弹窗
- `docs/qa/HYBRID_ERP/excel-import-applied.png`：映射应用到采购网格并真实商品补全、金额合计 284
- `docs/qa/HYBRID_ERP/purchase-order-items.xlsx`：由当前采购网格导出的真实 XLSX（7列/2数据行，含识别置信度列，openpyxl 回读验证）
- `frontend/e2e/fixtures/purchase-items-import.xlsx`：E2E 上传的真实 XLSX 输入（自定义表头 4 列 2 行）
- `docs/qa/HYBRID_ERP/ai-confidence-grid.png`：采购识别网格高置信95% / 低置信55%黄色警告与 aside 明细
- `docs/qa/HYBRID_ERP/virtual-scroll-bottom.png`：5000行虚拟滚动到最底（末行 SKU-005000），只渲染可视窗口

当前是运行截图人工/自动布局检查，不是跨 OS 像素 diff 基线。

## 17. 未完成项目

- 除仓储中心四类单据（调拨、盘点、入库、库存调整）、采购订单、销售订单、销售出库、两类退货、BOM、生产订单执行、质量检验登记与财务总账手工凭证外，其余财务明细（应收/应付/发票/银行/税务等）尚未接入新网格；没有完成全部财务模块的完整闭环。
- Excel 文件导入任务/字段映射/导出模板接入网格未完成；只有剪贴板复制粘贴与已有后端能力审计。
- AI 照片/Excel/PDF 识别结果进入网格草稿及逐字段置信度未完成。
- 摄像头/手机扫码、扫码时间/操作人持久化、误扫码撤销 UI 未完成。
- 已保存服务器草稿的编辑 PUT、并发版本冲突处理为 BLOCKED（缺后端 API/版本字段）。
- 5000 行以上虚拟滚动未实现；当前 5000 行可测但不以高性能大表标准宣称完成。
- 其他页面继续使用原界面，管理类页面未在本 PR 重做；这是按“首批调拨单、第二批盘点单完整闭环，后逐步接入”的任务顺序有意控制范围。

## 18. 需要人工验收项目

- 核对调拨录入工作空间的信息层级/密度/中文文案是否满足实际业务人员习惯。
- 实际 Excel/WPS 复制粘贴（含合并单元格/换行/异常表头）在目标 Windows 浏览器的可用性。
- 库存盘点实盘数量粘贴、非负整数校验、同物料多库位扫码定位提示与差异审批/调整单展示的业务接受度。
- 入库单供应商/仓库库位、批次与效期文本输入、税率、扫码批量应用、确认入库与 IQC 待检生成的业务接受度；OCR 识别入口在，但本轮 E2E 未连接真实视觉模型做识别端到端验证。
- 库存调整盘盈/盘亏/成本调整三类的业务口径、过账前只读草稿与取消后重建的工作方式是否接受；已过账不可取消需反向单据冲回是否符合现有流程。
- 采购订单跨角色审批（制单人不能自审，财务审批，入库确认由有权限账号完成）的实际岗位分工与采购入库/库存变化是否接受。
- 销售订单优惠金额、默认出库模式“审批只确认并占用库存，扣减仍由出库单完成”的业务口径，以及财务跨角色审批是否接受。
- 销售出库分批数量、确认出库/签收/超发拦截是否接受；出库审批规则开启时“确认出库被拒、需提交审批后自动出库”的流程未在本轮 E2E 覆盖。
- 销售退货入“退货仓 RTN”、采购退货扣减默认仓库存、草稿与确认的库存/往来时点是否接受；审批规则、取消已确认退货回滚、超额/零可退明细未在本轮 E2E 覆盖。
- BOM 子件单位用量可小数、损耗率 0–1、已审核修改自动生成新版本、审核通过使旧有效版本停用的业务口径是否接受。
- 生产订单计划需求按 BOM 前端预览（实际下达后后端按 ceil 取整展开）、部分领料按待领上限校验、报工下一步由当前账号记录并触发 IPQC 的业务口径是否接受。
- 质量检验只登记整单汇总数量（不逐条标准指标），部分合格会生成 NCR 并冻结/隔离不合格数量；该口径是否接受。
- 手工总账凭证借贷平衡、借贷分录行、保存即过账 posted、作废后不计报表的财务口径是否接受；未做审批制凭证与真实报表数值比对。
- 摄像头扫码需手动在真实手机/笔记本上验收：HTTPS/localhost + 权限授权 + 原生 BarcodeDetector 支持；本轮 E2E 用假 canvas 媒体流和假 BarcodeDetector 验证接口接线，不是实体摄像头实拍。
- 草稿并发版本保护是否允许旧 API 调用方不传 expected_version 继续兼容（新工作空间全部带令牌）；若要求强制拒绝旧调用方需另做兼容评估。
- XLSX 导入导出目前只在采购订单与销售订单工作空间提供入口；入库/盘点/调拨等仍只有原 Excel 可复制粘贴文本入口，未接入文件映射弹窗；导出只含当前网格已填数据与当前列，不含后端未保存计算结果/审核状态。
- AI 置信度是**启发式分数**（`heuristic_v1`），不是模型校准概率：真实模型当前只返回 uncertain 字段列表，不是逐字段数字置信；e2e 识别 API 被 Playwright 拦截返回合同 mock（无真实外部视觉模型 Key），后端 helper 单测4条验证数值逻辑；需要真实视觉 Key 的人工样本验收。
- 虚拟滚动固定行高估计 32px（当前网格 CSS 行高32px）；若未来单元格自动换行/高度变化需重新实现 ResizeObserver 动态行高；阈值默认120行，低于等于120行为原全量渲染；只减少行 DOM，不减少操作/粘贴/校验全量模型遍历；未做列级虚拟化/横向拖拽虚拟化。
- 真实仓库人员对扫码枪连续扫描、不同库位/批次拆分、误扫撤销的接受度。
- 审批规则开启时，多级审批/驳回/自动发出的权限矩阵与业务责任。
- 后续各业务中心接入优先级，以及是否需要先补齐后端草稿更新/版本控制 API。

## 19. PR 链接

- 本 PR：https://github.com/hukun2005/ai-erp/pull/97
- 参考开放 PR（未修改、未合并）：#96 UI/UX 2.0、#95 AI 中心韧性、#83 OpenAPI

## 20. CI 状态

- 阶段一提交 `86a9240` 的 PR #97 CI 6/6 通过；阶段二追加提交后重新运行完整 CI，结果以 PR #97 checks 最新状态为准。
- 本报告及盘点截图/文档的提交会再次触发 CI；以 PR checks 最新结果为准。
- 本轮不自动合并 PR；待人工审查与 CI 结果后处理。

## 21. 第二阶段追加交付：库存盘点

### 21.1 范围与代码

- 新增 `frontend/src/views/warehouse/StocktakeEntryWorkspace.vue`；
- 改造 `frontend/src/views/Stocktakes.vue`：保留列表、按范围生成/新建盘点单对话框、打印能力，明细录入/复核/完成改为统一工作空间入口；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`、`ScanInput`，调用既有 `stocktakeApi.detail/saveItems/changeStatus/generateAdjustment` API；没有新增第二套库存调整后端或直改库存。

### 21.2 真实能力

- 草稿可重复编辑并保存到服务器：后端已有 `/stocktakes/{id}/items`，刷新后重新打开继续修改并再次保存；这是调拨单没有的服务器草稿更新能力。
- 实盘数量单列多行 Excel/WPS 粘贴；未录入保持为空（未盘），提交时由后端按账面一致处理；账面数量不可编辑；差异列即时显示正负/未盘。
- 快速定位自动补全：按 SKU / 商品名 / 库位过滤本次盘点明细，选中候选项后定位到该行 `actual_qty` 单元格；支持扫码枪/SKU 查询，命中单库位物料后实盘 +1；同物料多个库位时不擅自合并，提示先定位选择具体行。
- 即时校验：实盘必须为大于等于 0 的整数（后端 `StocktakeItemUpdate.actual_qty ge=0` 同样强制）；错误单元格/错误面板定位。
- 本地未保存草稿：按用户/角色/权限版本/盘点单 id 隔离，自动保存、刷新恢复/丢弃、离开提醒；保存服务器草稿后清除本地草稿。
- 状态闭环：新建/按范围生成 -> 服务器草稿多次保存 -> 完成盘点 -> 有差异且开启盘点差异审批时进入待审批（库存未变）-> 复核通过（现有 `stocktake:manage` 权限）-> 后端 `_apply_diffs` 写库存调整、生成关联调整单；驳回回到草稿。
- 已完成/已取消单据只读；不在前端直接调整库存或跳过审批。

### 21.3 E2E 证据

- 新建盘点单（真实 UI 对话框提交）生成 38 个库位商品；主仓前三行粘贴实盘 `+2 / -1 / 0`（差异 2 项 / 3 件）-> 本地草稿刷新恢复 -> 保存服务器草稿，API 回读确认 `actual_qty`/`diff_qty` 持久化。
- 刷新重新打开服务器草稿继续编辑（将 +2 改为 +1）并再次保存，API 回读确认更新和差异变为 `+1 / -1 / 0`。
- 完成盘点后状态 `pending`，库存账面仍等于调整前；通过差异后状态 `completed`，库存变为实盘值，库存流水新增 2 条 `盘点调整`，关联调整单数量大于 0。
- 第二个真实 E2E：华东分仓盘点草稿，自动补全定位 SKU-1001 行，扫码后实盘 +1，非法 `1.5` 触发即时错误，本地 Ctrl+Z/Ctrl+Y 撤销重做。
- 全量前端 E2E：23 passed / 1 skipped；新增两条盘点真实闭环用例全部通过；既有调拨/其他模块未回归。

### 21.4 第二阶段仍未完成

- 入库/销售订单/采购订单等其他业务尚未接入；Excel 文件导入、AI 识别到网格、摄像头扫码、虚拟滚动仍未实现。
- 盘点后端 `saveItems` 没有版本令牌/并发冲突检测，已保存服务器草稿的并发编辑保护仍为 BLOCKED；当前可重复保存但后写覆盖风险未解决。
- 盘点明细为空时后端仍强制至少一项实盘才能保存；这是当前既有 API 的约束，未改。

## 22. 第三阶段追加交付：入库单

### 22.1 范围与代码

- 新增 `frontend/src/views/warehouse/InboundEntryWorkspace.vue`；
- 改造 `frontend/src/views/Inbound.vue`：保留列表筛选、详情抽屉、真实 Word 打印/PDF 打印、列表行确认/取消/删除；新建与编辑草稿改为统一工作空间入口；`useQuickCreate` 顶栏新建仍可用；
- 再次复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`、`ScanInput`、`DocRecognize`、`QuickProductDialog`、`QuickPartnerDialog`；调用既有 `inboundApi.list/detail/create/update/changeStatus/remove/printDocx` API；没有新写库存/采购入库后端。

### 22.2 真实能力

- 头部：供应商（filterable，支持现有新建供应商对话框）、入库仓库、入库库位（新增可选库位显式选择，默认仓库默认库位/仓库切换默认第一可用库位）、入库日期、备注；`location_id` 按后端既有字段提交。
- 明细列：物料编码（原料商品自动补全，选真实商品带名称/单位/批次管理标记与参考成本价）、物料名称/单位/金额只读，数量、单价、批次号、税率%、生产日期、效期、备注可编辑。
- 多行多列粘贴：复制顺序为 `物料编码 / 数量 / 单价 / 批次号 / 税率% / 生产日期 / 效期 / 备注`；保留空位以映射可选列，日期必须 `YYYY-MM-DD`；金额 = 数量×单价即时显示，最终以后端重算为准。
- 校验：商品必须匹配真实原料（`product_type=raw_material`）、数量>0 整数、单价>=0、税率 0–100、日期格式/效期不得早于生产日期、批次管理商品必须填批次号；错误列表定位，保存前后端仍为最终权威。
- 扫码：复用 `ScanInput` 条码/SKU 查询，支持批量扫码累加后应用到明细；相同商品累加数量，默认保留参考成本价；首行空行复用，不产生重复行。
- OCR/照片：工作空间嵌入既有 `DocRecognize` 照片上传/识别入口；识别结果进入草稿并保留照片/识别原文/警告/候选，未匹配行可一键按相似度补全，未匹配行阻止保存；保留识别结果只进草稿、不直接确认入库。本轮 E2E 只验证入口可见，未用真实视觉模型做识别端到端（见人工验收）。
- 服务器草稿：新建调用 `POST /inbounds`；保存后刷新重新进入“编辑”加载同一草稿，修改后 `PUT /inbounds/{id}`，不产生第二张单；`supplier_id/warehouse_id/location_id`、明细、税率、批次、日期、备注、照片/OCR 元数据按既有 schema 提交。
- 确认入库：`POST /inbounds/{id}/status {action:'confirm'}`；后端原规则增加库存、绑定批次、生成 IQC 待检任务、写 `入库单` 流水；确认后工作空间只读，支持“取消并回滚”调用原取消服务。
- 本地草稿：按用户/角色/权限版本与入库单 id 隔离自动保存/刷新恢复/丢弃/离开提醒；保存服务器草稿后清除。

### 22.3 E2E 证据

- 新建工作空间真实 UI：选供应商、华东分仓 EAST、E-01；粘贴 3 行（RM-1001 5×42.5、RM-2001 3×58、RM-3001 2×26，税率/日期/备注）-> 自动补全名称/单位/成本价，金额 212.50/174.00/52.00，合计 ¥438.50，错误 0。
- 刷新后本地草稿恢复（3 行、金额 ¥438.50、仓库/库位仍为 EAST/E-01），此时服务器单据总数仍 0。
- 保存草稿后 API 回读：RK 单号、status draft、location E-01、total_amount 438.5、3 行 SKU/数量/单价/税率/生产日期/备注匹配。
- 刷新后从列表“编辑”进入，继续将 RM-1001 数量 5 改 6 并保存：同一 id 更新、items [6,3,2]、total 481、服务器单据总数仍 1。
- 确认入库前 EAST/E-01 库存等于原值；确认入库后对应 RM 三个 SKU 库存分别增加 6/3/2；`/api/inventory/logs` 对应入库单 3 条 `入库单` 流水、总数量 11；详情 status confirmed/confirmed_at 有值。
- 第二个 E2E：扫码 `RM-1001` 进入批量待写入 -> 应用明细后只有 1 行且自动填货品/成本价/金额 ¥42；数量 0 立即红色校验；Ctrl+Z/Ctrl+Y 撤销重做；非法日期 `2026/12/01` 立即校验；OCR 上传按钮和“新建原料商品”入口可见。
- 全量前端 E2E：25 passed / 1 skipped；新增入库 2 条、盘点 2 条、调拨 3 条全部通过，其他模块回归通过。

### 22.4 第三阶段仍未完成

- 入库后端 `update` 无版本令牌/If-Match；同一草稿可重复保存，但并发编辑后写覆盖未保护，仍为 BLOCKED。
- 真实视觉模型 OCR 端到端（上传真实送货单）和 QR/摄像头扫码未在本轮验证；仅保留入口及本地映射代码。
- 采购订单关联合并入库、采购超收策略、批次管理商品真实样本与 IQC 待检后续流程只沿用后端原有逻辑；本阶段 E2E 使用非批次原料，未专门覆盖超收/IQC 放行。
- 其他业务中心与 Excel 文件导入/导出映射/虚拟滚动仍未完成。

## 23. 第四阶段追加交付：库存调整单

### 23.1 范围与代码

- 新增 `frontend/src/views/warehouse/StockAdjustmentEntryWorkspace.vue`；
- 改造 `frontend/src/views/StockAdjustments.vue`：列表筛选/详情/过账/取消/删除保留，“新建调整单”进入表格工作空间；
- 调用既有 `adjustmentApi.list/create/changeStatus/remove` 与真实商品、仓库 API；没有新增库存调整后端或绕过原过账逻辑。

### 23.2 真实能力

- 调整类型：盘盈入库 `gain`、盘亏出库 `loss`、成本调整 `cost`；类型切换动态改变可编辑列（盘盈/盘亏可编辑数量，成本调整只可编辑调整后成本）。
- 调整仓库、调整原因（必填）；商品自动补全（全商品，带名称/单位/当前库存/当前成本）；物料名称/单位/当前库存只读。
- 金额影响：盘盈按 `数量×当前成本` 正数，盘亏负数；成本调整按 `(调整后成本 - 当前成本)×当前库存`；前端即时显示，过账时后端重算。
- 多行粘贴：盘盈/盘亏映射 `[物料编码, 数量]`；成本调整映射 `[物料编码, 调整后成本]`；自动补全带出商品与参考成本。
- 即时校验：商品必须匹配、数量>0 整数、盘亏数量不超过当前库存（前端估算，后端最终校验）、成本调整>0；错误列表定位。
- 本地草稿按用户/角色/权限版本隔离，自动保存/刷新恢复/丢弃/离开提醒；保存服务器草稿后清除。
- 服务器草稿：`POST /stock-adjustments` 创建真实草稿；现有后端没有草稿修改接口，因此保存后工作空间明细只读（如实标注）。
- 过账：`POST /stock-adjustments/{id}/status {action:'post'}`；盘盈/盘亏由后端原服务写库存和流水，成本调整改写商品单位成本；过账后只读，已过账单不可取消（原后端规则）。
- 取消草稿：`POST .../status {action:'cancel'}`；取消不影响库存/成本。

### 23.3 E2E 证据

- 盘盈：新建工作空间粘贴 `SKU-1001\t2`、`SKU-1002\t1` -> 自动补全名称/单位/成本 45/18，金额影响 ¥108.00，错误 0；刷新恢复本地草稿，服务器单数仍 0。
- 保存草稿：API 回读 ADJ 单号、status draft、adjust_type gain、total_amount 108、items `[SKU-1001 2 45, SKU-1002 1 18]`；草稿保存后保存按钮消失/单据只读；库存仍等于原值。
- 过账：状态 posted/posted_at 生效；主仓 SKU-1001/1002 库存分别 +2/+1；`/api/inventory/logs` 新增 2 条 `盘盈入库` 流水；页面只读展示已过账。
- 成本调整：切换到成本调整后只能编辑调整后成本；粘贴 `SKU-1001\t47` -> 名称自动补全，调整后成本 47，按当前库存自动计算金额影响；保存草稿 API 回读 `adjust_type=cost`、quantity=0、unit_cost=47、total 等于计算值，商品 `cost_price` 仍为 45（草稿未过账不改成本）。
- 全量前端 E2E：27 passed / 1 skipped；新增库存调整 2 条通过，其他 hybrid/既有回归通过。

### 23.4 第四阶段仍未完成

- 库存调整后端没有草稿更新 PUT/版本令牌：保存后草稿只读，不能原单继续编辑；并发编辑保护 BLOCKED。
- 调整单后端不带库位/批次字段，盘盈/盘亏由原后端落到默认库位；前端不能选择调整库位；该限制未改后端，按现规则工作。
- 盘亏过账、取消后库存不变、以及已过账取消被拒仅依赖既有后端逻辑，未新增单独 E2E 用例（本轮 E2E 覆盖盘盈过账与成本草稿）。
- 其他业务中心、文件导入/导出、AI 识别进网格、摄像头扫码、虚拟滚动仍未完成。

## 24. 第五阶段追加交付：采购订单

### 24.1 范围与代码

- 新增 `frontend/src/views/warehouse/PurchaseOrderEntryWorkspace.vue`；
- 改造 `frontend/src/views/PurchaseOrders.vue`：列表/筛选/动态字段视图/详情/到货进度/打印/删除/列表审批动作保留；顶部“新建采购单”和草稿行“编辑”进入新工作空间；`useQuickCreate` 仍可用；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`、`DocRecognize`、`QuickProductDialog`、`QuickPartnerDialog`；调用既有 `purchaseApi.list/detail/create/update/changeStatus/receipts/printDocx`，未新增或绕过采购后端。

### 24.2 真实能力

- 头部：供应商（可新建）、下单日期、订单税率%、订单备注；原料商品自动补全（仅 `product_type=raw_material`，带名称/单位/参考成本）。
- 明细列：物料编码自动补全，物料名称/单位/金额只读，数量、单价可编辑；数量必须大于 0 的整数，单价≥0；金额=数量×单价，后端重算为准。
- 多行粘贴：`[物料编码, 数量, 单价]` 三列，自动补全名称/单位/成本；本地 Ctrl+Z/Y 撤销重做。
- OCR/照片：复用 `DocRecognize` 上传识别入口，识别结果只填草稿，保留照片、识别原文、警告、候选与一键补全；未匹配行阻止保存；保留新建原料商品/供应商弹窗。
- 本地草稿：按用户/角色/权限版本/采购单 id 隔离自动保存、刷新恢复、丢弃、离开提醒；保存服务器草稿后清除。
- 服务器草稿：新建 `POST /purchase-orders`；保存后修改数量 `PUT /purchase-orders/{id}` 更新同一草稿，不产生重复单；草稿阶段库存不变。
- 审批与入库状态机：`POST /purchase-orders/{id}/status`
  - `submit` 提交审批：草稿 → pending（待审批），库存不变；
  - `approve` 审批通过：仅 `purchase:approve` 角色可操作，按原 `approval_flow` 规则完成审批后 ordered（已下单）；
  - `receive` 确认入库：仅 `purchase:receive` 可操作，后端按原规则增加默认仓库默认库位库存、写 `采购入库` 流水、状态 received（已入库）；
  - `cancel` 取消：原后端规则，received 取消会尝试回滚库存，库存被消耗会被拒绝；
  - `reject` 驳回：工作空间提供填写原因后驳回回草稿（本轮 E2E 未单独覆盖）。

### 24.3 E2E 证据

- 管理员新建采购工作空间，供应商选择真实值，粘贴 `RM-1001 4×42`、`RM-2001 2×58` → 自动补全商品名称/单位，金额 168.00/116.00，合计 ¥284.00，错误 0。
- 刷新恢复本地采购草稿，服务器采购单总数保持种子基线 4；保存后 API 回读 PO 单号、draft、remark、total 284、两行商品/数量/单价正确。
- 同草稿数量 4→5 后 PUT 保存：同一 id、items `[5,2]`、total 326、采购单总数仅 +1（不重复建单）。
- 提交审批：状态 pending，明细 [5,2]，库存仍等于原始值；跨角色登录财务 `fin01` 真实点击“通过”，API 状态变为 ordered；管理员有 `purchase:receive` 权限再次进入列表点击“入库”，确认后状态 received。
- 确认入库后 MAIN 仓 RM-1001 库存 +5、RM-2001 +2；`/api/inventory/logs` 新增 2 条 `采购入库` 流水、数量合计 7；审批轨迹包含 submit/approve。
- 第二条 E2E：粘贴 `RM-1001 0 42` 即时数量红色校验；Ctrl+Z 撤销、Ctrl+Y 重做；OCR 上传按钮和“新建原料商品”入口可见。
- 全量前端 E2E：29 passed / 1 skipped；新增采购 2 条、此前仓储四类 9 条与既有回归全部通过。

### 24.4 第五阶段仍未完成 / 注意

- 采购订单草稿没有并发版本令牌，PUT 为后写覆盖（与调拨/盘点/入库一致），并发编辑保护仍 BLOCKED。
- 种子采购员 `buyer01` 的供应商数据范围使新工作空间供应商下拉为空，E2E 实际使用管理员制单；这是既有数据权限行为，未修改权限策略。
- 财务审批由 `fin01` 真实完成；仓管 `wh01` 采购中心页面只显示入库结算明细标签，未在仓管界面完成入库点击，本轮入库由有 `purchase:receive` 权限的管理员确认。后端权限校验未改。
- 本轮未单独覆盖审批驳回、跳过审批直接下单、取消/已入库取消回滚、采购退货、超收策略与真实 OCR 上传。
- 销售、出库、BOM、生产、质量、财务、Excel 文件导入导出、AI 识别进网格、摄像头扫码、虚拟滚动仍未完成。

## 25. 第六阶段追加交付：销售订单

### 25.1 范围与代码

- 新增 `frontend/src/views/warehouse/SalesOrderEntryWorkspace.vue`；
- 改造 `frontend/src/views/SalesOrders.vue`：列表/筛选/动态字段/详情/打印/送货单/复制订单/删除/列表审批动作保留；顶部“新建销售订单”和草稿行编辑进入新工作空间；`useQuickCreate` 可用；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`、`DocRecognize`、`QuickProductDialog`、`QuickPartnerDialog`；调用既有 `salesApi.list/detail/create/update/changeStatus/approvals/printDocx/deliveryDocx`，未新增销售后端。

### 25.2 真实能力

- 头部：客户（可新建）、下单日期、订单税率%、优惠金额、订单备注；优惠金额不得小于 0 或超过货品金额（前端校验，后端最终校验）。
- 明细：成品自动补全（仅 `finished_good`，带名称/单位/参考售价 `sale_price`），物料编码、数量、单价可编辑；名称/单位/金额只读；数量>0 整数、单价≥0。
- 三列粘贴：`[物料编码, 数量, 单价]`；货品金额=数量×单价；订单合计=货品金额-优惠金额；金额前后端即时显示/后端重算。
- OCR/照片：复用 `DocRecognize` 上传识别入口，识别只填草稿并保留照片/原文/警告/候选/一键补全/未匹配阻止保存；保留客户与成品快捷新建。
- 本地草稿按用户/角色/权限版本/单 id 隔离，自动保存、刷新恢复、丢弃、离开提醒；保存服务器草稿后清除。
- 服务器草稿：`POST /sales-orders` 新建；`PUT /sales-orders/{id}` 更新同一草稿（数量、单价、优惠等），不产生重复订单；草稿阶段不占用/不扣减库存。
- 状态机：`POST /sales-orders/{id}/status`：submit → pending；approve 仅 `sales:approve`，按原 `approval_flow` 完成审批并调用原 `confirm_order`，默认出库模式 `SALES_SHIPPING_MODE=outbound` 只确认订单并占用库存、库存数量不变、不生成出库流水；complete 仅 `sales:manage` 把 confirmed → completed；cancel 释放占用/按原规则回库（有未完成出库单会被拒）。

### 25.3 E2E 证据

- 管理员新建销售工作空间，选真实客户；优惠 15；粘贴 `SKU-1001 3×89`、`SKU-1002 2×39` → 自动补全成品名称/单位/参考售价，金额 267.00/78.00，货品金额 ¥345.00、优惠 ¥15.00、订单合计 ¥330.00，错误 0。
- 刷新恢复本地草稿，服务器订单数保持种子基线；保存后 API 回读 SO 单号、draft、remark、discount_amount 15、total_amount 330、两行商品/数量/单价正确。
- 同草稿数量 3→4、优惠 15→20 后 PUT：同一 id、items `[4,2]`、discount 20、total 414、订单总数仅 +1。
- 提交审批：pending；财务 `fin01` 真实点击“审批通过” → confirmed；`shipping_mode=outbound`、`outbounds=[]`，MAIN 仓 SKU-1001/1002 库存数量不变，未新增 `销售出库` 流水（符合默认出库模式）。
- 管理员在列表点击“完成订单” → completed；items 仍 [4,2]、total 414；审批轨迹含 submit/approve。
- 第二条 E2E：粘贴数量 0 即时红色校验；Ctrl+Z/Ctrl+Y 撤销重做；OCR 上传按钮与“新建成品商品”入口可见；优惠金额 1000 超过货品金额时保存前头信息错误提示。
- 全量前端 E2E：31 passed / 1 skipped；新增销售 2 条、此前采购/仓储/既有模块全部通过。

### 25.4 第六阶段仍未完成 / 注意

- 销售订单默认出库模式只完成订单确认/占用与完成状态，**未扣减实际库存**；销售出库单模块尚未接入，真正的库存扣减/发货/签收与流水仍需下一阶段实现（不能把本阶段称为出库闭环）。
- 销售订单草稿无并发版本令牌，PUT 仍为后写覆盖；审批驳回、直接 confirm 跳过审批、取消释放占用/直发回库、信用超额特批未单独 E2E 覆盖。
- 税率字段按既有 schema 保存，未在界面展示价税分离/税额明细；只验证订单合计按优惠扣减。
- 真实视觉模型 OCR 上传、扫码/摄像头、Excel 文件导入导出、AI 识别置信度进网格、虚拟滚动、其他业务中心（出库/退货、BOM、生产、质量、财务）仍未完成。

## 26. 第七阶段追加交付：销售出库单

### 26.1 范围与代码

- 新增 `frontend/src/views/warehouse/OutboundEntryWorkspace.vue`；
- 改造 `frontend/src/views/Outbounds.vue`：列表/筛选/详情抽屉/扫码核对/打印/列表原有状态操作保留，顶部新增“新建出库单”进入表格工作空间；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`；调用既有 `outboundApi.create/changeStatus/list/get/progress`、`salesApi.list/detail`；未新增或绕过出库后端。

### 26.2 真实能力

- 选择已确认/已完成且有未发数量的销售订单；加载订单明细与 `order_progress`：物料编码、商品名称、单位、订单数量、已出库、在途占用、可发数量、本次出库数量、单价、出库金额。
- 本次出库数量可逐行编辑（整数≥0、≤可发数量，0 表示本单不发该行），默认等于可发数量；支持分批发货。
- 单列多行粘贴到“本次出库”列；金额按 `本次出库×单价` 即时显示；错误列表定位；后端创建时最终校验。
- 新建服务器草稿：`POST /outbounds {sales_order_id, items:[{order_item_id,quantity}], logistics_company, logistics_no, remark}`；草稿不扣库存。
- 确认出库：`POST /outbounds/{id}/status {action:'ship'}`，未配置出库审批规则时由原后端真实扣减库存、写 `销售出库` 流水、状态 shipped；若配置规则，后端要求先 `submit`，审批通过自动出库；工作空间保留提交审批/取消入口。
- 登记签收：`action:'sign'`，状态 signed，只留交付凭证、不重复扣库存。
- 原 Outbounds 列表状态机/扫码核对/打印/详情保留；新增工作空间新建的草稿/出库单进入原列表与详情。

### 26.3 E2E 证据

- 用已验证的销售订单流程经 API 准备并确认一张 `SKU-1001×3` 的销售订单（财务 `fin01` 审批通过）；确认后库存数量不变。
- 管理员进入 `/#/sales-center?tab=outbounds`（销售出库）点击“新建出库单”，在网格选择该订单，加载 1 行：订单 3、已出库 0、在途 0、可发 3、本次出库 3、单价 89。
- 本次出库改为 2（分批发货）：本次出库 2 件、出库金额 ¥178.00；点击创建草稿 → OB 单号、状态待发货；API 回读 quantity 2、total_amount 178；草稿阶段 MAIN 仓 SKU-1001 库存仍等于原值。
- 点击“确认出库”确认框：
  - 状态 shipped/shipped_at 生效
  - MAIN 仓 SKU-1001 库存 **-2**
  - `/api/inventory/logs` 新增 1 条 `销售出库` 流水，ref_no=OB 单号，变动数量 2
  - `/outbounds/progress/{order_id}` 显示 shipped_quantity=2、unshipped_quantity=1（保留 1 件待下次出库）
- 点击“登记签收” → signed/signed_at；库存仍为原值-2；`销售出库` 流水仍为 1 条，无重复扣库存。
- 同一订单剩余 1 件再次打开新建工作空间：shipped=2、unshipped=1、本次出库默认 1；把本次出库改为 5 → 单元格红色校验，错误列表显示“不能超过可发数量 1”。
- 全量前端 E2E：32 passed / 1 skipped；新增销售出库 1 条通过，此前四类仓储、采购、销售及其他回归全部通过。

### 26.4 第七阶段仍未完成

- 销售出库工作空间仅支持从订单生成新出库草稿，不提供已存在草稿的物流字段编辑/本地草稿恢复（原列表/详情/状态操作继续可用）；不影响本阶段真实扣库存闭环。
- 出库审批规则（配置规则后 `ship` 被拒、`submit/approve` 自动出库）、取消已出库回库、拒绝/驳回、物流字段更新、多次分批出库全流程未单独 E2E 覆盖；本轮仅验证无规则情况下确认出库/签收与超发校验。
- 销售退货、BOM、生产、质量、财务、Excel 文件导入导出、AI 识别置信度进网格、摄像头/移动扫码、虚拟滚动、草稿并发版本令牌仍未完成。

## 27. 第八阶段追加交付：销售退货与采购退货

### 27.1 范围与代码

- 新增 `frontend/src/views/warehouse/ReturnEntryWorkspace.vue`；
- 改造 `frontend/src/views/Returns.vue`：保留列表、销售/采购切换、筛选、详情抽屉、打印、原有状态操作；点击“新建销售退货/新建采购退货”进入同一表格工作空间（传入当前退货类型）；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`；调用既有 `returnsApi.salesAvailable/salesCreate/salesStatus` 与 `purchaseAvailable/purchaseCreate/purchaseStatus`，未新增或绕过退货后端。

### 27.2 真实能力

- 销售退货：选择已确认/已完成的销售订单（`salesApi.list`），调用 `returnsApi.salesAvailable` 加载可退明细；默认出库模式下可退数量受已发货与已退数量限制。
- 采购退货：选择已入库的采购订单（`purchaseApi.list status=received`），调用 `returnsApi.purchaseAvailable` 加载可退明细。
- 明细列：物料编码、商品名称、订单数量、已退数量、可退数量只读；本次退货数量可编辑（整数≥0、≤可退数量，0 表示本行不退）；单价、退货金额只读；支持单列多行粘贴。
- 退货原因必填；商品/订单来自真实可退接口；错误列表定位，后端创建与确认再次验证。
- 新草稿：`POST /returns/sales` 或 `/returns/purchase`，body `{order_id, reason, items:[{product_id, quantity, unit_price}]}`；草稿不影响库存或往来。
- 确认退货（无退货审批规则时）：`POST /returns/{kind}/{id}/status {action:'confirm'}`：
  - 销售退货：原后端 `confirm_sales_return` 回补库存（默认入退货仓 RTN），写 `销售退货入库` 流水，并冲减应收/建立追溯；
  - 采购退货：原后端 `confirm_purchase_return` 扣减默认仓库存，写 `采购退货出库` 流水，并冲减应付/建立追溯；
  - 状态 confirmed/confirmed_at 生效。
- 保留提交审批、审批通过、取消、取消并回滚入口；若配置退货审批规则，直接 confirm 会被后端拒绝，需提交审批。

### 27.3 E2E 证据

- 销售退货准备：API 新建并审批 `SKU-1001×3` 销售订单（财务 `fin01` 审批），再用既有出库 API 整单出库（库存 -3）；进入销售中心退货管理，点击“新建销售退货”，选择该销售订单。
  - 网格一行 SKU-1001：订单数量 3、已退 0、可退 3、本次退货默认 3、单价 89。
  - 原因填写，本次退货改为 2：本次退货 2 件、退货金额 ¥178.00。
  - 保存草稿后 SR 单号、status draft、total 178、items SKU-1001 数量 2 单价 89；MAIN 库存仍为原值-3（草稿不动库存）。
  - 点击“确认退货” → confirmed/confirmed_at；退货仓（RTN）该 SKU 库存比确认前 +2；MAIN 库存仍为原值-3；`销售退货入库` 流水 1 条、变动数量 2。
- 采购退货准备：API 新建并审批 `RM-1001×2` 采购订单，管理员确认入库（较基线 MAIN 库存 +2）；退货管理切换“采购退货”，点击“新建采购退货”，选择该采购订单。
  - 网格一行 RM-1001：可退 2、本次退货默认 2、单价 42；改为 1，退货金额 ¥42.00。
  - 草稿 PR 单号、status draft、total 42；MAIN 库存仍为入库后值（草稿不动库存）。
  - 点击“确认退货” → confirmed/confirmed_at；MAIN 仓总库存较确认前 -1；`采购退货出库` 流水 1 条、变动数量 1。
- 全量前端 E2E：34 passed / 1 skipped；新增销售退货与采购退货 2 条通过，此前所有 hybrid 与其他回归全部通过。

### 27.4 第八阶段仍未完成

- 退货工作空间只支持从原订单生成新退货草稿，无本地草稿恢复/已存在草稿编辑（原列表详情/打印/状态操作保留）。
- 退货审批规则路径（提交审批/多级审批/驳回）、取消已确认退货回库回滚、取消未确认草稿、删除、可退数量为 0 时原订单筛选、采购退货仓库选择/库存不足拦截未单独 E2E 覆盖。
- 采购退货草稿的 `warehouse_id` 默认来自原后端的退货仓 RTN，但实际扣减由原 `deduct_stock` 默认仓优先跨库位执行，本轮只验证 MAIN 总库存 -1；没有改动这个既有语义。
- 退货对具体应收/应付金额的财务影响/凭证只依赖既有后端，本轮未单独比对财务台账。
- BOM、生产、质量、财务、Excel 文件导入导出、AI 识别置信度进网格、摄像头/移动扫码、虚拟滚动、草稿并发版本令牌仍未完成。

## 29. 第十阶段追加交付：生产订单执行（BOM 预览 / 领料 / 报工）

### 29.1 范围与代码

- 新增 `frontend/src/views/warehouse/ProductionEntryWorkspace.vue`；
- 改造 `frontend/src/views/Production.vue`：保留原列表、筛选、详情抽屉、原状态/领料/报工/完工/费用/删除等全部操作；顶部“新建生产订单”和列表新增“表格执行”进入新工作空间；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`；调用既有 `productionApi.create/detail/changeStatus/release/issuePreview/issue/scanProcess`、`bomApi.activeFor`、`productApi.list`、`warehouseApi.options`；
- 同时修复公共网格 `EnterpriseSpreadsheetGrid` 的列集合动态变化：`watch(columns, syncColumns)` 同步列宽。生产工作空间在同一网格上从只读 BOM 预览列切换为可编辑领料列时，原本新增列没有 colgroup 宽度会被挤出可视区域；修复后 9 列领料网格可正常横向排布/编辑。

### 29.2 真实能力

- 新建：成品（finished_good）下拉、生产数量（>0 整数）、入库仓库、订单备注；选择成品自动加载启用 BOM，只读网格预览计划用料（SKU/名称/单位/单位用量/损耗率/计划需求/当前库存）；计划需求=ceil(单位用量×生产数量/base_qty)，实际以下达后端为准。
- 保存 `POST /production-orders` → 草稿（不扣库存、尚未展开材料/工序）。
- 下达 `POST /production-orders/{id}/status {action:'release'}`：原后端校验/固化 BOM 版本与快照、按 ceil 展开 ProductionMaterial 需求、生成默认工序并返回已下达。
- 领料网格：切换为 `productionApi.issuePreview` 实时物料行（SKU/名称/单位/需求/已领/待领/可用库存/库存状态），可编辑“本次领料数量”（≥0、≤待领，默认待领）；支持单列粘贴、错误列表定位。
- 确认领料 `POST /production-orders/{id}/issue`：body `{items:[{product_id,quantity}], warehouse_id, idempotency_key}`；幂等键每次预览/成功后轮换；原后端按物料真实扣库存并写 `生产领料` 流水，返回后刷新详情与预览。
- 工序报工：工具栏“报工下一步：<工序>”调用 `POST /production-orders/{id}/processes/{process_id}/scan`，由后端记录当前账号/时间，订单 released→in_progress，并触发既有 IPQC；可重复逐道报工直到完成。
- 完工入库/费用/取消/删除仍走原生产页面既有 UI/后端，本阶段不改动；不修改任何后端库存/财务逻辑。

### 29.3 E2E 证据

- API 新建隔离成品 `E2E 混合生产成品` 及启用 BOM（RM-1001 单位用量 2、RM-2001 1.5，审批通过）；MAIN 仓基线 SKU 数量记录。
- 生产中心点击“新建生产订单”，工作空间选成品，只读网格 2 行：RM-1001 计划 2、RM-2001 计划 2；数量改 2 后计划需求 4 / 3、计划总需求 7。
- 保存 → MO 单号、草稿；API 回读 draft、product_id=新成品、quantity=2、remark 正确、materials=[]。
- 点击“下达生产”确认：
  - released、bom_id 正确
  - materials required_qty `[4,3]`、issued_qty `[0,0]`
  - process_total>0、process_done=0、首工序 pending
  - 下达后库存数量仍等于基线（未领料）
- 领料网格切换为 9 列编辑模式（RM-1001 本次默认 4、RM-2001 本次默认 3）。
- 将 RM-1001 本次领料改 2（部分领料），本次领料合计 5；确认领料后：
  - API 回读 RM-1001 issued=2/remaining=2，RM-2001 issued=3/remaining=0
  - MAIN 仓 RM-1001 库存较基线 −2，RM-2001 较基线 −3
  - `/api/inventory/logs` 关键字 MO：`生产领料` 2 条，变动绝对值合计 5
- 点击“报工下一步：备料”确认：
  - 订单状态 in_progress
  - process_done=1，首工序 completed、operator=admin、scanned_at 有值
- 全量前端 E2E：36 passed / 1 skipped；新增生产执行 1 条通过，全部既有 hybrid 与回归通过。

### 29.4 第十阶段仍未完成

- 新工作空间只覆盖：新建草稿 → 下达 → 领料 → 工序报工下一步；完工入库/取消/删除/生产费用/超领审批/费用成本结算仍走原页面，未迁入新网格。
- 报工只实现逐道“报工下一步”，不含批量报工、不良品/返工/报废/派工高级报工模块（生产中心的高级协同另有既有页面）；领料网格未展示/编辑批次库位（原抽屉的批次详情与高级领料仍保留）。
- 未单独 E2E 覆盖：缺料后端拒绝、幂等重复提交、无 BOM 下达失败、全部领齐后完工入库回写成本、工序全部完成、质检 IPQC 检验闭环。
- 新生产工作空间无本地草稿恢复、无服务器草稿并发版本令牌。
- 质量检验、财务明细、Excel 文件导入导出、AI 识别置信度进网格、摄像头/移动扫码、虚拟滚动、草稿并发版本令牌仍未完成。

## 31. 第十二阶段追加交付：财务总账手工凭证

### 31.1 范围与代码

- 新增 `frontend/src/views/warehouse/LedgerVoucherWorkspace.vue`；
- 改造 `frontend/src/views/Ledger.vue`：原科目余额表、凭证列表/展开、自动生成凭证、期末结账/反结账/检查、三大报表等全部保留；两个“记一笔/手工凭证”按钮改为打开新表格工作空间（原对话框保留未用）；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`；调用既有 `ledgerApi.accounts/createVoucher/voidVoucher`；未新增或绕过总账服务/期间检查。

### 31.2 真实能力

- 凭证头：凭证日期（默认当日）、凭证摘要必填、期间只读提示；后端 `period_service.ensure_open` 校验期间是否结账。
- 分录网格：会计科目（真实会计科目自动补全/名称只读）、分录摘要、借方金额、贷方金额、往来对象；支持多行/单列粘贴、本地撤销重做、错误定位。
- 校验：日期/摘要必填；科目必须从候选项选择；借/贷金额≥0 且最多两位小数；同一分录借贷不能同时>0；至少要有一条有效分录；借方合计=贷方合计且>0；前端即时显示合计/差额/平衡状态，后端再校验。
- 保存 `POST /ledger/vouchers`：原总账服务核对科目、借贷平衡、期间开放后生成凭证号、status=posted、source_type=manual、分录余额；并即时刷新原凭证列表/报表。
- 已过账后只读展示，保留“作废凭证”入口 → `POST /ledger/vouchers/{id}/void`，作废后不再计入报表但保留留痕。
- 没有新增审批流或更改会计政策；应收/应付/发票/银行/税务等其他财务子模块仍由原页面保留。

### 31.3 E2E 证据

- 管理员读取真实 `/ledger/accounts`（至少两个启用科目，前两个作为本次分录科目），读取当月 `/ledger/vouchers` 凭证基线数量。
- 财务中心进入总账与报表 → 记账凭证 → 手工凭证，新工作空间两行分录，默认日期当日；填写凭证摘要 `E2E 收到客户货款`。
- 从第一行会计科目开始粘贴两行：
  - 科目 A：摘要 E2E 货款、借方 1000、贷方 0、往来 E2E客户
  - 科目 B：摘要 E2E 货款、借方 0、贷方 1000、往来 E2E客户
  - 自动补全真实科目名称；汇总借方 ¥1000.00、贷方 ¥1000.00、借贷平衡、错误 0。
- 不平衡校验：把第二行贷方改为 800 → 差额 ¥200.00；点击保存前端提示“借贷不平衡”，期间凭证数量不变（未创建）。
- 改回 1000 → 借贷平衡；点击保存 → POST `/api/ledger/vouchers` 响应：
  - voucher_no 匹配 `记-YYYY-MM-####`
  - status=posted、source_type=manual、created_by=admin
  - total_debit=1000、total_credit=1000、summary 正确
  - lines 两条科目/借/贷/往来对象正确
- 列表回读当月凭证数量基线 +1，凭证 id 存在且 status=posted、total 1000、2 条分录；UI 单号/状态已过账。
- 点击作废并确认 → 状态已作废，列表数量不变且该凭证 status=voided，作废按钮消失。
- 全量前端 E2E：38 passed / 1 skipped；新增总账凭证 1 条通过，全部既有 hybrid 与回归通过。

### 31.4 第十二阶段仍未完成

- 财务仅完成总账手工凭证子集；应收/应付/收款/付款/发票/银行对账/税务/对账总览/三单匹配等仍是原页面既有能力，未接入新表格工作空间，不能声称全部财务中心已完成。
- 工作空间仅新建/已过账作废，不提供旧手工凭证编辑/反过账/重新过账；手工凭证为既有“保存即 posted”，没有新增审批流。
- 未单独 E2E：已结账期间保存被拒、无效科目编码/后端校验、借贷同时>0、两位以上小数、金额0/空行过滤、凭证报表数值变化/作废后报表重算。
- 工作空间无本地草稿恢复、无并发版本令牌。
- Excel 文件导入导出映射、AI 识别置信度进网格、摄像头/移动扫码、虚拟滚动、服务器草稿并发版本令牌仍未完成。

## 30. 第十一阶段追加交付：质量检验结果登记

### 30.1 范围与代码

- 新增 `frontend/src/views/warehouse/QualityInspectionWorkspace.vue`；
- 改造 `frontend/src/views/QualityCenter.vue`：保留原质量中心全部概览、检验单列表、登记结果弹窗、质量放行、NCR 处置、CAPA、供应商质量、批次追溯、检验标准库等；检验单行操作新增“表格检验”进入工作空间；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`；调用既有 `qualityApi.inspectionDetail`、`qualityApi.submitInspection`；未新增/绕过质量后端，未改质量放行/NCR 处置逻辑。

### 30.2 真实能力

- 工作空间读取既有检验单：检验类型 IQC/IPQC/FQC/OQC、来源单号、到货数量、批次、检验模式、放行状态、标准/AQL 等只读展示。
- 待检且非免检时，可编辑一行检验结果网格：抽检数量、合格数量、不合格数量、检验备注、不合格原因；支持一行多列粘贴、本地撤销重做、即时校验。
- 前置校验：抽检>0 且≤到货；合格/不合格≥0；合格+不合格≤抽检且合计>0；不合格>0 时不合格原因必填。
- `POST /api/quality/inspections/{id}/submit`：只发送既有 `sample_qty/qualified_qty/unqualified_qty/remark/ncr_reason`，由原后端：
  - 判定 pass（released）/fail（held）/partial（held）
  - 记录 inspector/时间
  - 释放/重冻结库存隔离
  - 不合格自动生成 NCR（qty/remaining_qty/isolation_status）
- 已登记/免检单只读，不能重复提交；不合格处置、质量授权放行、CAPA 等继续走原质量中心界面。

### 30.3 E2E 证据

- API 准备隔离入库单（供应商、MAIN 仓、RM-1001×5 @42），确认入库：原后端自动创建 pending IQC 检验单（source_no=入库单号）；未用直接采购订单接收绕过 IQC。
- 管理员进入 `/#/quality` 检验单列表，按来源单号定位行：来料检验/待检；点击“表格检验”进入工作空间，单号/待检/一行网格。
- 网格默认抽检 5、合格 5、不合格 0；粘贴一行 `5 / 3 / 2 / E2E 抽检外观 / E2E 外观划伤`，回读各列、汇总与错误 0。
- 点击“提交检验结果”：
  - API 响应 inspection.result=partial、release_status=held、sample=5、qualified=3、unqualified=2、inspector=admin、inspected_at 有值
  - 响应 ncr 存在：qty=2、remaining_qty=2、isolation_status 有值
  - 详情回读同结果；`/quality/ncrs` 回读 NCR 存在，qty=2/remaining=2/source_no=入库单号
  - UI 状态标签部分合格，显示 NCR 单号提示，提交按钮消失
- 全量前端 E2E：37 passed / 1 skipped；新增质量检验 1 条通过，全部既有 hybrid 与回归通过。

### 30.4 第十一阶段仍未完成

- 新工作空间只登记整单汇总的抽检/合格/不合格数量与备注/不合格原因，不提供逐条检验标准指标（item_name/standard/method/逐项合格等）的网格编辑；这些高级指标仍在原检验标准库/后端能力中，未逐项 E2E。
- 已登记结果的查看用同工作空间只读呈现；NCR 处置、CAPA、质量授权放行、供应商质量、批次追溯、检验标准库未迁入新网格，仍由原质量中心处理。
- 未单独 E2E：pass/fail 分支、免检、重复提交被拒、抽检超到货、NCR 后续处置/关闭、hold 模式下实际冻结核对、库存隔离后的出库拦截。
- 质量工作空间无本地草稿恢复/并发版本令牌。
- 财务明细、Excel 文件导入导出、AI 识别置信度进网格、摄像头/移动扫码、虚拟滚动、草稿并发版本令牌仍未完成。

## 32. 第十三阶段追加交付：摄像头 / 移动扫码

### 32.1 范围与代码

- 改造公共 `frontend/src/components/ScanInput.vue`（被调拨、盘点、入库、出库列表详情等使用）：保留扫码枪/手输回车与真实 `productApi.scan` 查询；
- 新增摄像头按钮/对话框：`navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'},audio:false})` 打开后置摄像头预览，原生 `window.BarcodeDetector` 检测常见条码/二维码；
- 识别条码后走同一真实商品查询与 `productType` 类型校验，再 `emit('select', product)`；成功后关闭摄像头并回填当前网格；组件卸载/关闭/成功时停止媒体轨道并清理定时器；
- 清除/错误/权限拒绝/不支持 `BarcodeDetector` 时给出明确降级提示，扫码枪与手输继续可用；无新增后端接口、未伪造扫码日志或持久化操作人。

### 32.2 真实能力

- 摄像头扫码按钮 aria-label/data-test `open-camera-scan`；对话框 `摄像头扫码` 含 `<video>` 预览、状态/错误提示、关闭/重试按钮。
- 需要安全上下文与浏览器支持原生 BarcodeDetector（建议新版 Chrome/Android）；不支持时：`当前浏览器不支持原生 BarcodeDetector 摄像头扫码…`。
- 权限/设备错误处理：NotAllowedError/SecurityError 提示允许摄像头权限；设备不可用显示原因，并保留扫码枪/手输输入。
- 识别循环 260ms 调度，识别后调用真实 `productApi.scan`；未匹配/类型不符不会写网格并显示提示；成功后关闭摄像头停止媒体轨道。
- 复用现有调拨、盘点、入库、出库等工作空间的扫码回填能力（摄像头只是同一个 `select` 事件的另一种输入源），库存与业务仍由原后端保存/校验。

### 32.3 E2E 证据

- Playwright 启动时加入假 `BarcodeDetector` 和假 `getUserMedia`（用 canvas.captureStream 生成可播放视频流，经 `navigator.mediaDevices.getUserMedia` 返回）只用于验证真实浏览器 API 接线；后端、商品查询、调拨网格全部真实。
- `wh01` 登录 → 仓储中心 → 调拨 → 新建调拨单 → 从华东分仓（苏州）到主仓（上海）；等待源库存加载。
- 点击摄像头扫码按钮 → 对话框可见、`<video>` 已挂载 → 识别 `SKU-1001` → 后端商品查询命中 → 网格第一行自动回填：
  - product_sku=SKU-1001
  - product_name 工业级螺丝刀套装
  - from_location_code=E-01
  - 汇总“明细 1 / 50 行”
  - 摄像头对话框关闭
- 删除 `window.BarcodeDetector` 后再次打开摄像头 → 出现明确降级错误（包含 BarcodeDetector），关闭对话框后原扫码/手输输入仍可输入 SKU-1001 并保持首行真实商品，无回归。
- 全量前端 E2E：39 passed / 1 skipped；新增摄像头扫码 1 条通过，全部既有 hybrid 与回归通过。

### 32.4 第十三阶段仍未完成 / 限制

- **实体摄像头实拍/真实手机权限授权未由自动 E2E 验证**：E2E 用假 canvas MediaStream 和假 BarcodeDetector，仅证明组件调用真实浏览器 getUserMedia/BarcodeDetector 接口、真实商品查询与网格回填；需人工在 HTTPS/localhost 真机验收实际识别准确率/对焦/权限弹窗。
- 目前只支持浏览器原生 BarcodeDetector 可解码的条码格式；未见原生接口的浏览器没有引入第三方 JS 解码库，只显示降级提示。
- 没有独立扫码日志、操作人持久化、误扫撤销 UI、手电筒/切换摄像头/变焦控制；扫码结果仍需人工确认后保存。
- 剩余大项：Excel 文件导入导出映射、AI 识别逐字段置信度进网格、大规模虚拟滚动、服务器草稿并发版本令牌/乐观锁、其他财务明细新工作空间。

## 33. 第十四阶段追加交付：服务器草稿乐观锁

### 33.1 范围与代码

- 数据库/模型：`SalesOrder`、`PurchaseOrder`、`OutboundOrder`、`StocktakeOrder`、`InboundOrder` 新增 `row_version` 整型默认 1；`database.py::_ensure_hybrid_row_versions` 为老 SQLite 库 `ALTER TABLE ... ADD COLUMN row_version INTEGER NOT NULL DEFAULT 1`，不重建/不删旧数据；
- 新 `backend/app/versioning.py`：`ensure_version(obj, expected)` 不匹配返回 HTTP 409（含服务器/客户端版本提示，未写入任何数据），`bump_version(obj)` 成功更新版本 +1；
- 请求 schema：`SalesOrderUpdate`、`PurchaseOrderUpdate`、`InboundCreate`（PUT 用）、`StocktakeSave`、`OutboundUpdate` 增加可选 `expected_version`；
- 后端 PUT/POST 更新处理：`purchase.py update_order`、`sales.py update_order`、`inbounds.py update_inbound`、`stocktakes.py save_items`、`outbounds.py update_outbound`；在状态/权限检查后、任何字段修改前检查版本；成功后 bump；序列化 sales/purchase/inbound/stocktake/outbound 返回 `row_version`；
- 前端新工作空间：采购、销售、入库草稿 PUT/POST payload 带 `expected_version: detail.row_version`；盘点 `stocktakeApi.saveItems` 接收 options 并传 `expected_version`；成功响应回填新的 `row_version`，失败保留本地未保存草稿供恢复；旧 API 未传 expected_version 保持兼容（可选，不强制），但一旦带旧版本即 409。

### 33.2 真实能力

- 典型两用户场景：A/B 读取同一草稿 v1；A 用 v1 成功更新 → 服务器 v2；B 提交 v1 → 409 且服务器保持 A 数据，不覆盖；B 本地输入保留，可刷新/恢复后基于最新版本重试。
- 版本范围：销售订单、采购订单、入库单、盘点单、出库单；均以真实数据库行 `row_version` 为准，不依赖前端时间/本地状态。
- 兼容性与边界：
  - 旧客户端不传 expected_version 仍可更新（为了不破坏既有调用）；新工作空间（采购/销售/入库/盘点）全部带令牌。因此不是对任意旧 API 客户端的强制锁。
  - 调拨单后端仍无“更新已保存草稿 PUT”，调拨并发保护仍不可用；
  - BOM（版本/审核流）、库存调整单（无 PUT）、生产订单成本等未纳入本阶段 row_version；
  - 未做自动合并/字段级合并，冲突统一 409 提示刷新重试。

### 33.3 E2E 证据

- 采购 UI 冲突：
  - API 创建采购草稿 v1（row_version=1）→ 管理员采购订单列表点“编辑”进入工作空间，网格数量 2。
  - UI 将数量改为 3（未保存）；另一用户/客户端用 expected_version=1 PUT 同草稿成功（remark 竞争者更新、数量5、金额210、row_version=2）。
  - UI 点击保存 → PUT 返回 **409**，detail 包含“已被其他用户更新”；UI 出现错误提示。
  - 服务器回读仍为竞争者的 remark、数量5、金额210、row_version=2；UI 网格仍保留自己的未保存数量3，未被服务器覆盖；localStorage 保留该草稿的未保存本地草稿（含数量3，供恢复）。
- API 直接验证：
  - 销售订单：创建 v1 → expected1 PUT 成功 v2；expected1 再 PUT → 409；详情仍 remark=成功更新、数量2、total178、row_version2。
  - 入库单：创建 v1 → expected1 PUT 成功 v2；expected1 再 PUT → 409；详情仍 remark=成功更新、row_version2。
  - 盘点单：创建 v1 → saveItems expected1 成功 v2（actual_qty 按预期变化）→ 旧 expected1 再提交 → 409；详情实盘数量仍为 v2 的目标值、row_version2。
- 全量前端 E2E：40 passed / 1 skipped；新增乐观锁 1 条通过，全部既有 hybrid 与回归通过。

### 33.4 第十四阶段仍未完成 / 注意

- 出库单 PUT 的 expected_version 校验已接入后端并有序列化版本，但本轮未单独 E2E 出库单 PUT 冲突（现有新出库工作空间只创建新草稿；旧 Outbounds 更新接口无 UI 编辑入口）。
- 调拨单无 PUT；BOM/生产/质量/财务等其他写接口未统一接入 row_version。
- 未做强制 If-Match/旧调用方拒绝策略；未做冲突自动合并、版本历史表或真实并发事务压力测试；仅顺序模拟两用户（先成功提交再旧版本提交）。
- 仍需完成：Excel 文件导入导出映射、AI 识别逐字段置信度进网格、大规模虚拟滚动、其他财务明细新工作空间等。

## 34. 第十五阶段追加交付：真实 XLSX 文件导入导出映射

### 34.1 范围与代码

- 新增后端 `backend/app/routers/spreadsheet_io.py`（main.py 注册 `/api/spreadsheet-io`）：
  - `POST /parse`：仅接收真实 `.xlsx`（非 CSV 改后缀），大小≤5MB、≤2000 数据行、≤100列、只读首个工作表；openpyxl 解析表头与二维标量数据，日期转 ISO、数字保留；
  - `POST /export`：按前端列映射（key/label）与行数据用 openpyxl 生成真实 XLSX，加粗表头/冻结首行；用户文本以 `= + - @` 开头加单引号防公式注入；返回附件下载；
  - 两个接口都仅登录依赖 `get_current_user`，只处理文件，不写业务单据/不改库存，权限仍由后续既有业务 API 校验。
- 前端 API `spreadsheetIoApi.parse/export`；新增 `SpreadsheetFileIo.vue`（`Excel 导入` / `导出 Excel` 按钮、隐藏 file input、字段映射对话框、映射预览、必填缺失拦截）；
- 已接入 **采购订单工作空间** 与 **销售订单工作空间**：导入把映射后的数据生成 TSV，含网格列标题行，交 `gridRef.applyPaste(text)` 走公共网格真实自动补全/类型转换/校验/撤销历史，不直接伪造 product_id；最终仍需用户保存草稿，经原后端保存（并带乐观锁 expected_version）。
- 导出只取当前网格非空已填行，映射所有可见列（包括只读名称/金额等），调用后端生成 XLSX 并浏览器下载。

### 34.2 真实 E2E 证据

- 输入 fixture `frontend/e2e/fixtures/purchase-items-import.xlsx` 是用 openpyxl 生成的真实 XLSX，工作表“采购原始数据”，自定义表头 4 列：物料编号/订购数量/含税单价/备注，2 行 RM-1001×4@42、RM-2001×2@58。
- 管理员新建采购工作空间→点击 Excel 导入→filechooser 上传 fixture（真实 multipart 后端 parse）：
  - 映射弹窗显示文件名、2 行数据、4 列；目标可编辑网格列 3 个（物料编码/数量/单价）
  - 手动映射：物料编码←物料编号、数量←订购数量、单价←含税单价；截图 `excel-import-mapping.png`
  - 应用后公共网格 2 行：SKU RM-1001/RM-2001，名称真实补全冷轧钢板 Q235/原木浆纸张 70g，数量 4/2、单价 42/58、金额 168.00/116.00，汇总金额 ¥284.00、错误0；截图 `excel-import-applied.png`
- 点击导出 Excel → 下载文件名匹配 `purchase-order-items-<14位时间>.xlsx`；保存 `docs/qa/HYBRID_ERP/purchase-order-items.xlsx`；用后端 `/parse` 重新读取该下载：
  - 工作表名采购订单明细；2 行数据；headers 精确为 [物料编码,物料名称,单位,数量,单价,金额,识别置信度]
  - 回读行 [RM-1001,4,42]、[RM-2001,2,58]
  - 另用 openpyxl 本地回读确认 3 行 7 列（表头+2数据）
- 再点保存草稿 → POST `/api/purchase-orders` 成功生成真实草稿：items 名称/数量/单价 为冷轧钢板 Q235 4 42、原木浆纸张 70g 2 58，total_amount=284，`.workspace-no` 显示真实 order_no。
- 全量前端 E2E：41 passed / 1 skipped（仅 spreadsheet-performance 显式跳过）；新增 XLSX IO 1 条通过，全部既有回归通过。
- 回归修复：CI 曾出现入库测试在供应商下拉加载中的抖动（等待选项被重渲染），入库工作空间给供应商 select 增加 `loading` 禁用与 `data-options-ready`，测试等待 ready；后续 CI 需要重新验证。

### 34.3 第十五阶段仍未完成 / 注意

- 文件导入导出入口只加在采购订单、销售订单两个工作空间；入库、盘点、调拨、BOM、生产、质量、总账等没有全部添加文件映射按钮，仍可用原剪贴板粘贴或原页面导入。
- 只解析首个工作表；不支持 `.xls` 旧格式、CSV 改后缀、公式计算（data_only=true 若未缓存则空）、合并单元格解码、多表选择或错误行报告；导入超出上限会被拒。
- 导入会把映射数据从当前选中起始行写入（可能覆盖当前网格已有内容），没有单独追加/去重/逐行提交预览；行数上限遵守网格 maxRows；最终需人工保存业务单据。
- 导出只含当前网格已填数据/当前列，不包含审核状态/后端计算但未显示字段；没有导出审计日志/文件权限新模型。
- 仍剩：AI 识别逐字段置信度进网格、大规模虚拟滚动、其他财务明细新工作空间及质量高级路径等。

## 35. 第十六阶段追加交付：AI 识别逐行置信度进网格

### 35.1 范围与真实口径

- 后端 `backend/app/services/vision.py`：
  - 每页识别后把模型 `uncertain` 字符串列表传入 `_normalize_item`；
  - 每行输出 `confidence = { product_match, fields:{name,quantity,unit_price}, overall, uncertain_fields, basis:'heuristic_v1' }`；
  - `product_match` 直接来自商品候选匹配分（score 0–100，best/candidates[0]）；字段分为启发式：字段存在/模型未标不确定=95，推导(由金额推数量/单价)=70，缺失=45，模型 uncertain 标记=44；overall 结合匹配分和字段分，未匹配商品或 uncertain 时上限55/59；`confidence_basis` 顶层明确说明非校准概率、低分只提示不阻止保存；
  - `uncertain` 中行号 tokens 对 `items[i]/item i/第i行/line i` 保守匹配（0/1 基歧义时可能同时影响相邻行），无行号但字段名如数量/单价会影响对应字段；
  - 新 `backend/tests/test_vision_confidence.py` 4 条单测：高分、uncertain 数量低分、无候选低分、推导/缺失单价分差。
- 前端采购/销售工作空间：
  - 网格新增只读列 `recognition_confidence` 标签“识别置信度”：显示 `综合 95% · 匹配 95%` / `综合 55% · 匹配 92%`；
  - 低于60 的单元格黄色 `.is-warning`，`validate` 返回 warning（不是 error），不增加错误数、不阻止保存；
  - aside 修改为即使错误数为0也显示 warning 列表（原先只显示“暂未发现校验问题”），可读“识别置信度55%（低于60）：请核对 数量；警告不阻止保存”；
  - 从识别响应映射 confidence 到行，local draft `serializeItem` 保留；手动清空/重选商品会清空该行旧 confidence（避免把旧识别分当新选择）。

### 35.2 E2E 证据

- 真实外部视觉模型未配置 Key：E2E 用 Playwright 拦截 `/api/vision/recognize`，返回符合后端 confidence 合同的识别响应（两行：RM-1001 高分95/95、RM-2001 候选92但数量 uncertain 字段44、overall55）；页面其余真实商品查询、校验、保存走真实后端。
- 管理员新建采购工作空间→上传照片 mock 文件→点击“识别 1 页”→真实 `DocRecognize` 处理 mock 响应：
  - 网格两行 SKU RM-1001/RM-2001
  - 第一行“综合 95% · 匹配 95%”非 warning
  - 第二行“综合 55% · 匹配 92%”有 `.is-warning`
  - aside 显示识别置信度55%（低于60）、请核对 数量、警告不阻止保存
  - 汇总错误 0
  - 截图 `ai-confidence-grid.png`
- 点击保存草稿 → POST `/api/purchase-orders` 成功真实草稿：status=draft、total_amount=284、两行数量/单价 [[4,42],[2,58]]、workspace-no 真实 order_no；低置信只是警告，不阻止保存。
- 后端 `python -m pytest tests/test_vision_confidence.py -q`：4 passed。
- 全量前端 E2E：42 passed / 1 skipped（仅 spreadsheet-performance 显式跳过）。
- 回归：新增 confidence 列后，XLSX 导出表头增加“识别置信度”，同步修正 Excel 回读断言并重跑通过。

### 35.3 第十六阶段仍未完成 / 限制

- **不是模型校准概率**：未修改 LLM prompt 要求模型输出逐字段数字概率，也未训练校准；只是已有候选匹配分 + uncertain 标记 + 字段存在/推导状态的启发式。若需要真实模型逐字段概率，需接入模型结构化 confidence 并重新校准。
- 没有用真实视觉 API Key/真实图片跑端到端（E2E 仅拦截识别 API 返回合同 mock；后端数值 helper 用单测验证）；真实模型 uncertain 文本与 heuristics 的匹配效果需要人工样本验证。
- 仅采购订单、销售订单网格有新列；入库/生产/出库等其它 DocRecognize 消费方未加 confidence 列；confidence 不写入业务单据持久字段/不进入审批/不改变后端保存规则；手工选择商品清空旧分后无新分。
- 仍剩：大规模虚拟滚动、其他财务明细新工作空间（应收/应付/发票/银行/税务）、质量高级路径等。

## 36. 第十七阶段追加交付：公共网格大规模虚拟滚动

### 36.1 范围与实现

- `frontend/src/components/spreadsheet/EnterpriseSpreadsheetGrid.vue` 新增 props：`virtualThreshold` 默认120、`rowHeight` 默认32、`virtualOverscan` 默认8；
- **超过阈值才启用**（≤120行保持原全量渲染，不改变所有既有工作空间的小表单 DOM）；启用后 tbody 只渲染 `[virtualStart, virtualEnd)` 窗口里的真实 `<tr>`（约可视 ~18 行 + 上下8行 overscan ≈36行），上下插入 `.virtual-spacer` 真实高度占位保持滚动条总高度/滚动位置；
- 滚动容器 `ref="scrollRef"` + `@scroll="onVirtualScroll"`：更新 scrollTop/clientHeight，若正在编辑先 commitEdit；窗口用 scrollTop/rowHeight 计算，clamp 防 rows 缩短后越界；
- `selectCell` / `moveActive` 调用 `ensureRowInVirtualWindow(row)`：键盘/聚焦移动到窗口外行先调整 scrollTop 并同步窗口，再 nextTick `scrollIntoView`；鼠标点击/双击/输入/校验/撤销重做/粘贴全部仍使用真实 `rowIndex` 与原始 model row，不复制/不改行索引；
- 现有新增行/校验/滚动/自动补全/错误定位/本地草稿不变；仅 DOM 层按窗口裁剪。

### 36.2 E2E 与显式基准证据

- 新增默认 E2E `hybrid-virtual-scroll.spec.js`（1/1 PASS，1.1s）：
  - 加载真实网格 Vite fixture `spreadsheet-benchmark.html`，render 5000 行
  - metrics：totalRows=5000、domCells<1000（远小于5000×6=30000）、domRows 5..120、spacerRows≥1
  - 首行 `.spreadsheet-cell[data-row=0]`=SKU-000001；末行 `data-row=4999` 不在 DOM（未渲染）
  - 滚动 scrollTop=scrollHeight → 末行 `data-row=4999` 可见且文本 SKU-005000，首行不在 DOM，domCells仍<1000
  - 末行 quantity 双击编辑填777 → Enter → 可见单元格/真实 model row quantity 变777，证明行号未错位可编辑
  - 滚回头部 → 首行 SKU-000001 恢复可见、末行移除，滚动高度 > 视口可滚动；截图 `virtual-scroll-bottom.png`
- 显式运行 `RUN_SPREADSHEET_BENCH=1 ... spreadsheet-performance.spec.js`：1/1 PASS，记录实测（frontend/benchmarks/spreadsheet-performance.json）：
  - 100行：DOM cells 600 / domRows100 / 无spacer（阈值以下原样全量）
  - 500行：DOM cells 216 / domRows36 / spacerRows2 / 首屏26ms / 粘贴500行58.6ms / 平均帧16.4ms
  - 1000行：DOM cells 216 / domRows36 / spacerRows2 / 首屏12ms / 粘贴1000行55.6ms / 平均帧15.9ms
  - 5000行：DOM cells **216 vs 30000**（约0.72%） / domRows36 / spacerRows2 / 首屏26.5ms / 单格更新39.1ms / 粘贴5000行30000 cells 1134.1ms / 撤销58.1ms / 平均帧14.5ms / memory约10MB
  - benchmark spec 已更新：验证≤100行全量、>100行窗口化上界与 TotalRows 一致；滚动后回顶部再核对撤销/首行值；benchmark fixture metrics 增加 domRows/spacerRows/totalRows；说明从“未虚拟化”改为窗口化。
- 全量前端 E2E：43 passed / 1 skipped（仅 performance 显式跳过）；既有全部回归通过（小表单未受阈值影响）。

### 36.3 第十七阶段限制 / 仍未完成

- 固定行高32px（当前样式），不支持动态换行/变高行的 ResizeObserver；若单元格高度变化需升级；
- 只做行窗口化，列/横向固定列仍全量渲染；粘贴/校验/撤销仍遍历全部模型行（5000行粘贴1.13s、撤销58ms），不是操作级虚拟化；
- 未做滚动节流/异步分页加载，数据仍需已在客户端 props.rows；未做移动端超高行触摸惯性基准；
- 仍剩未完成：其他财务明细新工作空间（应收/应付/发票/银行/税务/对账/三单匹配等）、质量高级路径（逐条标准指标/NCR处置/CAPA/授权放行等）、部分模块异常分支与真实视觉/真机摄像头人工验收等。

## 28. 第九阶段追加交付：BOM 主从管理

### 28.1 范围与代码

- 新增 `frontend/src/views/warehouse/BomEntryWorkspace.vue`；
- 改造 `frontend/src/views/Bom.vue`：原列表、筛选、库存/缺料/成本/版本/影响分析/复制/停用等操作保留；顶部“新建 BOM”和列表草稿/编辑入口进入新表格工作空间；
- 复用 `DocumentEntryWorkspace`、`EnterpriseSpreadsheetGrid`；调用既有 `bomApi.list/detail/create/update/audit`、`productApi.list`，未新增或绕过 BOM 后端。

### 28.2 真实能力

- 头部：成品（仅 finished_good 下拉）、BOM 名称、版本、基础数量（>0，可小数）、BOM 备注、变更原因；成品选择自动带出默认名称。
- 子件网格：物料编码自动补全（真实原料/成品/半成品档案），名称/单位只读；单位用量（>0 小数）、损耗率（0–1，如 0.05 表示 5%）、工序、备注可编辑。
- 多行粘贴：`物料编码 / 单位用量 / 损耗率 / 工序 / 备注`；错误列表定位；子件不能等于成品自身或未匹配真实物料；后端最终校验循环引用。
- 新建 `POST /boms` → 由后端强制为 draft/inactive，必须审核才生效；草稿/已驳回编辑 `PUT /boms/{id}` 保持同一 id；已审核修改 PUT 由后端自动生成新版本，旧版本保留（工作空间收到 versioned 新单号并提示）。
- 审核流转：`POST /boms/{id}/audit`：
  - draft/rejected → submit → pending（待审核，明细只读）
  - pending → approve（审核通过，原后端校验循环、停用同产品旧有效版本、记录审核人/时间，状态 approved/active）或 reject（驳回）
  - approved → obsolete 停用 / reopen 反审核；被未完成生产订单引用时后端拒绝停用/反审核。
- 保留 BOM 页面既有库存/缺料/逐层库存/成本/影响/版本等真实只读接口与 UI；本轮不改库存或财务，也未改 BOM 审批角色（后端仍是 `bom:manage`）。

### 28.3 E2E 证据

- API 新建隔离的成品 `E2E 混合交互成品`（`productApi.quick` finished_good，初始库存 0），在 BOM 中心点击“新建 BOM”进入工作空间。
- 选择成品自动带出 `E2E 混合交互成品 BOM`；粘贴两行：
  - `RM-1001` 单位用量 2、损耗率 0.05、工序 下料、备注 钢板
  - `RM-2001` 单位用量 1.5、损耗率 0、备注 纸张
  - 自动补全名称/单位，子件 2 行、单位用量合计 3.5、错误 0
- 保存草稿：BOM 单号、audit_status draft、status inactive、product_id=新成品、name 正确、子件 SKU/用量/损耗率/工序回读匹配。
- 草稿 PUT：子件 1 用量 2→2.5，同一 id 更新、audit_status 仍 draft、明细回读 2.5；不生成新版本。
- 提交审核：pending、status inactive、保存按钮隐藏/明细只读；点击审核通过：原后端校验通过并生效 → audit_status approved、status active、auditor=admin、audited_at 有值、明细仍 2.5。
- 审核通过后成品库存仍为原值（BOM 不改变库存）。
- 全量前端 E2E：35 passed / 1 skipped；新增 BOM 1 条通过，此前退货/出库/销售/采购/仓储及其他回归全部通过。

### 28.4 第九阶段仍未完成

- BOM 工作空间暂不提供替代料、客户供料字段、默认仓库/库位、费用参数（人工/能耗/制造费用）、税率/工价等高级字段的编辑；这些字段在原详情/原页面保留，编辑现有 BOM 时通过 hydrate/serialize 保留其已有值，但未做逐字段 E2E 覆盖。
- 已审核 BOM 修改自动新版本、停用/反审核、驳回后重新提交、循环引用/未完成工单阻塞、成本/库存联动新接口未在本轮 E2E 单独覆盖。
- BOM 工作空间无本地草稿恢复、无并发版本令牌（后写覆盖仍 BLOCKED）。
- 生产领料/报工、质量、财务、Excel 文件导入导出、AI 识别置信度进网格、摄像头扫码、虚拟滚动仍未完成。
