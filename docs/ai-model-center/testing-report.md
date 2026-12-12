# 测试报告（单模型 / 双模型 / 自定义 / 费用 / 故障）

## 1. 测试方式说明（重要）

- 平台不持有、也不会使用任何厂商的共享 Key，因此**无法由平台代替客户完成真实计费调用**。
- 本轮测试采用「真实代码路径 + 可控传输层」：请求组装、协议转换、能力判定、路由决策、
  预算拦截、切换规则、落库留痕全部是线上同一份代码，只有 HTTP 传输被替换为替身。
- 输出解析使用各协议的真实响应结构（`choices[].message`、`candidates[].content.parts`、`content[].tool_use`）。
- 真实 Key 的验收步骤见第 6 节，客户可用自己的 Key 在界面上逐项复现。

## 2. 自动化测试结果

命令：`cd backend && python -m pytest tests/test_ai_model_center.py -q`

```
29 passed in 213.94s
```

覆盖矩阵：

| 场景 | 用例 |
|---|---|
| A 单模型可用 | `test_single_model_is_enough`、`test_status_payload_reports_single_and_dual_modes` |
| A Key 安全 | `test_api_key_is_encrypted_and_never_returned` |
| A 能力真实检测 | `test_connection_test_records_real_capabilities`、`test_invalid_credentials_mark_model_unusable` |
| B 双模型 | `test_service_failure_switches_to_backup`、`test_fallback_disabled_by_policy`、`test_third_enabled_model_is_rejected`、`test_switching_primary_demotes_previous_one` |
| B 费用类不切换 | `test_quota_exhausted_stops_instead_of_switching` |
| C 自定义与 SSRF | `test_custom_public_endpoint_is_allowed`、`test_custom_base_url_with_private_address_is_rejected`、`test_custom_base_url_with_localhost_is_rejected`、`test_custom_base_url_with_metadata_ip_is_rejected`、`test_custom_base_url_with_unusual_port_is_rejected`、`test_private_dns_resolution_is_rejected` |
| D ERP 集成 | `test_capability_gap_blocks_task_without_calling_model`、`test_no_model_means_ai_unavailable_but_erp_works`、`test_erp_falls_back_to_rules_when_model_fails` |
| E 费用与预算 | `test_zero_cost_policy_blocks_paid_model`、`test_daily_call_limit_is_enforced`、`test_cost_is_estimated_only_when_price_configured` |
| F 故障 | `test_timeout_on_both_models_keeps_request_logged` |
| 协议转换 | `test_gemini_adapter_converts_messages_and_tool_calls`、`test_anthropic_adapter_converts_images_and_tool_results`、`test_http_errors_are_classified_for_fallback_decisions` |
| 权限 | `test_model_center_requires_permission` |
| 目录可扩展 | `test_catalog_lists_providers_without_forcing_a_brand` |
| 删除清凭证 | `test_delete_model_removes_credentials` |

## 3. 回归测试

| 命令 | 结果 |
|---|---|
| `pytest tests/test_ai_assistant.py tests/test_ai_security.py -q` | 29 passed |
| `pytest tests/test_ai_model_center.py -q` | 29 passed |
| `npm run build` | 构建成功（含 `AiModelCenter-CfHL4O6m.js` 19.78 kB） |
| 浏览器验收（127.0.0.1:5173 + 8000） | 登录 → 智能 → AI 模型接入中心：标题、空状态、添加对话框均正常 |

## 4. 关键断言（摘录）

- **单模型即可用**：只配一条模型，`ai.chat` 返回 `backup_used=false`，正常产出回答。
- **Key 不出库**：接口响应、列表接口 JSON 中都不含明文 Key；数据库字段以 `v1.` 开头且无法还原为明文。
- **能力不虚标**：探测脚本对图片返回 400 时，`image_input=UNSUPPORTED`，而 `text=SUPPORTED`；
  视觉任务因能力未验证被拦截，且**一次 HTTP 都没有发出**（`transport.calls == []`）。
- **服务故障切换**：主模型 503 → 备用模型接管，`ai_fallback_events.allowed=true`、`category=service`，
  两条 usage 记录依次为 `failed / success`，且成功后记录 `fallback_from`。
- **费用问题不切换**：主模型 429（insufficient quota）→ 不切备用，事件 `allowed=false / category=cost`，
  该免费模型状态变为 `NOT_AVAILABLE`，且备用模型 URL 一次都没有被请求。
- **零费用策略**：`require_free_only=true` 时付费模型直接被拦，`transport.calls == []`，usage 记 `blocked`。
- **预算上限**：`daily_call_limit=1` 时第二次调用被拦并给出中文原因。
- **费用来源**：未填单价 → `cost=0 / cost_source=unknown`；填了单价 → 按 token 估算且来源为 `user`。
- **双模型全挂**：两次超时后返回「主模型与备用模型均调用失败」，两条失败流水都带 `error_kind=timeout`。
- **ERP 不依赖模型**：模型调用抛错时，`ai_service.chat` 仍返回 `source=rule` 的有效回答。
- **SSRF**：私网 IP、localhost、云元数据 IP、非标端口、内网 DNS 解析全部返回 400 与中文原因。

## 5. 未覆盖项（如实说明）

- 未使用真实厂商 Key 做端到端计费调用（平台不持有客户凭证）。
- Gemini / Anthropic 原生协议的**转换逻辑**已有单元测试（消息、图片、工具调用、用量解析），
  但未对真实端点验证；上线前建议用客户 Key 各测一次。
- 流式响应未作为路由条件，能力表中固定为 UNKNOWN。
- 并发压测未做：路由单次调用为同步阻塞，尚未引入队列（见 `limitations.md`）。

## 6. 客户侧真实 Key 验收步骤

1. 进入「AI 模型接入中心 → 添加模型」，选择服务商，填 Model ID 与自己的 API Key。
2. 保持「添加后立即检测」开启，保存后观察能力卡片：
   文本/多轮/结构化/工具调用应为绿色；不支持图片的模型图片项应为灰色；Key 无效时文本项为红色并提示原因。
3. 到「AI 经营助手」问一句业务问题，确认回答来自模型（可看调用记录里的模型名与 token）。
4. 若配置了第二个模型，把主模型 Key 临时改错 → 重新测试 → 再发问，观察「主备切换事件」；
   再把备用模型费用状态设为 PAID 且打开「零费用策略」，确认此时**不会**切换。
