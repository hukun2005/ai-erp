# AI-ERP 4.1 审批引擎升级报告（PR-C）

- 分支：`feat/41-c-approval-snapshot`
- PR：**#48**（开放，未合并）
- 本地测试：新增 4 用例 + 审批回归通过
- CI：以后端/前端流水线结果为准

## 1. 目标

解决两个问题：① 审批过程中修改流程配置会影响在途审批的可解释性；② 已审批单据关键字段变化缺少重审闭环。

## 2. 修改文件

| 文件 | 变更 |
|---|---|
| `backend/app/models.py` | 新增 `approval_snapshots` |
| `backend/app/services/approval_snapshot.py` | 新增：捕获/关闭/历史/关键变更判定 |
| `backend/app/services/approvals.py` | `log_action` 统一写入快照与终态关闭 |
| `backend/app/services/approval_flow.py` | 多级审批全部完成时关闭快照 |
| `backend/app/routers/approvals.py` | 快照历史、变更影响、重新审批接口 |
| `backend/tests/test_approval_snapshot.py` | 新增 4 用例 |

## 3. 快照内容

**流程版本（flow JSON）**
- 命中的每一级：级别、名称、模式（single/or/counter）、权限 key、审批人名单、金额区间、条件表达式。
- 条件上下文：制单人、仓库、商品分类、客户等级、信用是否超限、毛利率。

**业务快照（business JSON）**
- 单号、状态、金额、客户/供应商、制单人、备注、仓库、审批进度、税率、折扣、明细行（SKU、数量、单价、金额）。

**唯一性**：`(order_type, order_id, version)` 唯一，版本只追加。

## 4. 生命周期

| 事件 | 快照状态 |
|---|---|
| 提交审批 | 新增 `in_flight` 版本 |
| 全部级别通过 | `approved` |
| 驳回 | `rejected` |
| 重新审批 | 旧版保留原状态，新增 `version+1`（`reason=reapproval:…`） |

## 5. 重新审批接口

```
GET  /api/approvals/{order_type}/{order_id}/snapshots      # 版本历史 + flow/business
POST /api/approvals/{order_type}/{order_id}/change-impact  # {changes:{字段:新值}} → 是否需重审
POST /api/approvals/{order_type}/{order_id}/reopen         # {reason} → 挂起重审（approval:manage）
```

关键字段（按单据类型）：金额、客户、供应商、折扣、税率、仓库、来源单、收付款方式、明细价格。数值比较容差 0.005。

## 6. 安全影响

- 审批人看到的金额与规则由快照固化，事后改配置不影响在途审批；
- `reopen` 需要 `approval:manage`，普通销售角色调用返回 403；
- 重新审批写审计日志与新的审批提交记录，历史决策不丢失；
- 未放宽任何既有权限。

## 7. 测试结果（本地）

```
tests/test_approval_snapshot.py          4 passed
tests/test_v108_approval_exec.py         通过
tests/test_approval_credit.py            通过
```

覆盖：提交生成 v1；规则新增后 v1 流程/金额不变；金额变化需重审、备注不需、金额相同不需；非管理员 403；重审生成 v2 且 v1 仍为 approved。

## 8. 未完成项与风险

1. **高风险类型未全部接入统一审批**：质量让步接收、NCR 关闭、库存报废、库存调整、销售价格折扣仍走各自权限校验，没有进入 `approval_rules`（引擎本身支持任意 `doc_type`，缺业务单据类型与前端）。
2. **阈值配置**已由管理员在审批规则中维护（未写死），但缺少「按企业/组织」多套阈值。
3. 已审批单据的修改入口目前仅草稿可编辑，因此「重审」需要通过 `reopen` 显式触发，尚未做成「改关键字段自动挂起」的自动拦截。
4. 快照对比视图未实现。
5. 本 PR **未合并**，等待人工审查。
