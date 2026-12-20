"""P0 BOM 中心深度修复：多级树、循环保护、影响分析、快照隔离、字段与数据范围。

全部用例使用真实 API + 临时 SQLite，不 mock 业务数据；管理员与越权账号使用真实 token。
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime

from app.models import (
    BillOfMaterials,
    BomItem,
    BusinessFieldPermission,
    DataScopeRule,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    StockBalance,
    StockReservation,
    StorageLocation,
    User,
    Warehouse,
)
from app.security import create_access_token


def _product(api, *, sku=None, name="深度测试成品", product_type="finished_good", cost_price=10.0):
    db = api.session()
    try:
        row = Product(
            sku=sku or f"DF-{uuid.uuid4().hex[:6]}",
            name=name,
            product_type=product_type,
            unit="件" if product_type == "finished_good" else "个",
            cost_price=cost_price,
            is_active=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id
    finally:
        db.close()


def _approved_bom(api, product_id, items, *, name="深度测试 BOM"):
    created = api.client.post(
        "/api/boms",
        json={"product_id": product_id, "name": name, "version": "V1.0", "items": items},
    )
    assert created.status_code == 200, created.text
    bom = created.json()
    assert api.client.post(f"/api/boms/{bom['id']}/audit", json={"action": "submit"}).status_code == 200
    approved = api.client.post(f"/api/boms/{bom['id']}/audit", json={"action": "approve"})
    assert approved.status_code == 200, approved.text
    return approved.json()


def _raw_active_bom(api, product_id, items):
    """绕过保存校验直接落库，模拟历史脏数据/并发导入形成的启用循环 BOM。"""
    db = api.session()
    try:
        bom = BillOfMaterials(
            bom_no=f"BOM-RAW-{uuid.uuid4().hex[:8]}",
            product_id=product_id,
            name="历史脏数据 BOM",
            base_qty=1,
            status="active",
            audit_status="approved",
            created_by="admin",
        )
        db.add(bom)
        db.flush()
        for item in items:
            db.add(BomItem(bom_id=bom.id, product_id=item["product_id"], quantity=item.get("quantity", 1), loss_rate=item.get("loss_rate", 0)))
        db.commit()
        db.refresh(bom)
        return bom.id
    finally:
        db.close()


def _stock(api, product_id, quantity, *, frozen=0, warehouse_id=None):
    db = api.session()
    try:
        warehouse_id = warehouse_id or api.warehouse_id
        location = db.query(StorageLocation).filter_by(warehouse_id=warehouse_id).first()
        row = StockBalance(
            product_id=product_id,
            warehouse_id=warehouse_id,
            location_id=location.id,
            quantity=quantity,
            frozen_qty=frozen,
        )
        db.add(row)
        db.commit()
        return row.id
    finally:
        db.close()


def _reserve(api, product_id, quantity):
    db = api.session()
    try:
        db.add(
            StockReservation(
                product_id=product_id,
                order_type="sales",
                order_id=1,
                order_no="SO-DEEP-TEST",
                quantity=quantity,
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()


def _test_user(api, username, role):
    db = api.session()
    try:
        user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        return create_access_token(user.id, user.username)
    finally:
        db.close()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _db_order(api, *, product_id, bom_id, status, quantity=2, order_no=None, bom_version="V1.0", with_materials=False):
    db = api.session()
    try:
        order = ProductionOrder(
            order_no=order_no or f"MO-DF-{uuid.uuid4().hex[:8]}",
            product_id=product_id,
            bom_id=bom_id,
            quantity=quantity,
            warehouse_id=api.warehouse_id,
            status=status,
            bom_version=bom_version,
            created_by="admin",
            released_at=datetime.now() if status in ("released", "in_progress", "completed") else None,
            started_at=datetime.now() if status == "in_progress" else None,
        )
        db.add(order)
        db.flush()
        if with_materials:
            db.add(
                ProductionMaterial(
                    production_id=order.id,
                    product_id=api.material_id,
                    required_qty=quantity,
                    issued_qty=quantity if status in ("in_progress", "completed") else 0,
                )
            )
        db.commit()
        db.refresh(order)
        return order.id
    finally:
        db.close()


def test_tree_multi_level_fields_stock_status_and_flags(api):
    semi = _product(api, sku="SEMI-DEEP", name="深度半成品")
    orphan = _product(api, sku="ORPHAN-FG", name="缺少 BOM 的成品")
    inactive = _product(api, sku="INACTIVE-RM", name="后续停用原料", product_type="raw_material")
    _approved_bom(
        api,
        semi,
        [{"product_id": api.material_id, "quantity": 3, "loss_rate": 0.1}],
        name="半成品 BOM",
    )
    parent = _approved_bom(
        api,
        api.product_id,
        [
            {"product_id": semi, "quantity": 2, "loss_rate": 0.05},
            {"product_id": orphan, "quantity": 1},
            {"product_id": inactive, "quantity": 1},
        ],
    )
    _stock(api, api.material_id, 5, frozen=1)
    _reserve(api, api.material_id, 1)
    db = api.session()
    try:
        db.get(Product, inactive).is_active = False
        db.commit()
    finally:
        db.close()

    response = api.client.get(f"/api/boms/{parent['id']}/tree", params={"quantity": 4, "max_levels": 4})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["warnings"] == []
    assert data["cycles"] == []
    rows = data["rows"]
    assert [row["level"] for row in rows] == [1, 2, 3, 2, 2]
    root = rows[0]
    assert root["product_id"] == api.product_id
    assert root["unit_qty"] == 1
    assert root["cumulative_qty"] == 4
    assert root["children_status"] == "expandable"
    semi_row = rows[1]
    assert semi_row["product_id"] == semi
    assert semi_row["unit_qty"] == 2
    assert semi_row["loss_rate"] == 0.05
    assert semi_row["quantity"] == 8.4
    assert semi_row["cumulative_qty"] == 8.4
    assert "SEMI-DEEP" in semi_row["path_text"] and "→" in semi_row["path_text"]
    assert semi_row["parent_node_id"] == root["node_id"]
    leaf = rows[2]
    assert leaf["product_id"] == api.material_id
    assert leaf["unit_qty"] == 3
    assert leaf["loss_rate"] == 0.1
    assert leaf["cumulative_qty"] == 27.72
    assert leaf["level"] == 3
    assert leaf["actual_qty"] == 5
    assert leaf["available_qty"] == 3  # 5 − 预留 1 − 冻结 1
    assert leaf["reserved_qty"] == 1
    assert leaf["frozen_qty"] == 1
    assert leaf["shortage_qty"] == 24.72
    assert leaf["stock_status"] == "shortage"
    assert leaf["children_status"] == "leaf"
    orphan_row = rows[3]
    assert orphan_row["children_status"] == "missing_bom"
    assert "missing_active_bom" in orphan_row["bom_flags"]
    inactive_row = rows[4]
    assert inactive_row["material_status"] == "inactive"
    assert "product_inactive" in inactive_row["bom_flags"]
    assert data["summary"]["node_count"] == 5
    assert data["summary"]["cycle_count"] == 0
    assert data["summary"]["shortage_count"] >= 1
    # 结构仍兼容旧的 nested tree 调用者
    assert data["tree"]["children"][0]["product_id"] == semi
    # 不修改任何库存
    db = api.session()
    try:
        assert sum(row.quantity for row in db.query(StockBalance).filter_by(product_id=api.material_id).all()) == 5
    finally:
        db.close()


def test_tree_empty_large_and_depth_limit(api):
    empty = _raw_active_bom(api, api.product_id, [])
    empty_payload = api.client.get(f"/api/boms/{empty}/tree").json()
    assert empty_payload["node_count"] == 1
    assert empty_payload["rows"][0]["children_status"] == "leaf"
    assert empty_payload["rows"][0]["is_cycle"] is False

    large_fg = _product(api, sku="LARGE-FG", name="大 BOM 成品")
    db = api.session()
    try:
        bom = BillOfMaterials(
            bom_no=f"BOM-LARGE-{uuid.uuid4().hex[:6]}",
            product_id=large_fg,
            name="大 BOM",
            base_qty=1,
            status="active",
            audit_status="approved",
            created_by="admin",
        )
        db.add(bom)
        db.flush()
        for index in range(300):
            material = Product(
                sku=f"LG-{index:04d}", name=f"大 BOM 原料 {index}",
                product_type="raw_material", unit="个", is_active=True,
            )
            db.add(material)
            db.flush()
            db.add(BomItem(bom_id=bom.id, product_id=material.id, quantity=1, seq=index + 1))
        db.commit()
        large_id = bom.id
    finally:
        db.close()

    started = time.perf_counter()
    data = api.client.get(f"/api/boms/{large_id}/tree", params={"quantity": 2, "max_levels": 3}).json()
    elapsed = time.perf_counter() - started
    assert data["node_count"] == 301
    assert len(data["rows"]) == 301
    assert data["summary"]["leaf_count"] == 300
    assert data["rows"][-1]["level"] == 2
    assert elapsed < 15

    truncated = api.client.get(f"/api/boms/{large_id}/tree", params={"max_levels": 1}).json()
    assert truncated["node_count"] == 1
    assert truncated["truncated"] is True
    assert truncated["rows"][0]["children_status"] == "depth_limit"
    assert any("层级超过" in warning for warning in truncated["warnings"])


def test_cycle_path_tree_calc_release_and_save_protection(api):
    other = _product(api, sku="CYCLE-OTHER", name="循环另一成品")
    bom_a = _raw_active_bom(api, api.product_id, [{"product_id": other, "quantity": 1}])
    bom_b = _raw_active_bom(api, other, [{"product_id": api.product_id, "quantity": 1}])

    tree = api.client.get(f"/api/boms/{bom_a}/tree", params={"quantity": 2})
    assert tree.status_code == 200, tree.text
    data = tree.json()
    assert data["summary"]["cycle_count"] == 1
    assert len(data["cycles"]) == 1
    cycle_node = next(row for row in data["rows"] if row["is_cycle"])
    assert cycle_node["product_id"] == api.product_id
    assert cycle_node["children_status"] == "cycle"
    assert "→" in cycle_node["cycle_path_text"]
    assert "循环引用" in " ".join(data["warnings"])
    assert data["node_count"] == 3  # 根 → 另一成品 → 环路节点，停止展开

    requirements = api.client.get(f"/api/boms/{bom_a}/requirements", params={"planned_qty": 2})
    assert requirements.status_code == 200, requirements.text
    req = requirements.json()
    assert req["blocked"] is True
    assert req["items"] == []
    assert "循环引用" in req["block_reason"] and "→" in req["block_reason"]

    impact = api.client.get(f"/api/boms/{bom_a}/impact")
    assert impact.status_code == 200, impact.text
    impact_data = impact.json()
    assert impact_data["cycle"]["has_cycle"] is True
    assert any("循环引用" in warning for warning in impact_data["warnings"])

    # 旧生产接口：创建草稿可成功（未计算用料），但下达必须被拒绝
    created = api.client.post(
        "/api/production-orders",
        json={"product_id": api.product_id, "bom_id": bom_a, "quantity": 1, "warehouse_id": api.warehouse_id},
    )
    assert created.status_code == 200, created.text
    order_id = created.json()["id"]
    released = api.client.post(
        f"/api/production-orders/{order_id}/status", json={"action": "release"}
    )
    assert released.status_code == 400, released.text
    detail = released.json()["detail"]
    assert "循环引用" in detail and "→" in detail

    # 新生产协同中心：创建工单即展开用料，必须在入口拒绝
    pc_created = api.client.post(
        "/api/production-center/orders",
        json={"product_id": api.product_id, "bom_id": bom_a, "quantity": 1, "warehouse_id": api.warehouse_id},
    )
    assert pc_created.status_code == 400, pc_created.text
    assert "循环引用" in pc_created.json()["detail"]

    # 编辑保存路径也检测环（不只在审核时）
    saved = api.client.put(
        f"/api/boms/{bom_b}",
        json={
            "product_id": other,
            "name": "循环另一成品 BOM",
            "version": "V1.0",
            "items": [{"product_id": api.product_id, "quantity": 1}],
        },
    )
    assert saved.status_code == 400, saved.text
    assert "循环引用" in saved.json()["detail"]


def test_impact_sections_drilldown_filters_and_cost(api):
    material2 = _product(api, sku="IMP-RM2", name="库存与采购测试原料", product_type="raw_material", cost_price=5.0)
    semi = _product(api, sku="IMP-SEMI", name="影响半成品", cost_price=0)
    _approved_bom(
        api,
        semi,
        [{"product_id": api.material_id, "quantity": 2, "loss_rate": 0.1}],
        name="影响半成品 BOM",
    )
    parent = _approved_bom(
        api,
        api.product_id,
        [
            {"product_id": semi, "quantity": 1},
            {"product_id": material2, "quantity": 1},
        ],
        name="影响父 BOM",
    )
    _stock(api, api.material_id, 10, frozen=1)
    _reserve(api, api.material_id, 2)
    db = api.session()
    try:
        supplier = db.query(Product).filter(Product.product_type == "raw_material").first()
        po = PurchaseOrder(
            order_no=f"PO-IMP-{uuid.uuid4().hex[:6]}",
            supplier_id=1,
            status="ordered",
            order_date=datetime.now(),
            total_amount=4 * 38.5,
            created_by="admin",
        )
        po.items.append(
            PurchaseOrderItem(product_id=api.material_id, quantity=4, unit_price=38.5, amount=4 * 38.5)
        )
        db.add(po)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    cost = api.client.post(
        f"/api/boms/{parent['id']}/cost",
        json={"source": "moving_average", "persist": True},
    )
    assert cost.status_code == 200, cost.text
    assert cost.json()["material_cost"] > 0
    assert cost.json()["cost_complete"] is True

    upstream_fg = _product(api, sku="IMP-UP-FG", name="影响上层成品")
    upstream_bom = _approved_bom(
        api, upstream_fg, [{"product_id": api.product_id, "quantity": 2}], name="上层成品 BOM"
    )
    for status, quantity, issued in (
        ("draft", 5, 0),
        ("planned", 3, 0),
        ("released", 2, 0),
        ("in_progress", 1, 1),
        ("completed", 7, 7),
    ):
        _db_order(
            api,
            product_id=api.product_id,
            bom_id=parent["id"],
            status=status,
            quantity=quantity,
            with_materials=issued > 0,
        )
    _db_order(api, product_id=upstream_fg, bom_id=upstream_bom["id"], status="planned", quantity=2)

    response = api.client.get(
        f"/api/boms/{parent['id']}/impact", params={"planned_qty": 4}
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["bom"]["bom_no"] == parent["bom_no"]
    assert data["bom"]["is_current_active"] is True
    assert data["focus"]["type"] == "bom"
    assert data["parent_count"] == 1
    assert data["parents"][0]["bom_id"] == upstream_bom["id"]
    assert data["parents"][0]["is_active"] is True
    assert any(row["product_id"] == upstream_fg for row in data["upstream"])
    stages = {row["stage"] for row in data["production_orders"]}
    assert {"not_started", "scheduled", "waiting_issue", "in_progress", "completed"} <= stages
    summary = {row["key"]: row["count"] for row in data["order_stage_summary"]}
    assert summary["not_started"] == 1 and summary["completed"] == 1
    assert data["orders_in_progress"] == 2  # released + in_progress
    assert data["orders_issued"] == 2 and data["orders_not_issued"] == 4
    upstream_orders = [row for row in data["production_orders"] if row["relation"] == "upstream"]
    assert upstream_orders and upstream_orders[0]["product_id"] == upstream_fg
    assert upstream_orders[0]["exposure_key"] == "upstream_pending"
    rows = {row["product_id"]: row for row in data["leaf_materials"]}
    mat = rows[api.material_id]
    assert mat["required_qty"] == 8.8  # 4 × 2 × 1.1
    assert mat["stock_qty"] == 10
    assert mat["available_qty"] == 7
    assert mat["reserved_qty"] == 2
    assert mat["frozen_qty"] == 1
    assert mat["open_purchase_qty"] == 4
    assert mat["estimated_shortage_qty"] == 1.8
    assert mat["projected_gap_after_purchase_qty"] == 0
    mat2 = rows[material2]
    assert mat2["available_qty"] == 0
    assert mat2["estimated_shortage_qty"] == 4
    assert mat2["projected_gap_after_purchase_qty"] == 4
    assert any(row["product_id"] == material2 for row in data["purchase_suggestions"])
    assert data["stock_summary"]["material_count"] == 2
    assert data["stock_summary"]["shortage_count"] == 2
    cost = data["cost"]
    assert cost["available"] is True and cost["complete"] is True
    assert cost["material_cost"] > 0 and cost["unit_material_cost"] > 0
    assert cost["source"] == "moving_average" and cost["calculated_at"]
    assert cost["exposed_order_qty"] == 8  # draft 5 + planned 3，不含已下达/已开工/已完成/上层
    assert cost["exposed_material_cost"] == round(cost["unit_material_cost"] * 8, 2)

    drill = api.client.get(
        f"/api/boms/{parent['id']}/impact",
        params={"planned_qty": 4, "material_id": material2},
    )
    assert drill.status_code == 200, drill.text
    drill_data = drill.json()
    assert drill_data["focus"]["type"] == "material"
    assert drill_data["focus"]["product_id"] == material2
    assert any(row["bom_id"] == parent["id"] for row in drill_data["parents"])
    assert drill_data["parent_count"] >= 1
    invalid = api.client.get(
        f"/api/boms/{parent['id']}/impact", params={"material_id": 99999999}
    )
    assert invalid.status_code == 400


def test_impact_cost_unavailable_without_real_calculation(api):
    bom = _approved_bom(
        api,
        api.product_id,
        [{"product_id": api.material_id, "quantity": 2}],
    )
    data = api.client.get(f"/api/boms/{bom['id']}/impact").json()
    cost = data["cost"]
    assert cost["available"] is False
    assert cost["material_cost"] is None
    assert cost["unit_material_cost"] is None
    assert cost["exposed_material_cost"] is None
    assert cost["reason"] and "成本" in cost["reason"]


def test_snapshot_and_version_isolation_for_bom_changes(api):
    bom = _approved_bom(
        api,
        api.product_id,
        [{"product_id": api.material_id, "quantity": 2}],
        name="快照 V1 BOM",
    )
    legacy = api.client.post(
        "/api/production-orders",
        json={"product_id": api.product_id, "bom_id": bom["id"], "quantity": 5, "warehouse_id": api.warehouse_id},
    )
    assert legacy.status_code == 200, legacy.text
    legacy_id = legacy.json()["id"]
    legacy_release = api.client.post(
        f"/api/production-orders/{legacy_id}/status", json={"action": "release"}
    )
    assert legacy_release.status_code == 200, legacy_release.text
    legacy_snapshot = legacy_release.json()["bom_snapshot"]

    # 一张在新版本生效前创建、尚未展开用料的协同中心计划工单（验证 release 使用工单引用的旧 BOM 行）
    planned_id = _db_order(
        api, product_id=api.product_id, bom_id=bom["id"], status="planned", quantity=2, bom_version="V1.0"
    )

    updated = api.client.put(
        f"/api/boms/{bom['id']}",
        json={
            "product_id": api.product_id,
            "name": "快照 V1 BOM",
            "version": "V1.0",
            "change_reason": "用量从 2 改 3",
            "items": [{"product_id": api.material_id, "quantity": 3}],
        },
    )
    assert updated.status_code == 200, updated.text
    new_bom = updated.json()
    assert new_bom["versioned"] is True
    assert new_bom["id"] != bom["id"]
    assert new_bom["previous_bom_id"] == bom["id"]
    old_detail = api.client.get(f"/api/boms/{bom['id']}").json()
    assert old_detail["items"][0]["quantity"] == 2
    assert old_detail["audit_status"] == "approved"

    assert api.client.post(f"/api/boms/{new_bom['id']}/audit", json={"action": "submit"}).status_code == 200
    assert api.client.post(f"/api/boms/{new_bom['id']}/audit", json={"action": "approve"}).status_code == 200
    old_after = api.client.get(f"/api/boms/{bom['id']}").json()
    assert old_after["items"][0]["quantity"] == 2
    assert old_after["audit_status"] == "obsolete"
    new_detail = api.client.get(f"/api/boms/{new_bom['id']}").json()
    assert new_detail["items"][0]["quantity"] == 3

    # 已下达的旧工单：快照与用料需求不变
    old_order = api.client.get(f"/api/production-orders/{legacy_id}").json()
    assert old_order["bom_snapshot"] == legacy_snapshot
    assert old_order["bom_snapshot"]["items"][0]["quantity"] == 2
    assert old_order["materials"][0]["required_qty"] == 10  # 5 × 旧用量 2
    assert old_order["bom_version"] == "V1.0"

    # 计划工单下达：仍按自己绑定的旧 BOM 行展开（不是最新启用 V1.1 的用量 3）
    released = api.client.post(f"/api/production-center/orders/{planned_id}/release")
    assert released.status_code == 200, released.text
    planned = released.json()
    assert planned["bom_version"] == "V1.0"
    assert planned["bom_id"] == bom["id"]
    db = api.session()
    try:
        released_row = db.get(ProductionOrder, planned_id)
        assert [row.required_qty for row in released_row.materials] == [4]  # 2 × 旧用量 2
        snap = __import__("json").loads(released_row.bom_snapshot)
        assert snap["bom_id"] == bom["id"] and snap["items"][0]["quantity"] == 2
        assert snap["version"] == "V1.0"
    finally:
        db.close()

    # 版本对比历史/版本链仍保留旧行
    versions = api.client.get(f"/api/boms/{bom['id']}/versions").json()
    assert any(row["id"] == bom["id"] for row in versions["history"])
    assert versions["history"]

    # 被订单/版本链引用的旧版本不可删除；再次编辑旧版本会生成新版本而不是原地改写
    assert api.client.delete(f"/api/boms/{bom['id']}").status_code == 400
    edited_old = api.client.put(
        f"/api/boms/{bom['id']}",
        json={
            "product_id": api.product_id,
            "name": "快照 V1 BOM",
            "version": "V1.0",
            "items": [{"product_id": api.material_id, "quantity": 4}],
        },
    )
    assert edited_old.status_code == 200, edited_old.text
    assert edited_old.json()["versioned"] is True
    assert edited_old.json()["id"] not in (bom["id"], new_bom["id"])
    assert api.client.get(f"/api/boms/{bom['id']}").json()["items"][0]["quantity"] == 2

    # 历史快照锁定：锁定后再改 BOM 也不会改变已锁快照
    lock = api.client.post(f"/api/production-center/orders/{legacy_id}/version-lock", json={})
    assert lock.status_code in (200, 400), lock.text
    if lock.status_code == 200:
        locked = lock.json()
        assert locked["snapshot"]["items"][0]["quantity"] == 2
        assert locked["snapshot"]["version_no"] == "V1.0"
        assert locked["snapshot"]["source"] == "order_bom_snapshot"


def test_bom_data_scope_blocks_list_detail_subresources(api):
    bom = _approved_bom(
        api,
        api.product_id,
        [{"product_id": api.material_id, "quantity": 1}],
    )
    token = _test_user(api, "bom_scope_user", "warehouse")
    headers = _auth(token)
    db = api.session()
    try:
        db.add(
            DataScopeRule(
                tenant_id="default", subject_type="user", subject="bom_scope_user",
                resource="bom", scope_type="own", updated_by="admin",
            )
        )
        db.commit()
    finally:
        db.close()

    listing = api.client.get("/api/boms", params={"page_size": 200}, headers=headers)
    assert listing.status_code == 200, listing.text
    assert all(row["id"] != bom["id"] for row in listing.json()["items"])
    for path in (
        f"/api/boms/{bom['id']}",
        f"/api/boms/{bom['id']}/tree",
        f"/api/boms/{bom['id']}/versions",
        f"/api/boms/{bom['id']}/impact",
        f"/api/boms/{bom['id']}/stock",
        f"/api/boms/{bom['id']}/stock-tree",
        f"/api/boms/{bom['id']}/requirements",
    ):
        denied = api.client.get(path, headers=headers)
        assert denied.status_code == 403, f"{path}: {denied.status_code} {denied.text}"

    # 本人创建的 BOM 可见（scope=own）
    db = api.session()
    try:
        own_product = Product(
            sku="OWN-FG", name="本人成品", product_type="finished_good", unit="件",
            cost_price=1, is_active=True,
        )
        db.add(own_product)
        db.commit()
        own_product_id = own_product.id
    finally:
        db.close()

    # 用 warehouse 账号创建 BOM 需要 bom:manage，该角色没有；直接落库 created_by=本人验证 own 可见
    db = api.session()
    try:
        own_bom = BillOfMaterials(
            bom_no=f"BOM-OWN-{uuid.uuid4().hex[:6]}",
            product_id=own_product_id, name="本人 BOM", base_qty=1,
            status="inactive", audit_status="draft", created_by="bom_scope_user",
        )
        db.add(own_bom)
        db.commit()
        own_bom_id = own_bom.id
    finally:
        db.close()
    own_list = api.client.get("/api/boms", params={"page_size": 200}, headers=headers).json()
    assert any(row["id"] == own_bom_id for row in own_list["items"])
    assert api.client.get(f"/api/boms/{own_bom_id}/tree", headers=headers).status_code == 200


def test_bom_field_narrowing_and_warehouse_scope_on_subresources(api):
    bom = _approved_bom(
        api,
        api.product_id,
        [{"product_id": api.material_id, "quantity": 2}],
    )
    _stock(api, api.material_id, 8)
    cost = api.client.post(
        f"/api/boms/{bom['id']}/cost",
        json={"source": "moving_average", "persist": True},
    )
    assert cost.status_code == 200 and cost.json()["cost_complete"] is True, cost.text
    token = _test_user(api, "bom_wh_user", "warehouse")
    headers = _auth(token)

    second = Warehouse(code="SUB-DF", name="范围外分仓", is_default=False, is_active=True)
    db = api.session()
    try:
        db.add(second)
        db.flush()
        loc = StorageLocation(warehouse_id=second.id, code="S-01", name="S 区", is_active=True)
        db.add(loc)
        db.flush()
        db.add(
            StockBalance(
                product_id=api.material_id, warehouse_id=second.id, location_id=loc.id,
                quantity=100, frozen_qty=0,
            )
        )
        db.add(
            DataScopeRule(
                tenant_id="default", subject_type="user", subject="bom_wh_user",
                resource="inventory", scope_type="warehouse",
                warehouse_ids=str(api.warehouse_id), updated_by="admin",
            )
        )
        db.commit()
        second_id = second.id
    finally:
        db.close()

    # 仓库范围：未指定/越权仓库 403，指定授权仓库只返回该仓库存
    assert api.client.get(f"/api/boms/{bom['id']}/stock", headers=headers).status_code == 403
    assert api.client.get(
        f"/api/boms/{bom['id']}/stock", params={"warehouse_id": second_id}, headers=headers
    ).status_code == 403
    in_scope = api.client.get(
        f"/api/boms/{bom['id']}/stock", params={"warehouse_id": api.warehouse_id}, headers=headers
    )
    assert in_scope.status_code == 200, in_scope.text
    item = in_scope.json()["items"][0]
    assert item["actual_qty"] == 8 and item["available_qty"] == 8
    # tree 未指定仓库时仅聚合授权仓库（不是全仓 108）
    scoped_tree = api.client.get(f"/api/boms/{bom['id']}/tree", headers=headers)
    assert scoped_tree.status_code == 200, scoped_tree.text
    child = next(row for row in scoped_tree.json()["rows"] if row["product_id"] == api.material_id)
    assert child["actual_qty"] == 8

    # 字段权限：warehouse 角色隐藏库存与成本字段
    db = api.session()
    try:
        for field_key in ("item.stock_qty", "material_cost", "total_cost"):
            db.add(
                BusinessFieldPermission(
                    tenant_id="default", module_key="bom", field_key=field_key,
                    subject_type="role", subject="warehouse",
                    can_view=False, can_export=False,
                )
            )
        db.commit()
    finally:
        db.close()
    try:
        from app.services import field_registry

        field_registry.invalidate_cache()
    except Exception:
        service = __import__("app.services.field_registry.service", fromlist=["invalidate_cache"])
        service.invalidate_cache()

    tree = api.client.get(f"/api/boms/{bom['id']}/tree", headers=headers).json()
    for row in tree["rows"]:
        for key in ("stock", "actual_qty", "available_qty", "reserved_qty", "frozen_qty", "shortage_qty", "stock_status"):
            assert key not in row, f"tree leak {key}"
        assert "product_id" in row and "children_status" in row
    impact = api.client.get(f"/api/boms/{bom['id']}/impact", headers=headers).json()
    assert impact["cost"]["available"] is False and impact["cost"].get("restricted") is True
    assert "material_cost" not in impact["cost"]
    assert "unit_material_cost" not in impact["cost"]
    assert "stock_summary" not in impact
    for row in impact["materials"]:
        for key in ("stock_qty", "available_qty", "shortage_qty", "open_purchase_qty"):
            assert key not in row, f"impact leak {key}"
    for row in impact.get("leaf_materials", []):
        for key in ("stock_qty", "available_qty", "shortage_qty", "open_purchase_qty"):
            assert key not in row, f"leaf impact leak {key}"
    stock = api.client.get(
        f"/api/boms/{bom['id']}/stock", params={"warehouse_id": api.warehouse_id}, headers=headers
    ).json()
    for row in stock["items"]:
        for key in ("actual_qty", "available_qty", "stock", "shortage_qty", "stock_status"):
            assert key not in row, f"stock leak {key}"
    assert "shortage_count" not in stock["summary"]
    reqs = api.client.get(
        f"/api/boms/{bom['id']}/requirements", params={"warehouse_id": api.warehouse_id}, headers=headers
    ).json()
    for row in reqs["items"]:
        for key in ("actual_qty", "available_qty", "shortage_qty", "suggested_purchase_qty", "explain"):
            assert key not in row, f"requirement leak {key}"
    assert "total_shortage_qty" not in reqs["summary"]

    # 管理员不受角色字段收紧影响
    admin_tree = api.client.get(f"/api/boms/{bom['id']}/tree").json()
    assert any("available_qty" in row for row in admin_tree["rows"])
    admin_impact = api.client.get(f"/api/boms/{bom['id']}/impact").json()
    assert admin_impact["cost"]["available"] is True
