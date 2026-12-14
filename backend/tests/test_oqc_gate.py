"""OQC 出库质量控制：策略配置、服务端拦截、授权放行与审计。"""
from __future__ import annotations


def _set_mode(client, mode: str) -> None:
    response = client.put(
        "/api/settings",
        json={"cost_method": "moving_average", "oqc_enforce_mode": mode},
    )
    assert response.status_code == 200, response.text
    assert response.json()["oqc_enforce_mode"] == mode


def _order(client, api, quantity: int = 1) -> int:
    customer = client.post("/api/customers", json={"name": "OQC 客户"}).json()
    order = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": api.product_id, "quantity": quantity, "unit_price": 100.0}],
        },
    )
    assert order.status_code == 200, order.text
    order_id = order.json()["id"]
    assert client.post(f"/api/sales-orders/{order_id}/status", json={"action": "submit"}).status_code == 200
    assert client.post(f"/api/sales-orders/{order_id}/status", json={"action": "approve"}).status_code == 200
    return order_id


def _outbound(client, order_id: int) -> int:
    response = client.post("/api/outbounds", json={"sales_order_id": order_id})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _oqc_ids(api, outbound_id: int) -> list[int]:
    db = api.session()
    try:
        from app.models import QualityInspection

        rows = (
            db.query(QualityInspection)
            .filter(QualityInspection.kind == "oqc")
            .filter(QualityInspection.source_type == "outbound")
            .filter(QualityInspection.source_id == outbound_id)
            .all()
        )
        return [row.id for row in rows]
    finally:
        db.close()


def test_default_off_keeps_legacy_ship(api, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "SALES_SHIPPING_MODE", "outbound")
    client = api.client
    outbound_id = _outbound(client, _order(client, api))
    shipped = client.post(f"/api/outbounds/{outbound_id}/status", json={"action": "ship"})
    assert shipped.status_code == 200, shipped.text
    # 默认策略仍会创建 OQC 任务，但不阻断发货
    assert _oqc_ids(api, outbound_id)


def test_passed_mode_blocks_until_waived(api, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "SALES_SHIPPING_MODE", "outbound")
    client = api.client
    _set_mode(client, "passed")
    outbound_id = _outbound(client, _order(client, api))

    blocked = client.post(f"/api/outbounds/{outbound_id}/status", json={"action": "ship"})
    assert blocked.status_code == 409, blocked.text
    assert "OQC" in blocked.json()["detail"]

    ids = _oqc_ids(api, outbound_id)
    assert ids, "拦截时应已创建 OQC 检验任务并落库"

    # 普通销售角色无质量放行权限
    denied = api.client.post(
        f"/api/quality/inspections/{ids[0]}/waive",
        json={"reason": "越权尝试"},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403

    waived = client.post(
        f"/api/quality/inspections/{ids[0]}/waive",
        json={"reason": "客户急单，质量负责人授权放行"},
    )
    assert waived.status_code == 200, waived.text
    assert waived.json()["release_status"] == "waived"

    shipped = client.post(f"/api/outbounds/{outbound_id}/status", json={"action": "ship"})
    assert shipped.status_code == 200, shipped.text


def test_waive_requires_reason(api, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "SALES_SHIPPING_MODE", "outbound")
    client = api.client
    _set_mode(client, "inspected")
    outbound_id = _outbound(client, _order(client, api))
    blocked = client.post(f"/api/outbounds/{outbound_id}/status", json={"action": "ship"})
    assert blocked.status_code == 409, blocked.text
    ids = _oqc_ids(api, outbound_id)
    empty = client.post(f"/api/quality/inspections/{ids[0]}/waive", json={"reason": ""})
    assert empty.status_code == 422
