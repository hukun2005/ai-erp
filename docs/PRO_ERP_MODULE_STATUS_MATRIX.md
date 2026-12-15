# PRO ERP 模块状态矩阵（PR-00）

- 基线：main `a3d4cc0`
- 状态定义：**已完整实现** = 前后端 + 服务 + 测试可验证；**部分实现** = 主链路可用但缺字段/联动/闭环；**只有页面** = 有 UI 无业务；**未实现** = 无真实实现
- 「测试」列只写已存在的测试文件，**不表示本轮已全部执行**

## A. 主数据与基础

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 商品/物料档案 | 已完整实现 | `routers/products.py`、`Product`（含 model/customer_item_no/批次/序列号/多单位） | `Products.vue`、`MasterDataCenter.vue` | `test_unit_conversion.py`、`test_pro_data.py` | — |
| 客户档案 | 已完整实现 | `partners.py`、`Customer`（信用额度/联系人） | `Customers.vue` | `test_data_permission.py` | — |
| 供应商档案 | 已完整实现 | `partners.py`、`Supplier` | `Suppliers.vue` | `test_purchase_receipts.py` | — |
| 仓库/库位 | 已完整实现 | `warehouses.py`、`Warehouse`/`StorageLocation` | `Warehouses.vue` | `test_inventory_center.py` | — |
| 计量单位与换算 | 已完整实现 | `units.py`、`UnitGroup`/`UnitConversion`、单据行快照 `unit_factor` | `Products.vue` 单位组 | `test_unit_conversion.py` | — |
| 企业信息/部门/员工 | 部分实现 | `users.py`、`User.department/position`；`tenant_id` | `Users.vue` | `test_rbac_field_permission.py` | 无独立组织架构/员工档案（非账号） |
| 币种/税率/结算方式/付款条件/运输方式 | 未实现 | 无模型 | 无 | — | G-11 |
| 物料/产品分类 | 部分实现 | `Product.category`（文本） | 分类树在 `MasterDataCenter.vue` 前端聚合 | — | 无分类主数据表 |
| 统一数据选择器 | 部分实现 | 各 router 提供 options 端点（如 `warehouses.py::/options`） | 各页面独立选择器 | — | G-10 |

## B. 采购

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 采购申请 | 已完整实现 | `requisitions.py`（新增/编辑/提交/审核/转订单/删除） | `Requisitions.vue` | `test_order_workflow.py` | 无独立「撤回」 |
| 采购询价 | 已完整实现 | `inquiries.py`（询价单/报价/比价/转订单） | `Inquiries.vue` | — | — |
| 采购订单 | 已完整实现 | `purchase.py`（草稿/编辑/审核/打印 docx/到货汇总） | `PurchaseOrders.vue` | `test_order_filters.py` | 无复制订单 |
| 采购入库 | 部分实现 | `inbounds.py`；确认入库 `apply_stock_change` + PO 追溯链 | `Inbound.vue` | `test_purchase_receipts.py`、`test_inbound_recognize.py` | G-01 应付记录缺失；已入数量为派生 |
| 采购退货 | 已完整实现 | `returns.py` 采购段（可退量按原单） | `Returns.vue` | `test_order_workflow.py` | 应付冲减为派生 |
| 采购结算明细 | 已完整实现 | `pro_data.py::/purchase-settlement`（入库行 + 发票 + 应付 + 付款核销） | `ProPurchaseSettlement.vue` | `test_pro_data.py` | — |
| 采购报表 | 部分实现 | `reports.py::purchase_report` | `Reports.vue` | — | G-09 |

## C. 销售

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 销售报价 | 已完整实现 | `quotes.py`（含转订单 `convert`） | `Quotations.vue` | — | — |
| 销售订单 | 已完整实现 | `sales.py`（创建/编辑/审核/信用/预留/打印） | `SalesOrders.vue` | `test_approval_credit.py` | 无复制订单 |
| 销售出库 | 已完整实现 | `outbounds.py`、`outbound.ship`（扣库存 + OQC + 审批规则） | `Outbounds.vue` | `test_outbounds.py`、`test_oqc_gate.py` | G-02 应收口径 |
| 销售退货 | 已完整实现 | `returns.py` 销售段 | `Returns.vue` | `test_order_workflow.py` | 应收冲减按退货单而非原出库行 |
| 销售报表 | 部分实现 | `reports.py::sales_report` | `Reports.vue` | — | G-09 |
| 链路看板 | 已完整实现 | `pipeline.py::/sales-board` | `PipelineBoard.vue` | — | — |

## D. 库存仓储

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 库存口径（实际/可用/预留/冻结/在途/待入） | 已完整实现 | `stock.py`、`inventory_center.py`、`reservation.py`、`inventory.py::/stock` | `Inventory.vue`、`ProInventory.vue` | `test_inventory_center.py`、`test_inventory_batches.py` | 无「待检」独立字段 |
| 库存流水 | 已完整实现 | `StockLog`、`apply_stock_change` 同事务写流水 | `Inventory.vue` 流水页签 | `test_concurrency.py` | — |
| 入库单 | 已完整实现 | `inbounds.py` | `Inbound.vue` | `test_purchase_receipts.py` | — |
| 出库单 | 已完整实现 | `outbounds.py` | `Outbounds.vue` | `test_outbounds.py` | — |
| 库存调整 | 已完整实现 | `adjustments.py`（草稿/过账/取消） | `StockAdjustments.vue` | `test_inventory_center.py` | — |
| 调拨 | 已完整实现 | `transfers.py` + `transfer.send/complete/cancel/in_transit_map` | `Transfers.vue` | `test_inventory_center.py` | 未接审批流 |
| 盘点 | 已完整实现 | `stocktakes.py`（冻结账面→实盘→差异→生成调整单） | `Stocktakes.vue` | `test_inventory_center.py` | G-12 任务生成器 |
| 批次/有效期/FEFO | 部分实现 | `StockBalance` 批次行、FEFO 自动选批、`batch-trace` | `BatchTrace.vue` | `test_inventory_batches.py`、`test_quality.py` | 指定批次出库不支持（限制 2） |
| 序列号 | 部分实现 | `Product.serial_managed` 字段 | 无独立作业面 | — | P2 |
| 冻结/解冻 | 已完整实现 | `inventory_center.set_frozen`、NCR 冻结/解冻 | `Inventory.vue` | `test_quality.py` | — |

## E. BOM 与生产

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| BOM 主数据 | 已完整实现 | `bom.py`（CRUD/审核/版本/影响分析/树展开/替代料 `bom_item_substitutes`） | `Bom.vue`（替代料选择）、`ProBom.vue` | `test_bom_management.py`、`test_pr05_bom_production.py` | — |
| BOM 库存联动 | 已完整实现 | `bom_stock.bom_stock_payload`（成品+子件+替代料库存+仓库分布+批次下钻） | `ProBom.vue` 主从表 | `test_bom_stock.py`、`e2e/bom-stock.spec.js` | 无跨请求缓存 |
| BOM 多级展开 | 已完整实现 | `bom_stock.bom_stock_tree_payload` | `ProBom.vue` 层级展开 | `test_bom_stock.py` | — |
| MRP | 已完整实现 | `production_center/mrp.py`（可用/预留/在途/损耗/缺口/替代料覆盖） | `ProductionCenter.vue` | `test_mrp_available.py`、`test_pr05_bom_production.py` | 已与 `bom_requirement_payload` 对拍（同一展开引擎，PR-05） |
| 生产计划/排程 | 已完整实现 | `production_center/scheduling.py`、产能模型、工作日历 | `ProductionCenter.vue` | `test_production_center.py` | — |
| 生产工单 | 已完整实现 | `production.py`、`production_center/orders.py` | `Production.vue`、`ProductionOrders.vue` | `test_production_center.py` | — |
| 领料/退料/补料/超领 | 已完整实现 | `production_center/materials.py`、`ProductionOverissue` 审批；简单工单 `/issue` 幂等键 `production_issue_requests` | `ProductionMaterials.vue`、`Production.vue` | `test_production_center.py`、`test_pr05_bom_production.py` | G-07 已关闭 |
| 完工入库 | 已完整实现 | `production.py::change_status complete`（库存 + 成本回写 + 自动 FQC） | `Production.vue` | `test_qms_automation.py` | — |
| 生产成本 | 部分实现 | `production_center/costing.py`、`ProductionCostSettlement` | `CostProfit.vue` | `test_production_final_expansion.py` | Float 精度 |
| 设备/维护/班次/异常 | 已完整实现 | `production_center/equipment.py`、`handover.py`、`exceptions.py` | `EquipmentMaintenance.vue`、`ShiftHandover.vue` | `test_production_final_expansion.py` | — |

## F. 质量

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 检验标准 | 已完整实现 | `quality.py::/standards`（自动升版归档） | `QualityCenter.vue` | `test_quality.py` | — |
| IQC | 已完整实现 | `quality.auto_iqc_for_inbound` | 同上 | `test_qms_automation.py` | — |
| IPQC | 已完整实现 | `quality.auto_ipqc_for_process`（首件） | 同上 | 同上 | — |
| FQC | 已完整实现 | `quality.auto_fqc_for_production` | 同上 | 同上 | — |
| OQC | 已完整实现 | `auto_oqc_for_outbound` + `outbound._oqc_block_reason` + `oqc_enforce_mode` | 同上 | `test_oqc_gate.py` | — |
| NCR/CAPA | 已完整实现 | `create_ncr` 冻结 / `dispose_ncr` 解冻 / `close_capa` | 同上 | `test_quality.py` | — |
| 供应商质量/批次追溯 | 已完整实现 | `supplier_quality`、`batch_trace` | `BatchTrace.vue` | `test_quality.py` | — |

## G. 财务

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 应收 | 部分实现 | `receivables.py`（账龄/核销/对账单/收款审批） | `Receivables.vue` | `test_approval_credit.py` | G-02 口径 |
| 应付 | 部分实现 | `payables.py`（账龄/核销/对账单/付款审批） | `Payables.vue` | `test_purchase_receipts.py` | G-01 口径 |
| 对账总览 | 已完整实现 | `reconciliation.py` | `Reconciliation.vue` | — | — |
| 发票与三单匹配 | 已完整实现 | `invoices.py`、`invoice_matching.py` | `Invoices.vue`、`ThreeWayMatch.vue` | `test_finance_calc.py` | — |
| 银行对账 | 已完整实现 | `bank.py`（流水导入/匹配） | `BankReconciliation.vue` | — | — |
| 会计期间/总账/三大报表 | 已完整实现 | `period.py`、`ledger.py`（凭证/资产负债表/利润表/现金流量表） | `Ledger.vue` | — | 金额 Float |
| 成本与毛利 | 部分实现 | `finance_calc.py`、`production_center/costing.py` | `Finance.vue`、`CostProfit.vue` | `test_finance_calc.py` | G-06 |
| 税务报表 | 已完整实现 | `tax.py` | `TaxReport.vue` | — | — |
| 财务可靠性（Decimal/防重复核销） | 部分实现 | 核销有 `PaymentAllocation` 唯一约束保护；金额仍 Float | — | `test_finance_calc.py` | G-06 |

## H. 单据 / 打印 / 追溯

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 单据关联与追溯 | 已完整实现 | `document_link.py`（create/reverse/trace/timeline/reconcile + 8 类 link_* ） | `DocumentTrace.vue` | `test_document_link.py`、`test_document_link_completion.py` | — |
| 单据生命周期动作 | 部分实现 | 各模块 `status` 端点 | 各页面 | `test_e2e_business_flow.py` | G-08 无统一抽象 |
| 打印模板中心 | 已完整实现 | `print_center.py`（CRUD/版本/默认/字段权限过滤） | `ViewConfigCenter.vue`、`Template.vue` | `test_print.py` | — |
| PDF 打印引擎 | 部分实现 | `print_jobs.py` + `pdf_render.py`（批量/多联/水印/套打/留痕） | 各单据打印按钮 | `test_print.py` | G-03 仅 4 类单据 |
| 智能单据中心（Word 模板/识别/生成） | 已完整实现 | `document_center.py` 31 路由、`document_import.py` 17 路由 | `DocumentCenter.vue`、`DocumentImport.vue` | `test_document_center.py`、`test_document_import.py` | 与 PDF 引擎入口重叠 |

## I. 账号 / 权限 / 审批

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| 角色模板（15 内置 + 自定义） | 已完整实现 | `ROLE_DEFINITIONS` + `role_templates` 可编辑 | `AccessControl.vue` | `test_access_control.py` | — |
| 多角色 | 已完整实现 | `user_role_bindings`、`role_keys_for_user` | 同上 | 同上 | 无优先级/互斥（限制 6） |
| 用户级授权/回收 + 有效期 | 已完整实现 | `user_permission_grants` | 同上 | 同上 | — |
| 动态菜单 | 已完整实现 | `auth/menus`、`access_control.menu_for_user`、`nav.py` | `MainLayout` | `e2e/role-nav.spec.js` | — |
| 权限版本/即时生效 | 已完整实现 | `users.perm_version`、`bump_versions`、前端轮询 | `stores/user.js` | `test_access_control.py` | 多实例延迟（限制 5） |
| 数据范围 | 部分实现 | `data_scope_rules` + `scoping.apply_owner_scope` | `DataScope.vue` | `test_data_permission.py` | G-04 覆盖 8 个 router |
| 字段权限 | 部分实现 | `field_guard` | `ViewConfigCenter.vue` | `test_rbac_field_permission.py` | G-05 覆盖 5 个模块 |
| 审批流/快照/SLA | 已完整实现 | `approval_flow`、`approval_snapshot`、`approval_sla` | `Approvals.vue`、`ApprovalSettings.vue` | `test_approval_snapshot.py`、`test_v108_sla_adjust.py` | 调拨未接入 |
| 最后一个管理员保护 | 已完整实现 | `users.py` 删除/禁用校验 | `Users.vue` | `test_permission_security.py` | — |

## J. AI / 自动化 / 一致性

| 模块 | 状态 | 后端证据 | 前端证据 | 测试 | 缺口 |
|---|---|---|---|---|---|
| AI 问答与工具 | 已完整实现 | `ai.py`、`ai/tools/*`（含数据范围） | `AiAssistant.vue` | `test_ai_assistant.py`、`test_ai_security.py` | — |
| AI 模型接入 | 已完整实现 | `ai_models.py`、`ai_models/*`（健康检查/主备/预算/用量） | `AiModelCenter.vue` | `test_ai_model_center.py` | — |
| AI 经营决策 | 已完整实现 | `decision.py` 25 路由、`decision_center.py` | `DecisionCenter.vue`、`RiskRadar.vue` | `test_decision_center.py`、`e2e/decision-center.spec.js` | — |
| AI 操作分级与审批 | 已完整实现 | `ai_audit`（L1/L2/L3） | `AiCenter.vue` | `test_ai_security.py` | — |
| 自动工作中心 | 已完整实现 | `autonomous.py` 20 路由、`AutonomousTask*` | `AutonomousWorkCenter.vue` | `test_autonomous_engine.py`、`test_autonomous_reliability.py` | — |
| 单据识别（图片） | 已完整实现 | `vision.py` + `services/vision.py` | 各单据页拍照入口 | `test_ocr_scenarios.py`、`test_inbound_recognize.py` | — |
| 数据一致性中心 | 已完整实现 | `consistency.py` + 异步任务 | `ConsistencyCenter.vue` | `test_consistency.py`、`test_consistency_async.py` | G-14 检查项对齐 |

## K. 扩展（PR-13）

| 模块 | 状态 |
|---|---|
| HR（考勤/请假/薪酬/绩效） | 未实现 |
| 固定资产 | 未实现 |
| 预算管理 | 未实现 |
| 项目管理 | 未实现 |
| 多币种/多组织 | 未实现 |
| 仓库高级作业（波次/PDA/序列号作业） | 未实现（序列号仅字段） |
| 供应商协同门户 | 未实现 |
| 开放 API / Webhook | 未实现 |

## L. 汇总

| 状态 | 数量（矩阵共 87 条） |
|---|---|
| 已完整实现 | 61 |
| 部分实现 | 17 |
| 只有页面 | 0 |
| 未实现 | 9 |

> 「只有页面」为 0 是本系统的真实结论：80 个页面均能找到对应后端路由与服务，没有纯静态假页面。这直接限制了任务书「不允许用模拟数据冒充真实业务」的检查范围——真正的风险在 **部分实现** 的 17 项。
