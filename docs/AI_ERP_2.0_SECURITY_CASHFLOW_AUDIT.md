# AI-ERP 2.0 数据权限与现金流专项审计报告

- 审计基准版本：`main` @ `e4e11801f26bc164e1d440bd6c09a982930b6490`（2026-12-11）
- 审计范围：数据权限（RBAC + 数据范围）、AI 分析接口、AI 工具链、现金流预测口径
- 审计方式：逐文件阅读 + 手工执行证据 + 新增自动化测试复现
- 结论摘要：**发现 9 项权限缺陷（P0×3 / P1×5 / P2×1）、7 项现金流口径缺口**。本报告出具后立即在同一分支修复，修复结果见 `docs/AI_ERP_2.0_PERMISSION_TEST_REPORT.md`。

---

## 一、现有权限模型（事实基线，不做推翻）

| 角色 | 数据范围 `data_scope` | 关键 AI 权限 |
|---|---|---|
| `admin` 管理员 | all | 全部 `*` |
| `sales` 销售员 | **own** | `ai:assist` / `ai:insight` / `ai:forecast` |
| `purchaser` 采购员 | **own** | `ai:assist` / `ai:insight` / `ai:replenish` / `ai:forecast` |
| `warehouse` 仓管员 | all | `ai:assist` / `ai:insight` |
| `finance` 财务 | all | `ai:assist` / `ai:insight` / `ai:forecast` |

- 角色定义：`backend/app/permissions.py`（`ROLE_DEFINITIONS`，L79-L257）。
- 数据范围过滤工具：`backend/app/scoping.py`（L14-L34），提供 `scope_owner` / `apply_owner_scope` / `ensure_owner` / `ensure_owner_or_public`。
- **仓库当前没有部门（Department）模型**，也没有"部门负责人"角色。`User` 仅含 `username/full_name/role/is_active/phone`（`models.py` L16）。因此本次专项按"全部数据 / 本人负责数据"实现，部门级范围在报告中如实标记为**未实现能力**，不做虚构。

### 1.1 数据归属字段现状

| 业务对象 | 归属字段 | 说明 |
|---|---|---|
| 客户 `Customer` | `owner`（空=公海） | 空值按公海处理 |
| 销售订单 `SalesOrder` | `created_by` | 下单人 |
| 采购订单 `PurchaseOrder` | `created_by` | 下单人 |
| 供应商 `Supplier` | **无归属字段** | 只能通过采购单归属反推可见性 |
| 库存/商品 `Product` | 无归属（企业级） | 仓管/采购/财务按权限可见 |
| 决策记录 `DecisionRecord` | `created_by` / `accepted_by` | — |

---

## 二、权限缺陷清单

### P0-1 `data_scope` 未知角色默认 `all`（失败放开）

- 位置：`backend/app/permissions.py` L291-L293
  ```python
  def data_scope(role: str) -> str:
      return ROLE_DEFINITIONS.get(role, {}).get("data_scope", "all")
  ```
- 风险：任何新增/拼写错误的角色（如 `role="sales_lead"`）在未定义前，`scope_owner()` 返回 `None`，所有 `apply_owner_scope` 静默降级为"全部数据"。
- 修复：默认改为 `own`（失败关闭），并在 `role_meta` 中保持一致的展示。

### P0-2 客户智能分析只过滤客户主表，交易统计全公司口径

- 位置：`backend/app/services/customer_intel.py`
  - `_order_stats` L43-L63：无 owner 过滤
  - `_payment_stats` L66-L90：无 owner 过滤
  - `_return_stats` L93-L99：无 owner 过滤
  - `_product_stats` L102-L135：无 owner 过滤
  - `_recent_amounts` L147-L182：无 owner 过滤
  - `opportunities` L338-L346：`best_sellers` 统计**全公司**销量，并把"全公司销量"直接写进建议文案（L383）
  - `segments` L230：应收 `ar_service.customer_receivables(db)` 全公司
- 影响：销售员（`customer:view` + `own`）可以拿到自己客户的**全公司**交易额、回款、退货、品类结构，且通过销售机会文案拿到其他客户的交叉销售依据。
- 修复：所有关联统计按"客户所属范围"（owner 过滤后的客户 ID 集合）过滤；应收同步过滤。

### P0-3 供应商智能分析无数据范围

- 位置：`backend/app/services/supplier_intel.py`
  - `score_suppliers` L118-L241：供应商全量、采购额/退货/报价/交付全量
  - `price_trends` L254-L308：任意商品的全部供应商历史采购价
  - `purchase_suggestions` L311-L338：全局补货 + 全量供应商评分
- 影响：采购员（`purchase:view` + `own`）可看到其他采购员负责的供应商全部采购价、退货率、履约表现与报价响应。
- 修复：`own` 范围下供应商集合 = 本人采购单涉及供应商，所有聚合按 `PurchaseOrder.created_by == 用户` 过滤；补货销量口径同步按 owner 过滤。

### P1-1 需求预测与库存预测汇总全公司销量

- 位置：`backend/app/services/demand_forecast.py`
  - `_daily_sales` L24-L40 无 owner
  - `forecast_all` L165-L182 全商品遍历
  - `record_snapshot` / `evaluate` L185-L253 不记录、不隔离数据范围
- 影响：销售员持有 `ai:forecast`，可拉取全商品销量与预测结果；预测快照跨用户共享，`/demand/evaluation` 暴露他人工商数据。
- 修复：`forecast_product/forecast_all/record_snapshot/evaluate` 增加 `owner`，按 `SalesOrder.created_by` 过滤；快照新增 `owner` 字段并在评估时隔离。

### P1-2 现金流预测使用全公司应收应付与银行余额

- 位置：`backend/app/services/cashflow.py`
  - `_due_items` L71-L110：`ar_service.customer_receivables(db)` / `ap_service.supplier_payables(db)` 全量
  - `forecast` L113-L199：`decision_center.cash_position(db)` 直接返回企业银行余额
  - `risks` L224-L329 / `suggestions` L332-L371：客户名、供应商名、金额全部全量
- 现状保护：仅 `backend/app/routers/decision.py` L95/L105/L113 的路由层 `require_perm("finance:view")`。
- 风险：路由层是唯一防线；一旦服务被其他路由/AI 复用，权限即失效；且未来出现"own 范围 + finance:view"的角色会直接拿到全企业资金。
- 修复：`forecast/risks/suggestions` 增加 `owner`，应收应付按归属过滤；`own` 范围下**不返回企业银行余额**（`opening_balance=0`，`balance_source="restricted"`），并把范围写进 `basis`。

### P1-3 经营异常检测存在跨用户明细

- 位置：`backend/app/services/decision_center.py` L903-L919
  - `stale_sales` 查询无 owner 过滤，且**未**受 `owner is None` 保护（对比 L887 的 `stale_purchase` 有保护）。
- 影响：销售员调用 `/api/decision/anomalies`（`ai:insight`）可看到他人停滞订单的**单号与金额**。
- 修复：`own` 范围按 `SalesOrder.created_by` 过滤。

### P1-4 决策记录跨用户可见、可改

- 位置：`backend/app/services/decisions.py`
  - `list_records` L93-L101 无范围
  - `effectiveness` L141-L163 全量统计
  - `update` L104-L138 无归属校验（越权可改他人记录）
- 修复：`own` 范围仅返回 `created_by == 本人`；`update` 校验归属；`effectiveness` 按范围统计。

### P1-5 AI 工具链：数据范围依赖各 handler 自觉

- 现状（良好）：`backend/app/ai/tools/registry.py` L56-L97 统一做"工具存在 → 角色权限 → 参数校验 → 执行 → 审计"，越权写 `result=denied` 审计；`ToolContext.owner` 由 `scoping.scope_owner` 推导，模型无法传入。
- 残留问题：
  - `queries.py` 的 `get_customer_profile`（L412-L473）只对客户主表做 owner 过滤，随后按 `customer_id` 统计订单/应收/近期订单——语义与 P0-2 一致，需与客户范围修复保持同一口径。
  - `planning.py` 与 `masterdata.py::purchase_suggestions` 复用的 `get_replenishment`（`services/replenishment.py` L21-L88）按全公司销量计算日均，`own` 范围下构成销量泄露。
- 修复：`get_replenishment` 增加 `owner`；工具层透传 `ctx.owner`。

### P2-1 缺少部门维度与字段级脱敏矩阵

- 无 `Department` 模型，无法实现"部门负责人看部门数据"。
- 字段级已有 `can_view_cost`（`permissions.py` L275-L280）与 AI 工具成本价裁剪（`masterdata.py` L48-L70），但财务报表接口未统一走该函数。
- 处理：如实记录为后续版本能力，不在本次虚构实现；字段级敏感字段（成本、毛利、银行余额）已在本次修复中显式收敛。

---

## 三、现金流预测口径缺口

| # | 缺口 | 证据 | 影响 |
|---|---|---|---|
| 1 | 全部收付款按"历史平均周期"平摊到期 | `cashflow.py` L71-L110 | 不同客户/供应商的回款差异被抹平，30/90 天预测失真 |
| 2 | 只有"周期内/周期外"二元标记，没有确定性/概率性/趋势三分 | `cashflow.py` L88、L103、L197 | 前端无法区分"已确认资金"与"趋势推测" |
| 3 | 无客户级回款模型（中位天数、逾期次数、稳定性、置信度） | 只有全局 `avg_collection_days` L34-L48 | 风险客户与优质客户同日到账 |
| 4 | 无供应商级付款模型（账期、逾期、条件） | 只有全局 `avg_payment_days` L51-L68 | 应付集中到期无法提前识别 |
| 5 | 无保守/基准/乐观情景 | `forecast` 单一结果 | 管理层无法做区间决策 |
| 6 | 无现金流预测快照与准确率回填 | `PredictionSnapshot` 仅用于 demand（`demand_forecast.py` L185-L253） | 无法评估预测误差，无法复盘 |
| 7 | 数据源缺失：无发票到期日、付款计划、银行账户余额模型 | `models.py` 中 `Invoice` 无 `due_date`；`BankStatement` 无账户余额 | 只能用 AR/AP 账龄 + 总账 1001/1002 推算，必须在报告中标注为估算 |

> 已确认存在、可直接使用的数据源：`SalesOrder`/`PurchaseOrder`（金额、状态、日期、created_by）、`Payment`/`SupplierPayment`（posted 收付款与核销明细）、`SalesReturn`/`PurchaseReturn`、`OpeningBalance`（期初往来）、`Voucher/VoucherLine`（1001/1002 现金银行）、`BankStatement`（收付流水）。

---

## 四、修复方案（与后续 PR 对应）

**PR A｜数据权限（本分支）**
1. `permissions.data_scope` 默认 `own`，失败关闭。
2. `customer_intel`：所有统计按客户范围过滤；应收过滤；销售机会不再暴露全公司销量。
3. `supplier_intel`：`own` 范围按本人采购单收敛供应商与全部聚合；补货口径增加 owner。
4. `demand_forecast`：全链路 owner；快照记录 owner 并按范围评估。
5. `cashflow`：`forecast/risks/suggestions` 增加 owner；`own` 范围隐藏企业银行余额。
6. `decision_center.detect_anomalies`：停滞销售订单按 owner 过滤。
7. `decisions`：列表/统计/更新按归属隔离。
8. 新增权限矩阵测试：多用户、多角色、跨部门数据、API + 底层查询 + AI 工具 + 异常信息不泄露。

**PR B｜现金流预测升级**
9. A/B/C 三级资金分层；客户级回款概率模型；供应商级付款模型；7/30/90 滚动；三情景；风险预警带单据依据；预测快照与到期误差回填。

**PR C｜E2E / 并发 / 性能**
10. Playwright 真实后端 E2E、并发与大数据量性能基线。

**PR D｜OCR / Windows**
11. OCR 真实场景用例；Windows 构建、覆盖升级、备份恢复验收（环境不可用则明确标记阻塞）。
