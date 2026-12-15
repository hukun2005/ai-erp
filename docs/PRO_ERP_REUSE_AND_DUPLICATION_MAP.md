# PRO ERP 复用与重复建设防护图（PR-00）

目的：后续每个 PR 开工前，必须先在本文件里找到「我要改的能力属于哪个已有服务」，**禁止新建第二套**。任何新增服务必须在此登记并说明为何不能复用。

---

## 1. 唯一可信入口（禁止重写的核心服务）

### 1.1 库存引擎（唯一库存写入口）

| 能力 | 入口 | 位置 | 契约 |
|---|---|---|---|
| 库存增减（含批次/库位/流水/成本） | `apply_stock_change(...)` | `backend/app/services/stock.py:106` | 入参含 product/direction/quantity/warehouse/location/batch/expiry/biz_type/ref_no/username/unit_cost；同一事务写 `StockBalance` + `StockLog` + 同步 `Product.stock_qty` |
| 出库原子扣减（并发安全） | `deduct_stock(...)` | `stock.py:359` | 条件更新防超扣；供出库/领料/退料冲减复用 |
| 批次可用量 | `batch_available(...)` | `stock.py:82` | 按批次返回可用 |
| 成本 | `compute_cogs(...)` | `stock.py:453` | 移动加权平均 / FIFO 由 `SystemSetting.cost_method` 决定 |
| 默认仓/默认库位解析 | `default_warehouse()` / `default_location()` / `resolve_target(...)` | `stock.py:18/30/44` | 单据不传仓时统一兜底 |
| 商品总库存同步 | `sync_product_stock(...)` | `stock.py:96` | 唯一允许改 `Product.stock_qty` 的函数 |

**规则**：任何业务模块不得直接 `product.stock_qty -= n`，不得直接 INSERT `StockLog`。

### 1.2 库存口径（读侧）

| 能力 | 入口 | 位置 |
|---|---|---|
| 冻结量 | `inventory_center.frozen_map(db, product_ids)` | `services/inventory_center.py:39` |
| 待入库量 | `pending_in_map(...)` | `:50` |
| 最近变动 | `last_move_map(...)` | `:77` |
| 实际库存 | `actual_map(...)` | `:96` |
| 冻结/解冻 | `set_frozen(...)` | `:105` |
| 商品 360 快照 | `product_snapshot(...)` | `:147` |
| 预留量/可用量 | `reservation.reserved_map` / `available_qty` | `services/reservation.py:20/36` |
| 在途量 | `transfer.in_transit_map` / `stats` | `services/transfer.py:181/192` |
| BOM 页库存快照（批量） | `bom_stock.stock_snapshot(...)` | `services/bom_stock.py:54` |
| 仓库分布 | `bom_stock.warehouse_distribution(...)` | `:105` |
| 批次行 | `bom_stock.batch_rows(...)` | `:139` |

**规则**：新增"可用库存"计算必须调用上述函数组合，不得自写 `sum(...)` 口径。

### 1.3 需求计算（MRP 唯一引擎）

| 能力 | 入口 | 位置 |
|---|---|---|
| 生产/库存上下文（实际/预留/冻结/可用/待入/在途） | `production_center.mrp.build_context` 及同文件函数 | `services/production_center/mrp.py:60-114` |
| BOM 展开与工单需求（含损耗率） | 同文件 `explode`/需求构建 | `mrp.py:117-268` |
| BOM 页需求测算 | `bom_stock.bom_requirement_payload(...)` | `bom_stock.py:450` |
| BOM 库存联动主表/多级 | `bom_stock_payload(...)` / `bom_stock_tree_payload(...)` | `bom_stock.py:244/331` |
| 补货建议 | `services/replenishment.py` | — |

**已知风险**：`mrp` 与 `bom_requirement_payload` 是两条计算路径，损耗率与单位换算入口不同。**PR-05 必须先做口径对齐测试**，再允许新增字段。

### 1.4 单据关联（唯一追溯入口）

`services/document_link.py`：`create_link` / `reverse_link` / `trace` / `timeline` / `reconcile` / `describe_document`，以及 8 个 `link_*`（inbound→purchase、outbound→sales、quotation→order、requisition→order、invoice→order、payment_allocation、sales_return、purchase_return、production→source）。

**规则**：新单据必须调用对应 `link_*`，不得自己在业务表加 `source_id` 字段另开追溯。

### 1.5 审批

`services/approval_flow.py`（`required_levels` / `perform_approval` / `has_rules` / `ensure_level_permission` / `context_for`）+ `services/approvals.py`（`ensure_status` / `log_action`）+ `services/approval_snapshot.py` + `services/approval_sla.py`。

**规则**：任何"提交/审核/驳回"必须走这三个服务；禁止在 router 内写 `if user.role == "admin"`。

### 1.6 权限

| 能力 | 入口 | 位置 |
|---|---|---|
| 有效权限解析 | `access_control.effective_permissions(db, user)` | `services/access_control.py:305` |
| 权限判断（DB 版） | `access_control.has_permission(db, user, perm)` | `:325` |
| 数据范围 | `access_control.effective_data_scope` | `:330` |
| 菜单 | `access_control.menu_for_user` | `:335` |
| 权限版本 +1 | `bump_versions` | `:406` |
| 角色模板初始化 | `ensure_templates` | `:226` |
| 路由依赖 | `deps.require_perm(...)` / `require_any_perm(...)` | `backend/app/deps.py` |
| 数据范围过滤 | `scoping.apply_owner_scope` / `ensure_owner` | `backend/app/scoping.py` |
| 字段脱敏 | `field_guard.can_view_field` / `mask_dict` / `mask_products` | `services/field_guard.py:68/92/99` |

**规则**：新增接口必须用 `Depends(require_perm(...))`（或 `require_any_perm`），禁止只用 `get_current_user` 就放行业务写操作。

### 1.7 质量

`services/quality.py`：`create_inspection` / `submit_inspection` / `create_ncr` / `dispose_ncr` / `create_capa` / `update_capa` / `close_capa` / `auto_iqc_for_inbound` / `auto_ipqc_for_process` / `auto_fqc_for_production` / `auto_oqc_for_outbound` / `supplier_quality` / `batch_trace` / `create_standard` / `latest_standard`。

**规则**：质检触发点只能加在上述 `auto_*` 函数内，不得在业务 router 里复制判定逻辑。

### 1.8 打印

| 能力 | 入口 | 位置 |
|---|---|---|
| 单据数据规格 | `print_data.build_spec(db, doc_type, doc_id)` + `DOC_TYPES` | `services/print_data.py:60/12` |
| PDF 渲染 | `pdf_render.render_document(spec, options, template)` | `services/pdf_render.py` |
| 批量合并 | `pdf_render.merge_pdfs` | 同上 |
| 打印留痕 | `PrintJob` + `print_jobs._record_job` | `routers/print_jobs.py:102` |
| 模板版本 | `print_center.py` + `DocumentTemplateVersion` | `routers/print_center.py` |
| Word 模板生成 | `document_center.py` / `template_bridge.py` / `docx_render.py` | — |

**规则**：PR-08 扩单据类型时，只允许**在 `print_data.DOC_TYPES` 注册 + 补 `build_spec` 分支 + 补 `print_jobs.DOC_PERMISSIONS`**，禁止再写一个新的 PDF 渲染器。

### 1.9 财务

`services/finance_calc.py`（税额/合计/round）、`services/receivables.py` / `payables.py`（账龄、`allocate` 核销、`build_statement`）、`services/invoice_matching.py`、`services/gl.py`（凭证）、`services/period.py`。

**规则**：PR-07 的 Decimal 改造必须收敛到 `finance_calc` + `models` 列类型，不允许各单据各自 `round()`。

### 1.10 AI

`ai_models/service.py`（模型接入）、`ai/tools/*`（工具注册 + `execute`）、`services/ai_audit.py`（L1/L2/L3 + `decide`）、`services/automation.py`、`services/production_center/automation.py`。

**规则**：AI 不得直接写业务表；必须调用 1.1–1.9 的服务，高风险走 `ai_audit` 审批。

---

## 2. 已识别的重复建设 / 重叠（需要收敛，不是立刻重写）

| 编号 | 重叠点 | 证据 | 处理策略 | 归属 |
|---|---|---|---|---|
| D-01 | PDF 打印 与 Word 模板打印 两套入口 | `print_jobs.py`（PDF）与 `document_center.py`/`templates.py`（docx） | 保留两套渲染，**统一入口与权限校验**，前端只暴露一个"打印"入口 | PR-08 |
| D-02 | 需求测算两条路径 | `mrp.py` vs `bom_stock.bom_requirement_payload` | 加"同输入同输出"对拍测试；差异处标注口径并收敛 | PR-05 |
| D-03 | 可用量两套读取路径 | `reservation.reserved_map` vs `bom_stock.stock_snapshot` | 由后者复用前者字段，补对拍测试 | PR-04/05 |
| D-04 | 金额 round 分散 | `finance_calc`、`docx_render.money`、各 router `round()` | 收敛到 `finance_calc`，统一舍入规则 | PR-07 |
| D-05 | 单据动作语义不一 | `purchase.py`/`sales.py`/`inbounds.py`/`outbounds.py` 各自 `status` 动作名 | 抽统一动作常量 + 公共组件，保留各自状态机 | PR-08 |
| D-06 | 打印模块权限映射仅 4 类 | `print_jobs.DOC_PERMISSIONS` | 扩表并加"未注册即拒绝"测试 | PR-08 |
| D-07 | 数据范围只在 8 个 router 生效 | `apply_owner_scope` 命中 8 文件 | 按模块清单补齐，并加跨部门越权测试 | PR-09 |
| D-08 | 字段权限只在 5 处生效 | `field_guard` 命中 5 文件 | 按敏感字段清单补齐（价格/成本/银行/薪酬） | PR-09 |

---

## 3. 共享文件的最小化修改规则（防止 PR 互相踩）

| 文件 | 规则 |
|---|---|
| `backend/app/models.py` | 只追加列/表；新增列必须可空或带默认值；**不改已有列类型**（Decimal 改造单独 PR 并附迁移测试） |
| `backend/app/database.py::ensure_schema` | 新列在此登记 `ALTER TABLE ADD COLUMN`，必须幂等、必须兼容旧库 |
| `backend/app/permissions.py` | 只追加权限 key；不得删除或重命名已有 key（否则旧角色配置失效） |
| `backend/app/nav.py` | 只追加页面/操作；`PAGE_ACTIONS` 与前端 `routes.js` 同步 |
| `frontend/src/router/routes.js` | 只追加路由；`name`/`meta.perm` 必须与 `nav.py` 对齐 |
| `backend/app/main.py` | 只追加 `include_router` |
| `backend/app/schemas.py` | 只追加模型；改字段需兼容默认值 |

---

## 4. 复用登记表（新 PR 开工必填）

| PR | 复用的服务入口 | 新增了什么 | 为什么不能复用 | 评审人 |
|---|---|---|---|---|
| PR-00 | 无代码变更 | 审计文档 ×5 | — | — |
| PR-02（计划） | `stock.apply_stock_change`、`purchasing.receipt_summary`、`document_link.link_inbound_to_purchase`、`quality.auto_iqc_for_inbound` | 入库行税率/生产日期、剩余量校验、应付业务记录 | 待该 PR 填写 | — |
| PR-08（计划） | `print_data.DOC_TYPES`、`pdf_render`、`print_jobs._record_job` | 14 类单据 spec + 权限映射 | 待该 PR 填写 | — |
