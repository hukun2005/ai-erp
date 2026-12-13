# AI-ERP 2.2 现有系统审计报告

- 审计时间：2026-12-13
- 仓库：`hukun2005/ai-erp`
- 审计基线：`main` @ `dcc63f90b5a98c1165b3e1fb95e35825b7668cc2`（2.1 最终验收已合并）
- 开放 PR：无；`main` 最近一次 CI：success
- 审计方式：重新拉取远端、逐文件核对 `backend/app/models.py`、`routers/`、`services/`、`frontend/src/views/`、`frontend/src/router/routes.js`、`.github/workflows/ci.yml`，不引用历史审计结论

> 本报告只描述代码中能验证的事实。凡未在代码中看到实现的字段或能力，一律标记为「缺失」，不按任务书愿景直接判定为已有。

---

## 一、总体结论

1. 系统已经是可运行的单企业部署 ERP，业务链路（销售、采购、入库、出库、库存、生产、财务、AI 任务）具备真实后端服务，不是演示壳。
2. 2.2 任务书要求的能力中，**MRP、BOM 展开、生产版本锁定、动态字段、打印快照、AI 任务引擎、库存预留/在途** 已有实现，必须复用，禁止新建第二套。
3. 真实缺口集中在四类：
   - **BOM 主从单据**：现有 `boms/bom_items` 只有 6 + 3 个业务字段，缺任务书要求的单据级字段、审核流、版本历史、成本口径、影响分析与循环检测。
   - **库存实时口径**：缺冻结数量、待入库、待出库、最后出入库时间；现有「在途」仅按未完成采购单粗算，与「待入库」口径未区分。
   - **采购入库累计**：入库单确认后不回写采购订单累计入库量，也不区分部分到货/超额到货，采购订单只有在人工操作时才会变成 `received`。
   - **业务流程首页**：现有看板是经营指标型（销售额、趋势、热销），没有按「销售→BOM→MRP→采购/备料→生产→入库→出库」节点展示真实数量、待办与异常。
4. 存在**两套 BOM 版本语义**（`boms.version` 字符串 vs `production_bom_versions` 追加式版本），以及**两套模板中心**（`document_templates` vs `business_print_templates`，2.1 已用 `services/template_bridge.py` 做只读统一 + 迁移草案）。2.2 只做整合，不删除历史数据。

---

## 二、功能审计矩阵

图例：✅ 完整 ｜ 🟡 部分实现 ｜ 🟦 只有模型 ｜ 🟧 只有 API ｜ 🟨 只有前端 ｜ ❌ 缺失 ｜ ⚠️ 有缺陷/风险 ｜ ♻️ 重复实现

| 模块 | 状态 | 代码证据 | 结论 |
|---|---|---|---|
| 首页经营指标 | ✅ | `routers/dashboard.py`（summary/trend/top-products/category-distribution/recent-orders） | 销售额、趋势、热销、最新订单已有 |
| 首页业务流程节点 | ❌ | 无 workflow 路由/服务 | 需新建「真实单据计数」聚合服务 |
| 首页 AI 业务预警 | 🟡 | `services/alerts.py`（库存预警）、`routers/risk.py`、`services/decision_center.py` | 有库存/风险能力，但未按业务节点聚合，也无「证据+建议动作+是否需审批」结构 |
| 销售订单/报价 | ✅ | `routers/sales.py`、`quotes.py`、`services/sales_orders.py`、`reservation.py` | 确认即预留库存，取消释放 |
| 销售订单 AI 识别待确认 | ✅ | `routers/order_intake.py`、`services/order_intake/`、`services/order_knowledge` | 识别结果进入待确认，不直接建正式单 |
| BOM 主表字段 | 🟡 | `models.py::BillOfMaterials` 仅 bom_no/product_id/name/version/base_qty/status/remark | 缺 BOM 类型、组、客户、订单号、生效/失效、成品率、层级、成本、审核状态/审核人 |
| BOM 子件字段 | 🟡 | `models.py::BomItem` 仅 product_id/quantity/remark | 缺序号、损耗率、用量比例、客供、客户料号、单价/金额、含税价、加工金额、工位/工序 |
| BOM 审核与版本历史 | ❌ | `boms.status` 只有 active/inactive；`version` 为自由文本 | 改已审核 BOM 无新版本、无修改原因、无版本对比、无历史查询 |
| BOM 循环引用/多级展开 | 🟡 | `services/production_center/mrp.py::explode`（深度 6、环检测） | 展开侧已有防环；**保存 BOM 时不做环检测** |
| BOM 成本计算 | 🟡 | `mrp`/`bom_versions` 按 `avg_cost` 估算理论成本 | 无成本来源标记（采购/最近/加权/指定）、无人工/能源/制造费、无成本快照 |
| 生产订单 BOM 快照 | ✅ | `services/production_center/bom_versions.py::lock_order_versions`、`ProductionOrderVersionLock.snapshot`；`production_orders.bom_version` | 已开工工单锁定快照，变更须走 `ProductionChangeRequest` |
| BOM 变更影响分析 | 🟡 | `bom_versions.request_version_change` 计算版本差异与成本影响 | 只覆盖生产版本；不覆盖「哪些产品/上层 BOM/未领料订单/库存/采购」的物料反查 |
| MRP 计算 | ✅ | `services/production_center/mrp.py`（requirements/readiness/shortages/purchase_suggestions） | 净需求、缺料、建议采购已有；可用扣减口径需与库存中心统一 |
| 库存余额/流水 | ✅ | `services/stock.py`（StockBalance/StockLog 同事务写入）、`apply_stock_change`/`deduct_stock` | 库位+批次余额、FEFO、原子扣减防超卖 |
| 库存预留 | ✅ | `services/reservation.py`、`StockReservation` | 活跃预留参与可用量 |
| 库存冻结/待入/待出 | ❌ | 全仓库无冻结字段；待入仅 `purchasing.open_quantities` 粗暴汇总；待出仅预留 | 需在库存中心统一口径，不新建库存表 |
| 库存最后出入库时间 | ❌ | `StockBalance.updated_at` 只反映最后变动 | 需由 `stock_logs` 聚合 |
| 库存明细下钻 | 🟡 | `GET /api/inventory/stock/{product_id}` 返回分布 | 缺「预留/可用/冻结」分列、缺批次→流水跳转 |
| 批次与追溯 | ✅ | `StockBalance.batch_no/expiry_date`、`GET /api/inventory/batch-trace` | 入库→库存→出库→销售订单链路已有；缺「领料→生产订单→完工品」反查 |
| 库存调拨/在途 | ✅ | `routers/transfers.py`、`services/transfer.py::in_transit_map` | 调拨发出扣源仓、到达入目标仓 |
| 库存预警 | ✅ | `services/alerts.py`、`AlertRule`、`routers/inventory.py` | 最低/安全库存、临期批次已有 |
| 采购订单 | ✅ | `routers/purchase.py`、`services/purchasing.py` | 草稿→审批→下单→取消；金额/税率已有 |
| 采购多次入库累计 | ❌ | `routers/inbounds.py::change_status` 只写库存，不累计 PO 数量 | 部分到货/超额到货/剩余待入无服务端计算 |
| 采购入库结算金额 | 🟡 | `InboundOrder.total_amount`；应付/付款在 `routers/payables.py`、`services/payables.py` | 入库与应付未按采购单关联汇总「已结算/未结算」 |
| 采购异常 | 🟡 | `routers/risk.py`、`services/supplier_intel.py`、三单匹配 `invoice_matching.py` | 缺「数量不一致/超额/重复入库/取消后入库」的入库侧校验 |
| 基础资料-物料 | 🟡 | `Product` 17 字段；`category` 是平铺字符串 | 缺物料组树、图片、客户料号、替代料、提前期、默认供应商、单位组、库位管理标记 |
| 基础资料-客户/供应商 | 🟡 | `Customer` 10 字段、`Supplier` 7 字段 | 缺编码、币种、税率、付款条件、采购周期、状态 |
| 基础资料操作 | 🟡 | `routers/products.py`、`partners.py`、`warehouses.py` | 有增改查/停用；缺树形分类、引用保护删除、批量修改 |
| 生产协同 | ✅ | `routers/production_center.py` + `services/production_center/`（orders/scheduling/materials/execution/allocations/monitor/prediction/knowledge） | MTO/MTS、排程、齐套、领料/超领/退料、报工入库、异常 |
| 仓库作业 | 🟡 | 入库/出库/调拨/盘点/调整各自路由 | 缺统一作业台与「来源单据+流水」一致视图 |
| 动态字段 | ✅ | `services/field_registry`（16 模块 290 字段、六维权限）、`routers/field_registry.py` | BOM/库存/采购等模块已注册，2.2 只扩字段 |
| 页面视图 | ✅ | `services/view_config`（企业/部门/岗位/个人四级）、`routers/view_config.py` | 列顺序、详情分组已支持 |
| 打印中心 | 🟡 | `services/print_center`（模板/版本/快照/SHA-256）、`document_center`（18 类旧版式）、`services/template_bridge.py` | 两套并存，2.1 已做只读统一；2.2 只加 BOM/入库新单据，不删历史 |
| AI 自动任务引擎 | ✅ | `services/autonomous/engine.py`（租约/心跳/幂等/重试/Outbox/死信/健康）、`routers/autonomous.py` | 持久化任务已有，禁止新建 |
| 多租户隔离 | 🟡 | `User.tenant_id/department/position`；业务表无 tenant 列 | 当前部署形态=单企业独立部署；2.2 不做大规模重写，只保证 AI 任务等敏感链路带租户参数 |
| 数据库迁移 | ✅ | `database.py::ensure_schema` + `backup_before_upgrade` | 采用增量 ALTER + 启动备份，无 Alembic；新增列需同时补 `ensure_schema` |
| 测试体系 | ✅ | `backend/tests/` 38 个用例文件；CI 5 job（Linux 全量、Win 3.8 关键路径、前端、Win7 前端、桌面配置） | 新关键用例需加入 `ci.yml` 的 Win7 文件列表 |

---

## 三、重复实现与冲突风险

### 3.1 BOM（最高风险）

| 位置 | 用途 | 数据 |
|---|---|---|
| `boms` / `bom_items` | 前端「BOM 物料清单」页面、生产下单展开 | 关系表，字段少 |
| `production_bom_versions` | 生产协同中心版本与审批 | JSON items（含 loss_rate/substitutes） |

- 两者同时存在，但**语义不同**：前者是当前生效用料，后者是追加式版本库。
- 2.2 处理方式：扩展 `boms/bom_items` 成为「BOM 单据主从」，把审核/版本历史落在同一张主表（`previous_bom_id` 版本链 + 只追加新行），**不新建第三套 BOM 表**；生产侧版本锁定继续复用 `production_bom_versions`，并在报告中写明桥接关系。
- 禁止：删除 `production_bom_versions`、改写历史工单快照。

### 3.2 模板/打印

- `document_templates`（旧版式，18 类）与 `business_print_templates`（打印中心）并存。
- 2.1 已提供 `template_bridge` 统一只读视图与迁移草案。2.2 只允许「新增单据类型 + 复用快照」，不得删除旧模板或建第三套打印存储。

### 3.3 库存口径

- `Product.stock_qty` 是 `StockBalance.quantity` 的汇总冗余（`sync_product_stock` 维护）。
- `transfer.in_transit_map`（调拨在途）、`purchasing.open_quantities`（采购未入库）、`reservation.reserved_map`（销售预留）三处分别计算。
- 2.2 统一到 `services/inventory_center.py` 一个只读聚合服务，输出 actual/reserved/frozen/available/pending_in/pending_out/in_transit，供列表、详情、MRP、首页共用；不新增余额表，不在前端算库存。

---

## 四、数据迁移风险评估

| 变更 | 风险 | 方案 |
|---|---|---|
| `boms`/`bom_items` 增加业务列 | 低（SQLite `ADD COLUMN` 带默认值） | `ensure_schema` 增量加列；老数据 `audit_status='approved'`、`version` 保留原值 |
| BOM 版本改为「新行追加」 | 中：外键 `production_orders.bom_id` 指向旧行 | 旧行保留不删，新版本行 `previous_bom_id` 指向旧行；工单继续引用旧行 |
| 库存聚合只读服务 | 低 | 不改表结构，不改流水 |
| 采购入库累计 | 低 | 由「已确认入库单明细」实时汇总，不改历史单据 |
| 基础资料新增字段 | 低 | 加列 + 默认值；物料分类树新增表需评估（本次仅在必要时新增，且不与 `products.category` 冲突） |
| 多租户 | 高 | 本次不做全链路改造，仅审计并记录结论 |

回滚方案：每个 PR 的迁移均为增量加列/新增表，回滚 = 停止使用新列（旧代码忽略新列），并提供 `backup_before_upgrade` 生成的启动备份。

---

## 五、本次必须复用、不得重建的清单

1. 库存余额与流水：`services/stock.py` 是唯一写入口。
2. BOM 展开与 MRP：`services/production_center/mrp.py`。
3. 生产版本锁定与变更审批：`services/production_center/bom_versions.py`。
4. 采购草稿创建：`services/purchasing.create_drafts`。
5. 库存预留：`services/reservation.py`。
6. 动态字段：`services/field_registry`；页面视图：`services/view_config`。
7. 打印：`services/print_center` + `template_bridge`。
8. AI 任务：`services/autonomous/engine.py`。
9. 单据编号：`utils.gen_order_no`。
10. 审计：`audit.record`。

---

## 六、本次明确不做的内容

1. 不更新/不构建 Windows 安装包，不发布版本。
2. 不重构为多租户共享数据库架构（当前为单企业独立部署；只保证未来租户隔离不被破坏）。
3. 不新增独立的质量管理（QMS）系统，只沿用入库验收字段。
4. 不重建 MRP、生产排程、AI 调度器、打印引擎。
5. 不把截图中的物料分类写死；分类由企业配置，本次仅在确有需要时提供树形结构存储。
6. 不伪造任何业务数据或成本；无真实数据的成本字段显示「未计算」。
7. 不自动合并 PR。

---

## 七、2.2 开发顺序与依赖

| 顺序 | 专项 | 依赖 | 主要落点 |
|---|---|---|---|
| A | 全系统审计 | 无 | 本文件 |
| B | 业务流程首页 | 库存/MRP/采购只读聚合 | `services/workflow_center.py`、`routers/workflow.py`、`Dashboard.vue` |
| C | BOM 主从与版本 | `boms/bom_items` 扩展、`mrp` 复用 | `models.py`、`routers/bom.py`、`Bom.vue` |
| D | 库存实时明细中心 | `stock`/`reservation`/`transfer`/`purchasing` | `services/inventory_center.py`、`routers/inventory.py`、`Inventory.vue` |
| E | 采购入库累计 | 入库单确认链路 | `services/purchasing.py`、`routers/inbounds.py`、`Inbound.vue` |
| F | 基础资料中心 | 物料/客户/供应商字段 | `models.py`、`routers/products.py`、`partners.py` |
| G | 仓库作业中心 | D/E 完成后 | 复用现有出入库路由，新增作业视图 |
| H | MRP/生产联动 | C/D 完成后 | `production_center/mrp.py` 口径对齐 |
| I | 动态字段/打印/UI | C/D/E 完成后 | `field_registry`、`print_center`、前端表格规范 |
| J | AI 可靠性与权限 | 无强依赖 | `autonomous/engine.py`、权限越权测试 |
| K | 性能/测试/验收 | 全部 | `docs/AI_ERP_22_*.md`、测试脚本 |

> 说明：本次交付按 A→C→D→E 优先实施（业务价值与任务书重点一致），B/F/G/H/I/J 中未能在本次完成的部分，在 `AI_ERP_22_PR_DELIVERY_REPORT.md` 中逐项列为未完成，不以「已规划」冒充「已完成」。
