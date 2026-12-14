# AI-ERP 4.1 现有系统审计（执行前基线）

- 审计时间：2026-12-14
- 基线：`origin/main` = `aec92da`（PR #36–#45 已合并，桌面端 1.3.2 / 后端 0.6.1）
- 审计方式：代码阅读 + 全量测试抽样执行 + 运行时接口验证
- 说明：本次审计只描述事实，不代表重新开发；凡已完整实现的功能一律标注「无需重复开发」。

## 1. 已完整实现（本次不重复开发）

| 领域 | 能力 | 代码位置 | 结论 |
|---|---|---|---|
| 销售 | 订单草稿/审批/确认/完成/取消、拆分出库、退货 | `routers/sales.py`、`services/sales_orders.py`、`services/returns.py` | 完整 |
| 采购 | 采购申请→订单→分次入库→退货、三单匹配 | `routers/purchase.py`、`services/purchasing.py`、`services/invoice_matching.py` | 完整 |
| 库存 | 批次/效期/FEFO、预留、冻结、调拨、盘点、流水、库存分布 | `services/stock.py`、`reservation.py`、`transfer.py`、`stocktake_adjustment.py` | 完整 |
| 生产 | BOM 快照、领料、工序报工、完工入库、成本回写、费用 | `routers/production.py`、`services/bom*` | 完整 |
| 财务 | 应收/应付账龄、收付款核销、发票、总账、银行对账、期间 | `services/receivables.py`、`payables.py`、`gl.py`、`bank.py`、`period.py` | 完整 |
| 审批 | 金额区间多级、或签/会签、委托代理、条件分支、SLA | `services/approval_flow.py`、`approvals.py`、`approval_sla.py` | 完整（缺版本快照，见 PR-C） |
| 权限 | RBAC（角色×权限 key）、`data_scope=all/own`、字段基线+配置 | `permissions.py`、`scoping.py`、`services/field_guard.py` | 基线完整（缺部门/仓库/客户范围，见 PR-B） |
| 质量 | IQC/IPQC/FQC/OQC 建模、NCR、CAPA、供应商质量、批次追溯、来料自动 IQC | `services/quality.py`、`routers/quality.py` | 基础完整（缺自动触发与标准库，见 PR-D） |
| 一致性 | 五模块检测器、fingerprint 去重、异常处理留痕 | `services/consistency.py`、`routers/consistency.py` | 基础完整（同步全表扫描，见 PR-E） |
| 单据关联 | `document_link` 基础表与服务、按单号查询 | `services/document_link.py`、`routers/document_links.py` | 基础存在（缺自动/反向/幂等，见 PR-A） |
| AI | 工具层鉴权与数据范围、经营洞察、补货、预测、操作分级审计 | `services/ai_service.py`、`ai/tools/*`、`routers/ai.py` | 完整 |
| UI | Element Plus + Vue3、ProTable/动态视图/打印模板/OCR/工作台 | `frontend/src` | 基础完整（专业页面与移动端待补，见 PR-F） |

## 2. 已实现但不完整

1. **单据关联**：`document_link` 只有手工/查询能力，报价转订单、申请转采购、发票挂订单、收付款核销、退货反向关联均未自动建立，数量/金额不随部分执行累计，重复事件可能重复写关联。
2. **数据范围**：只支持「全企业 / 本人」，无法按部门、仓库、客户、供应商限定；库存分布与流水没有仓库范围过滤。
3. **字段权限**：`field_guard` 只在商品接口执行；库存成本、期末 Excel 导出、AI 商品/库存工具未统一执行，存在「页面看不到、导出/问 AI 能拿到」的通道。
4. **审批**：无流程版本快照，提交后管理员改规则会影响在途审批的可解释性；已审批单据关键字段变化缺少重算/重审闭环。
5. **QMS**：只有来料自动 IQC；IPQC/FQC/OQC 需人工建单；无检验标准库/AQL/版本；无质量指标聚合接口。
6. **一致性**：检测同步执行、全表扫描，无进度/超时/重试/去重，大库会阻塞请求。
7. **UI**：六类专业页面已有骨架，但部分指标为后端聚合值，页面缺「口径与来源」说明；移动端为缩放表格而非触控视图；打印中心模板管理分散。

## 3. 只有前端没有后端

- 无。本次抽查全部页面均有对应 API；个别页面（如生产可视化）在无数据时前端展示「数据不足」，属于正确行为。

## 4. 只有后端没有前端

| 能力 | 后端 | 前端 |
|---|---|---|
| 数据范围配置（PR-B 新增） | `routers/data_scope.py` | 未接入 |
| 审批版本快照/重审（PR-C 新增） | `routers/approvals.py` | 未接入 |
| 检验标准库与质量指标（PR-D 新增） | `routers/quality.py` | 未接入 |
| 一致性异步任务（PR-E 新增） | `routers/consistency.py` | 未接入 |

## 5. 未接入统一业务流程的功能

- 质量让步接收、NCR 关闭、库存报废/调整未接入统一审批引擎（审批规则已支持任意 `doc_type`，但缺业务单据类型与界面）。
- 退货的财务冲销与质量复检是两条独立动作，缺少「退货→质检→财务」的统一单据链（关联能力由 PR-A 补齐一部分）。

## 6. 存在安全缺口的接口（审计发现，已在 PR-B 修复）

1. `GET /api/inventory/stock`、`/api/inventory/summary` 向仅有 `inventory:view` 的角色返回成本价与库存金额（仓管、质检可见成本）。
2. `GET /api/data-exchange/export` 导出 Excel 固定包含成本价、售价、客户电话、信用额度，未执行字段导出权限。
3. AI 工具 `search_products` / `get_stock` 用 `inventory:view` 判断成本可见性，仓管可通过 AI 间接拿到成本价。
4. 客户/供应商/库存列表缺少部门、仓库、指定客户/供应商范围过滤，直接调用 API 可跨范围读取。

## 7. 缺少自动化测试的模块

| 模块 | 现状 |
|---|---|
| 数据范围（部门/仓库/客户/供应商） | 无测试 → PR-B 新增 9 用例 |
| 导出字段权限 | 无测试 → PR-B 覆盖 |
| AI 字段越权 | 有 `test_ai_security.py`，未覆盖成本字段 → PR-B 补充 |
| 审批版本快照 | 无 → PR-C 新增 4 用例 |
| QMS 自动触发与标准库 | 无 → PR-D 新增 3 用例 |
| 一致性异步任务 | 无 → PR-E 新增 2 用例 |
| 重复提交/重复发货幂等 | 部分 → PR-G 新增 4 用例 |
| UI 级 E2E | 仅 `decision-center.spec.js` → PR-G 增加到 3 个 spec |

## 8. 本次需要开发的内容（与 PR 对应）

- PR-A：关联自动建立、部分执行累计、反向追溯、幂等、`POST /api/doc-links/sync`。
- PR-B：数据范围（部门/仓库/客户/供应商）、导出与 AI 字段权限、范围配置与变更历史接口。
- PR-C：审批版本快照、关键变更影响判定、重新审批、快照历史接口。
- PR-D：IPQC/FQC/OQC/首件自动触发、检验标准版本库、质量指标。
- PR-E：一致性异步任务、进度/去重/超时/重试、定时任务开关。
- PR-G：幂等验收用例、Playwright 核心流程 spec、CI e2e 任务。
- PR-F：UI/UX 最终完善 —— **本次未实施**，原因与剩余工作见 `AI_ERP_41_UIUX_FINAL_REPORT.md`。

## 9. 明确不需要重复开发

- 销售/采购/生产/库存/财务主流程、审批多级与会签、AI 工具层鉴权、字段权限基线、打印引擎、OCR、动态视图、ProTable 主体能力。
- 本次所有 PR 均基于既有服务扩展，没有新建第二套权限、审批、质量或库存体系。
