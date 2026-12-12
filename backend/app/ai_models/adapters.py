"""Provider Adapter：把统一的请求转换成各厂商协议，再把响应转回统一结构。

上层（任务路由、AI 服务）只认识「中性消息 + 中性结果」，不直接依赖任何厂商的
字段名。新增一家服务商时，只需要增加一个 Adapter 和在 catalog 里补一条记录。

已适配协议：
- openai_compatible：OpenAI / DeepSeek / Qwen(百炼兼容模式) / GLM / Kimi / MiniMax /
  Groq / OpenRouter / 自建兼容网关
- gemini：Google Gemini 原生 generateContent
- anthropic：Anthropic Messages API
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

DEFAULT_TIMEOUT = 45.0


# ---------------- 传输层 ----------------
class TransportError(Exception):
    """连接层失败（超时 / 网络不可达），此时没有 HTTP 状态码。"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class TransportResponse:
    status_code: int
    body: Optional[dict]
    text: str = ""
    latency_ms: int = 0


class HttpxTransport:
    """真实 HTTP 传输：关闭重定向跟随，避免被 302 带去内网地址。"""

    def __init__(self, trust_env: bool = False):
        self.trust_env = trust_env

    def post(
        self, url: str, headers: Dict[str, str], payload: dict, timeout: float
    ) -> TransportResponse:
        started = time.perf_counter()
        try:
            with httpx.Client(
                timeout=timeout, follow_redirects=False, trust_env=self.trust_env
            ) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise TransportError("timeout", f"请求超时（{timeout:.0f}s）") from exc
        except httpx.HTTPError as exc:
            raise TransportError("network", f"网络连接失败：{type(exc).__name__}") from exc
        latency = int((time.perf_counter() - started) * 1000)
        text = response.text or ""
        body = None
        try:
            body = response.json() if text else None
        except ValueError:
            body = None
        return TransportResponse(
            status_code=response.status_code, body=body, text=text[:2000], latency_ms=latency
        )


# ---------------- 统一结果 ----------------
@dataclass
class Reply:
    """一次模型调用的统一结果。ok=False 时 error_kind 说明失败性质（决定能否切备用）。"""

    ok: bool
    content: str = ""
    tool_calls: List[dict] = field(default_factory=list)
    usage: Dict[str, int] = field(default_factory=dict)
    finish_reason: str = ""
    error_kind: str = ""
    error: str = ""
    status_code: int = 0
    latency_ms: int = 0


# 可重试 / 可切换备用的错误：服务故障类
SERVICE_ERRORS = {"timeout", "network", "server", "rate_limit"}
# 明确不可自动切换的错误：费用、授权、能力、模型不存在
BLOCKING_ERRORS = {"auth", "quota", "not_found", "unsupported", "format"}


def classify_status(status_code: int, text: str) -> str:
    """把 HTTP 状态码归一到错误类型；挑不到就按服务端错误处理（保守）。"""
    snippet = (text or "").lower()
    if status_code in (401, 403):
        return "auth"
    if status_code == 402:
        return "quota"
    if status_code == 429:
        if any(word in snippet for word in ("quota", "balance", "insufficient", "exceeded")):
            return "quota"
        return "rate_limit"
    if status_code == 404:
        return "not_found"
    if status_code == 400:
        if any(word in snippet for word in ("image", "vision", "multimodal")):
            return "unsupported"
        if any(word in snippet for word in ("insufficient", "balance", "quota", "arrear")):
            return "quota"
        return "format"
    if status_code == 413:
        return "unsupported"
    if status_code >= 500:
        return "server"
    return "server"


def _error_text(body: Optional[dict], text: str) -> str:
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("type") or ""
            if message:
                return str(message)[:300]
        if isinstance(error, str) and error:
            return error[:300]
        for key in ("message", "detail", "msg"):
            if body.get(key):
                return str(body[key])[:300]
    return (text or "").strip()[:300]


def _as_obj(raw: Any) -> dict:
    """工具参数可能是 JSON 字符串或 dict，统一成 dict。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _split_data_uri(value: str) -> Tuple[str, str]:
    """data:image/png;base64,xxxx → (mime, base64)。"""
    if not value or not value.startswith("data:") or "," not in value:
        return "", ""
    header, _, payload = value.partition(",")
    mime = header[5:].split(";")[0] or "image/png"
    return mime, payload


# ---------------- Adapter ----------------
class BaseAdapter:
    key = "base"
    label = ""
    supports_embedding = False
    supports_stream = False

    def chat_endpoint(self, base_url: str, model: str) -> str:
        raise NotImplementedError

    def chat_headers(self, api_key: str, extra: Optional[dict]) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        for key, value in (extra or {}).items():
            if isinstance(key, str) and isinstance(value, str):
                headers[key] = value[:200]
        return headers

    def build_chat_payload(
        self,
        model: str,
        messages: List[dict],
        tools: Optional[List[dict]],
        tool_choice: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
        stream: bool,
    ) -> dict:
        raise NotImplementedError

    def parse_chat(self, body: Optional[dict], status_code: int, text: str) -> Reply:
        raise NotImplementedError

    def embedding_request(
        self, base_url: str, model: str, text: str
    ) -> Optional[Tuple[str, dict]]:
        return None


class OpenAICompatAdapter(BaseAdapter):
    key = "openai_compatible"
    label = "OpenAI 兼容协议"
    supports_embedding = True
    supports_stream = True

    def chat_endpoint(self, base_url: str, model: str) -> str:
        return base_url.rstrip("/") + "/chat/completions"

    def build_chat_payload(
        self,
        model: str,
        messages: List[dict],
        tools: Optional[List[dict]],
        tool_choice: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
        stream: bool,
    ) -> dict:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream"] = True
        return payload

    def parse_chat(self, body: Optional[dict], status_code: int, text: str) -> Reply:
        if status_code >= 400 or not isinstance(body, dict):
            kind = classify_status(status_code, text)
            return Reply(ok=False, error_kind=kind, error=_error_text(body, text), status_code=status_code)
        choices = body.get("choices") or []
        message = (choices[0] if choices else {}).get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "") for part in content if isinstance(part, dict)
            )
        usage = body.get("usage") or {}
        return Reply(
            ok=True,
            content=str(content or ""),
            tool_calls=[call for call in (message.get("tool_calls") or []) if isinstance(call, dict)],
            usage={
                "input_tokens": int(usage.get("prompt_tokens") or 0),
                "output_tokens": int(usage.get("completion_tokens") or 0),
            },
            finish_reason=str((choices[0] if choices else {}).get("finish_reason") or ""),
        )

    def embedding_request(self, base_url: str, model: str, text: str) -> Optional[Tuple[str, dict]]:
        return (
            base_url.rstrip("/") + "/embeddings",
            {"model": model, "input": text},
        )


class GeminiAdapter(BaseAdapter):
    """Gemini 原生协议：systemInstruction + contents + functionDeclarations。"""

    key = "gemini"
    label = "Google Gemini 原生协议"

    def chat_endpoint(self, base_url: str, model: str) -> str:
        return base_url.rstrip("/") + f"/models/{model}:generateContent"

    def chat_headers(self, api_key: str, extra: Optional[dict]) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["x-goog-api-key"] = api_key
        for key, value in (extra or {}).items():
            if isinstance(key, str) and isinstance(value, str):
                headers[key] = value[:200]
        return headers

    @staticmethod
    def _parts(content: Any) -> List[dict]:
        if isinstance(content, str):
            return [{"text": content}] if content else []
        parts: List[dict] = []
        for item in content or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                text = item.get("text") or ""
                if text:
                    parts.append({"text": str(text)})
            elif item.get("type") == "image_url":
                url = ((item.get("image_url") or {}).get("url") or "")
                mime, data = _split_data_uri(url)
                if mime and data:
                    parts.append({"inlineData": {"mimeType": mime, "data": data}})
        return parts

    def build_chat_payload(
        self,
        model: str,
        messages: List[dict],
        tools: Optional[List[dict]],
        tool_choice: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
        stream: bool,
    ) -> dict:
        system_parts: List[dict] = []
        contents: List[dict] = []
        call_names: Dict[str, str] = {}
        for message in messages:
            role = message.get("role")
            content = message.get("content")
            if role == "system":
                text = content if isinstance(content, str) else ""
                if text:
                    system_parts.append({"text": text})
            elif role == "tool":
                name = call_names.get(str(message.get("tool_call_id") or ""), "") or message.get("name") or "tool"
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": name,
                                    "response": {"result": _as_obj(content) or {"raw": str(content)[:4000]}},
                                }
                            }
                        ],
                    }
                )
            elif role == "assistant":
                parts: List[dict] = []
                if isinstance(content, str) and content:
                    parts.append({"text": content})
                for call in message.get("tool_calls") or []:
                    if not isinstance(call, dict):
                        continue
                    function = call.get("function") or {}
                    name = str(function.get("name") or "")
                    call_names[str(call.get("id") or "")] = name
                    parts.append(
                        {"functionCall": {"name": name, "args": _as_obj(function.get("arguments"))}}
                    )
                if parts:
                    contents.append({"role": "model", "parts": parts})
            else:
                parts = self._parts(content)
                if parts:
                    contents.append({"role": "user", "parts": parts})

        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        if max_tokens:
            payload["generationConfig"]["maxOutputTokens"] = max_tokens
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}
        # Gemini 没有 tool_choice=none，等价做法是不下发工具定义
        if tools and tool_choice != "none":
            declarations = []
            for tool in tools:
                function = tool.get("function") or {}
                declarations.append(
                    {
                        "name": function.get("name"),
                        "description": function.get("description") or "",
                        "parameters": function.get("parameters") or {"type": "object", "properties": {}},
                    }
                )
            payload["tools"] = [{"functionDeclarations": declarations}]
        return payload

    def parse_chat(self, body: Optional[dict], status_code: int, text: str) -> Reply:
        if status_code >= 400 or not isinstance(body, dict):
            kind = classify_status(status_code, text)
            return Reply(ok=False, error_kind=kind, error=_error_text(body, text), status_code=status_code)
        candidates = body.get("candidates") or []
        parts = (((candidates[0] if candidates else {}).get("content") or {}).get("parts")) or []
        texts: List[str] = []
        tool_calls: List[dict] = []
        for index, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if part.get("text"):
                texts.append(str(part["text"]))
            call = part.get("functionCall")
            if isinstance(call, dict) and call.get("name"):
                tool_calls.append(
                    {
                        "id": f"gemini-{index}",
                        "type": "function",
                        "function": {
                            "name": call.get("name"),
                            "arguments": json.dumps(call.get("args") or {}, ensure_ascii=False),
                        },
                    }
                )
        usage = body.get("usageMetadata") or {}
        return Reply(
            ok=True,
            content="".join(texts),
            tool_calls=tool_calls,
            usage={
                "input_tokens": int(usage.get("promptTokenCount") or 0),
                "output_tokens": int(usage.get("candidatesTokenCount") or 0),
            },
            finish_reason=str((candidates[0] if candidates else {}).get("finishReason") or ""),
        )


class AnthropicAdapter(BaseAdapter):
    """Anthropic Messages API：system 独立字段，图片走 base64 source。"""

    key = "anthropic"
    label = "Anthropic 原生协议"

    def chat_endpoint(self, base_url: str, model: str) -> str:
        return base_url.rstrip("/") + "/messages"

    def chat_headers(self, api_key: str, extra: Optional[dict]) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if api_key:
            headers["x-api-key"] = api_key
        for key, value in (extra or {}).items():
            if isinstance(key, str) and isinstance(value, str):
                headers[key] = value[:200]
        return headers

    @staticmethod
    def _content_blocks(content: Any) -> List[dict]:
        if isinstance(content, str):
            return [{"type": "text", "text": content}] if content else []
        blocks: List[dict] = []
        for item in content or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and item.get("text"):
                blocks.append({"type": "text", "text": str(item["text"])})
            elif item.get("type") == "image_url":
                url = ((item.get("image_url") or {}).get("url") or "")
                mime, data = _split_data_uri(url)
                if mime and data:
                    blocks.append(
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": mime, "data": data},
                        }
                    )
        return blocks

    def build_chat_payload(
        self,
        model: str,
        messages: List[dict],
        tools: Optional[List[dict]],
        tool_choice: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
        stream: bool,
    ) -> dict:
        system_chunks: List[str] = []
        converted: List[dict] = []
        call_names: Dict[str, str] = {}
        for message in messages:
            role = message.get("role")
            content = message.get("content")
            if role == "system":
                if isinstance(content, str) and content:
                    system_chunks.append(content)
            elif role == "tool":
                name = call_names.get(str(message.get("tool_call_id") or ""), "") or "tool"
                block = {
                    "type": "tool_result",
                    "tool_use_id": str(message.get("tool_call_id") or ""),
                    "content": str(content or "")[:8000],
                }
                if converted and converted[-1].get("role") == "user" and converted[-1].get("_tool"):
                    converted[-1]["content"].append(block)
                else:
                    converted.append({"role": "user", "content": [block], "_tool": True})
            elif role == "assistant":
                blocks: List[dict] = []
                if isinstance(content, str) and content:
                    blocks.append({"type": "text", "text": content})
                for call in message.get("tool_calls") or []:
                    if not isinstance(call, dict):
                        continue
                    function = call.get("function") or {}
                    call_id = str(call.get("id") or "")
                    call_names[call_id] = str(function.get("name") or "")
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call_id or f"tool-{len(blocks)}",
                            "name": function.get("name") or "",
                            "input": _as_obj(function.get("arguments")),
                        }
                    )
                if blocks:
                    converted.append({"role": "assistant", "content": blocks})
            else:
                blocks = self._content_blocks(content)
                if blocks:
                    converted.append({"role": "user", "content": blocks})

        # 相邻同角色消息合并（Anthropic 要求 user / assistant 交替）
        merged: List[dict] = []
        for message in converted:
            item = {"role": message["role"], "content": message["content"]}
            if merged and merged[-1]["role"] == item["role"]:
                merged[-1]["content"].extend(item["content"])
            else:
                merged.append(item)

        payload: Dict[str, Any] = {
            "model": model,
            "messages": merged,
            "max_tokens": max_tokens or 1024,
            "temperature": temperature,
        }
        if system_chunks:
            payload["system"] = "\n\n".join(system_chunks)[:8000]
        if tools and tool_choice != "none":
            payload["tools"] = [
                {
                    "name": (tool.get("function") or {}).get("name"),
                    "description": (tool.get("function") or {}).get("description") or "",
                    "input_schema": (tool.get("function") or {}).get("parameters")
                    or {"type": "object", "properties": {}},
                }
                for tool in tools
            ]
        return payload

    def parse_chat(self, body: Optional[dict], status_code: int, text: str) -> Reply:
        if status_code >= 400 or not isinstance(body, dict):
            kind = classify_status(status_code, text)
            return Reply(ok=False, error_kind=kind, error=_error_text(body, text), status_code=status_code)
        blocks = body.get("content") or []
        texts: List[str] = []
        tool_calls: List[dict] = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    {
                        "id": str(block.get("id") or ""),
                        "type": "function",
                        "function": {
                            "name": str(block.get("name") or ""),
                            "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                        },
                    }
                )
        usage = body.get("usage") or {}
        return Reply(
            ok=True,
            content="".join(texts),
            tool_calls=tool_calls,
            usage={
                "input_tokens": int(usage.get("input_tokens") or 0),
                "output_tokens": int(usage.get("output_tokens") or 0),
            },
            finish_reason=str(body.get("stop_reason") or ""),
        )


ADAPTERS: Dict[str, BaseAdapter] = {
    "openai_compatible": OpenAICompatAdapter(),
    "gemini": GeminiAdapter(),
    "anthropic": AnthropicAdapter(),
}


def get_adapter(key: str) -> BaseAdapter:
    """未知适配器按 OpenAI 兼容处理，并在调用方记录告警（不静默假装成功）。"""
    return ADAPTERS.get((key or "").strip(), ADAPTERS["openai_compatible"])


def adapter_labels() -> Dict[str, str]:
    return {key: adapter.label for key, adapter in ADAPTERS.items()}
