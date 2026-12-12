# 企业级动态业务视图与智能打印配置中心 开发前审计

审计时间：2026-12-12
审计对象：`hukun2005/ai-erp`（本地 `main` @ `865678f`，已包含 PR #20 AI 自动工作中心 V2）
审计方式：本地只读通读 + `gh` 查询远端 PR/CI。本文先于代码修改产出，作为 PR A–H 的实施依据。

## 0. 仓库与 CI 现状

| 项目 | 结论 |
| --- | --- |
| 最新 main | `865678f Merge pull request #20` |
| 开放 PR | 无 |
| 最近 CI | main run `48969080306` 全部通过；PR #20 run `48965405545` 全部通过 |
| 技术栈 | FastAPI 0.115 + SQLAlchemy 2.0 + SQLite(WAL) + Vue 3 + Element Plus，Electron 桌面壳 |
| 迁移方式 | `database.ensure_schema()`：`create_all` 建新表 + `ALTER TABLE` 补列，无独立迁移脚本目录 |
| 租户 | 目前单租户部署；上一轮新增表已带 `tenant_id`（默认 `default`），但查询层未按租户过滤 |

## 1. 已有字段展示能力

- 所有业务列表页（BOM、销售、采购、库存、生产等）均为**硬编码 `el-table` 列**，没有可复用的列配置组件，也没有列设置入口。
- 详情页/抽屉同样是固定字段布局，没有字段分组、折叠或按角色差异化的能力。
- 后端序列化集中在 `backend/app/utils.py` 的 `serialize_*` 与各 `routers/*.py`，**一次返回全部字段**，没有字段白名单。
- 已有唯一的字段级可见性判断：`permissions.can_view_cost(role)`，用于成本价/毛利类字段。
- 结论：**动态字段注册、视图配置、字段选择器全部缺失**，需新建；但 `el-table` + `el-drawer` 的写法可继续沿用。

## 2. 已有打印功能

- 智能单据中心：`backend/app/routers/document_center.py` 提供 `/generate`、`/generate/custom`、`/generate/preview`、`/generated/batch-print`、`/generated/{id}/print`，输出限 `pdf/docx/xlsx`。
- 渲染实现：`backend/app/services/document_center/renderers.py`（reportlab 生成 PDF、python-docx 填充 Word、openpyxl 生成 Excel），配套 `mapping.py`（字段映射）、`selection.py`（按 `doc_type/scope_type/scope_id/is_default/version` 选模板）、`generation.py`。
- 模板模型：`DocumentTemplate`（源文件、解析结果、版本、适用范围 global/customer/supplier/warehouse/org、布局、映射、使用次数）、`DocumentTemplateVersion`、`DocumentPrintRecord`（打印/导出留痕）。
- 旧式打印：`services/docx_render.py` 的 `build_docx_download`，业务路由直接暴露 `/{id}/print.docx`（如 `routers/inbounds.py`、`routers/sales.py`）。
- 导出：`routers/inventory.py`、`routers/payables.py`、`routers/data_exchange.py` 各自实现 xlsx/csv 导出，**无统一字段白名单**。
- 结论：**PDF/Word/Excel 渲染与打印留痕可复用**；但打印字段选择、打印布局配置、模板版本/快照与「页面配置分离」全部缺失。

## 3. 已有权限系统

- `backend/app/permissions.py`：`ALL_PERMISSIONS`（资源:动作）+ `ROLE_DEFINITIONS`（admin/sales/purchaser/warehouse/finance，admin 为 `*`）+ `data_scope`（all/own，未知角色失败关闭为 own）。
- 路由校验：`backend/app/deps.py` 的 `require_perm("xxx")`，只校验角色权限，**不校验字段**。
- 字段级：仅 `can_view_cost(role)` 一处，基于 `finance:view / purchase:view / inventory:view`。
- 模板/打印相关权限已存在：`template:view/manage`、`document:view/manage/generate/recognize/print/import`。
- 结论：字段查看/打印/导出/筛选/排序六维权限、字段锁定、敏感字段基线均需新建；`require_perm` 与角色权限体系直接复用。

## 4. 已有租户隔离方式

- `User` 模型**没有** `tenant_id`、`department`、`position` 字段；全库没有部门表与岗位表（仅采购申请单有文本「需求部门」描述）。
- 上一轮新增的 13 张表带 `tenant_id` 默认 `default`，但查询未过滤。
- 结论：四级配置需要以「部门名/岗位名」作为配置键，并在 `User` 上补 `department`、`position` 两列（`ensure_schema` 补列），避免为本次需求新建完整组织架构模块；租户字段统一写入，查询层显式过滤（单租户时恒为 `default`）。

## 5. 已有业务模块与字段结构（可注册的真实字段）

- **BOM**：`BillOfMaterials`（`boms`）`bom_no / product_id / name / version / base_qty / status / remark / created_by / created_at / updated_at`；`BomItem`（`bom_items`）`bom_id / product_id / quantity / remark`。
- **产品**：`Product` `sku / name / category / unit / product_type / cost_price / avg_cost / sale_price / stock_qty / safety_stock` 等。
- **销售**：`SalesOrder`（`order_no / customer_id / order_date / status / total_amount / discount_amount / tax_rate / remark / created_by / ... / customer_order_no / source_intake_id / source_file_sha256`）、`SalesOrderItem`（`product_id / quantity / unit_price / amount`）。
- **采购**：`PurchaseOrder` / `PurchaseOrderItem`（`product_id / quantity / unit_price / amount / received_qty`）。
- **库存**：`StockBalance`（`product_id / warehouse_id / location_id / quantity`）、`Warehouse`、`StockMovement` 类流水。
- **生产**：`ProductionOrder`（`order_no / product_id / bom_id / quantity / warehouse_id / status / plan_start / plan_end / total_cost / line_id / priority / strategy / source_type / bom_version / reported_qty ...`）。
- **审批**：`ApprovalLog`（`order_type / order_id / action / level / operator / principal / role / comment / created_at`）——**审批人与审批时间的唯一真实来源**。
- **应收应付/财务**：`routers/payables.py`、`receivables.py`、`gl.py`、`invoices.py` 对应的模型与服务。
- 重要事实：任务书示例中的「生产线、损耗率、工艺要求、物料成本、材料总成本」在 BOM 主表/明细表**并不存在**。本方案只注册真实存在的字段；`生产线` 来自 `ProductionOrder.line_id → production_lines`，`物料成本` 来自 `Product.cost_price/avg_cost`，`材料总成本` 只能作为**计算字段**（明细数量 × 物料成本，按 BOM 标准产出折算法），其余字段标注为「未实现，需业务扩展」，不虚构。

## 6. 已有模板中心

- 智能单据模板中心（`DocumentTemplate` 系列 + `document_center` 服务 + `frontend/src/views/document-center/TemplatePanel.vue`）已覆盖：模板上传、解析、字段映射、按范围选择、PDF/Word/Excel 渲染、生成记录、打印留痕、版本恢复。
- 与本项目的边界：**模板中心负责「版面文件 → 数据填充」**；本项目负责「显示什么字段、什么顺序、什么权限、打印哪些字段」，最终把选好的字段与数据交给既有渲染能力输出。
- 结论：不重复建设模板上传/解析；本项目新增独立的「视图配置 + 打印字段配置」，并在打印输出阶段调用既有渲染器（PDF 优先）。

## 7. 可以复用的组件和服务

- 权限：`require_perm`、`ROLE_DEFINITIONS`、`can_view_cost`、`audit.record`。
- 打印渲染：`services/document_center/renderers.py` 的 reportlab/xlsx 能力、`DocumentPrintRecord` 留痕模型思路。
- 数据装配：各业务 `serialize_*` 与正式业务服务（销售/采购/库存/生产/财务），打印数据必须经正式服务读取，不复用前端已加载数据。
- AI：`ai_models.router.run`（任务路由/预算/主备/失败降级）、`ai/tools/registry.py`（权限+参数校验+审计）、`AiAssistant.vue` 的「结构化草稿 + 人工确认」交互范式。
- 前端：`api/http.js` 拦截器、`el-tabs` 单页多标签、`el-drawer` 详情、`routes.js` 的 `meta.group='系统'` 设置分组。
- 调度/缓存：可复用上一轮任务引擎的「进程内 tick + 幂等」思路做配置缓存失效，不新增强制依赖。

## 8. 需要扩展的服务

| 服务 | 扩展方式 |
| --- | --- |
| `permissions.py` | 新增 `view:config:view/manage`、`view:print`、`field:permission:manage`；销售/采购/仓管/财务/生产角色授予查看与个人配置能力 |
| `models.py` | 追加字段注册/视图配置/打印模板/打印历史相关表；`User` 增加 `department`、`position`、`tenant_id` |
| `database.py` | 新增 `_ensure_dynamic_view_columns()`，为 `users` 补 3 列并建索引 |
| `utils.py` / 各 router | 列表与详情序列化改为「按字段权限过滤后的字典」，保留旧响应字段以兼容既有页面 |
| `document_center` | 打印输出复用其渲染器；模板中心与本项目通过 `template_id` 关联，不修改其既有接口语义 |
| `ai_models/catalog.py` | 新增任务 key：`ai.view.config`（视图/打印模板草稿） |
| `routes.js` / `api/index.js` | 新增「个性化与显示配置」页面与统一 API 客户端 |

## 9. 需要新增的数据模型

1. `business_field_definitions` —— 字段注册表（`module_key / field_key / label / field_type / group_key / source / sensitive / listable / detailable / printable / exportable / filterable / sortable / aggregatable / editable / format / enum_options / enabled / registry_version / tenant_id`）。
2. `business_field_permissions` —— 字段权限（`role` 或 `username`、`field_key`、`can_view / can_print / can_export / can_filter / can_sort / can_edit`、`locked`）。
3. `business_view_configs` —— 视图（`module_key / level_type(enterprise|department|position|personal) / level_key / name / columns_json / detail_json / filters_json / sorts_json / locked_fields_json / is_default / status / version / tenant_id`）。
4. `business_view_assignments` —— 视图分配（把某视图设为某层级默认，或共享给部门）。
5. `business_view_versions` —— 视图版本快照（变更人/原因/前后内容）。
6. `business_print_templates` —— 打印模板（`module_key / name / level_type / level_key / layout_json / fields_json / paper / orientation / header/footer/logo/signature / is_default / shared / status / version / tenant_id`）。
7. `business_print_template_versions` —— 打印模板版本。
8. `business_print_history` —— 打印历史（`module_key / biz_id / biz_no / biz_version / template_id / template_version / fields_json / operator / printed_at / data_hash / tenant_id`）。
9. `business_print_snapshots` —— 打印快照（归档后的字段值与展示文本，保证历史不随业务数据变化）。
10. `business_field_registry_versions` —— 字段注册表版本（发布/回滚审计）。

## 10. 数据库迁移方案

- 复用 `ensure_schema()`：10 张新表由 `create_all` 自动创建；`users` 新增 3 列由 `_ensure_dynamic_view_columns()` 用 `ALTER TABLE` 补齐，默认空字符串，老库升级安全。
- 字段注册表以**代码内目录为唯一事实来源**，服务启动时按 `field_key` 幂等 upsert 到 `business_field_definitions`（不覆盖管理员已修改的 `enabled/label/description`），保证「代码有字段、库里有记录、前端只能看到审核过的字段」。
- 回滚：新表可整体删除，业务数据不受影响；`users` 新列可空，回退旧版本不阻塞读写。

## 11. 与其他开放 PR 的冲突风险

- 当前无开放 PR；本轮开发在独立分支 `feature/dynamic-view-print` 上以追加式修改进行（表追加到 `models.py` 末尾、权限追加列表项、路由追加注册、菜单追加条目），不删除或重排既有内容。
- 共享文件风险：`models.py`、`permissions.py`、`database.py`、`main.py`、`utils.py`、`routes.js`、`api/index.js`。全部采用尾部追加 + 独立新文件，冲突面最小。
- 不使用强推、不覆盖 main、不绕过 Branch Protection；CI 全部通过后才请求合并。

---

## 12. 实施计划（PR A–H）

### PR A 全业务字段注册中心

- `services/field_registry/catalog.py`：按模块声明真实字段（BOM、产品、销售、采购、库存、生产、客户、供应商、应收、应付、审批），含类型/分组/来源/敏感/能力位/计算字段说明。
- `services/field_registry/service.py`：幂等同步、查询（按模块与用户权限）、启用/停用、字段说明维护、版本记录。
- `routers/field_registry.py`：`GET /api/field-registry/modules`、`GET /api/field-registry/fields`、`PUT /api/field-registry/fields/{key}`、`POST /api/field-registry/sync`。
- 测试：注册表同步幂等、字段能力位、敏感字段标记、未知字段拒绝。

### PR B 四级视图配置

- `services/view_config/`：配置 CRUD、四级继承合并（系统默认 → 企业 → 部门 → 岗位 → 个人，合并而非覆盖）、锁定字段保护、版本快照、恢复默认、视图分配与共享。
- `routers/view_config.py`：视图 CRUD/复制/共享/设为默认/恢复默认/生效视图查询。
- 权限：`view:config:view`（所有角色）、`view:config:manage`（管理员、部门负责人按范围）。
- 测试：A/B 企业不同视图、部门继承、岗位默认、个人覆盖、锁定字段不可隐藏、恢复默认。

### PR C 动态列表与详情

- 后端：`GET /api/dynamic-view/{module}/rows`（按生效视图裁剪字段 + 字段权限过滤 + 分页 + 稳定排序），`GET /api/dynamic-view/{module}/{id}`（详情分组，明细独立配置）。
- 前端：`DynamicTableView.vue`（动态列、列宽、排序、筛选、列设置抽屉、视图切换），BOM 先行，随后接入销售、采购、库存、生产。
- 兼容：无配置或配置服务异常时使用原硬编码页面（`Bom.vue` 保留为回退路径）。
- 测试：字段裁剪、成本字段按角色过滤、分页与排序、详情分组。

### PR D 独立打印配置中心

- 后端：`POST /api/print-center/data`（按模板/临时字段装配数据，走正式业务服务，字段打印权限逐项校验）、`POST /api/print-center/pdf`（reportlab 输出，支持纸张/方向/页眉页脚/Logo/签字区/明细列宽）、模板 CRUD + 版本 + 设为默认 + 部门共享。
- 前端：统一打印配置弹窗（临时打印 / 选模板 / 保存模板）、打印预览。
- 测试：页面隐藏字段在授权下可打印、未授权字段打印被拒、模板保存/复制/删除/默认/共享、历史版本。

### PR E 打印模板设计器与快照

- 设计器：拖拽排序、列宽、标题、对齐、字号、页眉页脚、Logo、签字区、纸张方向、分页规则（前端可视化 + 后端保存 `layout_json`）。
- 快照与历史：`POST /api/print-center/print` 生成 `business_print_history` + `business_print_snapshots`（数据哈希、模板版本、操作人、草稿标记），历史打印内容不随业务数据变化。
- 测试：多页/横纵向、PDF 输出、快照不漂移、草稿不伪装已审批。

### PR F 字段权限与安全

- 六维字段权限（查看/打印/导出/筛选/排序/编辑）+ 角色与个人两级授权 + 敏感字段基线（成本类必须 `finance:view|purchase:view|inventory:view`）。
- 后端强制过滤：列表、详情、打印、导出、AI 草稿全部走同一 `filter_fields()`；关联字段（BOM → 物料成本）独立校验。
- 租户隔离：所有新表按 `tenant_id` 过滤，跨租户读取返回 404/403。
- 测试：无成本权限四通道（页面/API/打印/导出）均无成本；跨租户拒绝；字段锁定；越权修改他人个人视图。

### PR G AI 自然语言配置助手

- 任务 key `ai.view.config`；输入自然语言 + 模块，输出结构化视图/打印模板草稿；`sanitize` 只允许已注册字段、按用户权限裁剪、禁止敏感字段自动加入；模型不可用时返回明确失败并保留手工作业。
- 前端：配置中心内「AI 配置助手」面板，展示草稿预览 → 人工修改 → 确认保存。
- 测试：AI 不提升权限、不自动公开成本、非法字段被拒、模型不可用降级、草稿人工确认后落库。

### PR H 回归与验收

- 全量 pytest + 前端 build/build:win7/check:win7 + 浏览器 E2E（BOM 动态列 → 个人视图 → 打印配置 → 历史）。
- 性能：字段目录缓存、生效视图缓存、权限结果缓存、批量关联读取（避免 N+1）、配置版本失效。
- 输出 `docs/DYNAMIC_VIEW_PRINT_FINAL_REPORT.md`，按任务书 18 条验收标准逐项给出证据。
