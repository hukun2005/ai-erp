"""业务流程首页 2.2：节点数量、待办与异常均来自真实单据。"""
from __future__ import annotations


def _nodes(client):
    response = client.get("/api/workflow/overview")
    assert response.status_code == 200, response.text
    data = response.json()
    return {node["key"]: node for node in data["nodes"]}, data


def test_workflow_nodes_are_real_counts(api):
    client = api.client
    nodes, data = _nodes(client)
    assert list(nodes) == [
        "sales",
        "outbound",
        "purchase",
        "inbound",
        "production",
        "inventory",
        "bom",
        "ai",
    ]
    assert data["summary"]["pending_total"] >= 0
    baseline = data["summary"]["pending_total"]
    # 成品没有生效 BOM 时应被识别为异常
    assert nodes["bom"]["exceptions"][0]["value"] == 1

    purchase = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 6, "unit_price": 38.5}],
        },
    )
    assert purchase.status_code == 200, purchase.text
    inbound = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [{"product_id": api.material_id, "quantity": 2, "unit_price": 38.5}],
        },
    )
    assert inbound.status_code == 200, inbound.text

    nodes, data = _nodes(client)
    purchase_badges = {row["label"]: row["value"] for row in nodes["purchase"]["badges"]}
    assert purchase_badges["进行中"] == 1
    inbound_badges = {row["label"]: row["value"] for row in nodes["inbound"]["badges"]}
    assert inbound_badges["待入库"] == 1
    assert data["summary"]["pending_total"] >= baseline + 1
