# AI-ERP 3.0 最新仓库全量审计与功能差距矩阵（PR-A）

- 审计基线：`origin/main` = `091b0d1`（2.2 全部 PR #26–#32 合并后）
- 审计方式：直接读取代码与测试，不依据 README、历史任务书或旧审计结论
- 审计日期：2026-12-13
- 说明：本文件只描述「代码里到底有什么」，不作为验收通过证明。所有「已实现」均给出代码路径，未给出测试证据的模块一律标注为「未真实业务验收」。

---

## 一、总体结论

1. 现有系统已具备可运行的进销存 + 生产协同 + 财务总账 + AI 辅助能力，共 159 个 ORM 模型、62 个路由模块、约 50 个前端页面、48 个后端测试文件。
2. 3.0 要求的企业级 ERP 标准模块中，**完全缺失**的有：单位组与换算引擎、客户/供应商多联系人、HR（员工/考勤/薪酬）、固定资产与折旧、项目管理与项目成本、多币种与汇率、开放 API Key。
3. **业务不完整或口径错误**的有：MRP 未接入库存实时可用量（核心 P0 缺陷）、采购建议无到货日期、生产成本与 BOM 理论成本口径不统一、仓库作业无拣货/上架单据。
4. **已具备且可复用**的有：库存余额/流水/预留/冻结/实时口径、BOM 主从与版本、采购多次入库累计、批次追溯、总账与三张报表、三单匹配、应收应付核销、审批与委托、动态字段/视图/打印、AI 自动工作中心与操作审计。
5. 本轮开发必须复用上述资产，禁止重建第二套库存/BOM/财务/AI/打印引擎。

---

## 二、功能差距矩阵

状态取值：`完整` = 前后端+流程+测试齐全；`不完整` = 有实现但业务链路或口径不足；`后有前无` = 有后端无前端；`前有后无` = 有前端无后端；`模型缺流程`；`缺失` = 完全没有；`待验收` = 有实现但无真实业务验收。

### 2.1 基础资料（PR-C 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 物料主数据 | 不完整 | `models.py::Product`（sku/barcode/name/category/product_type/unit/spec/cost_price/avg_cost/sale_price/stock_qty/safety_stock/batch_managed） | 缺采购/销售/生产多计量单位、最小采购量、采购提前期、默认供应商、替代料、序列号、图片、多级分类树 |
| 物料编码唯一校验 | 完整 | `routers/products.py` + `products.sku` 唯一索引 | — |
| 单位与换算 | 缺失 | `Product.unit` 仅单个字符串；全仓库无 `unit_group`/`conversion` 表或服务 | 1 箱=12 件 无法表达；入库/出库/BOM 全按同一单位 |
| 客户主数据 | 不完整 | `models.py::Customer`（name/contact/phone/email/address/level/credit_limit/owner/remark） | 缺多联系人、默认币种/税率/付款条件、收货地址、客户物料编码映射（仅 `CustomerProductMapping` 用于订单识别） |
| 供应商主数据 | 不完整 | `models.py::Supplier`（name/contact/phone/email/address/supply_category/remark） | 缺多联系人、默认币种/税率/付款条件、采购提前期、默认供应商标识、银行资料加密 |
| 部门/员工/岗位 | 缺失 | `User.department`/`User.position` 仅为文本字段 | 无组织架构、岗位体系、汇报关系 |
| 仓库/库位 | 完整 | `models.py::Warehouse` / `StorageLocation`，`routers/warehouses.py` | — |
| 工作中心/产线/设备 | 完整（生产域） | `ProductionLine` / `ProductionEquipment` / `routers/production_center.py` | 与固定资产未关联（见 2.7） |
| 币种/汇率/税率/付款条件 | 缺失 | 无对应模型；税率散落为 `tax_rate` 字段 | 无本位币、汇率快照、汇兑差额 |
| 动态字段登记 | 完整 | `models.py::BusinessFieldDefinition` / `services/field_registry/` | 新字段需登记 |
| 主数据停用与引用保护 | 不完整 | `is_active` 存在 | 多处删除未做引用检查 |

### 2.2 MRP / 库存 / 生产（PR-B 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 库存实时口径 | 完整 | `services/inventory_center.py`（actual/reserved/frozen/available/pending_in/pending_out/in_transit/last_move） | — |
| 库存余额与流水 | 完整 | `services/stock.py`、`models.py::StockBalance/StockLog` | — |
| 库存预留 | 完整 | `services/reservation.py`、`models.py::StockReservation` | — |
| 冻结库存 | 完整 | `inventory_center.set_frozen`、`routers/inventory.py::/frozen` | — |
| MRP 净需求口径 | **业务逻辑错误** | `services/production_center/mrp.py:40-46` `stock_on_hand` 直接汇总 `StockBalance.quantity`；`mrp.py:141-180` `requirements` 用 `on_hand-others-safety`，未扣减销售预留与冻结 | 必须改用 `inventory_center` 的 available/pending_in/in_transit |
| 多级 BOM 展开 | 完整 | `mrp.py:60-126` `explode`（含成环与层级保护） | — |
| MRP 需求来源 | 不完整 | `routers/production_center.py::/mrp` 仅按工单或产品数量 | 缺销售订单需求、MTS 安全库存需求的统一计划入口 |
| 采购建议 | 不完整 | `mrp.py:258-304` `purchase_suggestions` | 无建议采购日期、无供应商交期、无工作日历参与、`lead_time` 返回「数据不足」占位 |
| 采购在途 | 不完整 | `mrp.py:49-57` `in_transit` 只汇总订单数量，未扣已入库 | 与 `inventory_center.pending_in_map` 重复且口径不同（重复实现） |
| 生产成本结算 | 不完整 | `routers/production_center.py::/orders/{id}/cost-settle`、`services/production_center/` 成本模块 | 与 BOM `total_cost` 口径未统一，缺成本来源时间快照 |
| 排程 / 产能 / 工作日历 | 完整 | `production_center/scheduling.py`、`/knowledge/calendar`、`ProductionWorkCalendar` | — |
| 生产追溯 | 完整 | `production_center/traceability.py`（forward/backward/impact/freeze） | — |

### 2.3 仓库作业（PR-D 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 入库/出库/调拨/盘点/调整 | 完整 | `routers/inbounds.py` / `outbounds.py` / `transfers.py` / `stocktakes.py` / `adjustments.py` | — |
| 统一作业台 | 不完整 | `routers/workflow.py::/overview` 仅业务流程节点 | 缺待收货/待验收/待上架/待拣货/拣货中/待签收/调拨在途的仓库视角任务池 |
| 拣货任务 | 缺失 | 无 Picking 模型；`services/autonomous/sales_workflow.py:4` 仅创建出库草稿注释为「拣货/备货任务」 | 无拣货单、库位/批次分配、FIFO/FEFO 拣货策略、部分拣货、差异 |
| 上架任务 | 缺失 | 无 Putaway 模型 | 无推荐库位、容量校验、上架确认 |
| 库位容量 | 缺失 | `StorageLocation` 无容量字段 | — |
| 批次/效期 | 完整 | `StockBalance.batch_no/expiry_date`、`test_inventory_batches.py` | — |

### 2.4 财务（PR-E 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 会计科目/期间/凭证 | 完整 | `models.py::Account/Voucher/VoucherLine/AccountPeriod`、`services/period.py` | — |
| 借贷平衡/过账/反过账 | 完整 | `services/gl.py`、`routers/finance.py`、`routers/ledger.py` | — |
| 三张报表 | 完整 | `gl.py::balance_sheet/income_statement/cash_flow_statement` | — |
| 业务自动记账 | 不完整 | `gl.py:266 generate_vouchers` 按期间批量生成 | 单一入口、缺按业务单据逐笔触发与规则配置；未配置科目时行为需核查 |
| 应收应付与核销 | 完整 | `services/receivables.py` / `payables.py` / `Payment` / `PaymentAllocation` | — |
| 三单匹配 | 完整 | `services/invoice_matching.py`、`services/matching.py`、`views/ThreeWayMatch.vue` | — |
| 采购结算/账龄 | 不完整 | `routers/payables.py`、`SupplierStatement` | 缺预付款、部分结算、付款计划 |
| 金额 Decimal | 不完整 | `services/finance_calc.py` 存在；多个模型金额为 `Float` | 模型层仍为 Float，需在计算层统一量化（不在本轮改表结构） |

### 2.5 销售与 CRM（PR-F 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 报价/订单/退货/出库 | 完整 | `routers/quotes.py`（含 `/convert`）、`sales.py`、`returns.py`、`outbounds.py` | — |
| 订单 AI 识别后人工确认 | 完整 | `services/order_intake/`、`routers/order_intake.py`、`test_order_workflow.py` | — |
| 客户信用 | 完整 | `services/credit.py`、`credit_policy.py`、`CreditOverride` | — |
| 商机/销售漏斗 | 不完整 | `services/pipeline.py` 仅从 `Quotation/SalesOrder/Payment` 聚合漏斗；`views/PipelineBoard.vue` | 无独立商机实体：缺商机阶段、预计金额、成交概率、转订单、拜访与跟进记录 |
| 客户分析 | 完整 | `services/customer_intel.py`、`services/analytics.py` | — |

### 2.6 HR（PR-H 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 员工档案/组织/岗位 | 缺失 | 仅 `User` 的 department/position 文本 | 无员工、部门、岗位、汇报关系模型 |
| 考勤/请假/加班 | 缺失 | 无 | 无 |
| 薪酬/绩效 | 缺失 | 无 | 无 |
| 人员班次配置 | 部分 | `ProductionStaffingConfig`、`routers/production_center.py::/knowledge/staffing` | 仅为生产排程效率参数，不是 HR 模块 |

### 2.7 固定资产与设备（PR-G 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 设备档案/运行/故障/维护 | 完整（生产域） | `ProductionEquipment` / `ProductionEquipmentRun` / `ProductionEquipmentFault` / `ProductionMaintenancePlan` / `ProductionMaintenanceTask` | — |
| 固定资产卡片 | 缺失 | 无 `FixedAsset` 模型 | 无资产编号/类别/购置/部门/负责人/位置/处置 |
| 折旧 | 缺失 | 无 | 无折旧方法/年限/残值/月度折旧/折旧凭证 |
| 设备与资产关联 | 缺失 | — | 同一设备会形成两套对象 |

### 2.8 项目（PR-I 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 项目管理 | 缺失 | 全仓库无 Project 模型/路由/页面 | 无项目、任务、工时、预算、成本、毛利、结算 |

### 2.9 扩展能力（PR-J 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 多币种 | 缺失 | 无币种/汇率模型 | 全部金额按单一币种 |
| 多组织 | 部分 | `User.tenant_id/department/position` + `BusinessViewConfig` 四级归属 | 无公司/成本中心主数据；非多租户 |
| 开放 API | 缺失 | `routers/data_exchange.py` 仅期初导入/期末导出 | 无 API Key、幂等键、版本化开放接口 |
| 审批中心 | 完整 | `models.py::ApprovalRule/ApprovalLog/ApprovalDelegation`、`services/approval_flow.py`、`approval_sla.py`、`approval_templates.py` | 需确认会签/或签与金额/部门条件的覆盖度 |
| 审计 | 完整 | `audit.py::AuditMiddleware`、`models.py::AuditLog`、`views/AuditLogs.vue` | — |

### 2.10 AI 原生（PR-K 范围）

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 模型接入 | 完整 | `app/ai_models/`、`routers/ai_models.py`、`test_ai_model_center.py` | — |
| 自动工作中心 | 完整 | `services/autonomous/`、`routers/autonomous.py`、`test_autonomous_*.py` | — |
| AI 操作审计 | 完整 | `services/ai_audit.py`、`models.py::AiActionLog` | — |
| 决策中心 | 完整 | `services/decision_center.py`、`routers/decision.py` | — |
| 单据识别与导入 | 完整 | `services/document_center/`、`document_import/`、`routers/document_*.py` | 扩展单据类型需逐个补 |
| 预测 | 完整 | `services/demand_forecast.py`、`cashflow.py`、`production_center/prediction.py` | — |
| 企业知识 | 部分 | `ProductionKnowledgeSample` / `CustomerOrderKnowledge` / `ProductionLearningLog` | 仅覆盖生产与订单，未覆盖供应商交期/采购价/客户交易 |

### 2.11 前端与 UI

| 能力 | 状态 | 证据 | 差距 |
|---|---|---|---|
| 页面数量 | 完整 | `frontend/src/views/` 约 50 个页面 | — |
| 一级导航 | 不完整 | `frontend/src/router/routes.js` `meta.group` 为 工作台/销售/采购/… | 未按 3.0 的 13 个一级导航组织；缺 HR/资产/项目/基础资料入口 |
| 动态字段/视图/打印 | 完整 | `views/ViewConfigCenter.vue`、`services/dynamic_view/`、`print_center/` | 新模块需接入 |

---

## 三、重复实现与冲突风险

1. **库存口径重复**：`production_center/mrp.py::in_transit` 与 `inventory_center.pending_in_map` 各自计算采购在途，口径不同（前者不扣已入库）。3.0 必须只保留 `inventory_center` 为唯一口径。
2. **成本口径重复**：BOM `total_cost`（`models.py::BillOfMaterials`）与工单 `cost-settle` 结算各自累计，缺统一来源快照。
3. **拣货语义缺失**：`services/autonomous/sales_workflow.py` 把出库草稿称为「拣货任务」，但没有拣货单据与库存占用语义，3.0 必须新建正式拣货单据并明确「拣货不扣库存」。

---

## 四、本轮开发范围与顺序（对应 PR）

| 顺序 | 分支/PR | 内容 | 依赖 |
|---|---|---|---|
| 1 | `feat/30-audit-matrix`（PR-A） | 本审计与差距矩阵 | 无 |
| 2 | `feat/30-mrp-available`（PR-B） | MRP 统一库存口径、需求来源、可解释性、成本口径 | PR-A |
| 3 | `feat/30-unit-conversion`（PR-C） | 单位组与换算引擎、基础资料字段补齐 | PR-B |
| 4 | `feat/30-warehouse-ops`（PR-D） | 仓库作业台、拣货、上架 | PR-C |
| 5 | `feat/30-finance-posting`（PR-E） | 业务自动记账联动与采购结算补齐 | PR-B |
| 6+ | 后续 PR | 销售 CRM、固定资产、HR、项目、多币种/API、AI 扩展、E2E | 依次依赖 |

---

## 五、本轮明确不做

- 不更新、不构建 Windows 安装包，不发布版本。
- 不自动合并任何 PR，不 force push，不改 Branch Protection，不关闭 CI。
- 不重建现有库存/BOM/财务/AI/打印引擎。
- 不引入共享数据库多租户 SaaS 架构。
- 不修改现有 `Float` 金额列的数据类型（避免 SQLite 数据迁移风险），只在计算层统一量化。

---

## 六、本轮已交付 PR 与真实测试结果

| PR | 分支 | 内容 | 本地测试 | CI（记录时点） |
|---|---|---|---|---|
| [#33](https://github.com/hukun2005/ai-erp/pull/33) | `feat/30-audit-matrix` | 本审计与差距矩阵 | 文档变更，无代码测试 | 后端测试 pass / 前端构建 pass / Py3.8-Win7 job pending |
| [#34](https://github.com/hukun2005/ai-erp/pull/34) | `feat/30-mrp-available` | MRP 可用量口径、可解释采购建议、统一 MRP 计划 | 新增 6 passed；回归 61 + 2 + 2 passed | 后端测试 pass（7m17s）/ 前端 pass / Py3.8-Win7 job pending |
| [#35](https://github.com/hukun2005/ai-erp/pull/35) | `feat/30-unit-conversion` | 单位组与换算引擎、采购入库与 BOM 换算 | 新增 5 passed；回归 21 + 39 passed | 记录时点尚无检查结果，需继续跟进 |

说明：
- 以上 CI 结果来自 GitHub Actions 实际运行；Py3.8 / Win7 兼容 job 仍在运行时不得写成「通过」。
- 本地测试全部使用真实 SQLite 临时库与业务 API，没有 Mock 核心闭环。
- PR #35 基于 #34 分支（stacked PR），#34 未合并前不应声称单位换算已进入 main。

## 七、尚未交付的 3.0 范围（如实列出）

以下模块在本轮**未实现**，不能视为已完成：

1. 仓库作业中心：拣货任务、上架任务、库位容量、统一作业台（PR-D）。
2. 财务：按业务单据逐笔自动记账与规则配置、预付款/部分结算/付款计划（PR-E）。
3. 销售 CRM：独立商机实体、拜访与跟进记录、商机转订单（PR-F）。
4. 固定资产与折旧、设备与资产关联（PR-G）。
5. HR：员工、组织、考勤、薪酬、绩效（PR-H）。
6. 项目管理与项目成本（PR-I）。
7. 多币种与汇率、开放 API Key、成本中心与数据权限细化（PR-J）。
8. AI 企业知识扩展到供应商交期/采购价/客户交易，跨模块自动工作增强（PR-K）。
9. 全业务 E2E 六场景、并发/精度/性能/Win7 实机验收（PR-L）。
10. 单位管理前端页面、销售订单按销售单位录入、客户/供应商多联系人与银行资料加密。

以上缺口均需要后续 PR 逐项补齐，本轮不以「有字段/有接口」冒充业务闭环。
