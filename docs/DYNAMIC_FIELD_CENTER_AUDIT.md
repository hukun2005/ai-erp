# 全业务动态字段与标签配置中心 V2 · 仓库审计报告

审计对象：`hukun2005/ai-erp`（本地仓库 `repo/`，分支 `feature/dynamic-view-print`）
审计时间：2026-12
审计范围：字段展示、视图配置、打印、权限、租户、标签、各业务模型、AI 接入、CI。

> 本报告只描述「仓库里真实存在的能力与字段」。任务书里的示例字段如果数据库/服务里没有来源，这里明确标为不可用，不会为了凑数量编造。

---

## 1. 结论摘要

| 项目 | 现状 | V2 处理 |
|---|---|---|
| 字段注册中心 | V1 已实现 8 个模块约 120 个字段，含六维权限、版本留痕、幂等同步 | 复用并扩展元数据（business_object / 状态 / 必填 / 搜索 / 权限码），扩大模块覆盖 |
| 四级视图 | 系统→企业→部门→岗位→个人，字段级合并 + 锁定字段 | 直接复用，新增字段别名（四级）合并 |
| 动态列表/详情 | BOM / 销售订单 / 采购订单 / 库存 / 生产工单 已接入 | 复用，补充客户、供应商、应收、应付、出库、入库、退货、调拨、盘点等模块 |
| 打印 | 独立字段选择、模板 CRUD/版本/默认/共享、PDF、历史快照（SHA-256、草稿标记） | 复用，补打印标题、字段搜索、分页、与智能单据模板中心的关系说明 |
| 字段权限 | 后端 `narrow_record` 裁剪 + 打印/导出独立校验 + 敏感字段系统基线 | 复用，新增「改名不能提权」用例 |
| 标签 | 仅有各业务表自身的 `status` 枚举与前端 `statusMap`，**没有统一标签库** | 新增 `business_tag_definitions` / `business_tag_assignments`，系统标签按真实规则计算，企业标签独立存储 |
| 字段显示名称 | 仅有注册表全局 `label` | 新增 `business_field_aliases`（四级），底层字段编码不变 |
| 租户 | `User.tenant_id` + 所有 `business_*` 表带 `tenant_id` 并按租户过滤 | 复用；新增表同样带租户列 |
| AI | `ai_assist.generate_draft`（任务 key `ai.view.config`），只产草稿不落库 | 复用，增加岗位推荐（规则优先，AI 润色） |

---

## 2. 当前字段配置能力

- 代码目录：[catalog.py](../backend/app/services/field_registry/catalog.py) 是唯一事实来源，`FIELDS` 里每个字段都带 `source`（例如 `boms.bom_no`、`computed: quantity × cost_price`），启动时可追溯来源。
- 服务层：[service.py](../backend/app/services/field_registry/service.py) 负责幂等同步、结构变更更新、目录删除后停用、`BusinessFieldRegistryVersion` 留痕。
- 六维权限：`CAP_KEYS = view/edit/print/export/filter/sort`，角色行与用户行求交，敏感字段先过 `permissions.sensitive_baseline_ok`。
- 敏感字段：`sensitive` + `sensitive_group`（cost/price/finance），当前基线由 `permissions.SENSITIVE_BASELINE` 与 `sensitive_baseline_ok` 决定。
- 缺口：没有 `business_object`、字段状态（可用/待接入）、必填、搜索能力、权限码等元数据；字段显示名只有全局一份，无法按层级改名。

## 3. 当前页面个性化能力

- [view_config/service.py](../backend/app/services/view_config/service.py)：`effective_view` 按 `system → enterprise → department → position → personal` 合并 `columns/hidden/widths/detail/filters/sorts/locked_fields`，30 秒缓存，写入即失效。
- 视图 CRUD、复制为个人视图、设默认、恢复默认、版本快照与恢复、共享（`is_shared`）均已实现。
- 前端仅有「自定义显示」抽屉（勾选 + 上下移 + 宽度 + 排序），不是任务书要求的三栏配置器：缺少分类树、搜索、拖拽、改名、固定列、对齐、示例数据实时预览、标签设置。

## 4. 当前打印模板能力

- [print_center/service.py](../backend/app/services/print_center/service.py)：
  - 模板 CRUD、复制、设默认、共享、版本快照/恢复；
  - `_sanitize_fields` 逐字段校验打印权限，越权字段直接 403；
  - `build_print_data` 通过 `dynamic_view.load_record` 重新读库，不依赖前端已加载数据；
  - `render_pdf` → `pdf_render`，写 `business_print_history` + `business_print_snapshots`（`data_hash` SHA-256、`is_draft`）。
- 已有选项：纸张 A4/A5、方向、份数、字号、水印、企业名、页脚、签字栏、Logo、条码。
- 缺口：打印标题不可自定义；字段选择器无搜索；不支持分页/每页行数；预览只显示表头字段，没有明细预览；与既有「智能单据模板中心」`document_templates` 没有建立引用关系。

## 5. 当前字段权限机制

- 后端裁剪：`field_registry.narrow_record` 用于既有列表/详情接口；动态视图接口只输出 `columns` 内字段。
- 打印/导出独立：`print_center._printable_map`（capability=print）、`dynamic_view.export_xlsx`（capability=export）。
- 敏感字段基线：`permissions.SENSITIVE_BASELINE` + `sensitive_baseline_ok`，即使企业配置放开也先过基线。
- 关联字段：BOM 物料成本来自 `products.cost_price`，按 `cost` 组单独判权，同一条 BOM 的「物料明细」和「成本」不会因为能看 BOM 就一起泄露。
- 缺口：视图配置的 `locked_fields` 只锁「不能隐藏」，还没有与打印字段规则联动；缺少「改名不能绕过权限」的显式用例。

## 6. 当前标签与状态机制

- 各业务表用字符串 `status` 自描述（`draft/pending/confirmed/completed/cancelled`、`ordered/received`、`released/in_progress`、`draft/in_transit/completed` 等）。
- 前端每个页面自带 `statusMap`（例如 [Bom.vue](../frontend/src/views/Bom.vue)），没有统一字典，也没有企业自定义标签。
- 审批状态来自 `approval_logs.action`（submit/approve/reject），订单表只有 `approval_required/approval_approved` 计数。
- 结论：**没有 Business Tag Registry**，V2 需要新增表与规则计算，且严格区分「展示标签」与「真实业务状态」。

## 7. 各业务模块可用字段（真实模型核对）

已核对 [models.py](../backend/app/models.py) 中的列与关系：

| 模块 | 主表 | 明细/关联 | 可用于字段目录的关键列 |
|---|---|---|---|
| BOM | `boms` | `bom_items` → `products` | bom_no/name/version/status/base_qty/remark/created_by/created_at/updated_at；明细 quantity/remark；成本取 `products.cost_price` 计算 |
| 商品 | `products` | — | sku/barcode/name/category/spec/unit/product_type/cost_price/avg_cost/sale_price/stock_qty/safety_stock/batch_managed/is_active |
| 销售订单 | `sales_orders` | `sales_order_items` → `products`；`customers`；`approval_logs`；`payment_allocations`；`outbound_orders` | order_no/order_date/status/total_amount/tax_rate/discount_amount/customer_order_no/remark/created_by/created_at/approval_required/approval_approved |
| 采购订单 | `purchase_orders` | `purchase_order_items`、`inbound_items`、`supplier_payment_allocations` | order_no/order_date/status/total_amount/tax_rate/remark/created_by/created_at/approval_* |
| 库存 | `products` + `stock_reservations` + `stock_logs` | — | stock_qty/safety_stock/cost_price/avg_cost/可用量计算 |
| 生产工单 | `production_orders` | `production_materials`、`production_processes`、`production_expenses`、`production_lines`、`boms` | order_no/quantity/reported_qty/status/plan_start/plan_end/material_cost/total_cost/remark |
| 客户 | `customers` | — | name/contact/phone/email/address/level/credit_limit/owner/remark |
| 供应商 | `suppliers` | — | name/contact/phone/email/address/supply_category/remark |
| 销售出库 | `outbound_orders` | `outbound_items`、`warehouses`、`customers` | outbound_no/status/ship_date/shipped_at/signed_at/signed_by/logistics_*/total_quantity/total_amount |
| 采购入库 | `inbound_orders` | `inbound_items`、`suppliers`、`warehouses` | inbound_no/status/receipt_date/total_amount |
| 销售退货 | `sales_returns` | `sales_return_items` | return_no/status/total_amount/reason/confirmed_at |
| 采购退货 | `purchase_returns` | `purchase_return_items` | return_no/status/total_amount/reason/confirmed_at |
| 库存调拨 | `transfer_orders` | `transfer_items`、两个仓库 | transfer_no/status/sent_at/completed_at |
| 库存盘点 | `stocktake_orders` | `stocktake_items` | stocktake_no/status/submitted_by/approved_by/completed_at |
| 应收 | `sales_orders` + `payment_allocations` + `sales_returns` + `opening_balances` | — | `receivables.customer_receivables()` 真实口径（订单 − 退货 − 已核销 + 期初） |
| 应付 | `purchase_orders` + `supplier_payment_allocations` + `purchase_returns` | — | `payables.supplier_payables()` 同口径 |

## 8. 销售订单 24 个默认字段逐项核对

| # | 任务书字段 | 仓库事实 | 结论 |
|---|---|---|---|
| 1 | 订单编号 | `sales_orders.order_no` | 可用 |
| 2 | 订单日期 | `sales_orders.order_date` | 可用 |
| 3 | 客户名称 | `customers.name`（join） | 可用 |
| 4 | 产品名称 | 明细 `products.name`；列表按明细去重合并 | 可用（汇总口径已注明） |
| 5 | 订单数量 | 明细 `sales_order_items.quantity` 求和 | 可用（汇总计算） |
| 6 | 要求交期 | 订单表无该列，出库单仅有 `ship_date/shipped_at` | **待接入**（不伪造） |
| 7 | 订单状态 | `sales_orders.status` | 可用 |
| 8 | 订单类型 | 无类型列（`source_intake_id` 只表示来源单据） | **待接入** |
| 9 | 订单优先级 | 无优先级/加急列 | **待接入** |
| 10 | 客户编码 | `customers` 无编码列，只有自增 `id` | **待接入**（不把主键当客户编码） |
| 11 | 客户等级 | `customers.level` | 可用 |
| 12 | 联系电话 | `customers.phone` | 可用 |
| 13 | 联系人 | `customers.contact` | 可用 |
| 14 | 产品编码 | 明细 `products.sku`；列表合并 | 可用（汇总口径） |
| 15 | 产品规格 | 明细 `products.spec`；列表合并 | 可用（汇总口径） |
| 16 | 预计出货日期 | 无计划出货列，仅 `outbound_orders.ship_date`（实际发货日期） | **待接入** |
| 17 | 订单总额 | `sales_orders.total_amount` | 可用（敏感：finance） |
| 18 | 未收金额 | `total_amount − 退货 − 已核销`（`receivables` 口径） | 可用（敏感：finance） |
| 19 | 销售单价 | 明细 `unit_price`；列表用「Σ金额 ÷ Σ数量」加权平均 | 可用（敏感：finance） |
| 20 | 实际出货日期 | `outbound_orders.shipped_at` 取最大（真实出库时间） | 可用（关联计算） |
| 21 | 已收金额 | `payment_allocations` + `Payment.status=posted` | 可用（敏感：finance） |
| 22 | 销售人员 | 订单表无销售人员列；`customers.owner` 是真实「归属销售」 | 可用但**注明来源为客户归属销售**，未伪造 |
| 23 | 创建人 | `sales_orders.created_by` | 可用 |
| 24 | 审核人 | `approval_logs.operator`（`action=approve`，多级取最后一级） | 可用 |

**结果：19 个可用（其中 8 个为可追溯的汇总/关联计算），5 个待接入并明确标注原因**。待接入字段会以 `status=pending` 出现在字段目录里，界面显示为不可选并附原因，不会返回任何假数据。

## 9. 需要扩展/新增的后端服务

1. `field_registry`：新增元数据列与「待接入」状态；新增字段别名服务；字段能力增加 `supports_search`、`permission_code`。
2. 新增 `business_tag` 服务：系统标签规则计算 + 企业自定义标签 + 标签分配，标签只做展示，不改 `status`。
3. `dynamic_view`：新增客户/供应商/应收/应付/出库/入库/退货/调拨/盘点等 provider；销售订单补汇总计算字段；输出别名标签与标签列。
4. `print_center`：打印标题、每页行数、字段搜索（前端）、关联 `document_templates`（可选）。
5. `view_config`：叠加别名合并；岗位推荐接口（规则 + AI 草稿）。

## 10. 数据库变更

| 变更 | 说明 | 兼容性 |
|---|---|---|
| `business_field_definitions` 增列 | `business_object / is_custom_field / is_required / supports_search / permission_code / status / unavailable_reason` | 走 `database._ensure_dynamic_view_columns` 增量 `ALTER TABLE ADD COLUMN`，SQLite/MySQL 均可，无需重建表 |
| 新增 `business_field_aliases` | 四级显示名，唯一键 `(tenant, module, field, level_type, level_key)` | 新表 |
| 新增 `business_tag_definitions` | 系统/企业标签，`kind` 区分，`rule_json` 存规则 | 新表 |
| 新增 `business_tag_assignments` | 标签对单据的分配，唯一键防重复 | 新表 |
| 已有 `business_view_configs / versions / print_templates / ...` | 不动结构 | — |

回滚方案：新增表可保留（不影响老逻辑）；新增列在旧代码中不被读取，回退到上一提交即可运行。字段同步是幂等的，不会覆盖管理员改过的标签与启停。

## 11. PR 与 CI 风险

- 当前 PR #21（`feature/dynamic-view-print` → `main`）为 open 且 MERGEABLE，继续在同一分支追加 V2 提交，不新建重复 PR。
- CI 有两个 job：Linux 全量 + `backend-win7` 关键路径。新增测试必须同时挂到 `backend-win7` 的显式文件列表，否则 Windows job 覆盖不到。
- 动态视图是「新增旁路」，业务原接口保持不变；页面保留「经典视图」开关，配置服务异常时不影响业务流程。
- 风险点：字段目录指纹（`field_catalog_version`）变化会清缓存，属预期行为；新增表要保证 `create_all` 与 `_ensure_dynamic_view_columns` 都能建出来，否则老库升级失败。

## 12. 分阶段实施计划（复用优先）

| 阶段 | 内容 | 复用 |
|---|---|---|
| A | 字段注册中心扩展（元数据、状态、更多模块、销售 24 字段） | 复用 V1 同步/权限/缓存 |
| B | 标签库（系统规则 + 企业标签） | `approval_logs`、`outbound_orders`、`payment_allocations` 真实数据 |
| C | 四级别名 + 三栏字段配置器 UI | 复用 `effective_view` 合并链 |
| D | 销售 24 字段接入（含默认示范视图） | 复用 `DynamicTableView` |
| E | 采购/库存/生产/BOM 页面接入 | BOM 已有动态/经典切换范式 |
| F | 客户、供应商、应收、应付接入 | 复用客户/供应商/财务服务口径 |
| G | 打印增强（标题、分页、搜索、预览） | 复用 `print_center` |
| H | 岗位智能推荐 + AI 自然语言草稿 | 复用 `ai_assist` |
| I | 安全/多租户/回归测试、报告 | 复用 `test_dynamic_view.py` 基础 |

**不做的事**：不改写已有业务表结构、不伪造字段数据、不绕过既有审批与库存流程、不强制推送、不合并 main。
