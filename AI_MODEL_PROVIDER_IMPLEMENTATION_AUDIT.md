# AI 模型接入中心：开发前仓库审计

- 审计时间：2026-12-12
- 审计对象：`hukun2005/ai-erp`，默认分支 `main`（`ba7b5ae`，PR #18 已合并）
- 本轮任务：客户自主选择 AI 模型 + 全球多供应商统一接入 + 最多双模型智能路由 + 零平台 API 成本

## 一、仓库与 CI 现状

| 项目 | 结论 |
|---|---|
| 默认分支 | `main` |
| 最新提交 | `ba7b5ae feat(production): AI production knowledge engine ... (#18)` |
| 开放 PR | 无 |
| 运行中的 CI | 无（上一轮 PR #18 已全部通过并合并非 Win7 job） |
| 近期合并 | #16 生产协同、#17 生产全生命周期扩展、#18 生产知识引擎 |
| 本次开工前本地改动 | 3 个生产知识引擎文件仅 CRLF 行尾差异，无内容冲突 |

结论：可以新建独立分支 `feature/ai-model-center`，不存在与其他开放 PR 的 AI 核心模块冲突。
本分支不修改生产、库存、财务等既有业务逻辑，只新增模型接入层并对既有 AI 调用点做兼容改造。

## 二、已经实现的功能（可直接复用）

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 大模型问答 + 工具调用循环 | `backend/app/services/ai_service.py` | 保留循环与工具协议，只把「发请求」替换为路由入口 |
| AI 工具注册中心（权限 + 审计 + 参数校验） | `backend/app/ai/tools/` | 原样复用，模型仍只能通过注册中心调用 ERP 能力 |
| AI 操作分级 L1/L2/L3 + 幂等 + 审批 | `backend/app/services/ai_audit.py`、`routers/ai.py` | 原样复用，工具审计继续写 `ai_action_logs` 与 `audit_logs` |
| 视觉单据识别 | `backend/app/services/vision.py` | 增加模型路由分支，保留 `.env` 兼容通道 |
| OCR / 单据识别 | `backend/app/services/document_center/ocr.py` | 暂不改动，属于「已有 OCR 组件」，图片能力不足时作为降级方案 |
| 文档分类 / 字段映射 | `backend/app/services/doc_import/classifier.py`、`mapping.py` | 增加模型路由分支，保留本地规则与旧配置回退 |
| 权限体系（RBAC） | `backend/app/permissions.py`、`deps.require_perm` | 新增 `ai:model:view` / `ai:model:manage` 两个 key |
| 审计中间件与 `record()` | `backend/app/audit.py` | 配置变更与连接测试统一写审计 |
| 自动建表 / 老库补列 | `backend/app/database.py` 的 `ensure_schema` | 新表由 `create_all` 建，老库无需手写迁移 |
| 前端菜单由路由表生成 | `frontend/src/router/routes.js` | 新增一条路由即自动出现在「智能」分组 |
| 统一 HTTP 封装与错误提示 | `frontend/src/api/http.js` | 复用拦截器，超时按接口单独放宽 |

## 三、尚未实现的功能（本次新增）

1. 服务商 / 模型配置的数据模型与界面：客户无法在系统内填 Key、选模型。
2. 统一 Provider Adapter：现有代码直接拼 OpenAI 兼容 `/chat/completions`，只能接一家协议。
3. 模型能力真实检测：现在只有「有没有 Key」一个开关，无法回答「这个模型能不能看图 / 调工具」。
4. 任务级路由：所有 AI 功能共用一套 `.env` 配置，无法按任务选择模型。
5. 主备切换与费用策略：现在没有任何预算、限额、切换控制。
6. API Key 安全：现在 Key 只存在 `.env`，没有加密落库、脱敏回显、删除清除。
7. SSRF 防护：现在 Base URL 来自环境变量，若开放给前台填写，必须补防护。
8. 调用用量与费用留痕：现在只有日志行，没有可查询的调用流水与费用来源标记。
9. 自定义服务商接入：完全没有。
10. 上述能力的自动化测试与文档。

## 四、需要修改的模块（最小改动面）

| 文件 | 改动 | 风险控制 |
|---|---|---|
| `backend/app/services/ai_service.py` | `_llm_answer` 增加「已有模型配置则走 Router」分支 | 无模型配置时行为与原来完全一致，`_post_chat` 保留 |
| `backend/app/services/vision.py` | `_post_completion` 先尝试 Router，再回落旧通道 | 单测替换 `vision.httpx`，旧路径必须仍可测 |
| `backend/app/services/doc_import/classifier.py`、`mapping.py` | 同上 | 本地规则与旧 HTTP 通道保留 |
| `backend/app/routers/ai.py` | `/api/ai/status` 增加 `model_center` 字段 | 纯新增字段，不改原有字段语义 |
| `backend/app/models.py` | 追加 8 张表 | 只追加，不改既有表结构 |
| `backend/app/permissions.py` | 追加 2 个权限 key | `admin` 拥有 `*`，其他角色不受影响 |

## 五、数据模型与迁移风险

新增表（全部由 `Base.metadata.create_all` 自动创建，老库启动即补齐）：

- `ai_provider_configs`：服务商 + Base URL + 加密后的 Key
- `ai_model_configs`：Model ID、主力/备用、费用状态与单价
- `ai_model_capabilities`：能力 × 4 状态（唯一约束 `model_config_id + capability`）
- `ai_model_health_checks`：连接测试流水
- `ai_task_routes`：任务 → 所需能力 / 工具开关 / 允许切换
- `ai_budget_policies`：调用量与费用上限、切换策略（按租户唯一）
- `ai_usage_records`：每次调用流水（token / 费用 / 来源 / 是否切换）
- `ai_fallback_events`：主备切换事件（含被拒绝的切换）

风险与处置：

- 不改任何既有表字段，不存在与新库 `create_all` 冲突的 `ALTER TABLE`。
- SQLite 下 `create_all` 只建缺失表，老库升级不会重建业务表。
- 未使用新的原生依赖：加密基于标准库 `hashlib/hmac`，避免 Windows 7 上 `cryptography`/OpenSSL 的安装风险。
- 首次使用会生成 `ai_keys/master.key`；该文件不在数据库内，备份策略需单独覆盖（已写入文档的限制说明）。

## 六、模型调用与费用控制风险

| 风险 | 处置 |
|---|---|
| 平台被当成免费代理 | 不提供共享 Key、不内置任何厂商 Key；未配置模型时 AI 功能直接不可用 |
| 客户未授权就产生费用 | 默认「费用问题即停止」：额度/余额/鉴权类错误禁止自动切换；`require_free_only` 与 `allow_paid` 双重开关 |
| 免费额度被误当作永久免费 | 费用状态四态（FREE_VERIFIED/PAID/UNKNOWN/NOT_AVAILABLE），额度耗尽后置为 NOT_AVAILABLE 并暂停 |
| 能力虚标 | 能力只能由真实探测写入，未测即 UNKNOWN，未验证的能力不允许执行对应任务 |
| Key 泄露 | 加密落库、界面只回末 4 位、日志与审计不记录明文、删除配置即清除凭证 |
| 自定义 Base URL 变 SSRF | 协议/端口/账号密码/回环/内网/链路本地/云元数据全部拦截，解析结果逐个校验，禁止跟随重定向 |
| AI 故障拖垮业务 | 路由失败返回结构化原因，上层回落本地规则或本地解析；ERP 业务接口不依赖模型 |
| 模型输出直接改数据 | 路由只返回文本与工具调用；工具仍走 ERP 工具注册中心与 L1–L4 分级，写操作走原业务服务与审批 |

## 七、开发实施顺序

1. 数据模型 + 加密 + SSRF（基础设施）
2. Provider Adapter + 能力探测
3. 任务路由 + 预算/切换 + 用量留痕
4. 既有 AI 调用点接入（问答 / 视觉 / 文档分类 / 字段映射）
5. API + 权限
6. 前端「AI 模型接入中心」
7. A–F 测试
8. 文档、构建检查、PR 与 CI 验收

## 八、结论

仓库已有完整的 AI 工具层、审计分级与 OCR/文档解析能力，本次不重复建设这些模块，
只补「模型接入、能力检测、任务路由、费用控制、密钥安全」这一层，并把既有调用点
统一收口到路由中心；缺少界面上配置模型的能力是本轮的核心缺口。
