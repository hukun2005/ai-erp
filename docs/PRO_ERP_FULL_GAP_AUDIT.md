# PRO ERP 全量差距审计（PR-00）

- 审计对象：`hukun2005/ai-erp`，main = `a3d4cc0`（已合并 #58 / #59 / #60）
- 审计方式：**只读代码取证**，不采信 README、旧报告或任务书描述。使用四类证据：
  1. 静态代码：`backend/app/models.py`、`routers/`、`services/`、`deps.py`、`permissions.py`、`nav.py`、`frontend/src/router/routes.js`、`views/`、`stores/`、`api/`
  2. 运行时反射：导入 FastAPI `app`，遍历 743 条 `/api` 路由的真实依赖树，统计权限依赖
  3. 测试清点：`pytest --collect-only` 收集后端用例，核对 E2E spec 与 CI job
  4. 旧报告交叉验证：只用于核对**已知限制**，不用于判定功能存在
- 判定口径（四态）：**已完整实现**（前后端 + 服务 + 测试可验证）／**部分实现**（有主链路，缺字段、联动或闭环）／**只有页面**（有 UI，缺接口或业务）／**未实现**

---

## 1. 事实基线

| 指标 | 实测值 | 取证方式 |
|---|---|---|
| 声明式 API 路由 | 742 条（71 个 router 文件） | `@router.(get\|post\|put\|patch\|delete)` 计数 |
| 运行时 `/api` 路由 | 743 条 | `app.routes` 反射 |
| 声明 `require_perm` 的路由 | 660 条 | 运行时依赖树闭包解析 |
| 未解析到权限依赖的路由 | 43 条（明细见 §6） | 同上 |
| ORM 模型 / 表 | 177 张 | `models.py` 类定义 |
| 后端测试 | 511 条（64 个 test 文件） | `pytest --collect-only` |
| E2E spec | 5 个 | `frontend/e2e/` |
| 前端页面 | 80 个 `.vue`（含子目录） | `views/` |
| 前端路由 | 64 条，58 条带 `perm`/`permAny`，12 个一级分组 | `routes.js` |
| CI job | backend、backend-win7、frontend、frontend-win7、desktop-config、e2e | `.github/workflows/ci.yml` |
| `continue-on-error` | 未使用 | 同上 |
| 文档 | 114 份（含 1.4.1 专项） | `docs/` |
| 金额语义 Float 字段 | 114 个 | `models.py` `Mapped[float]` + 金额词根 |

结论：这是一个**已经具备 ERP 主干**的系统，不是演示壳。差距集中在「业务闭环的最后一公里」：出入库与财务/订单的过账联动、单据生命周期一致性、打印单据覆盖、数据范围与字段权限的覆盖面、金额精度。

---

## 2. 域级四态结论（摘要）

完整矩阵见 `docs/PRO_ERP_MODULE_STATUS_MATRIX.md`。

| 域 | 状态 | 核心证据 | 主要缺口 |
|---|---|---|---|
| 主数据（商品/客户/供应商/仓库/库位/单位） | 已完整实现 | `products.py`、`partners.py`、`warehouses.py`、`units.py`；`UnitGroup/UnitConversion` 支持多计量单位；`MasterDataCenter.vue` | 币种、税率、结算方式、付款条件、运输方式未建独立主数据 |
| 统一选择器 | 部分实现 | 各单据页各自实现选择器；`MasterDataCenter` 提供商品 360 | 无跨模块统一选择器组件与统一展示契约（库存/最近价/信用） |
| 采购申请 | 已完整实现 | `requisitions.py` 7 路由（含 `convert` 转订单、`status`） | 审批分级依赖 `approval_flow`，无独立「撤回」端点 |
| 采购订单 | 已完整实现 | `purchase.py`；创建/编辑/删除草稿/审核/打印 docx/到货汇总 | 无「复制订单」端点；关闭/取消通过 `status` 语义合并 |
| 采购入库 | 部分实现 | `inbounds.py` 8 路由；`confirm` 走 `apply_stock_change`（L397-416）并建 PO→入库 追溯链 | 不写应付业务记录；不更新 PO 行已入数量（靠 `purchasing.receipt_summary` 派生）；无「未过账不计库存」之外的过账状态机 |
| 采购退货 | 已完整实现 | `returns.py` 采购段 6 路由（可退明细按原单计算） | 与应付的冲减依赖 `payables._returned_amount` 派生 |
| 采购报表 | 部分实现 | `reports.py::purchase_report`（供应商/商品维度） | 缺价格趋势、及时交付率、未交付明细、采购员绩效 |
| 销售订单 | 已完整实现 | `sales.py`；信用校验、预留、审批、打印 | 无「复制订单」端点；交期检查粒度不足 |
| 销售出库 | 已完整实现 | `outbounds.py`；`outbound.ship` 扣库存 + OQC 拦截 + 审批规则（L196-245） | 应收仍按销售订单金额计算，非按实际出库金额 |
| 销售退货 | 已完整实现 | `returns.py` 销售段；退货入库走库存服务 | 应收冲减按退货单，未按原出库行 |
| 销售报表 | 部分实现 | `reports.py::sales_report` | 缺交付及时率、退货率、人员业绩、利润分析 |
| 库存口径 | 已完整实现 | `stock.py`（余额/流水/批次/库位/成本）、`inventory_center.py`、`reservation.py`、`bom_stock.stock_snapshot`；`inventory.py` 返回实际/预留/冻结/可用/在途/待入 | 无「待检」独立字段（以冻结近似）；`frozen_qty` 为整数字段 |
| 入库/出库/调拨/盘点/调整 | 已完整实现 | `inbounds`、`outbounds`、`transfers`（发出→在途→到达）、`stocktakes`（冻结账面→差异→调整单）、`adjustments` | 调拨审批未接 `approval_flow`；盘点无按分类/库位的任务生成器 |
| 批次 / 有效期 / FEFO | 部分实现 | `StockBalance` 批次行、`stock.batch_available`、FEFO 自动选批、`quality.batch_trace` | 不支持指定批次出库（安全设计，见已知限制 2）；批次冻结/解冻仅有 NCR 路径 |
| BOM | 已完整实现 | `bom.py` 16 路由；多级展开、版本、审核、影响分析、`production_bom_versions` | 替代料计算规则需在 PR-05 复核覆盖度 |
| BOM 库存联动 | 已完整实现 | `services/bom_stock.py`：`bom_stock_payload`/`bom_stock_tree_payload`/`bom_requirement_payload`；批量查询 + 仓库分布 + 批次下钻 | 多级展开按需接口，无跨请求缓存（已知限制 4） |
| MRP | 已完整实现 | `production_center/mrp.py`（L60-268）：实际/预留/冻结/可用/在途 + 递归展开 + 损耗率 | 简单 `/issue` 未复用全部口径（已知限制 1） |
| 生产计划/工单/领料/退料/超领/完工 | 已完整实现 | `production_center.py` 151 路由；`materials.py`；`production.py::change_status` 完工入库 + 成本回写 + 自动 FQC | 简单工单 `/issue` 无幂等键 |
| 生产成本 | 部分实现 | `production_center/costing.py`、`ProductionCostSettlement`、完工回写 `cost_price` | 金额为 Float，未走 Decimal |
| 质量 IQC/IPQC/FQC/OQC | 已完整实现 | `services/quality.py`：`auto_iqc_for_inbound`/`auto_ipqc_for_process`/`auto_fqc_for_production`/`auto_oqc_for_outbound`；`outbound._oqc_block_reason` 出库拦截 | OQC 放行为显式授权动作，审计字段齐全 |
| NCR / CAPA | 已完整实现 | `quality.create_ncr` 冻结、`dispose_ncr` 解冻、`close_capa` 强制效果验证 | — |
| 应收 / 应付 | 部分实现 | `receivables.py`/`payables.py` 各 12 路由；账龄、核销（`PaymentAllocation`/`SupplierPaymentAllocation`）、对账单快照 | 口径挂**销售/采购订单**而非出库/入库金额；无独立应收/应付单 |
| 收付款 / 发票 / 银行 / 期间 / 总账 | 已完整实现 | `receivables`/`payables` 付款审批、`invoices`（三单匹配）、`bank`（流水匹配）、`period`（结账检查）、`ledger`（凭证+三大报表） | 金额 Float；税额计算分散在 `finance_calc` 与各单据 |
| 单据生命周期 | 部分实现 | `document_links`（双向追溯、冲销 `reverse`、`reconcile`）；审批快照 `approval_snapshot` | 动作不统一：采购无「复制」，出库/入库状态语义各异；无统一「过账/作废/冲销」抽象层 |
| 打印中心 | 部分实现 | `print_center.py`（模板 CRUD/版本/默认/字段权限过滤/PDF 留痕）、`print_jobs.py`（PDF/批量/套打/留痕） | `print_data.DOC_TYPES` 仅 4 类：销售订单、采购订单、入库、出库；任务书要求 18 类 |
| 权限与动态导航 | 已完整实现 | `access_control.py`（角色模板/多角色/用户级 allow-deny/有效期/权限版本）、`access.py` 9 路由、`nav.py`、`auth/menus`、前端 `MainLayout` 按后端菜单渲染 | 数据范围仅 8 个 router 接入；字段权限仅 5 个模块接入；`require_any_perm` 等复合依赖未纳入统一清单 |
| 审批 | 已完整实现 | `approval_flow`（多级/金额分级）、`approvals`（快照/改单影响/重开）、`approval_rules`、SLA | 调拨未接入 |
| 数据一致性 | 已完整实现 | `consistency.py` + `services/consistency.py` + 异步任务（`ConsistencyCheck/Issue`） | 检查项覆盖需在 PR-12 对齐任务书 14.4 的 8 项 |
| AI | 已完整实现 | `ai.py`（问答/洞察/补货/预测/工具执行）、`ai_models.py`（自填 Key/健康检查/主备/预算）、`ai_audit`（L1/L2/L3 分级 + 人工审批）、`autonomous.py`（20 路由） | AI 查询的数据范围依赖工具层，需按角色矩阵补测试 |
| UI/UX | 已完整实现 | 12 个一级分组、64 路由、`ProTable`、`DynamicTableView`、`ProBom` 主从表、移动端布局 | 页内标签部分模块仍为并列菜单；无统一单据详情抽屉契约 |
| 扩展（HR/资产/预算/项目/多币种/开放 API） | 未实现 | 无对应模型与路由 | PR-13 范围，P2 |

---

## 3. 1.4.1 成果逐项核实

| 项 | 结论 | 证据 |
|---|---|---|
| BOM 实时库存查询 | 成立 | `routers/bom.py::/stock`、`bom_stock.bom_stock_payload` |
| BOM 多级库存展开 | 成立 | `/stock-tree`、`bom_stock_tree_payload`（逐层需求/可用/缺口） |
| MRP 物料需求 | 成立 | `production_center/mrp.py::build_requirements`（含损耗率） |
| 生产领料预览 | 成立 | `production.py::/issue-preview` |
| 动态导航菜单 | 成立 | `auth/menus` + `access_control.menu_for_user` + `nav.py` |
| 自定义角色 | 成立 | `role_templates` CRUD（`access.py` L105-221） |
| 多角色授权 | 成立 | `user_role_bindings` + `role_keys_for_user` |
| 用户级授权/回收 + 有效期 | 成立 | `user_permission_grants`（allow/deny/expires_at） |
| 数据范围 | 部分成立 | `data_scope_rules` 完整，但仅 8 个 router 调用 `apply_owner_scope`/`ensure_owner` |
| 字段权限 | 部分成立 | `field_guard` 仅接入 `products`、`inventory`、`exchange`、AI 工具 2 处 |
| 审批快照 | 成立 | `approval_snapshots`、`approvals.py` |
| QMS 自动检验 | 成立 | 四个 `auto_*` 触发点 |
| 一致性异步任务 | 成立 | `test_consistency_async.py` |
| OQC 出库控制 | 成立 | `outbound._oqc_block_reason` + `SystemSetting.oqc_enforce_mode` |
| E2E CI 门禁 | 成立 | `e2e` job，无 `continue-on-error` |
| AI 自动工作中心 | 成立 | `autonomous.py` + `AutonomousTask*` 表族 |
| 财务金额精度 | **不成立** | 114 个金额语义字段仍为 `Float`；仅 `finance_calc` 内部做 `round` |
| 库存并发安全 | 成立 | `stock.apply_stock_change` 原子更新 + `test_concurrency.py` |
| 异步任务可靠性 | 成立 | 租约/重试/接管（`test_autonomous_reliability.py`） |

---

## 4. 已知限制（原样保留，不得在后续报告中抹去）

来自 `docs/AI_ERP_141_BOM_INVENTORY_INTEGRATION.md` §9：

1. 简单生产订单 `/issue` 按整单剩余数量校验，**无幂等键**；需要幂等/超领审批须走生产协同中心领料。
2. 批次扣减由库存服务按 **FEFO 自动选批**，页面展示批次但不支持指定批次出库。
3. 指定仓库时预留为**商品级保守扣减**，可能出现「其他仓预留导致本仓可售偏少」。
4. 多级展开为按需接口，**无跨请求缓存**，超大 BOM 建议按层懒加载。

来自 `docs/AI_ERP_141_DYNAMIC_NAVIGATION_REPORT.md` §8：

5. 角色权限使用进程内覆盖缓存，多实例部署时其他实例在下次登录/菜单请求后同步。
6. 主角色与附加角色权限取并集，**无角色优先级/互斥**。
7. 数据范围角色默认值仅 all/own，细粒度规则由 `data_scope_rules` 组合。
8. 前端权限轮询 60 秒，撤权后最迟 60 秒或下一次 403 生效。

本轮新增核实到的限制：

9. 应收/应付口径挂销售/采购**订单金额**，未按出库/入库**实际金额**，部分出库场景会高估应收应付。
10. 采购入库确认**不写应付业务记录**，应付靠订单派生；入库行 `received_qty` 不落库，靠 `purchasing.receipt_summary` 汇总。
11. 打印中心仅 4 类单据（销售订单/采购订单/入库/出库），任务书 18 类中其余 14 类缺失。
12. 金额字段 Float 导致精度风险：合计、税额、成本、核销金额均可能产生分位偏差。

---

## 5. 缺口清单（按优先级）

### P0（阻塞「专业 ERP 日常可用」判定）

| 编号 | 缺口 | 影响 | 建议归属 |
|---|---|---|---|
| G-01 | 采购入库 → 应付业务记录缺失（订单派生口径） | 应付与入库脱节，部分入库金额无法入账 | PR-02 |
| G-02 | 应收按订单全额，未按出库实际金额 | 部分出库高估应收，核销对不平 | PR-03 |
| G-03 | 打印单据覆盖 4/18 | 领料单、完工入库单、盘点单、检验报告等无法正式打印 | PR-08 |
| G-04 | 数据范围仅 8 个 router 生效 | 跨部门越权风险 | PR-09 |
| G-05 | 字段权限仅 5 个模块生效 | 成本/价格等敏感字段可被越权读取 | PR-09 |
| G-06 | 金额 Float（114 字段） | 财务精度不达标 | PR-07 / PR-12 |
| G-07 | 简单工单 `/issue` 无幂等键 | 重复提交重复扣减 | PR-05 / PR-12 |
| G-08 | 单据动作不统一（无复制/撤回/冲销抽象） | 用户体验与审计不一致 | PR-08 |

### P1

| 编号 | 缺口 | 建议归属 |
|---|---|---|
| G-09 | 采购/销售报表缺价格趋势、及时率、绩效 | PR-02 / PR-03 |
| G-10 | 统一选择器缺契约（库存/最近价/信用/应付） | PR-01 |
| G-11 | 币种/税率/结算方式/付款条件/运输方式主数据 | PR-01 |
| G-12 | 盘点按分类/库位生成任务；调拨接入审批 | PR-04 |
| G-13 | 替代料规则覆盖度待验证 | PR-05 |
| G-14 | 一致性检查项未对齐任务书 8 项 | PR-12 |
| G-15 | 页内标签与统一详情抽屉未全量落地 | PR-10 |

### P2

| 编号 | 缺口 | 建议归属 |
|---|---|---|
| G-16 | HR、固定资产、预算、项目 | PR-13 |
| G-17 | 多币种/多组织、汇率与汇兑损益 | PR-13（依赖 G-06） |
| G-18 | PDA/波次/序列号、供应商门户、开放 API | PR-13 |

---

## 6. 未声明权限依赖的 43 条路由（需逐条复核，不允许当成"已安全"）

运行时反射结果，按性质分类：

| 类别 | 端点 | 判定 |
|---|---|---|
| 认证入口 | `/api/auth/login`、`/register`、`/register/send-code`、`/api/health` | 设计如此 |
| 登录态即可 | `/api/auth/me`、`/api/auth/menus` | 设计如此 |
| 公开分享（token） | `/api/public/s/{token}` ×4 | 设计如此，需限流与审计 |
| 函数内 `has_permission` | `/api/purchase-orders/{id}/status`、`/api/purchase-requisitions/{id}/status`（L367-382 分支校验） | 有效但**不在声明层**，易漏审 |
| 单据级权限（`DOC_PERMISSIONS`） | `/api/print/*` ×4 | 有效，映射表仅 4 类 |
| 工具层鉴权 | `/api/ai/tools/run`、`/api/ai/tools` | 有效（`ai.tools.execute` 内校验 + 越权审计） |
| 登录态 + 自带范围 | `/api/inbox` ×4、`/api/search`、`/api/approvals/pending`、`/api/approvals/*/logs`、`/api/approvals/*/snapshots`、`/api/data-scope/effective`、`/api/ai/status`、`/api/ai/actions/levels`、`/api/ai/actions/{id}/decide`、`/api/pipeline/sales-board`、`/api/warehouses`、`/api/warehouses/options` | 需在 PR-09 补声明式权限或白名单说明 |
| **待复核** | `/api/data-exchange/*` ×4、`/api/doc-links` POST/sync/reverse、`/api/vision/recognize`、`/api/vision/status`、`/api/uploads/image` | `uploads`/`vision` 实为 `require_any_perm`/`has_permission`；反射未能解析复合闭包，需补统一清单与测试 |

结论：**不存在"完全裸奔"的业务写接口**，但存在「权限声明方式不统一、无法用统一脚本审计」的问题。这是 PR-09 的加固目标。

---

## 7. 重复建设检查（详见 REUSE_AND_DUPLICATION_MAP）

| 检查项 | 结论 |
|---|---|
| 库存扣减 | **仅一套**：`services/stock.apply_stock_change` / `deduct_stock`。入库、出库、领料、退料、盘点、调整、调拨全部复用 |
| 可用量口径 | **两套并行但同源**：`reservation.reserved_map` 与 `bom_stock.stock_snapshot`；后者内部聚合前者字段，未出现第三套 |
| 物料需求 | **一套**：`production_center.mrp`；`bom_stock.bom_requirement_payload` 为 BOM 页测算视图，口径需在 PR-05 对齐 |
| 试算/校验 | `bom_stock` 与 `mrp` 都算需求，存在**口径漂移风险**（损耗率、单位换算入口不同） |
| 权限 | **一套**（`access_control` + `permissions.has_permission`），无第二套 RBAC |
| 打印 | **两套并行**：`print_jobs`（PDF 引擎）+ `templates`/`document_center`（Word/docx）。功能重叠，需在 PR-08 统一入口 |
| 金额计算 | 分散：`finance_calc`、`docx_render.money`、各 router 的 `round()`；**无统一金额服务** |
| AI | **一套**模型接入（`ai_models`）+ 一套工具注册（`ai/tools`），autonomous 复用，未重复 |

---

## 8. 审计结论

1. 系统主干完整，1.4.1 成果真实存在且可验证；任务书中「不允许重复开发」的约束对绝大多数模块成立。
2. 真正需要开发的不是"新模块"，而是**闭环补齐**：入库/出库与财务过账、打印覆盖、权限覆盖面、金额精度、单据动作统一。
3. 任务书「视频参考」部分无法核对原始视频（未提供媒体文件），只能按任务书文字描述建模，见 `PRO_ERP_VIDEO_REFERENCE_ANALYSIS.md`。
4. 后续 PR 一律以本文件的 G-01…G-18 为工作项编号，禁止无编号扩张。
