# AI-ERP 2.0 数据安全与权限设计

## 一、权限模型

采用 RBAC：`角色 → 权限（资源:动作） → 数据范围`。

| 角色 | 数据范围 | 典型权限 |
| --- | --- | --- |
| admin 管理员 | 全部 | `*` |
| sales 销售员 | 仅本人 | 客户、销售、报价、`ai:insight`、`ai:forecast` |
| purchaser 采购员 | 仅本人 | 供应商、采购、询价、`ai:replenish` |
| warehouse 仓管员 | 全部 | 库存、出入库、盘点、`ai:insight` |
| finance 财务 | 全部 | 财务、总账、发票、银行、`finance:view` |

三层校验：

1. **功能权限**：路由 `Depends(require_perm("..."))`；
2. **数据范围**：`scope_owner(user)` 生成 `created_by / owner` 过滤；
3. **字段权限**：`can_view_cost`、`include_finance` 决定成本、毛利、资金字段是否返回。

## 二、本次新增接口的权限

| 接口 | 权限 | 数据范围 |
| --- | --- | --- |
| `GET /api/decision/overview` | `finance:view` | 全局（仅财务/管理员） |
| `GET /api/decision/health` | `finance:view` | 全局 |
| `GET /api/decision/report/daily` | `finance:view` | 全局 |
| `GET /api/decision/cashflow*` | `finance:view` | 全局 |
| `GET /api/decision/anomalies` | `ai:insight` | 本人；无财务权限时不返回资金/成本类异常 |
| `GET /api/decision/suppliers/*` | `purchase:view` | 全局采购数据 |
| `GET /api/decision/customers/*` | `customer:view` | 本人负责客户 |
| `GET /api/decision/demand` | `ai:forecast` | 商品维度，不含客户隐私 |
| `GET /api/ai/actions` | `audit:view` | 全局审计 |
| `POST /api/ai/actions/{id}/decide` | 登录 + 管理数据范围 | 仅管理员可审批 |

销售角色没有 `finance:view`，因此无法进入经营驾驶舱；即使直接调用接口也会 403。
客户画像在 `own` 范围下校验 `customer.owner`，不是本人客户返回 403。

## 三、AI 操作分级

| 级别 | 含义 | 示例 | 执行方式 |
| --- | --- | --- | --- |
| L1 | 只读分析 | 查询销售、生成报告、预测、异常检测 | 自动执行 |
| L2 | 生成草稿 | 采购草稿、销售草稿、催收任务、付款建议 | 生成草稿，正式提交仍走审批 |
| L3 | 高风险 | 付款、转账、改凭证、删数据、改权限、改成本 | **禁止直接执行**，必须人工审批 |

未知动作默认 L3。高风险操作审批人必须是 `data_scope=all` 的管理角色。

## 四、审计字段

`ai_action_logs` 记录：

- 谁：`username`、`role`；
- 用什么：`model`、`tool_name`；
- 做什么：`action_type`、`params`；
- 访问什么：`data_scope`；
- 改前/改后：`before_data`、`after_data`（JSON，敏感字段脱敏）；
- 审批：`approval_required`、`approval_status`；
- 结果：`status`、`result`、`error`；
- 幂等：`idempotency_key`；
- 时间：`created_at`。

## 五、幂等与防重

- AI 操作携带 `idempotency_key`；
- 24 小时内同 key 且状态为 `success` 或 `pending_approval` 时，直接返回 `duplicated`，不写业务数据；
- 重复请求本身也会写一条 `status=duplicated` 的审计记录，便于追查。

## 六、数据脱敏建议

当前实现未对日志中的 `params` 做自动脱敏，接入真实客户数据前应补充：

- 手机号、身份证、银行卡：保留后 4 位；
- 密码、密钥、Token：完全禁止写入；
- 客户名称：审计日志可保留，导出报表按权限遮蔽。

## 七、已知安全边界

1. 数据库为 SQLite 文件，安全依赖操作系统文件权限；
2. JWT 密钥来自环境变量，桌面版默认值需在首次启动时生成并写入用户目录；
3. CORS 与静态资源同源托管，桌面版不开放公网；
4. 备份文件包含全量业务数据，下载接口仅 `user:manage` 可用，仍需防止本地拷贝；
5. 未实现字段级加密（如银行账号），属于后续增强项。

## 八、安全检查清单

- [x] 新接口全部有权限依赖
- [x] 数据范围在服务层过滤
- [x] 财务字段对无权限角色不返回
- [x] L3 操作无法绕过审批
- [x] 重复请求不重复建单
- [x] 审计日志不可由普通角色读取
- [ ] 日志敏感字段自动脱敏
- [ ] 数据库字段级加密
- [ ] 登录失败锁定与异地登录提醒
