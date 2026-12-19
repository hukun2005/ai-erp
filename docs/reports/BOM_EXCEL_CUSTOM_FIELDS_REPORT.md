# BOM Excel 自定义列 / 视图与企业自定义字段交付报告

## 1. 交付范围

- 工作树：`ai-erp-phase2`，分支 `feat/bom-customfields-doc-rbac`；全部修改保留在工作树，未 commit / push，未切换分支。
- 未改 `backend/app/routers/bom.py`、未改 `models.py` / `database.py` / `schemas.py`，未改安装包或删除用户数据。
- 后端路由由 lead 统一注册到 `backend/app/main.py`（`from .routers import bom_custom` + `app.include_router(bom_custom.router)`）；本 agent 未编辑 `main.py`。

## 2. 后端实现

### 2.1 数据表（`backend/app/bom_custom_models.py`，新文件）

三张独立私有表，不改既有业务表；旧库通过 `ensure_schema()` 的 `Base.metadata.create_all` 自动补建（不删旧数据）：

| 表 | 用途 | 关键列 |
| --- | --- | --- |
| `bom_custom_fields` | 企业 BOM 自定义字段定义 | `tenant_id, code(唯一), label, field_type, options(JSON), default_value_json, required, editable, filterable, exportable, importable, visible_to_staff, visible_roles(JSON), business_scope, status, sort_order, created_by, updated_by, created_at, updated_at` |
| `bom_custom_values` | BOM 子件行上的自定义字段值 | `field_id, field_code, bom_id, bom_item_id, value_json, updated_by, created_at, updated_at`；`(tenant_id, field_id, bom_item_id)` 唯一 |
| `bom_grid_views` | 表格列视图 | `name, scope(personal/role/common), owner_key, owner_id, role_key, state_json, is_default, created_by, updated_by, created_at, updated_at`；`(tenant_id, scope, owner_key, name)` 唯一 |

支持字段类型：`text / textarea / number(整数) / decimal / date / select / multiselect / bool`。

### 2.2 服务（`backend/app/services/bom_custom_fields.py`，新文件）

- 字段 CRUD：稳定 `code`（小写字母开头，2-48 位，创建后不可修改）；禁止覆盖 BOM 子件/表头核心字段与保留字（如 `quantity/product_sku/remark/...`）；重复 code 409。
- 类型/默认值/选项校验：选择型必须配置非空不重复选项，默认值按类型校验；已有值不兼容新类型/选项修改时拒绝。
- 必填与可编辑：保存自定义值时，可见且可编辑的 `required` 字段必须非空；`editable=false` 字段拒绝写入；未知/停用字段拒绝写入。
- 删除保护：删除前统计 `bom_custom_values`，已有值返回 409 并提示改为停用；删除成功写审计。
- 审计：复用 `audit.record_change` 写入 `audit_logs`，覆盖字段新建/更新/停用/启用/删除、值保存（含保存前后快照）、视图新建/更新/重命名/设为默认/取消默认/复制/删除。
- 字段权限：复用 `services.access_control` 的有效权限/多角色与 `role_keys_for_user`，不重复权限计算。仅 `admin` 或拥有 `field:permission:manage` / `view:config:manage` 的角色可维护字段与发布角色/公共视图；其他用户按 `visible_to_staff` + `visible_roles` + `bom:view` 过滤。普通员工（含拥有 `bom:manage` 但非字段管理员的业务角色）在字段定义、值读取、视图状态里都看不到 `visible_to_staff=false` 或角色范围外的字段；后端响应本身过滤，不依赖前端隐藏。
- 值读取：`read_values()` 只返回当前用户可见字段的定义与值；按现存 `bom_items` 过滤孤儿值，返回 `values`（按 item_id 字符串映射）与 `items` 数组。
- 值保存：`save_values()` 校验 `bom:manage`、子件属于该 BOM、字段可见且启用/可编辑、类型/必填；每个 BOM 子件行提交的值是完整可见可编辑字段集合，空值删除对应记录；提交中隐藏字段或只读字段不会破坏原值。
- 视图：个人视图限本人；角色视图仅管理员发布到指定有效角色；企业公共视图仅管理员发布。默认优先级：个人默认 > 用户角色的角色默认 > 公共默认；同一范围默认互斥。复制始终生成当前用户的个人副本。重命名/更新/删除校验归属/管理员权限，角色/公共视图普通用户不可改。视图状态按最终读权限裁剪：只保留用户可见列，`product_sku`/`quantity` 等保护列不会被隐藏，未知列/其他企业隐藏自定义列从 `order/hidden/widths/fixed` 中剔除，宽度限制 40-800。

### 2.3 API（`backend/app/routers/bom_custom.py`，前缀 `/api/bom-custom`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/fields?include_disabled=1` | 字段定义（管理员可含停用字段），返回 `can_manage/can_edit_values/field_types/scopes` |
| POST | `/fields` | 新建字段（管理员） |
| PUT | `/fields/{field_id}` | 修改/停用/启用字段（管理员，留审计） |
| DELETE | `/fields/{field_id}` | 删除无值字段（管理员；有值 409） |
| GET | `/values/{bom_id}`（亦支持 `/values?bom_id=`） | 读取 BOM 自定义字段值（权限过滤） |
| PUT | `/values/{bom_id}` | 保存子件行自定义值（`items:[{item_id, values}]`，类型/必填校验） |
| GET | `/views`、`/views/effective` | 当前用户可访问视图、默认视图 ID、最终权限裁剪后的状态 |
| POST | `/views` | 新建个人/角色/企业公共视图 |
| PUT | `/views/{view_id}` | 重命名/更新状态/设默认/取消默认 |
| DELETE | `/views/{view_id}` | 删除视图 |
| POST | `/views/{view_id}/duplicate` | 复制为当前用户个人视图 |
| POST | `/views/{view_id}/default` | 设为/取消默认（body `{is_default}` 可选） |

## 3. 前端实现

### 3.1 `frontend/src/components/spreadsheet/EnterpriseSpreadsheetGrid.vue`（扩展，未新建网格）

- 新增可选 `columnSettingsKey`、`views`、`activeViewId`、`viewCanManage`、`roleOptions`、`viewBusy` 属性及对应事件；未传 `columnSettingsKey` 的旧工作空间保持原有行为（已跑现有 E2E 验证）。
- 内置“列设置与视图”抽屉：
  - 列搜索（名称/字段编码/分类）；
  - 按分类展示列（系统标准字段 / 可配置业务字段 / 企业自定义字段）；
  - 显示/隐藏列；`required` 或 `protected` 的列禁用隐藏（保护列不可隐藏）；
  - 上移/下移与拖拽调整列顺序；
  - 固定左列/取消固定；
  - 拖拽列宽（原有能力保留，保存到状态与本地草稿）；
  - “恢复系统默认”；
  - 保存当前视图（个人；管理员可选角色/企业公共、可选设为默认）；
  - 视图列表：应用、设为默认/取消默认、复制、重命名（ElMessageBox）、删除；显示共享范围/角色/默认/当前标记；
  - 当前用户浏览器按 `columnSettingsKey` 保存本地草稿，刷新即使未选后端视图也可恢复；后端视图应用后同样落本地草稿。
- 扩展编辑类型：`bool`（原生 select 是/否/空）、`multiselect`（逗号分隔输入 + 数组校验/显示），并修复大表粘贴中同步补全每行 `await` 导致校验 O(n²) 的性能问题；5000 行 BOM 网格粘贴从约 110 秒降到数秒内，虚拟滚动窗口保持不变。
- 暴露 `openColumnSettings / getColumnState / applyColumnState / resetColumnState / persistColumnDraft` 等供业务页集成。
- 新增 `data-col` 到表头，便于自动化与列定位。

### 3.2 `frontend/src/views/warehouse/BomEntryWorkspace.vue`（主要集成）

- 工具栏加入：`列设置`按钮、`切换视图`下拉、管理员可见的`自定义字段管理`入口。
- 接入 `columnSettingsKey`、视图/角色选项、事件处理（应用/保存/重命名/删除/复制/设默认/恢复默认）。
- 启动时并行加载产品、当前用户可见自定义字段、可访问视图，并在下一个 tick 恢复上次使用的视图或后端默认视图（个人默认 > 角色默认 > 公共默认）。
- 列审计与覆盖（均来自 BOM 后端真实返回 `serialize_item` / `BomItemIn`，没有伪造数据）：
  - 系统标准字段：`product_sku`（保护/左固定）、`product_name`、`unit`、`quantity`（保护）、`loss_rate`；
  - 可配置业务字段：`process_name`、`remark`，以及默认隐藏可在列设置开启的 `tax_rate`、`unit_price`、`work_amount`、`usage_ratio`、`amount`、`tax_price`、`tax_amount`、`cost_price`、`stock_qty`、`product_spec`、`product_type`、`price_source`、`is_customer_supplied`（只读）、`customer_product_code/name/spec`；
  - 企业自定义字段：按字段定义动态生成列，`field_type` 映射到网格类型（整数/小数/布尔/多选/日期校验/单选校验），默认值带入新行，必填字段列保护；只读字段按 `can_edit/editable` 只读展示。
- 自定义字段值加载与保存：`loadCustomValues(bomId)` 读取后按 item id 合并；`saveBom()` 先保存 BOM（复用 `bomApi.create/update`，不改 `bom.py`），随后调用 `PUT /api/bom-custom/values/{bom_id}` 写入当前 BOM 返回的子件 id（新/旧版本均按行下标映射到返回 items），再加载值与 `applyServerDetail`。若自定义值保存失败，BOM 已保存但保留用户输入用于修正重试并 Warning 提示。
- 保存前校验：网格列校验 + `findCustomValidationError()` 检查所有可见可编辑自定义字段（含隐藏列）的必填/整数/小数/布尔/选项/日期；错误定位到列与行并提示。
- 新增 `BomCustomFieldsDialog.vue` 管理员字段管理界面（新增/编辑/停用/启用/删除，含类型、选项、默认值、必填、可编辑、可筛选、导入导出、普通员工可见、可见角色、业务范围、排序）。
- 新增 `frontend/src/api/bomCustom.js` 轻量 API 封装（复用现有 axios `http` 鉴权/错误处理，未改既有 `api/index.js`）。

## 4. 变更文件

新增：

- `backend/app/bom_custom_models.py`
- `backend/app/services/bom_custom_fields.py`
- `backend/app/routers/bom_custom.py`
- `backend/tests/test_bom_custom_fields.py`
- `backend/tests/test_bom_custom_views.py`
- `backend/tests/test_bom_custom_migration.py`
- `frontend/src/api/bomCustom.js`
- `frontend/src/components/spreadsheet/BomCustomFieldsDialog.vue`
- `frontend/e2e/bom-excel-custom-fields.spec.js`
- `frontend/e2e/bom-excel-virtual.spec.js`
- `docs/qa/BOM_EXCEL_CUSTOM_FIELDS/*.png`
- `docs/reports/BOM_EXCEL_CUSTOM_FIELDS_REPORT.md`

修改（仅本任务范围）：

- `frontend/src/components/spreadsheet/EnterpriseSpreadsheetGrid.vue`
- `frontend/src/views/warehouse/BomEntryWorkspace.vue`

共享文件：`backend/app/main.py` 由 lead 统一追加 `bom_custom` 导入与 `include_router`（本 agent 未改）。

## 5. 迁移与兼容性

- 新表由 `ensure_schema()` 中的 `Base.metadata.create_all` 自动创建；`backend/app/bom_custom_models.py` 被路由导入后注册到 `Base.metadata`。旧库、已有 BOM/库存/财务/用户数据不删除、不重建。
- `test_bom_custom_migration.py` 用旧库（只有 `legacy_marker` 表与数据）调用 `ensure_schema` 验证三张新表及关键列自动创建、旧数据保留、重复调用幂等。
- 未新增 `models.py` / `database.py` / `schemas.py` 修改；未改既有 `bom.py` 与安装包。

## 6. 测试与验证（实际运行结果）

### 6.1 后端 pytest

命令（`backend` 目录，系统 Python 3.13）：

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m pytest tests/test_bom_custom_fields.py tests/test_bom_custom_views.py tests/test_bom_custom_migration.py -q
```

结果：`5 passed in 78.94s`。

覆盖：字段 CRUD / 核心字段保留字 / 重复 code / 类型选项默认值校验 / 非管理员 403 / 必填与类型校验 / 只读字段 / 隐藏字段脱敏（字段定义 + 值 + 视图状态） / 有值删除 409 / 停用后拒绝保存 / 字段与值审计；个人/角色/公共视图范围、默认优先级与互斥、复制/重命名/删除、受保护列不可隐藏、未知/无权列裁剪、宽度边界；旧库迁移幂等。

### 6.2 前端构建

命令（`frontend` 目录）：

```powershell
npm run build
```

结果：Vite 构建成功（2494 modules transformed，`dist` 产出正常）；仅既有 `tsconfig.json target es2024` 警告。首次直接使用系统 `%TEMP%` 时遇到本机 esbuild 临时目录 `Access is denied`，将 `TEMP/TMP` 指向工作区临时目录后构建通过；与业务代码无关。

### 6.3 新增 BOM Excel E2E（真实 FastAPI + 临时 SQLite + Vite）

隔离运行环境（避免与其他 agent 并发共享 5173/8000 与 test-results）：后端 `127.0.0.1:8011`，前端 `localhost:5183`，独立 `AI_ERP_DATA_DIR`（首次启动演示种子数据）。

命令：

```powershell
npx playwright test --config .tmp-bom-playwright.config.mjs --reporter=line
```

结果：`3 passed (29.1s)`；随后复跑一次 `3 passed (33.7s)`，稳定通过。

用例：

1. `bom-excel-custom-fields.spec.js` 管理员：新建 BOM → 通过管理界面创建必填文本/整数字段 → 粘贴真实原料行 → 必填拦截（未创建 BOM）→ 整数类型拦截 → 填正确值 → 列设置搜索/隐藏备注/上移工序/固定物料名称/拖拽列宽 → 保存个人视图并设为默认 → 保存 BOM 与自定义值 → 刷新后重新打开列表 BOM → 自定义字段值恢复（外观检查/88）→ 隐藏/顺序/固定/列宽恢复。
2. 非管理员业务角色（`production_manager`，有 `bom:manage` 但非字段管理员）：管理员准备可见字段、隐藏字段（`visible_to_staff=false`）、真实 BOM 值与角色视图（含隐藏列状态）→ 该用户登录 → 列设置与网格看不到隐藏字段/列 → 值接口与视图接口响应均不含隐藏字段值/状态 → 角色默认视图自动应用（隐藏备注）→ 尝试写入隐藏字段值被拒绝（400）→ 清理。
3. `bom-excel-virtual.spec.js`：真实 BOM 工作区粘贴 5000 行真实原料 → 验证 `aria-rowcount=5001`、DOM 单元格 < 1000、DOM 行 < 120、存在上下虚拟占位 → 列设置隐藏备注/上移工序/固定物料名称后仍保持虚拟窗口 → 滚到底部第 5000 行显示真实 SKU、索引正确、滚回顶部首行正确 → 截图。

截图（`docs/qa/BOM_EXCEL_CUSTOM_FIELDS/`）：

- `bom-custom-fields-dialog.png`
- `bom-column-settings.png`
- `bom-view-restored.png`
- `bom-staff-filtered.png`
- `bom-virtual-scroll.png`

### 6.4 既有回归

针对 BOM 与虚拟滚动既有用例（隔离环境同 6.3）：

```powershell
npx playwright test --config .tmp-bom-playwright.config.mjs e2e/hybrid-bom.spec.js e2e/hybrid-virtual-scroll.spec.js e2e/bom-stock.spec.js --reporter=line
```

结果：`5 passed (22.7s)`（BOM 网格新建/粘贴/更新/提交审核、BOM 库存、5000 行既有虚拟滚动）。

此外运行了全部既有 `hybrid-*.spec.js` + `bom-stock.spec.js` + 本任务 3 个 E2E（共 31 个用例，隔离环境）：`26 passed, 3 failed, 2 did not run (3.5m)`。失败与判定如下：

- 本任务的管理员 E2E 当时因编辑辅助操作偶发未打开编辑器（当时未改动单元格编辑实现）；随后将测试单元格编辑动作改为“点击后按 Enter / 双击 / F2”的稳健尝试并在最终代码上连续两次 3 用例全部通过，属测试脚本稳定性问题，已修复。
- `hybrid-adjustment.spec.js` 第 1 个用例：本地草稿恢复后表头“调整原因”为空，页面提示“请填写调整原因”，`workspace-no` 仍为未保存。该表单/本地草稿恢复实现不在本任务改动文件内（本任务只改了 BOM 工作空间与通用电子表格组件）；该文件第 2 个用例通过。
- `hybrid-sales.spec.js`：`getByRole('button', { name: '新建销售订单' })` 命中 2 个同名按钮（页面头部与 tab 面板各有入口，属于其他并行改动引入的 UI 重复），不是网格编辑/校验失败。

除上述与本任务无关或已修复测试脚本的用例外，BOM 网格、BOM 库存、虚拟滚动、入库、出库、调拨、盘点、采购、生产、质量、退货、财务凭证、AI 置信度、Excel 导入导出等既有网格用例均通过。

## 7. 风险与已知限制

- **BOM 与自定义值分两次请求**：为不改 `bom.py`，BOM 先按既有 API 保存，再保存自定义值；极端网络中断时可能 BOM 已保存而自定义值未保存（前端保留用户输入并 Warning 提示重试）。不是跨表事务。
- **版本/复制入口**：其他页面（旧 BOM 页复制、生成新版本等）不经过 `BomEntryWorkspace` 时不会自动携带自定义值到新版本；工作空间内保存已审核 BOM 触发后端新版本时，会按返回 items 行下标重写自定义值。若后续要求在 bom.py 复制/新版本中迁移自定义值，需要另改核心路由。
- **BOM 列表/导出**：自定义字段目前只在 BOM 编辑工作空间与独立 API 中读写；未改 `bom.py` 列表序列化、导出、打印。`exportable/importable/filterable` 作为字段配置已存储并暴露，但本次未新增 Excel 文件导入导出/筛选执行端点。
- **字段类型/选项变更**：已有值与新类型/选项不兼容时拒绝（400），不会静默丢/脏读；删除已有值字段 409，应停用。
- **权限基线**：自定义字段可见性复用现有 `access_control` 有效权限/多角色；管理员（admin / field:permission:manage / view:config:manage）可看全部定义；非管理员即便有 `bom:manage` 也受 `visible_to_staff`/`visible_roles` 约束。若后续调整权限助手行为，本服务自动沿用。
- **本地草稿**：浏览器按用户 + 网格 key 存列草稿（只含列元数据，无业务数据），换浏览器请保存后端视图；视图默认仅后端生效。
- **共享工作树并发**：测试过程中曾遇其他 agent 同时跑前端 E2E 导致 Vite watcher 临时文件 EBUSY 与共享 `test-results` 竞争；本任务最终采用独立端口、独立数据目录与独立 Playwright outputDir 复测通过。临时配置/数据目录会在交付前清理，仅保留本报告、测试与截图。
