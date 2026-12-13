# AI-ERP 4.0 阶段三：统一审批与风险控制报告

- 代码：`backend/app/services/approval_flow.py`、`models.py::ApprovalRule/ApprovalLog/ApprovalDelegation`、`services/approval_sla.py`
- 分支/PR：[#39](https://github.com/hukun2005/ai-erp/pull/39) `feat/p3-security`

## 一、已具备的审批能力（复用）

1. 多级审批：`ApprovalRule.level`，按金额区间 [min, max) 与条件命中，每级取第一条规则。
2. 审批模式：单人（single）、会签（counter，需名单全部通过）、或签（or，任一人通过）。
3. 条件分支：客户等级、信用超限、毛利率、商品分类、仓库、制单人。
4. 审批人：固定名单（逗号分隔）或按角色权限；支持委托（`ApprovalDelegation`），代理人代表委托人审批并留痕。
5. 审批日志：级别、动作、意见、实际代表身份；驳回重置进度。
6. 超时提醒：`services/approval_sla.py`。
7. 模板：`services/approval_templates.py`。

## 二、本轮新增：申请人自审拦截

规则（`approval_flow.perform_approval`）：

1. 取单据 `created_by` 作为制单人；若本次实际审批身份（含委托代表身份）等于制单人：
   - 系统中存在其他可审批人 → 返回 403「申请人不能审批自己提交的单据，请转交其他审批人处理」。
   - 系统中确实只有这一名可审批人（单人企业） → 允许，避免正常业务被彻底卡死。
2. 「其他可审批人」判定：名单模式看名单中是否有其他存在的用户；权限模式看是否存在其他拥有该级权限的用户。
3. 该判断在审批日志写入之前执行，不会产生「已审批」痕迹。

## 三、审批与质量/风险控制的衔接

| 高风险动作 | 当前控制 |
|---|---|
| 让步接收 / 报废 / 退供应商 / 其他处理 | 必须 `quality:approve`；报废与退供应商真实扣库存 |
| 免检 | 必须 `quality:approve` 且填写原因 |
| CAPA 关闭 | 必须 `quality:approve` 且填写效果验证 |
| 数据一致性异常处理 | 必须 `consistency:manage`，解决/忽略必须填结果/原因 |
| 付款、库存调整、单据审核 | 沿用既有审批规则与权限 |

## 四、真实测试结果（本地）

- `tests/test_rbac_field_permission.py::test_applicant_cannot_approve_own_order_when_other_approver_exists`：存在第二名可审批人时，制单人审批自己的采购单返回 403，提示包含「自己」。
- 回归 `tests/test_approval_credit.py` + `tests/test_v108_approval_exec.py`：**14 passed**，证明单人环境与既有多级/驳回/会签流程未被破坏。
- 质量审批闸门在 `test_quality.py` 中覆盖（销售关闭 CAPA 403、管理员成功）。

## 五、未完成 / 限制

1. **审批流程版本快照**未实现：发布新规则仍会影响进行中的审批路径。建议新增 `approval_flow_snapshots`，在提交时冻结各级规则。
2. 审批通过后关键字段被修改时的「重新审批/撤销审批」未统一接入。
3. 质量 NCR 未走多级审批引擎，目前以 `quality:approve` 权限作为闸门。
4. 通知中心（站内信、已读、偏好、超时提醒落地）未实现，仅有 SLA 计算服务。
5. 审批工作台前端页面沿用既有页面，未新增「我代理的审批/超时审批」独立视图。
6. AI 自动操作按风险分级未代码化，仅沿用既有自动工作中心与 AiActionLog。
