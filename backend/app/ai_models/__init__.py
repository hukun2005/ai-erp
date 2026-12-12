"""AI 模型接入中心：供应商无关的模型接入、能力探测、任务路由与费用控制。

模块划分：
- crypto：API Key 加密与脱敏
- ssrf：自定义 Base URL 的 SSRF 防护
- catalog：内置服务商目录、能力清单与任务清单（可扩展数据，不写死在业务逻辑里）
- adapters：Provider Adapter（OpenAI 兼容 / Gemini / Anthropic）
- capabilities：真实能力探测
- service：配置 CRUD、连接测试、用量与预算统计
- router：统一 AI 任务路由、主备切换、调用留痕
"""
