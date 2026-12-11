# AI-ERP 智能生产协同中心 · 仓库现状与实施报告

> 分支：`feature/production-collaboration`　基线：`origin/main`（含并行 PR #13/#14/#15 未合并内容之外的现有 main）
> 说明：本任务不处理 Windows 7 专项适配；代码仍保持 Python 3.8 语法兼容，避免影响现有 CI。

## 1. 仓库审计结论

### 1.1 已有能力（全部复用，未重复建设）

| 领域 | 现有实现 | 本次复用方式 |
|---|---|---|
| 商品 / BOM | `models.Product`、`BillOfMaterials`、`BomItem`、`routers/bom.py` | 直接读取启用 BOM，新增多级展开，不另建 BOM 表 |
| 生产工单 | `ProductionOrder`、`ProductionMaterial`、`ProductionProcess`、`ProductionExpense`、`routers/production.py` | 扩展字段（产线/优先级/策略/报工/成本），保留原接口向后兼容 |
| 库存 | `StockBalance`、`StockLog`、`services/stock.py::apply_stock_change` | 领料/超领/退料/损坏/完工入库统一走该服务，保证库存与流水一致 |
| 销售订单 | `SalesOrder`、`SalesOrderItem`、`StockReservation`、`services/reservation.py` | 销售需求分析读取真实订单、库存与预留，不重复建需求表 |
| 采购 | `PurchaseOrder`、`PurchaseOrderItem`、`Supplier` | 采购在途、最近采购价、供应商历史仅做只读分析 |
| 审批与审计 | `services/approvals.py`、`audit.record`、`AuditLog` | 加急/重大变更走审批请求；关键动作全部写审计 |
| 权限 | `permissions.py` 角色权限表 + `require_perm` | 新增 `production:schedule / issue / approve` 三个权限 |
| 需求预测 | `services/demand_forecast.py` | 只作为辅助信息，预测不可用时不影响生产业务 |
| 智能单据中心 | PR #15 `services/document_center`（main 尚未合并） | 打印接口做可选依赖探测，未安装时返回明确提示，不另建模板系统 |

### 1.2 原有缺口

1. 生产工单没有产线、产能、优先级、策略、开工/完工实绩字段。
2. BOM 只有单级展开，无多级 MRP、无净需求与缺料分析。
3. 没有全局物料预留账本，多张工单可能重复占用同一批库存。
4. 领料只有一次性的 `ProductionMaterial.issued_qty`，没有材料台账，无法追溯批次、损坏、报废、退料。
5. 没有超领申请、风险分级、审批、分批发料与退料闭环。
6. 没有报工（良品/不良/返工/报废）与完工材料平衡校验。
7. 没有排程、产能冲突、维护窗口、计划冻结、计划版本。
8. 没有异常中心与计划实际偏差分析。

### 1.3 复用与新增边界

- 复用：商品、BOM、库存流水、销售订单、预留、采购、审批、审计、权限、预测。
- 新增：生产策略、产线/产能/适配/维护、计划版本、物料分配、材料台账、超领、损坏、退料、报工、完工入库、异常、AI 决策留痕。
- 禁止：绕过业务服务直接改库存；AI 直接改库；把申请数量当作发料数量；把订单数量当作实际产量。

## 2. 模块与任务书对应关系

| 任务书模块 | 实现位置 |
|---|---|
| AI 销售需求预测与生产需求分配 | `production_center/orders.py::analyze_sales_order` |
| AI 自动排程与动态重排 | `production_center/scheduling.py` |
| 生产线与产能 | `models.ProductionLine/Capability/Maintenance`、`lines.py` |
| 多级 BOM / MRP | `production_center/mrp.py` |
| 仓库备料 / 全局分配 | `production_center/allocations.py` |
| 正常领料 / 消耗 / 退料 | `production_center/materials.py` |
| 生产超领与审批 | `materials.py` + `ProductionOverissue` |
| 原料损坏 / 报废 | `materials.py` + `ProductionDamageRecord` |
| 报工 / 完工入库 / 成本 | `production_center/execution.py` |
| 异常中心 | `production_center/exceptions.py` |
| AI 学习与偏差分析 | `production_center/analytics.py` |
| API | `routers/production_center.py`（50+ 接口） |
| 前端 | `views/ProductionCenter.vue` + `views/production-center/*` |
| 测试 | `tests/test_production_center.py`（35 项） |

## 3. 关键业务规则落地

1. **真实数据闭环**：`units = 库存流水`，每笔领料/超领/退料/入库都写入 `StockLog`，材料台账与库存余额可核对。
2. **申请 ≠ 发料**：超领单 `apply_qty`（申请）、`approved_qty`（批准）、`issued_qty`（实际发料）、`returned_qty`（退料）分列，只有仓库发料才扣库存。
3. **风险由服务端计算**：客户端传入的 `risk_level` 被忽略；低风险是否自动批准由全局配置决定，AI 不能自行降级。
4. **材料平衡**：`领料 + 超领发料 = 消耗 + 损坏 + 退料 + 线边余额`，完工前有校验；消耗按实际投产数量 × BOM 计算，允许显式覆盖。
5. **超领原因 12 类**独立统计，不合并成单一原因。
6. **计划冻结**：冻结、已开工、已完工工单不参与自动重排；冻结窗口由配置控制。
7. **不可编造**：产线未配置产能、无 BOM、无历史采购价、无到货日期时，接口分别返回明确说明，不生成假数据。

## 4. 实施顺序（已完成）

1. 数据模型与老库迁移（`ensure_schema` 自动补列）。
2. 生产策略、产线产能、MRP、物料分配。
3. 领料/消耗/超领/损坏/退料/报工/完工入库。
4. 排程、加急三方案、计划版本与恢复、异常中心、学习分析。
5. API、权限、审计、幂等。
6. 前端多页签、甘特图、材料账本。
7. 35 项专项测试、全量回归、文档。

## 5. 风险与限制（详见 docs/production-center-limitations.md）

- 库存数量沿用现有整数口径；小数计量需先统一商品单位与库存精度。
- 采购到货日期、质检结果未建模，供应商准时率/合格率如实显示「数据不足」。
- 排程为单目标启发式（优先级 + 交期 + 最早可用产线），不做多目标最优求解。
- 打印依赖智能单据中心（PR #15），未合并时接口返回 501 提示。
- 未实现后台任务队列，排程/分析为同步请求，已用幂等与失败可重试兜底。
