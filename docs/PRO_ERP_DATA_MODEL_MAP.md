# PRO ERP 数据模型地图（PRO-ERP 交付配套）

- 权威来源：`backend/app/models.py`（本文按业务模块归纳，不重复列全部字段）
- 迁移方式：`database.ensure_schema()` 执行 `create_all` + 幂等补列/补索引；新表随模型自动创建
- 金额：`Float` 存储，业务计算统一走 `finance_calc`（按「分」整数分摊，见 PRO_ERP_FINANCE_RELIABILITY_REPORT.md）
- 时间：`created_at` 统一 `datetime.now`

---

## 1. 用户、权限与审计

| 表 | 作用 | 关键关系 |
|---|---|---|
| `users` | 账号、角色、启用状态、`perm_version` | 角色字符串 → `permissions.ROLE_DEFINITIONS` |
| `role_templates` | 自定义角色模板 | 被 `users.role` 引用 |
| `user_role_bindings` | 多角色绑定 | user_id → role |
| `user_permission_grants` | 用户级授权/回收 | user_id + permission |
| `permission_change_logs` | 权限变更留痕 | 记录变更前后与操作人 |
| `audit_logs` | 通用操作审计 | 由触发器 + `audit.record` 写入 |

数据范围规则不单独建表：使用 `data_scope` 资源配置（`DataScopeRule`），按 `subject_type + subject + resource` 匹配，支持 all/own/department/customer/supplier/warehouse。

---

## 2. 商品与单位

| 表 | 作用 |
|---|---|
| `products` | 商品主数据：SKU、名称、规格、单位、成本价/售价、库存、安全库存、`product_type`（成品/原材料） |
| `unit_groups` / `unit_conversions` | 计量单位组与换算 |
| `name_aliases` | 名称别名（识别/导入用） |
| `system_settings` | 系统开关（含 `iqc_hold_mode` 等） |

---

## 3. 库存与仓储

| 表 | 作用 | 关键点 |
|---|---|---|
| `warehouses` / `storage_locations` | 仓库与库位 | 库位归属仓库 |
| `stock_balances` | 库存余额（商品+仓库+库位+批次） | 含 `quantity` / `frozen_qty`；可用量 = 现存 − 预留 − 冻结 |
| `stock_logs` | 库存流水 | `ref_no + biz_type` 关联业务单据；重复过账检测依据 |
| `stock_reservations` | 销售预留 | status=active 计入预留 |
| `opening_balances` | 期初库存 | 导入后生成余额与流水 |
| `transfer_orders` / `transfer_items` | 调拨单 | 调出/调入仓库与库位 |
| `stocktake_orders` / `stocktake_items` | 盘点单 | 账面/实盘/差异，确认后生成调整 |
| `stock_adjustments` / `stock_adjustment_items` | 库存调整（盘盈/盘亏/成本） | 过账写余额与流水 |

---

## 4. 销售与应收

| 表 | 作用 | 关键关系 |
|---|---|---|
| `customers` | 客户 | 信用额度、联系方式 |
| `sales_orders` / `sales_order_items` | 销售订单与明细 | 审批通过扣减可用量 |
| `outbound_orders` / `outbound_items` | 销售出库 | 关联销售订单，发货/签收 |
| `quotations` / `quotation_items` | 报价单 | 可转销售订单 |
| `sales_returns` / `sales_return_items` | 销售退货 | 确认后回补库存 |
| `payments` / `payment_allocations` | 收款单与核销 | 核销明细指向销售订单 |
| `share_tokens` / `document_events` | 公开对账单分享 | token + 口令 + 次数 + 留痕 |
| `statement_snapshots` | 对账单快照 | 防止历史对账被改 |

---

## 5. 采购与应付

| 表 | 作用 | 关键关系 |
|---|---|---|
| `suppliers` | 供应商 | 应付对象 |
| `purchase_requisitions` / `purchase_requisition_items` | 采购申请 | 审批后可转采购订单 |
| `purchase_orders` / `purchase_order_items` | 采购订单 | 累计入库不得超订单 |
| `inbound_orders` / `inbound_items` | 采购入库 | 可触发 IQC 冻结 |
| `purchase_returns` / `purchase_return_items` | 采购退货 | 确认后扣减库存 |
| `supplier_payments` / `supplier_payment_allocations` | 付款单与核销 | 核销明细指向采购订单 |
| `purchase_inquiries` / `purchase_inquiry_quotes` | 询价比价 | 结果可转采购订单 |
| `supplier_statements` | 供应商对账 | 快照留存 |

---

## 6. 生产

| 分组 | 表 |
|---|---|
| BOM | `boms`、`bom_items`、`bom_item_substitutes`、`production_bom_versions` |
| 工单 | `production_orders`、`production_materials`、`production_processes`、`production_expenses` |
| 领料/退料 | `production_issue_requests`、`production_material_allocations`、`production_material_ledger`、`production_overissues`、`production_return_records`、`production_damage_records` |
| 报工/入库 | `production_reports`、`production_finished_receipts` |
| 异常/变更 | `production_exceptions`、`production_change_requests` |
| 批次追溯 | `production_batches`、`production_batch_movements`、`production_batch_trace_links` |
| 产线/设备 | `production_lines`、`production_line_capabilities`、`production_equipments`、`production_equipment_runs/faults`、`production_maintenance_plans/tasks` |
| 排程/产能 | `production_plan_versions`、`production_capacity_models`、`production_capacity_model_versions`、`production_work_calendars`、`production_simulation_scenarios` |
| 成本 | `production_cost_items`、`production_cost_settlements`、`production_sales_profit` |
| 其他 | `production_shifts`、`production_shift_handovers`、`production_automation_runs`、`production_learning_logs`、`production_knowledge_samples`、`production_staffing_configs` |

生产与库存的边界：领料/完工入库都通过库存引擎写 `stock_balances` 与 `stock_logs`，工单本身不直接改库存。

---

## 7. 质量（QMS）

| 表 | 作用 |
|---|---|
| `quality_standards` | 检验标准与版本 |
| `quality_inspections` / `quality_inspection_items` | 检验单与检验项；`hold_qty` 为待检冻结数量 |
| `non_conformance_reports` | 不合格品报告（NCR） |
| `ncr_dispositions` | 不合格处置明细（让步/返工/报废/退货） |

联动：IQC hold 模式入库确认按批次冻结；判定不合格转 NCR 冻结；放行/让步/作废按 `hold_qty` 精确解冻。

---

## 8. 财务

| 表 | 作用 |
|---|---|
| `accounts` | 会计科目 |
| `vouchers` / `voucher_lines` | 凭证与分录 |
| `account_periods` | 会计期间与结账 |
| `invoices` | 发票（销售/采购） |
| `bank_statements` / `bank_statement_matches` | 银行流水与匹配 |
| `payments` / `supplier_payments` | 收付款（见销售/采购） |

应收应付为查询口径（订单金额 − 核销金额），不单独建余额表，避免两套账。

---

## 9. 单据、打印与识别

| 表 | 作用 |
|---|---|
| `document_links` | 单据关联（来源/目标类型 + ID + 单号） |
| `document_templates` / `document_template_versions` | 打印模板与版本 |
| `document_field_mappings` | 模板字段映射 |
| `generated_documents` | 生成文件记录（幂等键） |
| `print_jobs` | 打印任务（单据级权限映射） |
| `document_print_records` | 打印留痕 |
| `document_recognitions` | 识别任务与结果 |
| `document_import_tasks` / `document_import_rows` / `document_import_mapping_rules` | 智能导入 |

---

## 10. 审批、通知与自动化

| 表 | 作用 |
|---|---|
| `approval_rules` | 审批规则（单据类型 + 金额 + 层级） |
| `approval_logs` | 审批轨迹 |
| `approval_snapshots` | 审批时单据快照 |
| `approval_slas` | 审批时效 |
| `approval_delegations` | 审批委托 |
| `notifications` | 站内消息/待办 |
| `automation_rules` / `automation_runs` | 自动化规则与执行记录 |
| `autonomous_tasks` / `_steps` / `_events` / `_attempts` / `_outbox` / `_metrics` / `_repairs` | 自治任务引擎（幂等、重试、指标、修复） |

---

## 11. AI

| 表 | 作用 |
|---|---|
| `ai_action_logs` | AI 动作日志（L1/L2/L3、审批状态、`status=denied` 越权留痕、幂等键） |
| `prediction_snapshots` | 预测快照 |
| `decision_records` | 决策记录 |
| `ai_provider_configs` / `ai_model_configs` / `ai_model_capabilities` / `ai_model_health_checks` / `ai_task_routes` | 模型接入、能力与路由 |

---

## 12. 一致性与开放 API（本次新增）

| 表 | 作用 |
|---|---|
| `consistency_checks` | 检测任务（范围、进度、统计） |
| `consistency_issues` | 异常（fingerprint 去重、状态机、处理记录） |
| `api_clients` | 开放 API 客户端（密钥哈希、scope、限流、启停） |

---

## 13. 关系速查（跨模块主线）

```
销售订单 → 出库单 → 库存流水/余额 → 收款单 → 核销 → 应收
采购申请 → 采购订单 → 入库单 → 质检(IQC) → 库存冻结 → NCR → 应付 → 付款核销
销售订单/预测 → BOM → 生产工单 → 领料 → 报工 → 完工入库 → 成本结算
任意单据 → document_links → 打印/识别/审批快照
```

> 本文只覆盖核心与本次交付相关表；完整字段以 `models.py` 为准。新增表随 `ensure_schema()` 自动创建，不需要手工迁移脚本。
