"""全局搜索：分组、跳转参数与权限过滤。"""
from __future__ import annotations

from app.models import ProductionOrder, StockBalance


def _group(result: dict, key: str):
    return next((item for item in result["groups"] if item["key"] == key), None)


def test_empty_keyword_returns_no_groups(api):
    response = api.client.get("/api/search", params={"q": "   "})
    assert response.status_code == 200
    assert response.json()["groups"] == []


def test_search_matches_product_and_batch_with_jump_params(api):
    db = api.session()
    try:
        db.add(
            StockBalance(
                product_id=api.product_id,
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                quantity=3,
                batch_no="BATCH-2026-A01",
            )
        )
        db.commit()
    finally:
        db.close()

    result = api.client.get("/api/search", params={"q": "BATCH-2026"}).json()
    batches = _group(result, "batches")
    assert batches is not None
    assert batches["items"][0]["path"] == "/batch-trace"
    assert batches["items"][0]["query"]["batch_no"] == "BATCH-2026-A01"

    products = _group(api.client.get("/api/search", params={"q": "SKU-1001"}).json(), "products")
    assert products is not None
    assert products["items"][0]["query"]["keyword"] == "SKU-1001"


def test_search_matches_production_order(api):
    db = api.session()
    try:
        db.add(
            ProductionOrder(
                order_no="MO-20261213-001",
                product_id=api.product_id,
                quantity=10,
                warehouse_id=api.warehouse_id,
                status="released",
            )
        )
        db.commit()
    finally:
        db.close()

    result = api.client.get("/api/search", params={"q": "MO-20261213"}).json()
    production = _group(result, "production")
    assert production is not None
    item = production["items"][0]
    assert item["path"] == "/production"
    assert item["query"]["keyword"] == "MO-20261213-001"
    assert "已下达" in item["subtitle"]


def test_search_respects_permissions(api):
    sales_headers = {"Authorization": f"Bearer {api.sales_token}"}
    result = api.client.get(
        "/api/search", params={"q": "MO-2026"}, headers=sales_headers
    ).json()
    assert _group(result, "production") is None
