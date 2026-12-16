"""统一的环境兼容模型通道。

仅在客户尚未在 AI 模型接入中心配置可用模型时使用。所有旧模块的直连 `.env`
调用都必须经过这里，集中处理 Base URL、API Key、超时和请求构造，避免各页面
各自维护一套 HTTP 请求与密钥读取逻辑。
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from ..config import settings


@dataclass(frozen=True)
class LegacyChannel:
    name: str
    base_url: str
    api_key: str
    model: str
    timeout: float

    @property
    def url(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}


def channel_config(name: str = "llm") -> LegacyChannel:
    """读取 .env 模型通道；当前只有 llm 与 vision 两个兼容通道。"""
    if name == "vision":
        return LegacyChannel(
            name="vision",
            base_url=settings.VISION_BASE_URL,
            api_key=settings.VISION_API_KEY,
            model=settings.VISION_MODEL,
            timeout=settings.VISION_TIMEOUT_SECONDS,
        )
    if name == "llm":
        return LegacyChannel(
            name="llm",
            base_url=settings.LLM_BASE_URL,
            api_key=settings.LLM_API_KEY,
            model=settings.LLM_MODEL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
        )
    raise ValueError(f"未知模型兼容通道：{name}")


def post_chat(
    payload: dict,
    *,
    name: str = "llm",
    client: httpx.Client | None = None,
    client_factory=httpx.Client,
) -> httpx.Response:
    """向兼容 OpenAI 协议的 `.env` 通道发送一次请求，不做重试（由调用方决定）。"""
    config = channel_config(name)
    if client is not None:
        return client.post(config.url, headers=config.headers, json=payload)
    with client_factory(timeout=config.timeout) as http:
        return http.post(config.url, headers=config.headers, json=payload)
