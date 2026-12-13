# AI-ERP 4.0 阶段二：现有仓库审计

- 审计基线：`origin/main` = `efe3a92`（阶段一 PR #33/#34/#35 已合并，含单位换算引擎）
- 审计方式：直接阅读后端模型、服务、路由、迁移逻辑、测试与前端路由，不依据 README 或旧任务书
- 审计日期：2026-12-13
- 声明：本文件只描述代码事实；标「已具备」不等于通过验收，均给出代码位置。

---

## 一、已实现且可直接复用

| 能力 | 证据 | 复用方式 |
|---|---|---|
| 库存余额 / 流水 / 预留 / 冻结 / 可用量 | `services/inventory_center.py`（actual/reserved/frozen/available/pending_in/pending_out/in_transit） | 一致性检测唯一口径来源 |
| 出入库、调拨、盘点、调整 | `routers/inbounds.py`、`outbounds.py`、`transfers.py`、`stocktakes.py`、`adjustments.py` | 单据关联的自动建链挂载点 |
| 采购多次入库与累计 | `routers/inbounds.py::change_status(confirm)`、`services/purchasing.py` | 累计收货、剩余未交计算 |
| BOM 主从、版本、成本快照 | `models.py::BillOfMaterials/BomItem`、`services/bom*`、`routers/bom.py` | 生产成本追溯 |
| 生产工单 / 领料 / 完工 / 成本结算 | `models.py::ProductionOrder/ProductionMaterial`、`routers/production_center.py` | 生产一致性检查 |
| 应收应付与核销 | `models.py::Payment/PaymentAllocation/SupplierPayment/SupplierPaymentAllocation`、`services/receivables.py/payables.py` | 财务一致性检查 |
| 三单匹配 | `services/invoice_matching.py`、`services/matching.py`、`views/ThreeWayMatch.vue` | 发票一致性 |
| 总账 / 期间 / 三张报表 | `services/gl.py`、`services/period.py`、`routers/finance.py`、`routers/ledger.py` | 财务口径 |
| 审批引擎（多级 / 会签 / 或签 / 条件 / 委托 / SLA） | `models.py::ApprovalRule/ApprovalLog/ApprovalDelegation`、`services/approval_flow.py`、`approval_sla.py` | 异常修复审批、质量放行审批 |
| 操作审计（中间件 + 日志表 + 页面） | `audit.py::AuditMiddleware`、`models.py::AuditLog`、`views/AuditLogs.vue` | 阶段二审计中心扩展基础 |
| 动态字段 / 视图 / 打印 | `services/field_registry/`、`services/dynamic_view/`、`services/print_center/` | 新单据接入字段与打印 |

## 二、部分实现（阶段二必须补齐）

1. **单据关系仅靠外键，且只覆盖正向**
   - 已有：`inbounds.purchase_order_id`、`outbounds.sales_order_id`、`production_orders` 来源字段、退货单 `order_id`。
   - 缺失：统一关联表、行级关联、部分收货/部分发货累计、反向追溯、撤销/退货反向关系、关联数量金额校验。
2. **审批留痕有，但审计日志没有改前/改后**
   - `AuditLog` 仅有 action/resource/detail/result/ip；无法回答「改了什么」。
3. **库存口径已统一在 `inventory_center`，但无异常检测**
   - 余额、流水、预留、冻结都可查，但没有「余额 vs 流水」「冻结 > 库存」「预留 > 实际」的自动发现。
4. **采购累计入库有计算，但没有一致性判定**
   - `received_qty` 在采购详情中展示，未与订单数量做超收拦截/检测，也未扣已确认退货。
5. **生产工单有 BOM 快照字段，但没有缺失检测**
   - 历史工单可能没有 `bom_snapshot`，成本依据不可追溯。
6. **财务核销有服务，但没有超额核销检测**
   - 核销入口本身有部分校验，缺少企业级巡检与异常台账。

## 三、尚未实现（本轮新增）

1. 统一单据关联表（来源/目标 + 行 + 关系类型 + 数量金额 + 创建人 + 状态 + 撤销留痕）。
2. 双向业务链追溯、执行汇总（已执行/剩余）与单据操作时间线。
3. 数据一致性检测中心：检测运行记录、异常去重、风险等级、处理状态机、监控指标与趋势。
4. 经营审计中心：模块/动作类型/单据/改前改后/原因/请求 ID、哈希链、只追加约束、CSV 导出、链校验。
5. 全业务追溯工作台与一致性监控工作台前端页面。

## 四、数据一致性风险（审计结论）

| 风险 | 影响 | 现有代码依据 |
|---|---|---|
| 余额与流水可能不一致（期初导入/手工调整绕过流水） | 库存金额与数量失真 | `StockBalance` 与 `StockLog` 分表，无对账 |
| 冻结未释放（NCR/预留取消未回滚） | 可用库存被长期占用、缺货误判 | `frozen_qty` 仅由业务显式修改 |
| 预留超过实际库存 | 超卖 | `StockReservation` 与库存无强约束 |
| 采购超量入库 | 应付虚增、库存虚增 | 入库确认未强制校验订单剩余量 |
| 生产工单缺 BOM 快照 | 历史成本不可解释 | 快照字段可空 |
| 收/付款核销超订单金额 | 应收应付失真 | 核销金额校验分散在业务入口 |
| 审计日志可被 DBA 直接修改/删除 | 追责失效 | 无 append-only 约束与哈希链 |

## 五、需要修改的代码与表（实际落地）

- 新增表：`document_links`、`consistency_checks`、`consistency_issues`。
- 扩展表：`audit_logs` 增加 11 列（模块、动作、单据、改前改后、原因、请求 ID、哈希链）。
- 迁移方式：`database.py::ensure_schema` 自动补列/建索引/建 SQLite 只追加触发器；不重写历史数据。
- 修改服务：`services/document_link.py`、`services/consistency.py`、`audit.py`、`services/outbound.py`。
- 修改路由：`routers/document_links.py`、`routers/consistency.py`、`routers/audit.py`、`routers/inbounds.py`。
- 新增权限：`consistency:view/manage`。

## 六、历史数据影响与迁移策略

1. 新增表与新增列均为增量，老库启动自动补齐，不删列、不改类型。
2. 历史单据没有 `document_links` 记录：追溯链只覆盖上线后的业务动作；如需历史回填，必须另行走只读脚本 + 人工审核，本轮不自动回填。
3. 历史审计日志没有 `hash`：链校验会报告断链，属预期；禁止回填历史日志（回填本身即篡改）。
4. 一致性检测对历史数据只读，不会自动修复。

## 七、测试方案（已执行）

1. 单据关联：4 个用例（自动建链、部分/多单累计、重复与撤销、搜索与权限）。
2. 一致性：4 个用例（全量检测、六类异常检出且不改数据、处理状态机、单据级检测）。
3. 审计：3 个用例（改前改后与脱敏、筛选与导出、哈希链与只追加触发器）。
4. 回归：出库/入库/批次 40 项、审批执行 14 项、Python 3.8 兼容 2 项。
