"""真实能力探测。

原则：只写「测过的结论」。探测失败 ≠ 不支持，所以状态分成四种：
SUPPORTED / UNSUPPORTED / UNKNOWN / FAILED。

探测顺序有讲究：先跑文本，如果连鉴权或额度都过不了，就没有必要继续打后面的
接口（会给客户账户制造无意义的失败请求），剩余能力统一标记 FAILED 并写明原因。
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import adapters

# 1×1 透明 PNG：体积最小，能验证「是否接受图片输入」
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
DATA_URI = "data:image/png;base64," + base64.b64encode(TINY_PNG).decode("ascii")

SUPPORTED = "SUPPORTED"
UNSUPPORTED = "UNSUPPORTED"
UNKNOWN = "UNKNOWN"
FAILED = "FAILED"


@dataclass
class Target:
    """一次调用需要的全部连接信息（已解密）。"""

    model_id: str
    adapter: str
    base_url: str
    api_key: str
    extra_headers: Dict[str, str] = field(default_factory=dict)
    timeout: float = 45.0
    max_output_tokens: int = 512


@dataclass
class ProbeResult:
    capability: str
    status: str
    detail: str = ""
    latency_ms: int = 0


def _chat(
    target: Target,
    transport,
    messages: List[dict],
    *,
    tools: Optional[List[dict]] = None,
    json_mode: bool = False,
    tool_choice: str = "auto",
    max_tokens: int = 0,
) -> adapters.Reply:
    """执行一次真实调用，失败统一转成 Reply（不抛异常，方便逐项判定）。"""
    adapter = adapters.get_adapter(target.adapter)
    url = adapter.chat_endpoint(target.base_url, target.model_id)
    headers = adapter.chat_headers(target.api_key, target.extra_headers)
    payload = adapter.build_chat_payload(
        target.model_id,
        messages,
        tools,
        tool_choice,
        0.1,
        max_tokens or target.max_output_tokens,
        json_mode,
        False,
    )
    started = time.perf_counter()
    try:
        response = transport.post(url, headers, payload, target.timeout)
    except adapters.TransportError as exc:
        latency = int((time.perf_counter() - started) * 1000)
        return adapters.Reply(
            ok=False, error_kind=exc.kind, error=exc.message, latency_ms=latency
        )
    reply = adapter.parse_chat(response.body, response.status_code, response.text)
    reply.latency_ms = response.latency_ms or int((time.perf_counter() - started) * 1000)
    return reply


def _describe(reply: adapters.Reply) -> str:
    if reply.ok:
        return ""
    return (reply.error or "调用失败")[:200]


def _probe_text(target: Target, transport) -> ProbeResult:
    reply = _chat(
        target,
        transport,
        [{"role": "user", "content": "这是连通性测试，请只回复：OK"}],
        max_tokens=16,
    )
    if reply.ok and reply.content.strip():
        return ProbeResult("text", SUPPORTED, f"模型已返回内容（{reply.latency_ms}ms）", reply.latency_ms)
    if reply.ok:
        return ProbeResult("text", FAILED, "接口返回成功但没有内容", reply.latency_ms)
    return ProbeResult("text", FAILED, _describe(reply), reply.latency_ms)


def _probe_multi_turn(target: Target, transport) -> ProbeResult:
    reply = _chat(
        target,
        transport,
        [
            {"role": "user", "content": "记住数字 7，只回复：收到"},
            {"role": "assistant", "content": "收到"},
            {"role": "user", "content": "刚才的数字加 1 是多少？只回复数字"},
        ],
        max_tokens=16,
    )
    if not reply.ok:
        return ProbeResult("multi_turn", FAILED, _describe(reply), reply.latency_ms)
    if "8" in reply.content:
        return ProbeResult("multi_turn", SUPPORTED, "多轮上下文保持正常", reply.latency_ms)
    return ProbeResult(
        "multi_turn", UNSUPPORTED, "多轮追问未得到预期结果，上下文可能不保留", reply.latency_ms
    )


def _probe_image(target: Target, transport) -> ProbeResult:
    reply = _chat(
        target,
        transport,
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "这张图片的主色调是什么？只回答一个词。"},
                    {"type": "image_url", "image_url": {"url": DATA_URI}},
                ],
            }
        ],
        max_tokens=20,
    )
    if reply.ok:
        return ProbeResult("image_input", SUPPORTED, "已成功接收图片", reply.latency_ms)
    if reply.error_kind in ("unsupported", "format", "not_found"):
        return ProbeResult("image_input", UNSUPPORTED, _describe(reply), reply.latency_ms)
    return ProbeResult("image_input", FAILED, _describe(reply), reply.latency_ms)


def _probe_structured(target: Target, transport) -> ProbeResult:
    reply = _chat(
        target,
        transport,
        [
            {
                "role": "user",
                "content": '只输出 JSON，不要解释：{"status":"ok","count":1}',
            }
        ],
        json_mode=True,
        max_tokens=64,
    )
    if not reply.ok:
        return ProbeResult("structured_output", FAILED, _describe(reply), reply.latency_ms)
    text = reply.content.strip()
    text = text[text.find("{"):] if "{" in text else text
    try:
        parsed = json.loads(text.rstrip("`").strip())
    except ValueError:
        return ProbeResult(
            "structured_output", UNSUPPORTED, "返回内容不是可解析的 JSON", reply.latency_ms
        )
    if isinstance(parsed, dict):
        return ProbeResult("structured_output", SUPPORTED, "返回 JSON 可解析", reply.latency_ms)
    return ProbeResult("structured_output", UNSUPPORTED, "JSON 结构不是对象", reply.latency_ms)


_PROBE_TOOL = [
    {
        "type": "function",
        "function": {
            "name": "ping_probe",
            "description": "连通性测试工具，收到指令时必须调用它",
            "parameters": {
                "type": "object",
                "properties": {"echo": {"type": "string", "description": "原样回传的文本"}},
                "required": ["echo"],
            },
        },
    }
]


def _probe_tools(target: Target, transport) -> ProbeResult:
    reply = _chat(
        target,
        transport,
        [{"role": "user", "content": "请调用 ping_probe，参数 echo 填 ok"}],
        tools=_PROBE_TOOL,
        max_tokens=200,
    )
    if not reply.ok:
        return ProbeResult("tool_calling", FAILED, _describe(reply), reply.latency_ms)
    if reply.tool_calls:
        name = ((reply.tool_calls[0].get("function") or {}).get("name")) or ""
        return ProbeResult("tool_calling", SUPPORTED, f"模型返回了工具调用：{name}", reply.latency_ms)
    return ProbeResult(
        "tool_calling", UNSUPPORTED, "模型未返回工具调用（只能用自然语言回答）", reply.latency_ms
    )


def _probe_long_context(target: Target, transport) -> ProbeResult:
    filler = "本段为上下文长度测试内容，不含结论。" * 160  # 约 4000 字
    reply = _chat(
        target,
        transport,
        [
            {
                "role": "user",
                "content": filler + "\n\n以上最后一句的第一个词是什么？只回答这个词。",
            }
        ],
        max_tokens=16,
    )
    if reply.ok:
        return ProbeResult("long_context", SUPPORTED, "已接受约 4K 字输入", reply.latency_ms)
    if reply.error_kind in ("format", "unsupported", "not_found"):
        return ProbeResult("long_context", UNSUPPORTED, _describe(reply), reply.latency_ms)
    return ProbeResult("long_context", FAILED, _describe(reply), reply.latency_ms)


def _probe_embedding(target: Target, transport) -> ProbeResult:
    adapter = adapters.get_adapter(target.adapter)
    request = adapter.embedding_request(target.base_url, target.model_id, "连通性测试")
    if request is None:
        return ProbeResult("embedding", UNKNOWN, "该协议未定义统一的向量接口，需人工确认")
    url, payload = request
    headers = adapter.chat_headers(target.api_key, target.extra_headers)
    started = time.perf_counter()
    try:
        response = transport.post(url, headers, payload, target.timeout)
    except adapters.TransportError as exc:
        return ProbeResult("embedding", FAILED, exc.message, int((time.perf_counter() - started) * 1000))
    if response.status_code == 200 and isinstance(response.body, dict):
        data = response.body.get("data")
        if isinstance(data, list) and data:
            vector = (data[0] or {}).get("embedding")
            if isinstance(vector, list) and vector:
                return ProbeResult("embedding", SUPPORTED, f"返回 {len(vector)} 维向量", response.latency_ms)
    if response.status_code in (400, 404, 405):
        return ProbeResult("embedding", UNSUPPORTED, "该模型未开放向量接口", response.latency_ms)
    return ProbeResult(
        "embedding",
        FAILED,
        adapters.classify_status(response.status_code, response.text),
        response.latency_ms,
    )


def _existing_capability_map(model_capabilities) -> Dict[str, str]:
    return {item.capability: item.status for item in (model_capabilities or [])}


def probe_all(
    target: Target,
    transport=None,
    capabilities: Optional[List[str]] = None,
) -> List[ProbeResult]:
    """按顺序探测能力；文本失败（鉴权/额度/网络）时其余项标记 FAILED 并停止。"""
    transport = transport or adapters.HttpxTransport()
    wanted = capabilities or [
        "text",
        "multi_turn",
        "structured_output",
        "tool_calling",
        "image_input",
        "long_context",
        "embedding",
        "streaming",
        "file_input",
        "error_handling",
    ]
    results: List[ProbeResult] = []
    if "text" in wanted:
        text_result = _probe_text(target, transport)
        results.append(text_result)
        if text_result.status != SUPPORTED:
            reason = f"文本连通测试未通过：{text_result.detail or '未知原因'}"
            for capability in wanted:
                if capability == "text":
                    continue
                if capability in ("file_input", "streaming"):
                    results.append(ProbeResult(capability, UNKNOWN, "依赖文本接口，未单独探测"))
                else:
                    results.append(ProbeResult(capability, FAILED, reason))
            return results

    runners = {
        "multi_turn": _probe_multi_turn,
        "structured_output": _probe_structured,
        "tool_calling": _probe_tools,
        "image_input": _probe_image,
        "long_context": _probe_long_context,
        "embedding": _probe_embedding,
    }
    for capability in wanted:
        if capability == "text":
            continue
        if capability == "file_input":
            results.append(
                ProbeResult(
                    "file_input",
                    UNKNOWN,
                    "各厂商文件接口差异大，未做自动探测；文档解析优先使用 ERP 本地组件",
                )
            )
            continue
        if capability == "streaming":
            results.append(
                ProbeResult(
                    "streaming",
                    UNKNOWN,
                    "当前以非流式调用为主，未把流式作为路由条件",
                )
            )
            continue
        if capability == "error_handling":
            results.append(
                ProbeResult(
                    "error_handling",
                    UNKNOWN,
                    "错误分类在调用链路中实时判定（超时/限流/额度/鉴权），不做伪造错误探测",
                )
            )
            continue
        runner = runners.get(capability)
        if runner is None:
            results.append(ProbeResult(capability, UNKNOWN, "未定义探测方法"))
            continue
        results.append(runner(target, transport))

    # 文本通过但结构化输出失败时，文档类任务要降级到本地规则，这里标注出来
    return results


def status_map(results: List[ProbeResult]) -> Dict[str, str]:
    return {item.capability: item.status for item in results}
