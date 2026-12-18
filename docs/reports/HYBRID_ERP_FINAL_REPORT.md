# AI-ERP 企业级混合式交互架构升级 — 首阶段与第二阶段交付报告

报告日期：2026-12-18

本报告记录 PR #97 上两个连续交付切片：**阶段一：公共 EnterpriseSpreadsheetGrid + 库存调拨真实业务闭环；阶段二：复用同一网格与工作空间的库存盘点真实闭环（含服务器草稿重复编辑、差异审批与库存调整）**。其余业务模块、文件导入、识别、摄像头扫码等仍按后续 PR 推进；未完成项明确标记，不以静态页面或按钮冒充完成。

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
| **#97（本 PR）** | `feat/hybrid-erp-interaction` | **OPEN / 非 Draft** | 含阶段一与阶段二；最新提交的 CI 结果见 PR checks |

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
| 销售订单 / 销售出库 / 销售退货 | 未开始 | 审计当前字段与状态机完成；下一期接入 |
| 采购订单 / 入库 | 未开始 | 审计完成；未修改原页面 |
| 库存调整 | 未开始 | 审计完成；局部编辑逻辑留在原页面 |
| BOM 工程 | 未开始 | 审计完成；版本/审核规则未动 |
| 生产领料 / 报工 | 未开始 | 审计完成；计划/实际口径未改 |
| 质量检验 | 未开始 | 审计完成；放行/处置沿用原服务 |
| 财务明细 | 未开始 | 审计完成；未触碰记账/审批/过账 |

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
| 全量前端 E2E | 23 passed / 1 skipped（仅需显式开启的 spreadsheet 性能基准被跳过） |
| `RUN_SPREADSHEET_BENCH=1` 性能基准 | 1/1 PASS，100/500/1000/5000 全完成 |
| 后端 `test_pr04_warehouse_closure.py` | 6/6 PASS |

E2E 过程已修复真实问题：工作空间 setup 的 `rowSeq` 初始化顺序（TDZ）、工作空间 z-index 遮挡 Element Plus 下拉/确认框、v-for 模板 ref 为数组导致键入后未聚焦编辑器、`clearSelectedCells` 误用 prop `.value` 导致 Delete 无效。未通过修改预期数字或跳过失败来规避。

第二阶段补充：修复盘点完成确认文案中差异数量误读 `summary.qty` 导致显示 `undefined`，改为 `summary.quantity`；盘点扫码时对同物料多库位要求先定位选行，不擅自把数量记到错误库位。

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

当前是运行截图人工/自动布局检查，不是跨 OS 像素 diff 基线。

## 17. 未完成项目

- 除库存调拨、库存盘点外的其余业务中心尚未接入新网格；没有完成销售订单、采购订单、入库、出库、库存调整、BOM、生产领料/报工、质量检验、财务明细的完整闭环。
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
