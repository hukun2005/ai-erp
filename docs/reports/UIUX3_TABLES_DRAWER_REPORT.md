# UIUX 3.0 Batch 5-8：全局表格工具栏、详情抽屉 / 生命周期、表单体验与响应式深色适配报告

- 分支：`feat/ui-ux-3-visual-polish`（基于 `5aaae3a`，未切分支、未 commit / push、未更新安装包）
- 范围：仅前端表格工具栏、销售/采购列表与详情抽屉、表单体验、响应式与深色适配，以及对应 E2E / 截图 / 本报告
- 未改动：后端、权限、`tokens.css` / `main.css`、`MainLayout` / `PageHeader` / `SideNav` / `BusinessCenterTabs` / `ProductionCenter` / `CenterWorkbench` / `Dashboard` / `DecisionCenter`、其他中心页面与工作空间组件；保留了其他 agent 的 shell / centers 修改

## 1. 修改范围

### 新增

| 文件 | 作用 |
| --- | --- |
| `frontend/src/components/TableToolbar.vue` | 公共表格工具栏：左侧搜索 / 筛选 / 高级筛选 / 重置 / 查询，右侧导出 / 导入 / 刷新 / 更多与调用方动作；按 props / slots 能力动态显示 |
| `frontend/src/components/DocumentLifecycle.vue` | 公共单据生命周期时间线：汇总审批记录、审计日志（有权限时）与单据关联时间线，另以详情真实字段兜底；无记录展示空态 |
| `frontend/e2e/uiux3-tables.spec.js` | UIUX 3.0 表格 / 抽屉 / 生命周期 / 表单 / 响应式 / 深色 E2E，真实后端、默认 Playwright 配置 |
| `docs/qa/UIUX_3_0/checks/*.png` | 本次新增的 6 张检查截图（见第 6 节） |
| `docs/reports/UIUX3_TABLES_DRAWER_REPORT.md` | 本报告 |

### 修改

| 文件 | 改动 |
| --- | --- |
| `frontend/src/components/ProTable.vue` | 工具栏改用 `TableToolbar`，保留原搜索、`filters` slot、高级筛选与方案、密度切换、列设置、导出、刷新、`actions` slot；筛选激活时显示「重置」；高级筛选面板仍使用 `.filter-panel` / `.filter-field` 原结构 |
| `frontend/src/components/spreadsheet/EnterpriseSpreadsheetGrid.vue` | 网格内置统一工具栏：行数、清晰选区数量（格 / 行 × 列）、当前单元格、查找定位、撤销 / 重做 / 复制选区；全部使用已有 `undo/redo/copySelection/focusCell` 能力；颜色改为设计令牌；不再依赖全局注册的 Element Plus 组件（独立基准 fixture 仍可用） |
| `frontend/src/components/spreadsheet/SpreadsheetFileIo.vue` | 导入 / 导出按钮纳入 `TableToolbar` 的 inline 布局；保留原按钮、文案、`data-test="excel-import" / "excel-export" / "excel-file-input"`、导入映射弹窗与全部功能；映射弹窗深色令牌与窄屏单列适配 |
| `frontend/src/views/SalesOrders.vue` | 列表工具栏接入 `TableToolbar`；客户筛选保留在工具栏，日期范围 / 金额区间 / 排序归入可展开「高级筛选」；「打印本页 PDF」进入「更多」；批量栏标明「已选 N 张草稿订单」；详情抽屉接入 `DocumentLifecycle`、移动端全宽、关闭后恢复 `main.content` 滚动位置且不重置筛选；复制订单弹窗增加表单分组、必填标记、行内明细错误、失败保留输入与错误提示、loading、离开确认（`before-close` / `beforeunload`） |
| `frontend/src/views/PurchaseOrders.vue` | 列表工具栏接入 `TableToolbar`；状态 / 供应商保留在工具栏，日期 / 金额 / 排序归入高级筛选；打印本页 PDF 进入「更多」；行操作收敛为「详情 + 常用主动作 + 更多」，低频打印 / 到货进度 / 驳回 / 取消 / 删除进入更多并保留确认与权限；详情抽屉接入 `DocumentLifecycle`、加载态、移动端全宽、底部「关闭」、真实字段描述与关闭后滚动恢复；旧采购弹窗同步表单分组 / 必填 / 行内错误 / 失败保留 / loading / 离开保护 |

> 说明：销售 / 采购当前实际新建、编辑入口是 `SalesOrderEntryWorkspace` / `PurchaseOrderEntryWorkspace`（不在本次允许修改清单内），它们已具备必填校验、即时错误、保存 loading、失败保留本地草稿与 `beforeunload` / 路由离开保护；本次未改这两个工作空间文件。本次表单增强落在允许修改的销售「复制为新订单」弹窗（`SalesOrders.vue` 内真实可达入口）与采购弹窗（`PurchaseOrders.vue`）。

## 2. 复用组件与能力保留

### TableToolbar（新增公共组件）

- 左侧：搜索框（`searchable`）、`filters` slot、高级筛选按钮（`showAdvanced` / `advancedOpen` / `activeFilterCount`）、重置（`resetVisible`）、查询（`searchButton`，文案可通过 `searchButtonLabel` 配置，电子表格用「查找」）。
- 右侧：`actions` slot、导出（`exportable` / `exportLoading` / `exportLabel`）、导入（`importable` / `importLoading` / `importLabel`）、刷新（`refreshable` / `refreshLoading`）、更多（`moreActions` 或 `more` slot，支持 danger / disabled / divided）。
- 所有入口都由 prop 或 slot 能力控制；父页面按既有权限（`v-perm` / `userStore.hasPerm`）与真实功能传入，没有能力时不渲染无效按钮。
- 响应式：flex-wrap、`min-width: 0`、搜索框弹性宽度与 max-width；`variant` 支持 `plain`（ProTable）、`card`（销售 / 采购列表）、`inline`（文件工具栏）、`embedded`（网格内嵌）。
- 主题：全部颜色使用 `--erp-*` 设计令牌并提供浅色兜底，不依赖主题判断。
- 显式导入 `ElButton / ElInput / ElDropdown / ElIcon` 与图标，使电子表格基准 fixture（未安装 Element Plus 插件）仍能渲染可交互控件。

### EnterpriseSpreadsheetGrid

- 保留原有：虚拟滚动阈值（默认 120 行）、上下占位、固定列、列宽拖拽、列集合动态切换、剪贴板 TSV 解析 / 序列化、粘贴、撤销 / 重做历史（上限 100）、逐格 / 行校验、`validation-change` / `paste-applied` / `notice` 事件、`defineExpose` 的全部方法。
- 新增工具栏：`共 N 行`、`已选 N 格（R 行 × C 列）`、`当前：第 X 行 · 列名`、查找输入 + 「查找」（从当前单元格顺序定位、必要时调整虚拟窗口并 `scrollIntoView`，不改行数据与索引）、「撤销」「重做」「复制选区」。
- 工具栏所有键盘事件在工具栏容器内 `stop`，不会触发网格快捷键；按钮操作后焦点回到网格根节点。
- 查找定位在 5000 行数据上验证可定位到末行 `SKU-005000`，且 DOM 仍保持窗口化。
- 深色 / 浅色：边框、表头、奇数 / 偶数行、只读、选区、活动格、校验三角、编辑器、补全浮层、空态、必填星号、工具栏摘要均使用设计令牌。

### SpreadsheetFileIo

- 现在由 `TableToolbar variant="inline"` 承载原有「Excel 导入」「导出 Excel」两个按钮，原 `data-test` 与真实文件选择 / XLSX 解析 / 字段映射 / 导出下载逻辑均未改。
- 只改动了布局外壳与映射弹窗的令牌颜色、窄屏响应式；`hybrid-excel-io.spec.js` 通过验证真实导入映射、导出文件与后端重解析。

### 列表页（SalesOrders / PurchaseOrders）

- 销售订单：`TableToolbar test-id="sales-toolbar"`；原「搜索订单号 / 客户」、`查询`、`重置`、`高级筛选`、`刷新`、`更多 → 打印本页 PDF` 均可发现；高级筛选面板含原日期范围、金额上下限、排序，条件变更自动查询与原来一致。
- 采购订单：`TableToolbar test-id="purchase-toolbar"`；原搜索、状态、供应商、日期、金额、排序、重置、打印本页 PDF 全部保留；行操作从 10 个平铺收敛为常用主动作直接显示 + 「更多」，`通过` / `入库` / `编辑` 等既有测试依赖的直接入口仍在原位。
- 权限：采购管理动作继续使用原 `v-perm="'purchase:manage'"` / `purchase:receive` 与 `hasPerm('purchase:approve')`；销售继续使用 `canManage` / `canApprove`；批量选择仅对可管理草稿可选。
- 危险操作确认：删除、取消、审批等原有 `ElMessageBox.confirm/prompt` 均保留；采购「更多」中的删除仍弹「删除确认」。
- 批量选中数量：销售批量栏继续显示「已选 N 张草稿订单」，电子表格工具栏显示格 / 行 / 列数量。

### DocumentLifecycle

真实数据来源（不伪造节点 / 时间）：

1. 审批轨迹：父页面已加载的 `approvalLogs`（销售 / 采购均为 `*Api.approvals(id)`），组件不再重复请求；
2. 审计日志：仅当 `userStore.hasPerm('audit:view')` 时调用 `auditApi.list({ keyword: docNo, page_size: 100 })`，按 `doc_no` / `resource` / `detail` 包含单号过滤真实记录；
3. 单据关联时间线：仅当 `hasPerm('document:view')` 时调用 `documentLinkApi.timeline(docType, docId)`，只合并 `link` / `link_reverse`，跳过与审批轨迹重复的 `approval` 项；
4. 详情字段兜底：没有创建类记录时，用 `detail.created_at` + `detail.created_by` 展示「创建单据」；若详情无 `created_at`（如采购详情）则用真实 `order_date` 展示「单据日期（下单时间）」，来源标注「单据详情字段」；
5. 当前状态：显示 `detail.status`（`StatusTag`）与多级审批进度（`approval_required > 1` 时）。

其他行为：同一来源内按 `kind / at / actor / title / detail` 去重；按真实时间升序（缺少时间的排最后）；加载中态；无任何真实记录时显示「暂无操作记录」空态并明确不展示推测节点；`requestSeq` 防止过期请求回写；对外暴露 `reload()` / `events`。

接入位置：销售订单详情抽屉、采购订单详情抽屉。销售 / 采购详情抽屉的筛选、列表分页、加载逻辑与 API 未改；关闭抽屉后筛选值仍在，列表仍为原结果。打开详情前记录 `main.content`（MainLayout 真实滚动容器）或 `window` 的滚动位置，`@closed` 后下一帧恢复，避免 drawer 关闭后回到顶部。

### 表单体验（允许修改的两个订单弹窗）

- 字段分组：「基本信息」「订单明细」「备注与金额」小节标题与左侧品牌色标记；必填项带 `*`，并提示「带 * 为必填项」。
- 必填 / 错误就近：客户 / 供应商沿用 Element Plus `el-form` rules 并在字段下方显示错误；明细行缺商品 / 数量 <= 0 时在该行下方显示「第 N 行：…」行内错误（`data-test="sales-item-error-0"` / `purchase-item-error-0"`），不再只是全局提示。
- 保存 / 提交 loading：按钮绑定 `submitting`，`loading` 期间禁用取消和重复提交。
- 失败保留输入：请求失败时不关闭弹窗、不清空表单，解析后端错误详情的字符串 / 数组格式并在表单内显示 `el-alert`（`data-test="sales-submit-error"` / `purchase-submit-error`），可直接重试。
- 离开未保存保护：表单快照比对 `dirty`；关闭图标 / ESC 走 `before-close`、取消按钮走确认框，「继续编辑」保留全部输入；`beforeunload` 在 `dirty` 时阻止离开；保存成功后正常关闭并重置快照。
- 客户 / 供应商与明细商品选择增加 `clearable`，便于用户清空重选与错误恢复，不改变提交字段或校验规则。

## 3. 测试结果

### 构建

- `cd frontend && npm run build`：通过（exit 0，`✓ built in 10.90s`）。
- 备注：本机 Windows TEMP 下 esbuild 清理临时文件偶发 `Access is denied`；将 `TEMP/TMP` 指向工作区内 `.tmp-esbuild` 后构建通过，属环境问题，与本次代码无关。

### 新增 E2E（默认 Playwright 配置 / 真实后端）

命令：`cd frontend && npx playwright test e2e/uiux3-tables.spec.js --reporter=line`（测试输出用 `--output` 重定向，未改 `playwright.config.js`）

结果：**7 passed（28.7s）**

1. `全局表格工具栏统一：销售/采购/ProTable 分组入口、渲染响应式与列设置筛选可用`
   - 销售 / 采购工具栏搜索、查询、高级筛选、刷新、更多、PDF 入口与原 `data-test` 存在；高级筛选展开 / 收起；1920 / 1440 / 1366 / 1280 无整体横向溢出、工具栏自身无溢出；
   - ProTable 工具栏出现，列设置抽屉勾选后表头移除该列，高级筛选「库存状态=有库存」应用后请求带 `stock_status=in_stock` 且面板收起。
2. `5000 行虚拟滚动网格：统一工具栏、选区摘要、查找定位、编辑撤销重做仍可用`
   - 5000 行 fixture：`totalRows=5000`、`domCells < 1000`、`domRows < 120`、`spacerRows >= 1`；工具栏「共 5000 行」「已选 1 格」；查找 `SKU-005000` 定位到第 5000 行且 cell 文本正确；批量粘贴 3 行后工具栏撤销 / 重做 / 撤销生效；末行数量双击编辑 777 生效。
3. `录入工作空间：统一表格/文件工具栏、选区数量清晰、四分辨率不溢出、深色主题可读`
   - 新建销售订单工作空间：`grid-toolbar` 与 `spreadsheet-io-toolbar` 存在，原 `excel-import` / `excel-export` 保留；Shift 选区显示「已选 2 格（1 行 × 2 列）」；四分辨率页面与工具栏不溢出；`data-theme=dark` 下网格表头 / 正文 / 工具栏信息对比度均 `>= 4.5`、边框亮度 `< 0.4`。
4. `销售订单详情抽屉：生命周期来自真实详情/审批/审计，关闭后筛选与滚动保持`
   - 通过 API 真实创建并提交订单，按单号筛选后打开详情；生命周期含真实创建记录（审计日志存在时为审计动作，否则为详情 `created_at/created_by` 的「创建单据」）、真实审批记录「提交审批」与真实操作人、详情 `created_by`、来源标签；
   - 关闭后搜索框仍为该单号、列表仍为同一行；清除筛选后滚动 `main.content` 再打开关闭详情，滚动位置恢复（±2px）。
5. `采购订单详情抽屉与生命周期：真实详情字段/审批/审计文本、关闭后筛选保持`
   - 采购订单生命周期含真实审批「提交审批」、审批人、详情 `created_by`，无 `created_at` 时显示真实「单据日期（下单时间）」与「单据详情字段」来源；详情抽屉显示供应商、创建人；关闭后筛选保持。
6. `行操作收敛：常用直接展示、低频进更多、危险操作仍确认、批量数量清晰、无权限不显示`
   - 销售草稿行：详情 + 提交审批直接显示，打印等仅在「更多」；勾选后批量栏「已选 1 张草稿订单」、批量提交 / 删除可见，取消选择后消失；
   - 采购草稿行：详情 / 编辑 / 提交审批直接显示，到货进度 / 打印 Word / 取消 / 删除在「更多」；删除弹确认框且取消不删数据；
   - 财务账号（有 `purchase:approve`、无 `purchase:manage`）采购草稿行不显示编辑 / 提交审批，更多中含打印但无删除 / 取消。
7. `销售订单复制表单：字段分组、必填/明细就近提示、失败保留输入、loading、离开未保存保护`
   - 三个分组标题与必填提示；清空客户后保存显示字段下「请选择客户」；清空商品后保存显示行内「第 1 行：请选择商品」；
   - 首次 POST 通过 Playwright route 注入 500 真实错误体，表单内错误提示可见且弹窗保持、备注 / 客户 / 商品均保留；第二次延迟 900ms 放行，按钮出现 `is-loading`，真实保存成功为草稿并核对 remark；
   - 修改备注后取消：出现「离开确认」，继续编辑保留输入，`beforeunload` 事件 `defaultPrevented=true`；再次取消并放弃后关闭。

> 测试说明：除上述失败注入 / loading 延迟（仅作用于测试浏览器内单个请求，真实后端仍参与成功保存）外未使用任何 mock。未修改既有 `spreadsheet-performance` 基准 fixture。

### 相关既有 E2E（默认 Playwright 配置 / 真实后端）

命令：`cd frontend && npx playwright test e2e/hybrid-bom.spec.js e2e/hybrid-virtual-scroll.spec.js e2e/hybrid-excel-io.spec.js e2e/hybrid-purchase.spec.js e2e/phase2-workspace.spec.js --reporter=line`

结果：**10 passed（32.0s）**

- `hybrid-bom.spec.js`：1 passed
- `hybrid-virtual-scroll.spec.js`：1 passed（5000 行虚拟滚动，末行编辑，回滚首行）
- `hybrid-excel-io.spec.js`：1 passed（真实 XLSX 导入映射 → 网格 → 后端保存 → 导出后重解析）
- `hybrid-purchase.spec.js`：2 passed（采购闭环 + 采购网格即时校验 / 撤销重做 / OCR 入口）
- `phase2-workspace.spec.js`：5 passed（含 ProTable 高级筛选、方案持久化与恢复）

### 电子表格性能基准（扩展至 5000 行）

命令：`$env:RUN_SPREADSHEET_BENCH='1'; npx playwright test e2e/spreadsheet-performance.spec.js --reporter=line`

结果：**1 passed（4.7s）**；控制台关键数据：

| 行数 | 首次渲染 ms | 单格更新 ms | 粘贴 cells / 耗时 | 撤销 ms | 滚动平均帧 ms | DOM cells / rows | spacer | 总行数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 39.2 | 35.5 | 600 / 32.2ms | 31.2 | 16.6 | 600 / 100 | 0 | 100 |
| 500 | 20.6 | 33.3 | 3000 / 30.5ms | 32.6 | 16.6 | 216 / 36 | 2 | 500 |
| 1000 | 18.2 | 33.0 | 6000 / 31.7ms | 31.7 | 16.8 | 216 / 36 | 2 | 1000 |
| 5000 | 19.7 | 31.9 | 30000 / 500.1ms | 59.8 | 17.0 | 216 / 36 | 2 | 5000 |

基准为单次本机运行（Playwright Chromium 1259，1440×900，合成行数据，仅用于网格性能对比）。基准脚本会重写 `frontend/benchmarks/spreadsheet-performance.json`；本分支已按原内容恢复该受跟踪文件，未留下基准文件 diff。

### `hybrid-sales.spec.js` 说明与外部阻塞

- **未修改 / 未削弱该文件。** 开发过程中，并发工作的 `uiux3-centers` 在销售中心页头新增了第二个「新建销售订单」按钮；`hybrid-sales.spec.js` 的 `page.getByRole('button', { name: '新建销售订单' })` 在 Playwright strict mode 下解析到 2 个元素而失败（`resolved to 2 elements`）。该失败发生在打开工作空间之前，与本次表格 / 抽屉 / 表单改动无关。
- 为诊断该外部冲突，我曾临时在工作树把该选择器改为限定销售订单页 / 加 `.first()` 以继续跑完整流程；**仅用于本地诊断**，随后已用 `git checkout -- frontend/e2e/hybrid-sales.spec.js` 完整还原。最终 `git diff --stat -- frontend/e2e/hybrid-sales.spec.js` 为空，原断言与文件内容均未改变。
- 该测试当前仍会被上述页头重复按钮阻塞；需要由 `uiux3-centers` / 集成方决定是收敛页头按钮还是更新原测试的作用域选择器。新增的 `uiux3-tables.spec.js` 已将新建按钮限定到包含 `sales-toolbar` 的订单页 `.page` 内。
- 另外，本机运行期间 `GET /api/audit-logs/summary` 返回 `total: 0`（管理员的真实操作也未读到审计记录），因此新 E2E 对生命周期验证的是「审批记录 + 详情字段 / 审批人」真实文本回退路径，审计来源断言在确实有审计记录时才要求出现；审计来源代码分支已实现但仍需在审计数据可用的环境做一次实测。

## 4. 截图（`docs/qa/UIUX_3_0/checks/`）

- [sales-toolbar-1440.png](../qa/UIUX_3_0/checks/sales-toolbar-1440.png) — 销售订单统一工具栏（1440）
- [purchase-toolbar-1440.png](../qa/UIUX_3_0/checks/purchase-toolbar-1440.png) — 采购订单统一工具栏（1440）
- [workspace-dark-1440.png](../qa/UIUX_3_0/checks/workspace-dark-1440.png) — 销售录入工作空间深色主题（1440）
- [sales-detail-lifecycle-1440.png](../qa/UIUX_3_0/checks/sales-detail-lifecycle-1440.png) — 销售订单详情抽屉与生命周期
- [purchase-detail-lifecycle-1440.png](../qa/UIUX_3_0/checks/purchase-detail-lifecycle-1440.png) — 采购订单详情抽屉与生命周期
- [sales-copy-form-1440.png](../qa/UIUX_3_0/checks/sales-copy-form-1440.png) — 销售订单复制表单字段分组

## 5. 风险与后续建议

1. **`hybrid-sales.spec.js` 与页头重复按钮**：合并其他 agent 的 `uiux3-centers` 改动后需统一处理；本分支没有改该测试的断言。
2. **审计日志接口**：当前后端环境返回 0 条记录，生命周期的审计来源分支未在真实数据上验证；无权限或无数据时组件自动跳过审计来源并用详情字段 + 审批记录兜底，不会阻塞抽屉。
3. **工作空间字段分组**：实际新建 / 编辑入口的工作空间不在允许修改的清单内，保留其原有校验 / 保存 / 离开保护；本次分组、必填标记与就近错误主要集中在允许修改的两个订单表单弹窗。后续如允许修改工作空间，可复用同一分组标题与错误样式。
4. **`DocumentLifecycle` 依赖父页面传入 `approvalLogs`**：当前只在销售 / 采购详情接入；其他详情组件接入时需传入真实 approvals 或让 registry 提供 `logs`，否则只能展示详情字段与关联时间线。
5. **表格工具栏能力按页面差异保留**：销售 / 采购是原生 `el-table`，没有列设置与导出列能力，因此工具栏不显示无效的「列设置 / 导出当前筛选」按钮；仅 ProTable 与电子表格文件工具保留对应能力。
6. **表格工具栏高度**：电子表格工具栏占用约 36–64px，网格最大高度仍沿用原 `min(62vh, 650px)`，在低视口下可滚动查看；如后续需要更高密度可再调整。

## 6. 结论

- 公共表格工具栏已覆盖 ProTable、销售订单、采购订单、电子表格及 XLSX 文件工具，并保留原按钮、`data-test` 与既有能力。
- 新增 `DocumentLifecycle` 仅展示真实记录 / 字段，无数据时为空态，并已接入销售 / 采购详情抽屉；关闭抽屉保留原筛选并恢复滚动位置。
- 表单体验、行操作收敛、批量数量、权限隐藏、深色与 1280–1920 响应式均已有自动化测试与截图证据。
- 新 spec 7/7 通过，相关既有 spec 10/10 通过，构建通过，5000 行性能基准通过；`hybrid-sales.spec.js` 因外部并发新增的重复页头按钮暂被阻塞（文件本身未改动、断言未削弱）。
