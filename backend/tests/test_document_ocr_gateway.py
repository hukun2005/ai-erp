"""文档中心 OCR 必须优先走统一 AI 模型网关。"""
from __future__ import annotations

import json

import pytest
from PIL import Image

from app.ai_models import router as ai_task_router
from app.config import settings
from app.services.document_center import ocr


def _image():
    return Image.new("RGB", (40, 20), "white")


def test_ocr_uses_model_gateway_without_legacy_vision_key(monkeypatch):
    content = json.dumps(
        {
            "doc_type": "inbound",
            "raw_text": "入库单 RK-1",
            "fields": {"doc_no": "RK-1", "total_amount": "12.5"},
            "items": [{"name": "螺栓", "quantity": 5, "unit_price": 2.5, "amount": 12.5}],
            "confidence": {"doc_no": 0.9, "items": 0.8},
        },
        ensure_ascii=False,
    )
    calls = []

    def fake_run(task_key, payload, user=None, transport=None):
        calls.append((task_key, payload))
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(settings, "VISION_API_KEY", "", raising=False)
    monkeypatch.setattr(ai_task_router, "detached_available", lambda key: True)
    monkeypatch.setattr(ai_task_router, "run_openai_payload_detached", fake_run)

    text, fields, items = ocr._vision_recognize(_image())

    assert calls and calls[0][0] == "ai.vision.ocr"
    assert text == "入库单 RK-1"
    assert {field["key"] for field in fields} == {"doc_no", "total_amount"}
    assert items[0]["name"]["value"] == "螺栓"


def test_ocr_without_gateway_or_legacy_key_is_unsupported(monkeypatch):
    monkeypatch.setattr(settings, "VISION_API_KEY", "", raising=False)
    monkeypatch.setattr(ai_task_router, "detached_available", lambda key: False)

    with pytest.raises(RuntimeError, match="未配置视觉识别模型"):
        ocr._vision_recognize(_image())
