"""BOM 主从管理 2.2：审核、版本链、循环检测、成本、影响分析与生产快照。

所有用例都通过真实 API 与业务服务走完整流程，不直接改库存或 BOM 行。
"""
from __future__ import annotations

import json

from app.models import Product


def _create_bom(client, product_id: int, items: list, **extra):
    payload = {"product_id": product_id, "name": "测试 BOM", "items": items}
    payload.update(extra)
    return client.post("/api/boms", json=payload)


def _approve(client, bom_id: int):
    submitted = client.post(f"/api/boms/{bom_id}/audit", json={"action": "submit"})
    assert submitted.status_code == 200, submitted.text
    approved = client.post(f"/api/boms/{bom_id}/audit", json={"action": "approve"})
    assert approved.status_code == 200, approved.text
    return approved.json()


def test_bom_master_detail_fields_and_audit(api):
    client = api.client
    response = _create_bom(
        client,
        api.product_id,
        [
            {
                "product_id": api.material_id,
                "quantity": 2,
                "loss_rate": 0.05,
                "usage_ratio": 1,
                "is_customer_supplied": True,
                "customer_product_code": "C-001",
                "process_name": "装配",
                "tax_rate": 13,
                "remark": "客供料",
            }
        ],
        bom_type="assembly",
        bom_group="包装",
        yield_rate=98,
        order_no="SO-TEST-001",
        change_reason="首版",
    )
    assert response.status_code == 200, response.text
    bom = response.json()
    assert bom["audit_status"] == "draft"
    assert bom["status"] == "inactive"
    assert bom["bom_type"] == "assembly"
    assert bom["bom_group"] == "包装"
    assert bom["yield_rate"] == 98
    item = bom["items"][0]
    assert item["loss_rate"] == 0.05
    assert item["seq"] == 1
    assert item["unit"] == "个"
    assert item["is_customer_supplied"] is True
    assert item["customer_product_code"] == "C-001"
    assert item["tax_rate"] == 13
    assert item["amount"] == round(2 * 1.05 * 38.5, 2)

    approved = _approve(client, bom["id"])
    assert approved["audit_status"] == "approved"
    assert approved["status"] == "active"
    assert approved["auditor"] == "admin"

    # 同产品再审核一张新 BOM：旧版本自动停用但不删除
    second = _create_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 3}]).json()
    _approve(client, second["id"])
    old = client.get(f"/api/boms/{bom['id']}").json()
    assert old["audit_status"] == "obsolete"
    assert old["status"] == "inactive"


def test_edit_approved_bom_creates_new_version(api):
    client = api.client
    bom = _create_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 2}]).json()
    _approve(client, bom["id"])

    updated = client.put(
        f"/api/boms/{bom['id']}",
        json={
            "product_id": api.product_id,
            "name": bom["name"],
            "version": bom["version"],
            "base_qty": 2,
            "status": "active",
            "items": [{"product_id": api.material_id, "quantity": 3}],
            "change_reason": "用量调整",
        },
    )
    assert updated.status_code == 200, updated.text
    data = updated.json()
    assert data["versioned"] is True
    assert data["id"] != bom["id"]
    assert data["previous_bom_id"] == bom["id"]
    assert data["audit_status"] == "draft"
    assert data["version"] != bom["version"]
    assert data["items"][0]["quantity"] == 3

    # 旧版本保持原样，生产历史不会因改版被改写
    old = client.get(f"/api/boms/{bom['id']}").json()
    assert old["items"][0]["quantity"] == 2
    assert old["audit_status"] == "approved"

    history = client.get(f"/api/boms/{data['id']}/versions").json()
    assert history["chain"][0]["id"] == data["id"]
    assert history["chain"][1]["id"] == bom["id"]
    assert len(history["history"]) == 2


def test_cycle_detection_rejects_circular_bom(api):
    client = api.client
    db = api.session()
    try:
        semi = Product(
            sku="SF-100", name="半成品支架", product_type="finished_good", unit="件", cost_price=10
        )
        db.add(semi)
        db.commit()
        semi_id = semi.id
    finally:
        db.close()

    first = _create_bom(client, api.product_id, [{"product_id": semi_id, "quantity": 1}])
    assert first.status_code == 200, first.text
    _approve(client, first.json()["id"])

    circular = _create_bom(client, semi_id, [{"product_id": api.product_id, "quantity": 1}])
    assert circular.status_code == 400
    assert "循环引用" in circular.json()["detail"]


def test_cost_calculation_and_missing_price(api):
    client = api.client
    bom = _create_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 2}]).json()
    cost = client.post(
        f"/api/boms/{bom['id']}/cost",
        json={"source": "moving_average", "labor_cost": 5, "energy_cost": 1.5, "persist": True},
    )
    assert cost.status_code == 200, cost.text
    data = cost.json()
    assert data["material_cost"] == round(2 * 38.5, 2)
    assert data["total_cost"] == round(2 * 38.5 + 5 + 1.5, 2)
    assert data["cost_complete"] is True
    assert data["items"][0]["cost_status"] == "ok"

    db = api.session()
    try:
        free = Product(sku="RM-FREE", name="无价物料", product_type="raw_material", unit="个")
        db.add(free)
        db.commit()
        free_id = free.id
    finally:
        db.close()

    bom2 = _create_bom(client, api.product_id, [{"product_id": free_id, "quantity": 1}]).json()
    cost2 = client.post(f"/api/boms/{bom2['id']}/cost", json={"source": "moving_average"}).json()
    assert cost2["cost_complete"] is False
    assert cost2["items"][0]["cost_status"] == "missing"
    assert "无价物料" in cost2["missing_price_items"]


def test_impact_analysis_and_delete_guard(api):
    client = api.client
    bom = _create_bom(client, api.product_id, [{"product_id": api.material_id, "quantity": 1}]).json()
    _approve(client, bom["id"])

    order = client.post(
        "/api/production-orders",
        json={"product_id": api.product_id, "bom_id": bom["id"], "quantity": 5, "warehouse_id": api.warehouse_id},
    )
    assert order.status_code == 200, order.text
    released = client.post(
        f"/api/production-orders/{order.json()['id']}/status", json={"action": "release"}
    )
    assert released.status_code == 200, released.text
    snapshot = released.json()["bom_snapshot"]
    assert snapshot["bom_id"] == bom["id"]
    assert snapshot["version"] == bom["version"]
    assert snapshot["items"][0]["product_id"] == api.material_id

    impact = client.get(f"/api/boms/{bom['id']}/impact").json()
    assert impact["order_count"] == 1
    assert impact["orders_in_progress"] == 1
    assert impact["orders_not_issued"] == 1
    assert impact["materials"][0]["stock_qty"] == 0

    deleted = client.delete(f"/api/boms/{bom['id']}")
    assert deleted.status_code == 400
    assert "已审核" in deleted.json()["detail"] or "引用" in deleted.json()["detail"]


def test_multi_level_tree_expansion(api):
    client = api.client
    db = api.session()
    try:
        semi = Product(
            sku="SF-200", name="半成品组件", product_type="finished_good", unit="件", cost_price=20
        )
        db.add(semi)
        db.commit()
        semi_id = semi.id
    finally:
        db.close()

    child = _create_bom(client, semi_id, [{"product_id": api.material_id, "quantity": 2}]).json()
    _approve(client, child["id"])
    parent = _create_bom(client, api.product_id, [{"product_id": semi_id, "quantity": 1}]).json()
    _approve(client, parent["id"])

    tree = client.get(f"/api/boms/{parent['id']}/tree", params={"quantity": 4}).json()
    assert tree["tree"]["product_id"] == api.product_id
    assert tree["tree"]["children"][0]["product_id"] == semi_id
    assert tree["tree"]["children"][0]["quantity"] == 4
    assert tree["tree"]["children"][0]["children"][0]["product_id"] == api.material_id
    assert tree["warnings"] == []
