"""PR-05 BOM/生产闭环：领料幂等键、替代料覆盖、MRP 与 BOM 需求口径对拍。

所有用例都走真实 API 与业务服务，不直接改库存、BOM 行或幂等表。
"""
from __future__ import annotations


def _create_product(client, sku: str, name: str, *, product_type: str = "raw_material") -> int:
    created = client.post(
        "/api/products",
        json={
            "sku": sku,
            "name": name,
            "category": "五金",
            "product_type": product_type,
            "unit": "个",
            "cost_price": 5.0,
            "sale_price": 8.0,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _create_bom(client, product_id: int, items: list, **extra):
    payload = {"product_id": product_id, "name": "PR-05 测试 BOM", "items": items}
    payload.update(extra)
    response = client.post("/api/boms", json=payload)
    return response


def _approve(client, bom_id: int):
    submitted = client.post(f"/api/boms/{bom_id}/audit", json={"action": "submit"})
    assert submitted.status_code == 200, submitted.text
    approved = client.post(f"/api/boms/{bom_id}/audit", json={"action": "approve"})
    assert approved.status_code == 200, approved.text
    return approved.json()


def _active_bom(client, product_id: int, items: list, **extra) -> dict:
    created = _create_bom(client, product_id, items, **extra)
    assert created.status_code == 200, created.text
    bom = created.json()
    _approve(client, bom["id"])
    detail = client.get(f"/api/boms/{bom['id']}")
    assert detail.status_code == 200, detail.text
    return detail.json()


def _inbound(client, api, product_id: int, quantity: float):
    created = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": 5.0}],
        },
    )
    assert created.status_code == 200, created.text
    confirmed = client.post(
        f"/api/inbounds/{created.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _stock_qty(client, product_id: int) -> int:
    detail = client.get(f"/api/inventory/stock/{product_id}")
    assert detail.status_code == 200, detail.text
    return int(detail.json()["distribution"][0]["quantity"]) if detail.json()["distribution"] else 0


def _released_order(client, api, bom_id: int, quantity: int) -> dict:
    created = client.post(
        "/api/production-orders",
        json={
            "product_id": api.product_id,
            "bom_id": bom_id,
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
        },
    )
    assert created.status_code == 200, created.text
    order = created.json()
    released = client.post(
        f"/api/production-orders/{order['id']}/status", json={"action": "release"}
    )
    assert released.status_code == 200, released.text
    return released.json()


def test_issue_idempotency_key_deducts_once(api):
    client = api.client
    _inbound(client, api, api.material_id, 10)
    bom = _active_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 2}])
    order = _released_order(client, api, bom["id"], 3)

    payload = {
        "warehouse_id": api.warehouse_id,
        "items": [{"product_id": api.material_id, "quantity": 2}],
        "idempotency_key": "issue-pr05-001",
    }
    first = client.post(f"/api/production-orders/{order['id']}/issue", json=payload)
    assert first.status_code == 200, first.text
    assert first.json()["idempotent_replay"] is False
    assert first.json()["idempotency_key"] == "issue-pr05-001"
    assert _stock_qty(client, api.material_id) == 8

    # 同一幂等键 + 同一明细：返回同一结果，不再扣减库存
    second = client.post(f"/api/production-orders/{order['id']}/issue", json=payload)
    assert second.status_code == 200, second.text
    assert second.json()["idempotent_replay"] is True
    assert _stock_qty(client, api.material_id) == 8
    issued = [row for row in second.json()["materials"] if row["product_id"] == api.material_id]
    assert issued[0]["issued_qty"] == 2

    # 幂等键相同但明细不同：409，且库存不变
    conflict = client.post(
        f"/api/production-orders/{order['id']}/issue",
        json={**payload, "items": [{"product_id": api.material_id, "quantity": 1}]},
    )
    assert conflict.status_code == 409, conflict.text
    assert _stock_qty(client, api.material_id) == 8


def test_issue_idempotency_key_via_header(api):
    client = api.client
    _inbound(client, api, api.material_id, 10)
    bom = _active_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 1}])
    order = _released_order(client, api, bom["id"], 2)

    headers = {"Idempotency-Key": "header-key-pr05"}
    body = {"warehouse_id": api.warehouse_id, "items": [{"product_id": api.material_id, "quantity": 2}]}
    first = client.post(f"/api/production-orders/{order['id']}/issue", json=body, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["idempotency_key"] == "header-key-pr05"
    second = client.post(f"/api/production-orders/{order['id']}/issue", json=body, headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["idempotent_replay"] is True
    assert _stock_qty(client, api.material_id) == 8


def test_issue_without_key_keeps_old_behavior(api):
    client = api.client
    _inbound(client, api, api.material_id, 10)
    bom = _active_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 1}])
    order = _released_order(client, api, bom["id"], 4)
    body = {"warehouse_id": api.warehouse_id, "items": [{"product_id": api.material_id, "quantity": 1}]}

    first = client.post(f"/api/production-orders/{order['id']}/issue", json=body)
    assert first.status_code == 200, first.text
    assert first.json()["idempotency_key"] == ""
    second = client.post(f"/api/production-orders/{order['id']}/issue", json=body)
    assert second.status_code == 200, second.text
    assert second.json()["idempotent_replay"] is False
    # 不传幂等键时仍是「每次调用都扣减」，不静默改变旧行为
    assert _stock_qty(client, api.material_id) == 8


def test_bom_substitute_covers_shortage(api):
    client = api.client
    substitute_id = _create_product(client, "RM-3001", "替代法兰")
    _inbound(client, api, substitute_id, 5)
    bom = _active_bom(
        client,
        api.product_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 2,
                "substitutes": [
                    {"product_id": substitute_id, "usage_ratio": 1, "priority": 10},
                ],
            }
        ],
    )
    item = bom["items"][0]
    assert item["substitutes"][0]["product_id"] == substitute_id
    assert item["substitutes"][0]["priority"] == 10

    requirements = client.get(
        f"/api/boms/{bom['id']}/requirements", params={"planned_qty": 2}
    )
    assert requirements.status_code == 200, requirements.text
    payload = requirements.json()
    row = payload["items"][0]
    assert row["product_id"] == api.material_id
    assert row["required_qty"] == 4
    assert row["shortage_qty"] == 4
    assert row["substitute_covered_qty"] == 4
    assert row["substitute_remaining_shortage_qty"] == 0
    assert row["suggested_purchase_qty"] == 0
    assert row["substitute_coverage"][0]["used_qty"] == 4
    assert payload["summary"]["total_substitute_covered_qty"] == 4
    assert payload["shortage_list"] == []


def test_inactive_substitute_is_ignored(api):
    client = api.client
    substitute_id = _create_product(client, "RM-3002", "停用替代料")
    _inbound(client, api, substitute_id, 5)
    bom = _active_bom(
        client,
        api.product_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 2,
                "substitutes": [
                    {"product_id": substitute_id, "usage_ratio": 1, "is_active": False},
                ],
            }
        ],
    )
    payload = client.get(
        f"/api/boms/{bom['id']}/requirements", params={"planned_qty": 1}
    ).json()
    row = payload["items"][0]
    assert row["shortage_qty"] == 2
    assert row["substitute_covered_qty"] == 0
    assert row["suggested_purchase_qty"] == 2


def test_substitute_validation_rejects_self_and_duplicate(api):
    client = api.client
    same = _create_bom(
        client,
        api.product_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 1,
                "substitutes": [{"product_id": api.material_id}],
            }
        ],
    )
    assert same.status_code == 400
    assert "替代料不能与主料相同" in same.text

    substitute_id = _create_product(client, "RM-3003", "重复替代料")
    duplicated = _create_bom(
        client,
        api.product_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 1,
                "substitutes": [
                    {"product_id": substitute_id},
                    {"product_id": substitute_id},
                ],
            }
        ],
    )
    assert duplicated.status_code == 400
    assert "替代料重复" in duplicated.text

    # BOM 成品本身不能作为替代料
    self_product = _create_bom(
        client,
        api.product_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 1,
                "substitutes": [{"product_id": api.product_id}],
            }
        ],
    )
    assert self_product.status_code == 400
    assert "BOM 成品本身" in self_product.text


def test_mrp_and_bom_requirement_use_same_explosion(api):
    client = api.client
    _inbound(client, api, api.material_id, 2)
    bom = _active_bom(
        client,
        api.product_id,
        [{"product_id": api.material_id, "quantity": 3, "loss_rate": 0.1}],
    )

    mrp_payload = client.get(
        "/api/production-center/mrp", params={"product_id": api.product_id, "quantity": 5}
    )
    assert mrp_payload.status_code == 200, mrp_payload.text
    exploded = {
        row["product_id"]: row["required_qty"] for row in mrp_payload.json()["exploded"]["items"]
    }

    requirement = client.get(
        f"/api/boms/{bom['id']}/requirements", params={"planned_qty": 5}
    )
    assert requirement.status_code == 200, requirement.text
    rows = {row["product_id"]: row["required_qty"] for row in requirement.json()["items"]}

    # 同一 BOM、同一数量：两个入口的展开结果必须逐项一致（含损耗率）
    assert rows == exploded
    assert rows[api.material_id] == 16.5  # 5 × 3 × (1 + 10%) 损耗
    assert requirement.json()["items"][0]["shortage_qty"] == 14.5


def test_mrp_plan_reports_substitute_coverage(api):
    client = api.client
    substitute_id = _create_product(client, "RM-3004", "计划替代料")
    _inbound(client, api, substitute_id, 5)
    # 另建一个无库存、有安全库存的成品，用「安全库存缺口」制造生产需求
    finished_id = client.post(
        "/api/products",
        json={
            "sku": "FG-3005",
            "name": "计划成品",
            "category": "电动工具",
            "product_type": "finished_good",
            "unit": "台",
            "stock_qty": 0,
            "safety_stock": 4,
        },
    ).json()["id"]
    _active_bom(
        client,
        finished_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 2,
                "substitutes": [{"product_id": substitute_id, "usage_ratio": 1}],
            }
        ],
    )

    plan = client.get(
        "/api/production-center/mrp/plan", params={"include_safety_stock": "true"}
    )
    assert plan.status_code == 200, plan.text
    payload = plan.json()
    row = next(item for item in payload["items"] if item["product_id"] == api.material_id)
    assert row["required_qty"] == 8  # 安全库存缺口 4 台 × 每台 2 个主料
    assert row["net_required"] == 8
    assert row["substitute_covered_qty"] == 5
    assert row["substitute_remaining_shortage_qty"] == 3
    assert row["suggested_purchase_qty"] == 3
    assert payload["summary"]["substitute_covered_count"] == 1
