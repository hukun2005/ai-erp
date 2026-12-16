"""统一 .env 模型兼容通道：URL、Key、超时只在网关层读取。"""
from __future__ import annotations

import pytest

from app.ai_models import legacy
from app.config import settings


class _Response:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": "ok"}}]}


class _Client:
    calls = []

    def __init__(self, timeout=None):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, headers=None, json=None):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": self.timeout})
        return _Response()


def test_legacy_llm_channel_reads_all_config_in_one_place(monkeypatch):
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://llm.example/v1/", raising=False)
    monkeypatch.setattr(settings, "LLM_API_KEY", "llm-key", raising=False)
    monkeypatch.setattr(settings, "LLM_TIMEOUT_SECONDS", 12.0, raising=False)
    _Client.calls = []

    response = legacy.post_chat({"messages": []}, name="llm", client_factory=_Client)

    assert response.status_code == 200
    call = _Client.calls[0]
    assert call["url"] == "https://llm.example/v1/chat/completions"
    assert call["headers"] == {"Authorization": "Bearer llm-key"}
    assert call["json"] == {"messages": []}
    assert call["timeout"] == 12.0


def test_legacy_vision_channel_uses_vision_config(monkeypatch):
    monkeypatch.setattr(settings, "VISION_BASE_URL", "https://vision.example/v1", raising=False)
    monkeypatch.setattr(settings, "VISION_API_KEY", "vision-key", raising=False)
    monkeypatch.setattr(settings, "VISION_TIMEOUT_SECONDS", 60.0, raising=False)
    _Client.calls = []

    legacy.post_chat({"messages": []}, name="vision", client_factory=_Client)

    call = _Client.calls[0]
    assert call["url"] == "https://vision.example/v1/chat/completions"
    assert call["headers"] == {"Authorization": "Bearer vision-key"}
    assert call["timeout"] == 60.0


def test_unknown_legacy_channel_is_rejected():
    with pytest.raises(ValueError, match="未知模型兼容通道"):
        legacy.channel_config("other")
