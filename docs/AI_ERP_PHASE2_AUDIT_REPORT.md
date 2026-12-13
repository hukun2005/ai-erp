# AI-ERP 4.0 阶段二：经营审计中心报告

- 代码：`backend/app/audit.py`、`backend/app/routers/audit.py`、`models.py::AuditLog`、`database.py`
- 前端：沿用 `views/AuditLogs.vue`（筛选/详情扩展随后续 UI PR）
- 分支/PR：[#37](https://github.com/hukun2005/ai-erp/pull/37)

## 一、记录范围

| 操作 | 记录方式 |
|---|---|
| 登录成功/失败 | 登录接口显式 `record()`（既有能力保留） |
| 401/403 越权访问 | `AuditMiddleware` 自动记录，含方法、路径、状态码、身份 |
| 新增/编辑/删除、审核/反审核、提交/撤销 | 各业务路由显式 `record()` / `record_change()` |
| 单据关联建立/撤销、一致性检测与处理、审计导出 | 本轮新增显式记录 |
| 字段级敏感信息 | 写入前统一脱敏 |

`AuditLog` 本轮新增字段：`module`、`action_type`、`doc_type`、`doc_id`、`doc_no`、`before_json`、`after_json`、`reason`、`request_id`、`prev_hash`、`hash`。

## 二、防篡改机制

1. **哈希链**：每条日志的 `hash = SHA256(prev_hash + 操作人 + 角色 + 动作 + 模块 + 单据 + 改前 + 改后 + 原因 + 结果 + IP + 请求 ID + 时间)`；`prev_hash` 取上一条日志的 hash。
2. **只追加触发器**：SQLite 上创建 `trg_audit_logs_append_only_update` 与 `trg_audit_logs_append_only_delete`，数据库层直接拒绝 UPDATE/DELETE。
3. **链校验接口**：`GET /api/audit-logs/verify` 重算全链，返回断链记录与原因（内容被改 / 上一条被删）。
4. **接口层没有修改/删除审计日志的入口**；`audit:view` 只读权限。

## 三、脱敏

写入前递归处理字典/列表，命中 `password/hashed_password/phone/mobile/bank/bank_account/account_no/id_card/id_no/salary/token/secret` 的键，值替换为「首两位 + *** + 末两位」（长度 ≤ 4 时整体 `***`）。审计日志不会成为敏感数据泄露渠道。

## 四、查询与导出

- 筛选：关键字（操作人/动作/资源/详情/单号）、动作、结果、角色、模块、动作类型、单据类型、单号、操作人、开始/结束日期（含当天）。
- 概览：`GET /api/audit-logs/summary`（总量、今日、越权、登录失败、用户权限变更）。
- 导出：`GET /api/audit-logs/export` 生成带 BOM 的 CSV（Excel 直接打开），导出动作本身写入审计。
- 动作下拉：`GET /api/audit-logs/actions`。

## 五、真实测试结果（本地）

`backend/tests/test_audit_center.py`：**3 passed**

1. `record_change` 写入改前/改后与原因；手机号 `13800000000` 落库为 `13***00`；按模块/单号/日期过滤正确；非法日期返回 400；哈希链校验 `ok=true`。
2. CSV 导出包含目标单号，且产生一条「导出审计报告」审计记录。
3. 创建只追加触发器后，UPDATE 与 DELETE 均被数据库拒绝。

## 六、已知问题

1. 历史审计日志无 hash，链校验会报告断链；这是历史事实，本轮不回填（回填等于改写日志）。
2. `request_id` 目前取请求头 `x-request-id`，未强制网关注入；未注入时为空。
3. AI 自动操作仍使用独立 `AiActionLog`，尚未合并进统一审计视图。
4. 保留策略（按天数归档/清理）未实现，避免与只追加约束冲突需另行设计归档表。
5. 前端审计页面仅保留原有列表，新增字段筛选与哈希校验入口随后续 UI PR 接入。
