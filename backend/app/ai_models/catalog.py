"""内置服务商目录、能力清单与任务清单。

这几张表是「数据」而不是「逻辑」：新增一家服务商只需要在这里补一条记录，
业务代码不需要改；客户自定义服务商走 custom 适配器，同样不写死品牌。

注意：目录里的名称、默认地址、示例模型只用于下拉选择与预填，平台不保证
任何地区、账户或型号可用，也不承诺任何服务商永久免费。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

# 能力 key → 中文名与说明；状态取值见 CAPABILITY_STATUSES
CAPABILITIES: List[dict] = [
    {"key": "text", "label": "文本理解", "desc": "中文、英文与企业业务文本对话"},
    {"key": "multi_turn", "label": "多轮对话", "desc": "保持多轮上下文"},
    {"key": "image_input", "label": "图片输入", "desc": "JPG / PNG 等图片识别"},
    {"key": "file_input", "label": "文件输入", "desc": "供应商侧文件接口（无统一标准，需人工确认）"},
    {"key": "structured_output", "label": "结构化输出", "desc": "JSON / 受约束结构化响应"},
    {"key": "tool_calling", "label": "工具调用", "desc": "Function Calling / 工具定义与调用"},
    {"key": "long_context", "label": "长文本", "desc": "长文档与较大上下文窗口"},
    {"key": "streaming", "label": "流式响应", "desc": "流式返回增量内容"},
    {"key": "embedding", "label": "向量生成", "desc": "Embedding 接口"},
    {"key": "error_handling", "label": "错误处理", "desc": "超时、限流、额度、鉴权错误的可识别性"},
]
CAPABILITY_KEYS = [item["key"] for item in CAPABILITIES]
CAPABILITY_LABELS = {item["key"]: item["label"] for item in CAPABILITIES}

CAPABILITY_STATUSES = {
    "SUPPORTED": "已通过真实测试",
    "UNSUPPORTED": "已确认不支持",
    "UNKNOWN": "尚未验证",
    "FAILED": "测试失败",
}

FEE_STATUSES = {
    "FREE_VERIFIED": "已验证存在免费额度",
    "PAID": "明确需要付费",
    "UNKNOWN": "费用规则无法确认",
    "NOT_AVAILABLE": "当前不可用",
}

FALLBACK_MODES = {
    "never": "禁止自动切换",
    "service_only": "仅服务故障时切换",
    "budget": "在预算范围内切换",
}

COST_SOURCES = {
    "provider": "供应商实际返回",
    "estimate": "按公开价格估算",
    "user": "用户自行填写",
    "unknown": "无法确认",
}

# adapter 取值决定用哪个转换器
ADAPTER_LABELS = {
    "openai_compatible": "OpenAI 兼容协议",
    "gemini": "Google Gemini 原生协议",
    "anthropic": "Anthropic 原生协议",
}

PROVIDERS: List[dict] = [
    {
        "key": "deepseek",
        "name": "DeepSeek",
        "region": "中国",
        "adapter": "openai_compatible",
        "base_url": "https://api.deepseek.com/v1",
        "docs": "https://platform.deepseek.com/api-docs/",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "note": "按官方定价计费，无永久免费承诺",
    },
    {
        "key": "qwen",
        "name": "阿里云百炼 Qwen",
        "region": "中国",
        "adapter": "openai_compatible",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "docs": "https://help.aliyun.com/zh/model-studio/",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "note": "百炼的新用户免费额度以控制台实际显示为准",
    },
    {
        "key": "glm",
        "name": "智谱 GLM",
        "region": "中国",
        "adapter": "openai_compatible",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "docs": "https://bigmodel.cn/dev/api",
        "models": ["glm-4-flash", "glm-4-plus", "glm-4v-flash"],
        "note": "部分轻量型号有免费额度，是否收费以控制台为准",
    },
    {
        "key": "kimi",
        "name": "Moonshot Kimi",
        "region": "中国",
        "adapter": "openai_compatible",
        "base_url": "https://api.moonshot.cn/v1",
        "docs": "https://platform.moonshot.cn/docs/",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k"],
        "note": "按 token 计费",
    },
    {
        "key": "minimax",
        "name": "MiniMax",
        "region": "中国",
        "adapter": "openai_compatible",
        "base_url": "https://api.minimax.chat/v1",
        "docs": "https://platform.minimaxi.com/document",
        "models": ["MiniMax-Text-01"],
        "note": "部分接口需要 GroupId，可在自定义请求头补充",
    },
    {
        "key": "openai",
        "name": "OpenAI",
        "region": "国际",
        "adapter": "openai_compatible",
        "base_url": "https://api.openai.com/v1",
        "docs": "https://platform.openai.com/docs/api-reference",
        "models": ["gpt-4o-mini", "gpt-4o"],
        "note": "按 token 计费，无免费额度",
    },
    {
        "key": "gemini",
        "name": "Google Gemini",
        "region": "国际",
        "adapter": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "docs": "https://ai.google.dev/docs",
        "models": ["gemini-2.0-flash", "gemini-1.5-flash"],
        "note": "免费额度与地区限制以 Google 官方为准",
    },
    {
        "key": "anthropic",
        "name": "Anthropic Claude",
        "region": "国际",
        "adapter": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "docs": "https://docs.anthropic.com/",
        "models": ["claude-3-5-sonnet-20241022", "claude-3-5-haiku-20241022"],
        "note": "按 token 计费",
    },
    {
        "key": "groq",
        "name": "Groq",
        "region": "国际",
        "adapter": "openai_compatible",
        "base_url": "https://api.groq.com/openai/v1",
        "docs": "https://console.groq.com/docs",
        "models": ["llama-3.3-70b-versatile"],
        "note": "有免费速率额度，是否持续提供以官方为准",
    },
    {
        "key": "openrouter",
        "name": "OpenRouter",
        "region": "国际",
        "adapter": "openai_compatible",
        "base_url": "https://openrouter.ai/api/v1",
        "docs": "https://openrouter.ai/docs",
        "models": ["openrouter/auto"],
        "note": "聚合网关，费用由具体路由到的上游模型决定",
    },
    {
        "key": "ollama",
        "name": "自建 Ollama / 本地模型",
        "region": "本地",
        "adapter": "openai_compatible",
        "base_url": "http://127.0.0.1:11434/v1",
        "docs": "https://github.com/ollama/ollama/blob/main/docs/openai.md",
        "models": ["qwen2.5:7b", "llama3.1:8b"],
        "note": "受控本地部署，需要在服务端打开 AI_ALLOW_PRIVATE_ENDPOINTS=1",
    },
    {
        "key": "custom",
        "name": "自定义服务商（OpenAI 兼容）",
        "region": "自定义",
        "adapter": "openai_compatible",
        "base_url": "",
        "docs": "",
        "models": [],
        "note": "适合兼容 /chat/completions 的自建或第三方网关",
    },
]

PROVIDER_MAP: Dict[str, dict] = {item["key"]: item for item in PROVIDERS}


def provider_meta(key: str) -> Optional[dict]:
    return PROVIDER_MAP.get(key)


# ---------------- 任务清单 ----------------
# capability：任务要求的能力；allow_tools：是否允许调用 ERP 工具；
# allow_fallback：是否允许切备用；timeout 为单次调用上限（秒）
TASKS: List[dict] = [
    {
        "task_key": "ai.chat",
        "label": "AI 经营问答",
        "description": "自然语言查数据、要建议、生成单据草稿",
        "capability": "text",
        "allow_tools": True,
        "allow_fallback": True,
        "timeout": 45.0,
    },
    {
        "task_key": "ai.insight",
        "label": "经营洞察解读",
        "description": "解释库存、滞销、客户流失等洞察结论",
        "capability": "text",
        "allow_tools": False,
        "allow_fallback": True,
        "timeout": 30.0,
    },
    {
        "task_key": "ai.forecast.explain",
        "label": "预测结果解释",
        "description": "解释 ERP 预测结果，不生成预测数字",
        "capability": "text",
        "allow_tools": False,
        "allow_fallback": True,
        "timeout": 30.0,
    },
    {
        "task_key": "ai.doc.classify",
        "label": "文档智能分类",
        "description": "Word / Excel / CSV 片段的模块归类",
        "capability": "structured_output",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 45.0,
    },
    {
        "task_key": "ai.doc.map",
        "label": "文档字段映射",
        "description": "表格表头到 ERP 字段的智能映射",
        "capability": "structured_output",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 45.0,
    },
    {
        "task_key": "ai.vision.ocr",
        "label": "单据图片识别",
        "description": "入库单/送货单照片结构化识别",
        "capability": "image_input",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 60.0,
    },
    {
        "task_key": "ai.production.explain",
        "label": "排程与交期解释",
        "description": "解释排程结果与交期变化原因",
        "capability": "text",
        "allow_tools": False,
        "allow_fallback": True,
        "timeout": 30.0,
    },
    {
        "task_key": "ai.production.anomaly",
        "label": "生产异常分析",
        "description": "汇总超领、缺料、停机等异常原因",
        "capability": "text",
        "allow_tools": False,
        "allow_fallback": True,
        "timeout": 30.0,
    },
    {
        "task_key": "ai.automation",
        "label": "AI 自动化任务",
        "description": "按规则生成自动化建议，经工具权限校验后执行",
        "capability": "text",
        "allow_tools": True,
        "allow_fallback": False,
        "timeout": 45.0,
    },
    {
        "task_key": "ai.order.kind",
        "label": "客户订单文件分类",
        "description": "判断上传文件是采购订单、询价、报价、修改或取消通知",
        "capability": "structured_output",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 40.0,
    },
    {
        "task_key": "ai.order.extract",
        "label": "客户订单字段提取",
        "description": "从文本片段补全客户、订单号、日期等表头字段（不编造）",
        "capability": "structured_output",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 60.0,
    },
    {
        "task_key": "ai.autonomous.plan",
        "label": "自动任务规划",
        "description": "把业务目标拆成可执行步骤，仅规划不直接写库",
        "capability": "structured_output",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 60.0,
    },
    {
        "task_key": "ai.view.config",
        "label": "视图与打印模板草稿",
        "description": "把自然语言需求转成页面视图/打印模板草稿，只选已授权字段且不直接写库",
        "capability": "structured_output",
        "allow_tools": False,
        "allow_fallback": False,
        "timeout": 60.0,
    },
]

TASK_MAP: Dict[str, dict] = {item["task_key"]: item for item in TASKS}


def task_meta(key: str) -> Optional[dict]:
    return TASK_MAP.get(key)


def task_choices() -> List[Tuple[str, str]]:
    return [(item["task_key"], item["label"]) for item in TASKS]
