# AI-ERP AI 基础设施审计（AI Gateway 阶段 1）

> 基线：`main` `1168d2a`
> 本轮范围：文档中心 OCR 接入统一 AI 模型网关；统一 `.env` 模型兼容通道；审计其余 AI 调用、工具、任务、日志路径。
> 重要结论：模型中心、工具注册、自动任务引擎已经存在；本次修复 OCR 绕过模型中心并统一了 `.env` 兼容 HTTP 通道，**仍不是 AI 基础设施全部统一完成**。

## 1. 现有基础设施

### 1.1 模型配置与网关

- 配置模型：`AiProviderConfig`、`AiModelConfig`、`AiTaskRoute`；模型中心接口在 `backend/app/routers/ai_models.py`。
- 统一调用层：`backend/app/ai_models/adapters.py` 支持 OpenAI 兼容、Gemini、Anthropic；`backend/app/ai_models/router.py` 负责任务路由、能力检查、主备切换、超时、预算与调用记录。
- 旧模块兼容入口：`run_openai_payload` / `run_openai_payload_detached`。
- 已接入模型中心的模块：
  - `ai_service`（AI 经营助手，优先任务路由，未配置模型时才回落到 `.env`）
  - `services/doc_import/classifier.py`、`mapping.py`（文档分类/映射）
  - `services/vision.py`（视觉识别）
  - `services/document_center/ocr.py`（**本次修复后接入**）

### 1.2 工具注册与权限

- 注册表：`backend/app/ai/tools/registry.py`，通过 `register` 唯一注册，工具名重复直接报错。
- 权限：`Tool.required_perm` 与 REST 权限共用 `permissions.ALL_PERMISSIONS`；执行顺序为“工具存在 → 角色权限 → 参数校验 → 执行”。
- 数据范围：工具上下文 `ToolContext.owner` 由服务端数据范围推导，不接受模型传入。
- 审计：工具调用、越权拒绝写入 `audit.record` 与 `ai_audit`。
- 开单类工具只返回预览和待确认草稿，不直接写库。

### 1.3 自动任务与日志

- 已有 `AutonomousTask`、`AutonomousTaskStep`、`AutonomousTaskEvent`、`AutonomousTaskAttempt`、`AutonomousTaskMetric` 模型与 `services/autonomous` 引擎。
- 模型调用记录：`ai_models/router.py` 的 usage/fallback 记录；工具调用审计；文档识别任务记录。
- 这为统一任务中心提供了基础，但本次没有重做任务引擎。

## 2. 本次修复

### 2.1 问题

`backend/app/services/document_center/ocr.py` 的图片识别直接读取 `VISION_BASE_URL` / `VISION_API_KEY` 并请求 `/chat/completions`，没有优先使用 AI 模型接入中心，导致：

- 客户在模型中心配置的视觉模型不会生效；
- 模型能力检测、主备切换、预算、调用日志无法覆盖文档中心 OCR；
- 需要单独维护第二套视觉 Key 与 HTTP 请求。

### 2.2 修改

- `_vision_recognize` 优先调用 `ai_task_router.run_openai_payload_detached("ai.vision.ocr", payload)`。
- 没有可用网关模型时才回落到原有的 `VISION_*` 兼容通道。
- 图片识别入口在 `.env` Key 为空但模型中心可用时也会尝试视觉模型。
- 网关调用失败时明确报错，由上层降级到 Tesseract 或返回错误，不静默伪造识别结果。

### 2.3 测试

新增 `backend/tests/test_document_ocr_gateway.py`：

- 无 `VISION_API_KEY`、但模型网关可用时，OCR 必须走 `ai.vision.ocr`，并能解析字段/明细。
- 没有网关模型且没有旧 Key 时，明确抛出“未配置视觉识别模型”。

回归：

- `test_document_ocr_gateway.py` + `test_ocr_scenarios.py` + `test_document_import.py`：21 passed（129.58s）

### 2.4 `.env` 兼容通道统一

- 新增 `backend/app/ai_models/legacy.py`：集中读取 LLM/VISION Base URL、API Key、模型名和超时，统一构造 `/chat/completions` 请求。
- `ai_service`、`doc_import/classifier`、`doc_import/mapping`、`services/vision`、`document_center/ocr` 的旧兼容分支全部改为调用该通道，不再各自读取 Base URL/Key 并拼接 HTTP 请求。
- 视觉重试、失败提示和降级边界仍由调用方处理；本轮没有把旧兼容通道并入模型中心预算/主备策略。
- 回归：`test_ai_legacy_gateway.py` + `test_ai_assistant.py` + `test_document_import.py` + `test_document_ocr_gateway.py` + `test_ocr_scenarios.py`：46 passed（191.30s）

## 3. 仍然存在的重复/缺口

1. **`.env` 兼容通道已集中但仍独立**：HTTP/URL/Key 已统一到 `ai_models/legacy.py`，但它仍走 `.env` 的 LLM/VISION 两套配置，不进入模型中心的预算、能力检测和主备切换；后续需评估是否合并为环境兼容 Provider。
2. **视觉调用入口仍有两套**：`services/vision.py` 与 `services/document_center/ocr.py` 各有不同解析逻辑；本次只保证 OCR 优先走网关，没有合并识别业务逻辑。
3. **工具风险分级**：已在独立 PR #90 中增加 `risk_level`、`requires_approval`、超时和审计规则元数据；尚未与 `AiActionLog` 的 L1/L2/L3 审批流程打通。
4. **任务中心未全面审计**：`AutonomousTask` 已存在，仍需核对任务创建、取消、重试、失败恢复、并发防重、审批与所有 AI 场景的接入情况。
5. **调用审计的用户归属**：文档中心 OCR 通过网关时未传 `user`，调用记录无法归属具体用户；应在后续改造中把当前用户传入识别调用链。
6. **模型调用失败后的主备切换**：网关已有 fallback 机制，但 OCR/视觉模块只在“没有可用模型”时回退到旧 Key，不会在模型失败时再次直接重试旧 Key；这是为了避免重复识别，行为需在后续产品评审中确认。

## 4. 建议后续拆分

- **PR-C2**：评估将 `ai_models/legacy.py` 纳入模型中心统一配置/预算，并合并 vision 与 OCR 的视觉解析逻辑。
- **PR-D1**：为 `Tool` 增加风险等级、是否需要审批、超时、审计规则，并增加写工具保护测试。
- **PR-D2**：对 `AutonomousTask` 服务做任务状态、并发、失败恢复、审批、取消的完整审计与回归。
