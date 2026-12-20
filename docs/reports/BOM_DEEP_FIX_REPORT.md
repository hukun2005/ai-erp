# BOM 中心深度修复报告（P0）

范围：多级 BOM 业务树表、循环引用保护、工程变更影响分析、BOM 版本/工单快照保护、字段权限与数据范围、真实 E2E。
工作树：`ai-erp-phase2`，分支 `feat/bom-customfields-doc-rbac`；所有修改留在工作树，未提交、未切分支。

## 1. 根因

1. **页面直接打印 API JSON**：`ProBom.vue` 的「多级展开」「影响分析」弹窗直接 `<pre class="json">{{ JSON.stringify(...) }}</pre>`；`Bom.vue` 仍调旧 `stockTree`/旧 `impact` 结构，没有可操作业务 UI。
2. **树接口信息不足**：`/boms/{id}/tree` 只返回嵌套 `product_id/quantity/children`，缺损耗、可用/预留/冻结库存、路径、缺料与异常标识，也未区分环路、缺启用 BOM、停用物料、深度/节点截断；生产需求展开仅给告警且仍返回部分结果。
3. **循环保护不完整**：保存/审核的 `_cycle_warning` 只检查回到根成品的环，且提示为商品 ID；`mrp.explode` 遇环只停分支加告警，仍返回部分用料；旧生产下达 `legacy_release` 直接拷贝一级子件，完全没有环检测；生产协同中心下达未拒绝环；根 BOM 展开未按工单固化的 BOM 行（`override_bom`）计算。
4. **影响分析结构与业务不匹配**：旧 `/impact` 只有 `bom/parents/production_orders/materials` 少量字段，没有按阶段区分工单、没有上层多级与路径、没有预留/冻结/待采购/预计缺料、没有真实成本可用性标记；直接拿 `materials[].quantity` 与库存对比，多级 BOM 的叶级真实需求缺失。
5. **快照与版本漏洞**：编辑 `obsolete` 或已被订单/版本链引用的 BOM 仍可原地覆盖；`build_materials_from_bom` 调用 `explode` 时未传入工单绑定的 BOM 行，旧计划工单下达可能按「当前最新启用 BOM」重算；生产协同中心下达未写 `bom_snapshot`；`_legacy_bom_snapshot` 忽略已有工单快照/用料；删除旧版本未阻止破坏版本链。
6. **权限缺口**：BOM 列表/详情有 `narrow_record`，但 `tree/versions/impact/stock/stock-tree/requirements` 没有字段裁剪；BOM 数据范围未接入 `data_scope`；库存类子接口未应用仓库范围，存在越权读取其他仓库库存的风险。

## 2. 修改文件

### 后端

- `backend/app/services/production_center/mrp.py`
  - 新增 `find_bom_cycle`（显式栈迭代 DFS，支持根 BOM override）、`format_bom_cycle`、`assert_bom_acyclic`（400，带 SKU/名称完整环路，阻止生产计算并提示到 BOM 管理修复）。
  - `explode` 遇环由「告警后返回部分结果」改为「抛 400 并给环路」；新增 `override_bom`，根节点严格使用工单固化/指定 BOM 行。
  - `build_materials_from_bom` 先做环检测，并以工单绑定的 `bom` 作为展开根。
- `backend/app/services/production_center/orders.py`
  - `create_work_order`、`release_work_order` 增加环检测。
  - 生产协同中心下达时写入 `bom_snapshot`（bom id/no/version/base_qty/items/locked_at），与旧接口一致。
- `backend/app/services/production_center/legacy_release.py`
  - 旧 `/api/production-orders` 下达前增加环检测，明确拒绝环路。
- `backend/app/services/production_center/bom_versions.py`
  - `_legacy_bom_snapshot` 优先已有 `order.bom_snapshot`，其次订单绑定的 BOM 行，最后 `order.materials`；附 `source`、`bom_id/bom_no`、`order_materials` 审计。
  - 未固化/未展开的计划工单锁版本前，对当前 BOM 行做环检测。
- `backend/app/services/bom_stock.py`
  - 库存批次/聚合接口支持 `warehouse_ids` 多仓过滤；`stock_snapshot`、`warehouse_distribution`、`batch_rows`、stock/stock-tree/requirements 均支持。
  - 新增 `bom_tree_payload`：显式栈遍历、单次批量库存、根/子级 BOM、本层/单台用量、累计用量（含损耗与单位换算）、路径、库存/可用/预留/冻结/缺料、物料/子级状态、`bom_flags`、循环路径、层级/节点上限截断；`cycles`、`warnings`、`summary` 与兼容旧嵌套 `tree`。
  - `bom_requirement_payload` 遇环返回 `blocked:true` + `block_reason` + 空需求，不返回部分结果；`bom_stock_tree_payload` 加 `blocked/scope_limited`。
- `backend/app/routers/bom.py`
  - 列表用 `data_scope_service.apply`，详情及 `tree/versions/impact/stock/stock-tree/requirements` 与所有写操作经 `_get(..., user)`/`ensure` 做 BOM 数据范围校验；`/active/{product_id}` 同样校验。
  - 库存接口用 `ensure_warehouse_access`；树/影响按 `warehouse_scope` 多仓过滤或显式仓库 403/过滤；`scope_limited` 回报。
  - 字段权限：`/tree`、`/versions`、`/impact`（含 `leaf_materials/focus/upstream/parents/cost`）、`/stock`、`/stock-tree`、`/requirements` 按 `field_service` 有效字段权限裁剪；未授权库存/成本字段直接不返回（不是返回 0）。字段注册表尚未初始化且无权限行时走静态目录默认值快路径，避免首个大 BOM 请求触发注册表初始化写入导致查询数暴涨（千行 BOM 批量查询测试仍 <200 次）。
  - `_cycle_warning` 改为从根可达的任意环路（不只回根），带 SKU/名称；`_level_count` 加 path 防环。
  - `update_bom`：审核中禁止编辑；`approved/obsolete`、被生产工单引用或被版本链引用的 BOM 一律 `_new_bom_from` 追加新版本，不原地改旧行；`delete_bom` 追加版本链/引用保护。
  - `bom_tree` 委托 `bom_tree_payload` 并应用字段裁剪；旧 `stock-tree` 仍兼容 `rows/level`。
  - `bom_impact` 重构扩展（向后兼容旧字段）：`focus`（支持 `material_id` 任意物料下钻）、`parents/upstream`（多级，含 SKU、路径、启用状态）、`production_orders` 阶段（未开始/已排产/待领料/生产中/已完成/已取消 + pending/executing/history）、`exposed` 保护依据与 `protected_by`、`order_stage_summary`、`orders_*` 旧字段、`materials`（直接子件）+ `leaf_materials`（叶级真实需求 + 库存/采购/预计缺料/采购后缺口）、`stock_summary`、`purchase_suggestions`、`cost`（仅保存了真实完整成本才返回金额，否则 `available:false` + reason + source/time）、`cycle`、`explode_warnings`、`generated_at`。
  - 成本完整度对多级 BOM 按 `_cost_rows` 叶级缺价判断，与 `/cost` 的 `cost_complete` 同口径。
- 未改 `models.py/database.py/main.py/schemas.py`；无数据库模型或字段迁移。

### 前端

- 新增 `frontend/src/components/bom/BomTreeExplorer.vue`
  - 业务树表（扁平化显式栈）：层级、SKU、名称（含缺料/循环/未配置 BOM/停用/非启用版本标识与层级路径）、规格、单位、本层/单台用量、累计用量、损耗率、库存、可用库存、物料状态、子级状态。
  - 单节点展开/收起、全部展开/收起、按 SKU/名称/路径搜索（命中节点 + 路径）、计划数量/展开层级/仓库筛选。
  - 循环/警告提示、loading 骨架、空状态、错误可重试（不展示原始异常/JSON）。
  - 导出真实 CSV（UTF-8 BOM，RFC4180 转义，含全部节点与路径）；点击 SKU/名称打开物料详情抽屉。
- 新增 `frontend/src/components/bom/BomImpactPanel.vue`
  - 五类统计卡：A 物料基础、B 受影响上层产品、C 生产工单阶段、D 库存与采购影响、E 成本影响（真实数据才显示金额，否则「金额不可用」+ 原因/来源/时间）。
  - 工单状态/产品/BOM 版本筛选；点击上层行按成品筛选工单；点击「查看该 BOM 影响」沿 物料 → 受影响 BOM → 成品 → 工单 下钻，面包屑返回。
  - 叶级物料库存/采购/预计缺料/采购后缺口表、建议采购表；点击物料下钻其上游影响。
  - 真实影响分析 CSV 导出（A–E 分区，包含筛选后的工单与 BOM 编号）；loading/错误重试/空状态；不展示原文 JSON。
- 新增 `frontend/src/components/bom/BomMaterialDrawer.vue`
  - 复用商品列表档案 + 现有 `StockDetailPanel` 实时库存明细（点击树表/影响分析物料打开）。
- 新增 `frontend/src/components/bom/csv.js`
  - CSV 编码与浏览器真实下载工具（含公式注入前缀防护，数值保持原样）。
- `frontend/src/views/ProBom.vue`
  - 移除 `<pre class="json">` 与 `.json` 样式；多级展开/影响分析改用上述组件；版本对比增加「仅未执行业务评估、已开工按快照保留」提示；稳定 `data-testid`；错误提示过滤原始异常；接入物料详情抽屉。
- `frontend/src/views/Bom.vue`
  - 列表页下拉「树形展开」改为 `BomTreeExplorer`，「影响分析」改为 `BomImpactPanel`，物料详情抽屉复用；详情内旧「多级库存展开」保留为逐层库存业务表（兼容既有用例）。
- 未改前端 router/nav/EnterpriseSpreadsheetGrid/BomEntryWorkspace/DocumentImport（其它 agent 负责）。

### 测试

- 新增 `backend/tests/test_bom_deepfix.py`（8 个真实 API + 临时 SQLite 用例）：多级树字段/库存/缺料/缺 BOM/停用，空 BOM/大 BOM（301 节点）/层级截断，环路路径/树/需求阻断/旧下达/协同中心下达/保存拒绝，影响五卡/阶段/筛选/下钻/成本，成本不可用不造假，版本与快照隔离（旧工单/旧计划/旧版本编辑/删除保护/锁定快照），BOM 数据范围越权 403，字段权限与仓库范围（库存/成本字段隐藏、越权仓库 403、授权仓库仅聚合授权仓库）。
- 新增 `frontend/e2e/bom-deepfix.spec.js`（4 个真实 E2E：admin 与 wh01；全部业务数据经真实 API 创建；临时 SQLite + 演示数据，不使用 mock）。覆盖 ProBom 树表展开/收起/搜索/CSV/物料抽屉、影响分析五卡/阶段筛选/上层产品筛选/物料下钻/上层 BOM 下钻返回/CSV、经典 Bom 列表树形与影响分析、wh01 打开树表；校验 `pre.json` 为 0。
- 临时环境使用独立 `AI_ERP_DATA_DIR` 临时 SQLite（`AI_ERP_SEED_DEMO=1`, `SCHEDULER_ENABLED=0`），未写仓库 `erp.db`。E2E 用 Playwright 默认配置的既有 `localhost:5173` + `8000`，前端由构建产物 `dist` 静态服务 + `/api` 代理提供（运行期间另有多 agent 的 Vite watch 临时文件导致默认 Vite dev 崩溃，故改用 `dist`；构建等价验证 `npm run build` 成功）。Playwright 输出目录隔离到 `--output`，避开多 agent 共享 `frontend/test-results` 时的 trace 清理竞态。

## 3. 迁移情况

- **无迁移**：无新表、无新列、无改列；复用现有 `BillOfMaterials/BomItem/ProductionOrder.bom_version/bom_snapshot/materials` 与 `ProductionOrderVersionLock.snapshot`。
- API 仅做向后兼容的**新增字段**：旧的 `tree` 嵌套、`rows/level_summary`、`impact.parents/production_orders/materials/orders_in_progress/orders_issued/orders_not_issued` 等字段保留。
- `mrp.explode` 遇环行为由「部分返回+告警」改为 400 拒绝，属于有意的安全语义收紧。

## 4. 测试命令与结果

在 `backend/` 下（当前环境 `python` 为 3.13.15，pytest 9.2.0；`.venv` 无 pytest）：

```bash
python -m pytest tests/test_bom_deepfix.py -q
# 8 passed in 69.88s

python -m pytest tests/test_bom_management.py tests/test_bom_stock.py tests/test_production_final_expansion.py -q -k "bom or version or stock or cycle or tree or impact or requirements"
# 15 passed, 9 deselected in 115.65s
```

前端构建（`frontend/`）：

```bash
npm run build
# ✓ built；在 Windows 上需将 TEMP/TMP 指向工作区本地临时目录（esbuild 临时文件删除 EACCES 时）；
# 构建后已清理临时目录
```

真实 E2E（`frontend/`；临时 SQLite 后端 + `dist` 静态/代理，`admin/admin123`、`wh01/123456`）：

```bash
npx playwright test e2e/bom-deepfix.spec.js --reporter=line --output <isolated-dir>
# 4 passed (22.4s)
```

说明：期间还单独重跑过：

```bash
python -m pytest tests/test_bom_stock.py -q -k "stock_tree_keeps_levels or query_is_batched"
# 2 passed in 18.73s（修复股票树 level 字段裁剪与首请求字段注册表初始化写入导致的查询数回归后）
python -m pytest tests/test_bom_deepfix.py -q -k "field_narrowing or data_scope"
# 2 passed in 20.83s
npx playwright test e2e/bom-deepfix.spec.js --reporter=line --output <isolated-dir>
# 多次最终 4 passed（22s 左右）
```

## 5. 未解决风险 / 已知限制

1. **既有库中的脏循环数据不会自动修复**：`tree/impact` 可安全展示环并阻止展开，`requirements` 返回 blocked，所有保存/审核/生产下达/协同中心建单/锁定快照路径拒绝；管理员仍需到 BOM 管理停用/新建版本修复（报告提示路径与 SKU）。若直接改库或并发导入绕过 API 注入新环，仍会由计算/下达入口拒绝。
2. **生产中心独立的 `ProductionBomVersion` 体系**是扁平物料清单模型，不与 `BillOfMaterials` 多级树互通；本次环路保护覆盖 `BillOfMaterials` 的 MRP/下达/协同中心展开/需求计算路径。领料 `materials.issue` 消费已固化的 `ProductionMaterial`，不重新展开 BOM，故不存在递归环风险。
3. **旧版本再次编辑可能重复版本号**：编辑 `obsolete`/被引用旧版本会追加新版本以保证历史行不变；版本号沿用原 `_next_version(old.version)`，若同产品已有更高版本，可能生成同名版本字符串（数据库无唯一约束）。不影响快照/历史隔离，但建议后续集中在版本发布入口做同产品版本号去重。
4. **影响分析口径**：`stock_summary/purchase_suggestions` 使用叶级展开结果（`leaf_materials`）；`materials` 保留直接子件。预计缺料 = 需求 − 可用（≥0）；采购后缺口 = 预计缺料 − 待采购 − 待入 − 在途。工单最多返回最近 500 张（`orders_truncated` 提示），上游 BOM 最多 200 个、深度 6。成本暴露金额仅按「单位材料成本 × 未执行工单数量」估算，标签明确为材料成本口径，不含人工/制造/能源；成本完整性按当前 `_cost_rows` 重算判断，若保存成本后物料价格又变化，显示的是当前完整性+原保存来源/时间。
5. **字段权限**：库存/成本等字段按 `field_service` 的 `view` 权限过滤；CSV 导出沿用当前可见数据，未单独校验字段 `can_export` 能力（与既有 BOM 详情导出风格一致，后续若需字段级导出权限可在导出入口追加）。`_bom_field_map` 快路径只在字段定义/权限表均为空时使用代码目录默认值，字段注册表有任意配置后即走 `field_service` 有效权限。
6. **Windows 构建环境**：esbuild 在本机默认 `%TEMP%` 删除临时文件偶发 `EACCES`，使用工作区本地 `TEMP/TMP` 可稳定构建；已清理临时目录。另一个 agent 的 Vite watch 临时配置目录导致默认 Vite dev 进程崩溃，E2E 使用同一构建产物 `dist` 静态服务+代理验证（真实后端/真实 API/真实浏览器，无 mock）；后续统一清理 `.vite.rbac-*` 后可直接用默认 Vite dev。

## 6. 截图路径（`docs/qa/BOM_DEEP_FIX/`）

| 文件 | 内容 |
| --- | --- |
| `docs/qa/BOM_DEEP_FIX/01-probom-tree.png` | ProBom 多级 BOM 业务树表（计划 4、4 节点、累计 27.72、缺料标识、展开/收起/搜索/导出工具栏） |
| `docs/qa/BOM_DEEP_FIX/02-probom-material-drawer.png` | 点击物料 SKU 打开物料详情抽屉（复用 StockDetailPanel） |
| `docs/qa/BOM_DEEP_FIX/03-probom-impact.png` | 影响分析五类统计卡 + 上层产品 + 工单表 |
| `docs/qa/BOM_DEEP_FIX/04-probom-impact-orders.png` | 影响分析工单阶段/产品/BOM 版本筛选与阶段标签 |
| `docs/qa/BOM_DEEP_FIX/05-probom-impact-material-drill.png` | 物料下钻后的上游 BOM/成品影响与面包屑 |
| `docs/qa/BOM_DEEP_FIX/06-bom-list-tree.png` | 经典 BOM 清单入口的树形展开业务 UI |
| `docs/qa/BOM_DEEP_FIX/07-bom-list-impact.png` | 经典 BOM 清单入口的影响分析业务 UI |
| `docs/qa/BOM_DEEP_FIX/08-wh01-bom-tree.png` | 仓管员 wh01 登录后打开 BOM 工作台多级树表 |

以上截图均由真实 E2E 运行时 `page.screenshot` 生成（非手绘/非 mock）。
