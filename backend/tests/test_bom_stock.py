"""BOM 实时库存联动：库存口径、按仓库筛选、多级逐层展开、需求缺料与领料预览。

所有用例通过真实 API 构造 BOM、工单与库存，验证「查看不扣库存、过账才扣减」。
"""
from __future__ import annotations

from app.models import Product, StockBalance, StockReservation, StorageLocation, Warehouse


def _stock(api, product_id, quantity, warehouse_id=None, location_id=None, frozen=0, batch_no=""):
    db = api.session()
    try:
        warehouse_id = warehouse_id or api.warehouse_id
        if location_id is None:
            location = db.query(StorageLocation).filter_by(warehouse_id=warehouse_id).first()
            location_id = location.id if location else api.location_id
        row = StockBalance(
            product_id=product_id,
            warehouse_id=warehouse_id,
            location_id=location_id,
            batch_no=batch_no,
            quantity=quantity,
            frozen_qty=frozen,
        )
        db.add(row)
        db.commit()
        return row.id
    finally:
        db.close()


def _second_warehouse(api, quantity=3):
    db = api.session()
    try:
        warehouse = Warehouse(code="SUB", name="分仓", is_default=False, is_active=True)
        db.add(warehouse)
        db.flush()
        location = StorageLocation(warehouse_id=warehouse.id, code="B-01", name="B 区", is_active=True)
        db.add(location)
        db.flush()
        db.add(
            StockBalance(
                product_id=api.material_id,
                warehouse_id=warehouse.id,
                location_id=location.id,
                quantity=quantity,
            )
        )
        db.commit()
        return warehouse.id
    finally:
        db.close()


def _bom(api, items, **extra):
    payload = {"product_id": api.product_id, "name": "库存联动 BOM", "items": items}
    payload.update(extra)
    response = api.client.post("/api/boms", json=payload)
    assert response.status_code == 200, response.text
    bom = response.json()
    assert api.client.post(f"/api/boms/{bom['id']}/audit", json={"action": "submit"}).status_code == 200
    approved = api.client.post(f"/api/boms/{bom['id']}/audit", json={"action": "approve"})
    assert approved.status_code == 200, approved.text
    return approved.json()


def _order(api, quantity, product_id=None):
    response = api.client.post(
        "/api/production-orders",
        json={
            "product_id": product_id or api.product_id,
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
        },
    )
    assert response.status_code == 200, response.text
    order = response.json()
    released = api.client.post(
        f"/api/production-orders/{order['id']}/status", json={"action": "release"}
    )
    assert released.status_code == 200, released.text
    return released.json()


def _total_stock(api, product_id):
    db = api.session()
    try:
        return sum(
            row.quantity
            for row in db.query(StockBalance).filter_by(product_id=product_id).all()
        )
    finally:
        db.close()


def test_bom_stock_breakdown_and_warehouse_filter(api):
    _stock(api, api.material_id, 10, frozen=1)
    db = api.session()
    try:
        db.add(
            StockReservation(
                product_id=api.material_id, order_type="sales", order_id=1,
                order_no="SO-RESERVE", quantity=2, status="active",
            )
        )
        db.commit()
    finally:
        db.close()

    bom = _bom(api, [{"product_id": api.material_id, "quantity": 2, "loss_rate": 0.1}])
    response = api.client.get(f"/api/boms/{bom['id']}/stock", params={"planned_qty": 5})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["product"]["product_id"] == api.product_id
    assert data["product"]["stock"]["actual_qty"] == 5
    item = data["items"][0]
    assert item["theoretical_qty"] == 11  # 5 × 2 × (1 + 10%)
    assert item["actual_qty"] == 10
    assert item["reserved_qty"] == 2
    assert item["frozen_qty"] == 1
    assert item["available_qty"] == 7
    assert item["shortage_qty"] == 4
    assert item["stock_status"] == "shortage"
    assert item["warehouses"][0]["warehouse_id"] == api.warehouse_id
    assert data["summary"]["shortage_count"] == 1

    sub_id = _second_warehouse(api, quantity=3)
    filtered = api.client.get(
        f"/api/boms/{bom['id']}/stock",
        params={"planned_qty": 5, "warehouse_id": sub_id},
    ).json()
    sub_item = filtered["items"][0]
    assert sub_item["actual_qty"] == 3
    # 实际/冻结按仓库过滤，预留不区分仓库按商品整体保守扣减：3 − 2 − 0 = 1
    assert sub_item["available_qty"] == 1
    assert sub_item["shortage_qty"] == 10

    # 查看 BOM 不修改库存
    assert _total_stock(api, api.material_id) == 13


def test_bom_requirements_reuse_mrp_and_shortage_list(api):
    _stock(api, api.material_id, 5)
    bom = _bom(api, [{"product_id": api.material_id, "quantity": 2, "loss_rate": 0.05}])
    response = api.client.get(f"/api/boms/{bom['id']}/requirements", params={"planned_qty": 10})
    assert response.status_code == 200, response.text
    data = response.json()
    row = data["items"][0]
    assert row["required_qty"] == 21  # 10 × 2 × 1.05
    assert row["available_qty"] == 5
    assert row["shortage_qty"] == 16
    assert row["suggested_purchase_qty"] == 16
    assert data["shortage_list"][0]["product_id"] == api.material_id
    assert data["summary"]["shortage_count"] == 1
    assert _total_stock(api, api.material_id) == 5


def test_bom_stock_tree_keeps_levels_separate(api):
    db = api.session()
    try:
        semi = Product(
            sku="SEMI-3001", name="半成品组件", product_type="finished_good", unit="件",
        )
        db.add(semi)
        db.commit()
        db.refresh(semi)
        semi_id = semi.id
    finally:
        db.close()

    child = _bom(api, [{"product_id": api.material_id, "quantity": 3}], product_id=semi_id)
    assert child["id"]
    parent = _bom(api, [{"product_id": semi_id, "quantity": 2}])
    response = api.client.get(f"/api/boms/{parent['id']}/stock-tree", params={"planned_qty": 1})
    assert response.status_code == 200, response.text
    data = response.json()
    by_level = {}
    for row in data["rows"]:
        by_level.setdefault(row["level"], []).append(row)
    assert by_level[0][0]["product_id"] == api.product_id
    assert by_level[1][0]["product_id"] == semi_id
    assert by_level[1][0]["required_qty"] == 2
    assert by_level[2][0]["product_id"] == api.material_id
    assert by_level[2][0]["required_qty"] == 6  # 2 × 3，未与上层需求合并
    assert [row["level"] for row in data["level_summary"]] == [0, 1, 2]


def test_bom_stock_query_is_batched_for_large_bom(api):
    """1000 个子件的 BOM：库存聚合必须批量查询，禁止逐子件 N+1。"""
    import time

    from sqlalchemy import event

    db = api.session()
    try:
        from app.models import BillOfMaterials, BomItem

        bom = BillOfMaterials(
            bom_no="BOM-PERF-1000", product_id=api.product_id, name="性能 BOM",
            base_qty=1, status="active", audit_status="approved", created_by="admin",
        )
        db.add(bom)
        db.flush()
        for index in range(1000):
            product = Product(
                sku=f"PERF-{index:04d}", name=f"性能物料 {index}", product_type="raw_material", unit="个",
            )
            db.add(product)
            db.flush()
            db.add(BomItem(bom_id=bom.id, product_id=product.id, quantity=1, seq=index + 1))
        db.commit()
        bom_id = bom.id
    finally:
        db.close()

    counted = {"value": 0}

    def _before_execute(*args, **kwargs):
        counted["value"] += 1

    bind = api.session.kw["bind"] if hasattr(api.session, "kw") else None
    if bind is not None:
        event.listen(bind, "before_cursor_execute", _before_execute)
    try:
        started = time.perf_counter()
        response = api.client.get(
            f"/api/boms/{bom_id}/stock", params={"planned_qty": 10, "include_batches": False}
        )
        elapsed = time.perf_counter() - started
    finally:
        if bind is not None:
            event.remove(bind, "before_cursor_execute", _before_execute)

    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 1000
    assert elapsed < 10
    # 库存查询应保持批量：即使 1000 行也远小于逐行查询的 1000 次
    if bind is not None:
        assert counted["value"] < 200


def test_issue_preview_and_partial_issue_keeps_stock_consistent(api):
    _stock(api, api.material_id, 15)
    bom = _bom(api, [{"product_id": api.material_id, "quantity": 2}])
    assert bom["id"]
    order = _order(api, 10)

    preview = api.client.get(f"/api/production-orders/{order['id']}/issue-preview")
    assert preview.status_code == 200, preview.text
    row = preview.json()["materials"][0]
    assert row["required_qty"] == 20
    assert row["issued_qty"] == 0
    assert row["remaining_qty"] == 20
    assert row["available_qty"] == 15
    assert row["shortage_qty"] == 5
    assert row["batches"][0]["quantity"] == 15

    partial = api.client.post(
        f"/api/production-orders/{order['id']}/issue",
        json={"warehouse_id": api.warehouse_id, "items": [{"product_id": api.material_id, "quantity": 6}]},
    )
    assert partial.status_code == 200, partial.text
    preview = api.client.get(f"/api/production-orders/{order['id']}/issue-preview").json()
    row = preview["materials"][0]
    assert row["issued_qty"] == 6
    assert row["remaining_qty"] == 14
    assert row["available_qty"] == 9

    too_much = api.client.post(
        f"/api/production-orders/{order['id']}/issue",
        json={"warehouse_id": api.warehouse_id, "items": [{"product_id": api.material_id, "quantity": 20}]},
    )
    assert too_much.status_code == 400
    assert "超出" in too_much.text or "库存不足" in too_much.text
    assert _total_stock(api, api.material_id) == 9

    ok = api.client.post(
        f"/api/production-orders/{order['id']}/issue",
        json={"warehouse_id": api.warehouse_id, "items": [{"product_id": api.material_id, "quantity": 5}]},
    )
    assert ok.status_code == 200, ok.text
    blocked = api.client.post(
        f"/api/production-orders/{order['id']}/issue",
        json={"warehouse_id": api.warehouse_id, "items": [{"product_id": api.material_id, "quantity": 10}]},
    )
    assert blocked.status_code == 400
    assert _total_stock(api, api.material_id) == 4
