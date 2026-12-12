# 支持的服务商与协议清单

> 以下清单是**可选接入示例**，不代表平台保证每个型号、地区或账户可用，也不代表平台为其背书。
> 客户可随时添加自定义服务商；平台不把任何一家写成唯一指定模型。

## 一、内置目录（`ai_models/catalog.py`）

| key | 名称 | 区域 | 协议 | 默认 Base URL |
|---|---|---|---|---|
| `deepseek` | DeepSeek | 中国 | OpenAI 兼容 | `https://api.deepseek.com/v1` |
| `qwen` | 阿里云百炼 Qwen | 中国 | OpenAI 兼容 | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `glm` | 智谱 GLM | 中国 | OpenAI 兼容 | `https://open.bigmodel.cn/api/paas/v4` |
| `kimi` | Moonshot Kimi | 中国 | OpenAI 兼容 | `https://api.moonshot.cn/v1` |
| `minimax` | MiniMax | 中国 | OpenAI 兼容 | `https://api.minimax.chat/v1` |
| `openai` | OpenAI | 国际 | OpenAI 兼容 | `https://api.openai.com/v1` |
| `gemini` | Google Gemini | 国际 | Gemini 原生 | `https://generativelanguage.googleapis.com/v1beta` |
| `anthropic` | Anthropic Claude | 国际 | Anthropic 原生 | `https://api.anthropic.com/v1` |
| `groq` | Groq | 国际 | OpenAI 兼容 | `https://api.groq.com/openai/v1` |
| `openrouter` | OpenRouter | 国际 | OpenAI 兼容 | `https://openrouter.ai/api/v1` |
| `ollama` | 自建 Ollama | 本地 | OpenAI 兼容 | `http://127.0.0.1:11434/v1` |
| `custom` | 自定义（OpenAI 兼容） | 自定义 | OpenAI 兼容 | 客户填写 |

目录字段：`key / name / region / adapter / base_url / docs / models / note`。
`models` 只用于下拉预填，客户可以填任何自己账户可用的 Model ID。

## 二、协议适配

### 1. OpenAI 兼容（`openai_compatible`）

- 端点：`{base}/chat/completions`，向量：`{base}/embeddings`
- 鉴权：`Authorization: Bearer <key>`
- 工具：`tools`（`{type:function,function:{name,description,parameters}}`）+ `tool_choice`
- 结构化：`response_format: {"type":"json_object"}`
- 覆盖：OpenAI、DeepSeek、百炼兼容模式、GLM、Kimi、MiniMax、Groq、OpenRouter、自建网关、Ollama

### 2. Gemini 原生（`gemini`）

- 端点：`{base}/models/{model}:generateContent`
- 鉴权：`x-goog-api-key`
- 转换：`system` → `systemInstruction`；`image_url(data URI)` → `inlineData`；
  `tools` → `functionDeclarations`；`assistant.tool_calls` → `functionCall`；`tool` 消息 → `functionResponse`
- 无 `tool_choice=none`：等价做法是不下发工具定义
- 限制：工具调用 ID 由适配器生成（`gemini-<index>`），多轮里按名称回填 `functionResponse.name`

### 3. Anthropic 原生（`anthropic`）

- 端点：`{base}/messages`
- 鉴权：`x-api-key` + `anthropic-version: 2023-06-01`
- 转换：`system` 提升为顶层字段；`image_url` → base64 `source`；
  `tool_calls` → `tool_use`；`tool` 消息 → `tool_result` 并合并相邻同角色消息
- `max_tokens` 必填：未配置时按 1024 兜底

## 三、自定义服务商

必填：服务商名称、Base URL、API Key、Model ID；可选：自定义请求头（安全白名单）、超时、能力声明。

- 自定义请求头禁止覆盖 `Host / Authorization / x-api-key / Content-Length / Connection / Cookie / Proxy-Authorization`。
- Base URL 必须通过 SSRF 校验（见 `security-keys-ssrf.md`）。
- 不假设所有 API 完全兼容 OpenAI：客户若选择原生协议，需选择对应 adapter；协议不兼容时
  连接测试会失败并给出可读原因，不会假装成功。

## 四、扩展方式

新增服务商：

1. 若协议兼容 OpenAI，只需在 `PROVIDERS` 增加一条记录（可附默认 Base URL 与常见型号）。
2. 若是新协议，新增一个 `BaseAdapter` 子类并注册到 `ADAPTERS`，实现：
   `chat_endpoint / chat_headers / build_chat_payload / parse_chat`（可选 `embedding_request`）。
3. 补一条该协议的探测用例（能力检测必须真实），无需改动 ERP 业务逻辑与前端页面。
