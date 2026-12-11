"""单据识别场景验收：多页合并、低清晰度、字段缺失、多币种/含税、只产出草稿。

重要说明：本环境没有配置视觉模型 Key，**真实图片识别无法执行**（调用外部视觉模型）。
这里通过替换 `vision._call_model`（外部模型调用边界）注入不同形态的模型返回，
验证「识别结果的归一化、金额核对、候选匹配、告警与留痕」逻辑；
不把固定文本当成"真实 OCR 识别成功"。
"""
from __future__ import annotations

import io
import json

import pytest
from PIL import Image
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models import InboundOrder, Product, Supplier
from app.services import vision


def png(size=(240, 120)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


def page(**data) -> str:
    return json.dumps(data, ensure_ascii=False)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'ocr.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    session.add_all(
        [
            Supplier(name="华东五金厂"),
            Product(sku="P-001", name="内六角螺栓", product_type="raw_material", unit="个", cost_price=1, sale_price=2,
                    stock_qty=0, safety_stock=0),
        ]
    )
    session.commit()
    # 视觉模型可用性开关与外部调用边界
    monkeypatch.setattr(settings, "VISION_API_KEY", "test-key", raising=False)
    yield session
    session.close()


def test_multi_page_merge_and_total_from_last_page(db, monkeypatch):
    pages = [
        page(supplier_name="华东五金厂", doc_no="RK-001", items=[
            {"name": "内六角螺栓", "quantity": 10, "unit_price": 1.5, "amount": 15}
        ]),
        page(items=[
            {"name": "内六角螺栓", "quantity": 20, "unit_price": 1.5, "amount": 30}
        ], total_amount=45),
    ]
    monkeypatch.setattr(vision, "_call_model", lambda data, mime, prompt: pages.pop(0))

    result = vision.recognize_images(db, [(png(), "p1.png"), (png(), "p2.png")], "inbound")

    assert [item["line_no"] for item in result["items"]] == [1, 2]
    assert result["total_amount"] == 45
    assert result["total_check"]["ok"] is True
    assert len(result["pages"]) == 2
    assert result["doc_no"] == "RK-001"
    assert result["supplier_name"] == "华东五金厂"


def test_low_quality_and_unmatched_fields_are_flagged(db, monkeypatch):
    monkeypatch.setattr(
        vision,
        "_call_model",
        lambda data, mime, prompt: page(
            supplier_name="华东五金厂",
            doc_no="RK-002",
            items=[{"name": "手写模糊品名XYZ", "quantity": 3, "unit_price": 2, "amount": 6}],
            total_amount=6,
            uncertain=["doc_no", "total_amount"],
        ),
    )

    result = vision.recognize_images(db, [(png(), "low.jpg")], "inbound")

    assert result["items"][0]["match_status"] in ("unmatched", "suggested")
    assert result["items"][0]["product_id"] is None
    assert any("字迹不清晰" in warning for warning in result["warnings"])
    assert any("未自动匹配到商品" in warning for warning in result["warnings"])


def test_item_name_differs_from_sku_still_offers_candidates(db, monkeypatch):
    monkeypatch.setattr(
        vision,
        "_call_model",
        lambda data, mime, prompt: page(
            supplier_name="华东五金厂",
            items=[{"name": "螺栓", "sku": "P-001", "quantity": 5, "unit_price": 1.5, "amount": 7.5}],
            total_amount=7.5,
        ),
    )
    result = vision.recognize_images(db, [(png(), "x.png")], "inbound")
    item = result["items"][0]
    assert item["product_sku"] == "P-001"
    assert item["match_status"] == "matched"
    assert item["product_id"] is not None


def test_unreadable_page_returns_502_and_creates_no_draft(db, monkeypatch):
    monkeypatch.setattr(vision, "_call_model", lambda data, mime, prompt: "抱歉，图片太模糊")
    before = db.scalar(select(func.count()).select_from(InboundOrder))

    with pytest.raises(vision.HTTPException) as excinfo:
        vision.recognize_images(db, [(png(), "blur.png")], "inbound")

    assert excinfo.value.status_code == 502
    assert "未能从图片中识别出有效单据" in excinfo.value.detail
    assert db.scalar(select(func.count()).select_from(InboundOrder)) == before


def test_tax_inclusive_total_mismatch_is_warned(db, monkeypatch):
    # 单据合计含税 56.5，明细不含税 50 → 必须给出差异提醒，不能静默接受
    monkeypatch.setattr(
        vision,
        "_call_model",
        lambda data, mime, prompt: page(
            supplier_name="华东五金厂",
            items=[{"name": "内六角螺栓", "quantity": 25, "unit_price": 2, "amount": 50}],
            total_amount=56.5,
        ),
    )
    result = vision.recognize_images(db, [(png(), "tax.png")], "inbound")
    assert result["total_check"]["ok"] is False
    assert result["total_check"]["diff"] == 6.5
    assert any("相差" in warning for warning in result["warnings"])
    # 识别结果只是草稿数据，尚未写入任何单据
    assert db.scalar(select(func.count()).select_from(InboundOrder)) == 0


def test_recognition_requires_vision_key(db, monkeypatch):
    monkeypatch.setattr(settings, "VISION_API_KEY", "", raising=False)
    monkeypatch.setattr(settings, "LLM_API_KEY", "", raising=False)
    with pytest.raises(vision.HTTPException) as excinfo:
        vision.recognize_images(db, [(png(), "a.png")], "inbound")
    assert excinfo.value.status_code == 400
    assert "未配置视觉模型 Key" in excinfo.value.detail
