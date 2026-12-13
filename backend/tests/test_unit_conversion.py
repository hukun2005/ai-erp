"""3.0 多计量单位：单位组、采购入库换算、BOM 用量换算与历史快照。"""
from __future__ import annotations


def _group(client, code: str, name: str, base_unit: str):
    response = client.post(
        "/api/units/groups", json={"code": code, "name": name, "base_unit": base_unit}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _conversion(client, group_id: int, unit_name: str, factor: float):
    response = client.post(
        f"/api/units/groups/{group_id}/conversions",
        json={"unit_name": unit_name, "factor": factor},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _product(client, **fields):
    payload = {"sku": fields.pop("sku"), "name": fields.pop("name"), "product_type": "raw_material"}
    payload.update(fields)
    response = client.post("/api/products", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_unit_group_and_product_units(api):
    client = api.client
    group = _group(client, "UG-PCS-BOX", "件箱组", "件")
    _conversion(client, group["id"], "箱", 12)

    product = _product(
        client,
        sku="RM-BOX-01",
        name="纸箱装法兰",
        unit="箱",
        unit_group_id=group["id"],
        purchase_unit="箱",
        sale_unit="件",
        production_unit="件",
        min_purchase_qty=1,
        lead_time_days=7,
    )
    # 基本单位强制等于单位组基本单位，避免存错口径
    assert product["unit"] == "件"
    assert product["purchase_unit"] == "箱"
    assert product["sale_unit"] == "件"
    assert product["lead_time_days"] == 7

    units = client.get(f"/api/units/products/{product['id']}/units").json()
    assert units["base_unit"] == "件"
    box = next(row for row in units["units"] if row["unit_name"] == "箱")
    assert box["factor"] == 12

    preview = client.get(
        "/api/units/convert",
        params={"product_id": product["id"], "quantity": 2, "unit": "箱"},
    ).json()
    assert preview["base_qty"] == 24
    assert preview["factor"] == 12


def test_inbound_converts_to_base_unit_and_keeps_snapshot(api):
    client = api.client
    group = _group(client, "UG-PCS-BOX2", "件箱组2", "件")
    conversion = _conversion(client, group["id"], "箱", 12)
    product = _product(
        client, sku="RM-BOX-02", name="箱装法兰", unit="件", unit_group_id=group["id"],
        purchase_unit="箱",
    )

    created = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [
                {"product_id": product["id"], "quantity": 2, "unit": "箱", "unit_price": 240}
            ],
        },
    )
    assert created.status_code == 200, created.text
    inbound = created.json()
    line = inbound["items"][0]
    assert line["quantity"] == 24
    assert line["transaction_qty"] == 2
    assert line["unit"] == "箱"
    assert line["unit_factor"] == 12
    assert inbound["total_amount"] == 480

    confirmed = client.post(f"/api/inbounds/{inbound['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    snapshot = client.get(f"/api/inventory/realtime/{product['id']}").json()
    assert snapshot["summary"]["actual_qty"] == 24
    # 批次成本按 480/24 = 20 元/件
    assert snapshot["balances"][0]["unit_cost"] == 20

    # 修改换算率不影响历史单据
    changed = client.put(
        f"/api/units/conversions/{conversion['id']}", json={"factor": 10}
    )
    assert changed.status_code == 200, changed.text
    detail = client.get(f"/api/inbounds/{inbound['id']}").json()
    assert detail["items"][0]["quantity"] == 24
    assert detail["items"][0]["unit_factor"] == 12


def test_unknown_unit_and_non_integer_base_are_rejected(api):
    client = api.client
    group = _group(client, "UG-BOX3", "件箱组3", "件")
    _conversion(client, group["id"], "箱", 12)
    product = _product(
        client, sku="RM-BOX-03", name="箱装法兰3", unit="件", unit_group_id=group["id"]
    )

    unknown = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [{"product_id": product["id"], "quantity": 1, "unit": "托", "unit_price": 1}],
        },
    )
    assert unknown.status_code == 400
    assert "单位组" in unknown.json()["detail"]

    # 1 袋 = 0.5 千克：换算后不是整数，必须拒绝而不是悄悄取整
    weight = _group(client, "UG-KG-BAG", "千克袋组", "千克")
    _conversion(client, weight["id"], "袋", 0.5)
    powder = _product(
        client, sku="RM-POWDER-01", name="粉末原料", unit="千克", unit_group_id=weight["id"]
    )
    fractional = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [{"product_id": powder["id"], "quantity": 3, "unit": "袋", "unit_price": 10}],
        },
    )
    assert fractional.status_code == 400
    assert "整数" in fractional.json()["detail"]


def test_bom_item_unit_is_converted_to_base(api):
    client = api.client
    group = _group(client, "UG-BOM-BOX", "BOM 件箱组", "件")
    _conversion(client, group["id"], "箱", 12)
    material = _product(
        client,
        sku="RM-BOM-01",
        name="BOM 箱装料",
        unit="件",
        unit_group_id=group["id"],
        cost_price=5,
    )

    created = client.post(
        "/api/boms",
        json={
            "product_id": api.product_id,
            "name": "单位换算 BOM",
            "items": [{"product_id": material["id"], "quantity": 1, "unit": "箱"}],
        },
    )
    assert created.status_code == 200, created.text
    bom = created.json()
    assert client.post(f"/api/boms/{bom['id']}/audit", json={"action": "submit"}).status_code == 200
    assert (
        client.post(f"/api/boms/{bom['id']}/audit", json={"action": "approve"}).status_code == 200
    )

    mrp = client.get(
        "/api/production-center/mrp", params={"product_id": api.product_id, "quantity": 2}
    ).json()
    row = mrp["readiness"]["items"][0]
    # 2 台成品 × 1 箱 = 2 箱 = 24 件
    assert row["required_qty"] == 24

    order = client.post(
        "/api/production-center/orders",
        json={"product_id": api.product_id, "quantity": 2, "warehouse_id": api.warehouse_id},
    )
    assert order.status_code == 200, order.text
    detail = client.get(f"/api/production-center/orders/{order.json()['id']}").json()
    materials = detail["materials"]
    assert materials[0]["required_qty"] == 24


def test_unit_group_change_blocked_when_stock_exists(api):
    client = api.client
    group = _group(client, "UG-STOCK-BOX", "有库存组", "件")
    _conversion(client, group["id"], "箱", 12)
    product = _product(
        client, sku="RM-BOX-STOCK", name="已有库存料", unit="件", unit_group_id=group["id"]
    )
    inbound = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [{"product_id": product["id"], "quantity": 1, "unit_price": 10}],
        },
    )
    assert inbound.status_code == 200, inbound.text
    client.post(f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "confirm"})

    other = _group(client, "UG-OTHER", "另一单位组", "件")
    blocked = client.put(
        f"/api/products/{product['id']}", json={"unit_group_id": other["id"]}
    )
    assert blocked.status_code == 400
    assert "单位组" in blocked.json()["detail"]
