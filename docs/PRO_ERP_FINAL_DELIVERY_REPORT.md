# PRO ERP 阶段交付报告（截至 PR-04 之前）

- 基线 main：`a3d4cc0`（已合并 #58 / #59 / #60）
- 本报告只陈述**真实执行结果**：CI 状态取 GitHub Actions 实际结果，测试数字取本地实跑输出。
- 未完成的项一律列出，不以「已规划」充当「已完成」。

---

## 1. 已提交 PR 与 CI 状态

| PR | 分支 | 范围 | CI 状态（如实记录） |
|---|---|---|---|
| [#61](https://github.com/hukun2005/ai-erp/pull/61) | `docs/pro-erp-audit-00` | PR-00 全仓审计 + 五份审计文档 | **全部通过**（后端 / Python3.8 / 前端 / 前端 Win7 / 桌面 / E2E） |
| [#62](https://github.com/hukun2005/ai-erp/pull/62) | `feat/pro-erp-print-docs` | PR-08 打印中心补到 18 类单据 + `test_print_extended_docs.py`（19 passed） | 通过 5/6；「后端测试（Python 3.8）」排队中 |
| [#63](https://github.com/hukun2005/ai-erp/pull/63) | `feat/pro-erp-purchase-closure` | PR-02 采购闭环：应付按入库金额、超收策略、入库行税率/生产日期 | 通过 5/6；「后端测试（Python 3.8）」排队中 |
| [#64](https://github.com/hukun2005/ai-erp/pull/64) | `feat/pro-erp-sales-closure` | PR-03 应收按已出库金额 | 通过 5/6；「后端测试（Python 3.8）」排队中 |

说明：「后端测试（Python 3.8 / Win7 兼容关键路径）」在 #61 上曾长时间排队后通过，说明是**runner 排队延迟**，
不是用例失败；三个后续 PR 的该 job 仍在队列中。未做任何绕过或 `continue-on-error`。

所有 PR 均：独立分支、未直接推 main、未 force push、未自动合并、未改安装包、未建 Release、未提前升版本。

---

## 2. 本轮实际修复的缺口

### G-01 采购入库不形成应付口径（PR #63）

- 应付基数改为「该订单已确认入库金额合计」，唯一入口 `payables.payable_basis()`。
- 草稿/取消入库不计应付；取消已确认入库后应付回退；应付日期改为首次入库日期。
- 旧库兼容：状态为 `received` 但无任何已确认入库单的历史订单，仍按订单金额入账。
- 超收策略 `over_receipt_policy`（warn 默认 / block 拦截）在扣库存前校验。
- 入库行新增 `tax_rate`、`production_date`，老库幂等补列，前端可录入。

### G-02 应收按订单金额而非出库金额（PR #64）

- 新增 `receivables.receivable_basis()`：已出库订单按已出库金额，未出库订单保持订单金额。
- 账龄、总额、核销候选、对账单四处统一改用该入口；核销金额被已出库应收上限约束。
- 保留「确认订单即形成应收」以不破坏信用占用、现金流预测、结账、逾期提醒。

### G-03 打印单据覆盖 4/18（PR #62）

- 新增 `print_docs_extra.py` 覆盖 15 类单据（采购申请/退货、销售退货、生产计划/工单/领料/退料/完工入库、
  调拨、盘点、检验报告、NCR、对账单、收款单、付款单），加上原有 4 类共 19 类 key。
- `print_jobs.DOC_PERMISSIONS` 全覆盖，未注册类型返回 400。

### 审计文档（PR #61）

`PRO_ERP_FULL_GAP_AUDIT.md`、`PRO_ERP_MODULE_STATUS_MATRIX.md`（87 项四态）、`PRO_ERP_VIDEO_REFERENCE_ANALYSIS.md`、
`PRO_ERP_REUSE_AND_DUPLICATION_MAP.md`、`PRO_ERP_UPGRADE_ROADMAP.md`。

### 业务链路文档

- `PRO_ERP_BUSINESS_FLOW_MAP.md`（#63）
- `PRO_ERP_SALES_AR_REPORT.md`（#64）
- `PRO_ERP_PRINT_CENTER_REPORT.md`（#62）

---

## 3. 尚未开始的路线图项（不得视为完成）

| 项 | 内容 | 状态 |
|---|---|---|
| PR-01 | 币种/税率/结算方式/付款条件/运输方式主数据；统一选择器契约（G-10、G-11） | 未开始 |
| PR-04 | 盘点按分类/库位生成任务、调拨接入审批、批次冻结/解冻入口（G-12） | 未开始 |
| PR-05 | 简单工单 `/issue` 幂等键、`mrp` 与 `bom_requirement` 口径对拍、替代料覆盖验证（G-07、G-13） | 未开始 |
| PR-06 | 检验报告打印联动、质量与库存状态联动补齐 | 部分（打印已在 #62） |
| PR-07 | 金额 Decimal（114 个 Float 字段，G-06） | 未开始 |
| PR-08 其余 | 统一单据动作常量/按钮组（G-08），打印动作抽象 | 部分（打印已完成） |
| PR-09 | 43 条未声明端点定论、数据范围扩到全部业务模块、字段权限扩到价格/成本（G-04、G-05） | 未开始 |
| PR-10 | 页内标签、统一详情抽屉、移动端高频场景（G-15） | 未开始 |
| PR-11 | AI 查询按数据范围过滤、AI 建议接入业务 | 未开始 |
| PR-12 | 一致性检查对齐 8 项、过账事务/幂等全链路对拍（G-14） | 未开始 |
| PR-13 | HR/资产/预算/项目/多币种/开放 API（G-16…G-18） | 未开始 |

对应 14 份交付文档中，`PRO_ERP_DATA_MODEL_MAP.md`、`PRO_ERP_PERMISSION_MATRIX.md`、
`PRO_ERP_BOM_PRODUCTION_ACCEPTANCE.md`、`PRO_ERP_FINANCE_RELIABILITY_REPORT.md`、
`PRO_ERP_INVENTORY_RELIABILITY_REPORT.md`、`PRO_ERP_AI_AUTOMATION_REPORT.md`、
`PRO_ERP_E2E_ACCEPTANCE_REPORT.md` **尚未产出**（依赖对应 PR 落地）。

---

## 4. 已知限制（继续保留，不做美化）

1. 应收确认点仍是「订单确认 + 出库修正」，未实现应收单据化。
2. 应付基数按入库时单价，后续改订单价不回算历史入库。
3. 金额仍为 `Float`，税额仅存税率不落税额。
4. 简单生产订单 `/issue` 无幂等键；批次出库仍由 FEFO 自动选批。
5. 数据范围仅 8 个 router 生效；字段权限仅 5 个模块生效。
6. 多级 BOM 展开无跨请求缓存；权限缓存多实例有分钟级延迟。
7. 采购/销售报表仍缺价格趋势、及时交付率、人员绩效。
8. 旧入口 `purchase-orders/{id}/status {"action":"receive"}` 仍可无入库单直接入库并计应付。

---

## 5. 发布阻塞项

1. 三个 PR 的「后端测试（Python 3.8）」仍在排队，未全绿前不应合并。
2. G-06 金额精度（Decimal）未落地，财务口径不建议对外承诺「分位无损」。
3. G-04/G-05 数据范围与字段权限覆盖面不足，多部门/多仓场景不建议直接上线。
4. 本阶段未做整体 E2E 验收（`PRO_ERP_E2E_ACCEPTANCE_REPORT.md` 未产出）。
