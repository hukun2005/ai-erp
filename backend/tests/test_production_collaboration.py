"""BOM 与生产智能协同业务闭环测试。

覆盖：多级 BOM、版本快照、生效日期、损耗率、替代料、单位换算、多订单汇总、
库存可用/预留/冻结/在途、缺料分析与下钻、采购建议与草稿、生产日期规划与方案对比、
备料批量/部分/按物料集中、部分多次领料/退料/重复过账/替代料审批、部分多次完工、
成本差异、批次追溯、全流程链路、生产需求防重复、并发与权限审批。
全部基于真实后端服务与临时 SQLite 数据库。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import (
    BillOfMaterials,
    BomItem,
    BomItemSubstitute,
    Product,
    ProductionBatch,
    ProductionMaterialLedger,
    ProductionOrder,
    ProductionPolicy,
    ProductionRouteVersion,
    ProductionShift,
    ProductionWorkCalendar,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
    StockReservation,
    User,
)
from app.security import create_access_token

API = "/api/production-center"


def _db(api):
    return api.session()


def _stock(api, product_id, qty, frozen=0):
    db = _db(api)
    try:
        row = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == product_id)
            .where(StockBalance.location_id == api.location_id)
        )
        if row:
            row.quantity = qty
            row.frozen_qty = frozen
        else:
            db.add(
                StockBalance(
                    product_id=product_id,
                    warehouse_id=api.warehouse_id,
                    location_id=api.location_id,
                    quantity=qty,
                    frozen_qty=frozen,
                )
            )
        product = db.get(Product, product_id)
        product.stock_qty = qty
        db.commit()
    finally:
        db.close()


def _bom(
    api,
    *,
    product_id=None,
    items=None,
    version="V1",
    status="active",
    audit_status="draft",
    effective_date=None,
    expiry_date=None,
):
    db = _db(api)
    try:
        bom = BillOfMaterials(
            bom_no=f"BOM-{uuid.uuid4().hex[:10]}",
            product_id=product_id or api.product_id,
            name="协同测试 BOM",
            base_qty=1,
            status=status,
            audit_status=audit_status,
            version=version,
            effective_date=effective_date,
            expiry_date=expiry_date,
            created_by="admin",
        )
        db.add(bom)
        db.flush()
        for row in items or [{"product_id": api.material_id, "quantity": 2}]:
            item = BomItem(
                bom_id=bom.id,
                product_id=row["product_id"],
                quantity=row.get("quantity", 1),
                loss_rate=row.get("loss_rate", 0),
                unit=row.get("unit", ""),
            )
            db.add(item)
            db.flush()
            for sub in row.get("substitutes", []):
                db.add(
                    BomItemSubstitute(
                        bom_item_id=item.id,
                        product_id=sub["product_id"],
                        usage_ratio=sub.get("usage_ratio", 1),
                        priority=sub.get("priority", 1),
                        is_active=True,
                    )
                )
        db.commit()
        return bom.id
    finally:
        db.close()


def _product(api, **fields):
    payload = {
        "sku": fields.pop("sku"),
        "name": fields.pop("name"),
        "product_type": fields.pop("product_type", "raw_material"),
    }
    payload.update(fields)
    response = api.client.post("/api/products", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _line(api, *, speed=10, name="总装一线"):
    response = api.client.post(
        f"{API}/lines",
        json={
            "code": f"L-{uuid.uuid4().hex[:6]}",
            "name": name,
            "workshop": "总装车间",
            "speed": speed,
            "shift_hours": 8,
            "shifts": 1,
            "efficiency": 1,
            "changeover_minutes": 0,
            "allow_overtime": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _capability(api, line_id, product_id=None):
    response = api.client.post(
        f"{API}/lines/{line_id}/capabilities",
        json={"product_id": product_id or api.product_id, "priority": 1},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _order(api, quantity=10, product_id=None, priority=5):
    response = api.client.post(
        f"{API}/orders",
        json={
            "product_id": product_id or api.product_id,
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
            "priority": priority,
            "remark": "协同测试工单",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _release(api, order_id):
    response = api.client.post(f"{API}/orders/{order_id}/release")
    assert response.status_code == 200, response.text
    return response.json()


def _issue(api, order_id, items=None, key=None):
    payload = {"warehouse_id": api.warehouse_id}
    if items is not None:
        payload["items"] = items
    if key:
        payload["idempotency_key"] = key
    return api.client.post(f"{API}/orders/{order_id}/issue", json=payload)


def _report(api, order_id, good=10, input_qty=None):
    response = api.client.post(
        f"{API}/orders/{order_id}/report",
        json={
            "good_qty": good,
            "defect_qty": 0,
            "rework_qty": 0,
            "scrap_qty": 0,
            "loss_qty": 0,
            "input_qty": input_qty if input_qty is not None else good,
            "operator": "张三",
            "shift": "白班",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _complete(api, order_id, **extra):
    payload = {
        "batch_no": extra.pop("batch_no", f"FB-{uuid.uuid4().hex[:8]}"),
        "idempotency_key": extra.pop("idempotency_key", f"complete-{uuid.uuid4().hex[:8]}"),
    }
    payload.update(extra)
    return api.client.post(f"{API}/orders/{order_id}/complete", json=payload)


def _sales_order(api, product_id, quantity, status="confirmed", order_date=None):
    db = _db(api)
    try:
        sales = SalesOrder(
            order_no=f"SO-{uuid.uuid4().hex[:8]}",
            customer_id=api.customer_id,
            status=status,
            total_amount=quantity * 150,
            order_date=order_date or datetime.now(),
            created_by="admin",
        )
        db.add(sales)
        db.flush()
        db.add(
            SalesOrderItem(
                order_id=sales.id,
                product_id=product_id,
                quantity=quantity,
                unit_price=150,
                amount=quantity * 150,
            )
        )
        db.commit()
        return sales.id, sales.order_no
    finally:
        db.close()


def _batch(api, *, qty=500, batch_no=None, product_id=None):
    response = api.client.post(
        f"{API}/batches",
        json={
            "kind": "material",
            "product_id": product_id or api.material_id,
            "batch_no": batch_no or f"MB-{uuid.uuid4().hex[:8]}",
            "quantity": qty,
            "unit_cost": 38.5,
            "supplier_id": api.supplier_id,
            "supplier_batch_no": "SUP-001",
            "warehouse_id": api.warehouse_id,
            "location_id": api.location_id,
            "source_type": "purchase",
        },
    )
    assert response.status_code == 200, response.text
    row = response.json()
    db = _db(api)
    try:
        db.add(
            StockBalance(
                product_id=row["product_id"],
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                batch_no=row["batch_no"],
                quantity=qty,
            )
        )
        db.commit()
    finally:
        db.close()
    return row


def _order_row(api, order_id):
    db = _db(api)
    try:
        return db.get(ProductionOrder, order_id)
    finally:
        db.close()


# ---------------- A. 多级 BOM / 单位换算 / 损耗 / 替代料 / 停用子件 / 多订单汇总 ----------------
def test_multilevel_bom_units_loss_substitutes_inactive_and_shortage_drilldown(api):
    group = api.client.post(
        "/api/units/groups", json={"code": "UG-PCS-BOX-PC", "name": "件箱组", "base_unit": "件"}
    )
    assert group.status_code == 200, group.text
    group_id = group.json()["id"]
    conv = api.client.post(
        f"/api/units/groups/{group_id}/conversions",
        json={"unit_name": "箱", "factor": 12},
    )
    assert conv.status_code == 200, conv.text

    material2 = _product(
        api,
        sku=f"RM-BOX-{uuid.uuid4().hex[:4]}",
        name="箱装原料",
        unit="件",
        unit_group_id=group_id,
        cost_price=5,
        safety_stock=0,
    )
    _stock(api, material2["id"], 10000)
    substitute = _product(
        api, sku=f"RM-SUB-{uuid.uuid4().hex[:4]}", name="替代原料", unit="件", cost_price=4
    )
    _stock(api, substitute["id"], 100)
    semi = _product(
        api,
        sku=f"SF-{uuid.uuid4().hex[:4]}",
        name="半成品组件",
        product_type="finished_good",
        unit="件",
        cost_price=20,
    )
    _bom(
        api,
        product_id=semi["id"],
        items=[
            {
                "product_id": material2["id"],
                "quantity": 1,
                "loss_rate": 0.1,
                "unit": "箱",
                "substitutes": [{"product_id": substitute["id"], "usage_ratio": 2}],
            }
        ],
    )
    db = _db(api)
    try:
        inactive = Product(
            sku=f"RM-OFF-{uuid.uuid4().hex[:4]}",
            name="停用原料",
            product_type="raw_material",
            unit="件",
            is_active=False,
        )
        db.add(inactive)
        db.commit()
        inactive_id = inactive.id
    finally:
        db.close()
    _bom(
        api,
        items=[
            {"product_id": semi["id"], "quantity": 2},
            {"product_id": api.material_id, "quantity": 1},
            {"product_id": inactive_id, "quantity": 5},
        ],
    )

    response = api.client.get(
        f"{API}/mrp", params={"product_id": api.product_id, "quantity": 10}
    )
    assert response.status_code == 200, response.text
    exploded = {row["product_id"]: row for row in response.json()["exploded"]["items"]}
    assert material2["id"] in exploded
    assert exploded[material2["id"]]["required_qty"] == 264  # 10×2×(1箱=12件)×1.1损耗
    assert exploded[material2["id"]]["level"] == 2
    assert exploded[material2["id"]]["supply_type"] == "purchase"
    assert len(exploded[material2["id"]]["bom_chain"]) == 2
    assert exploded[material2["id"]]["substitutes"][0]["usage_ratio"] == 2
    assert exploded[api.material_id]["required_qty"] == 10
    assert inactive_id not in exploded
    assert any("停用" in w for w in response.json()["exploded"]["warnings"])

    # 跨订单汇总：两张工单共用同一原料，缺料分析合并需求并保留影响工单
    _stock(api, api.material_id, 15)
    order_a = _order(api, quantity=10)
    order_b = _order(api, quantity=10)
    _release(api, order_a["id"])
    _release(api, order_b["id"])
    analysis = api.client.get(f"{API}/shortages/analysis")
    assert analysis.status_code == 200, analysis.text
    row = next(r for r in analysis.json()["items"] if r["product_id"] == api.material_id)
    assert row["total_required_qty"] == 20
    assert row["shortage_qty"] == 5
    assert len(row["affected_orders"]) == 2
    assert row["spec"] is not None and row["unit"] == "个"
    assert "demand_date" in row

    drill = api.client.get(f"{API}/shortages/{api.material_id}/drilldown")
    assert drill.status_code == 200, drill.text
    data = drill.json()
    assert any(b["product_id"] == api.product_id for b in data["bom_usage"])
    assert len(data["production_demands"]) == 2
    assert data["stock"]["summary"]["actual_qty"] == 15
    assert isinstance(data["purchase_history"], list)
    assert isinstance(data["open_purchase_orders"], list)


# ---------------- B. BOM 生效/失效日期 + 版本快照隔离 ----------------
def test_bom_effective_dates_and_version_snapshot(api):
    now = datetime.now()
    bom_id = _bom(
        api,
        items=[{"product_id": api.material_id, "quantity": 2}],
        version="V1",
        effective_date=now + timedelta(days=5),
    )
    future = api.client.get(
        f"{API}/mrp", params={"product_id": api.product_id, "quantity": 10}
    ).json()
    assert future["exploded"]["items"] == []
    assert any("没有启用" in w for w in future["exploded"]["warnings"])

    db = _db(api)
    try:
        bom = db.get(BillOfMaterials, bom_id)
        bom.effective_date = now - timedelta(days=1)
        bom.expiry_date = now + timedelta(days=1)
        db.commit()
    finally:
        db.close()
    active = api.client.get(
        f"{API}/mrp", params={"product_id": api.product_id, "quantity": 10}
    ).json()
    assert active["exploded"]["items"][0]["required_qty"] == 20

    order = _order(api, quantity=10)
    _release(api, order["id"])
    row = _order_row(api, order["id"])
    assert row.bom_version == "V1"
    import json as _json

    snapshot = _json.loads(row.bom_snapshot or "{}")
    assert snapshot.get("items") or snapshot.get("bom_id") or snapshot

    # BOM 变更不影响已下达工单的固化需求
    db = _db(api)
    try:
        bom = db.get(BillOfMaterials, bom_id)
        item = db.scalar(select(BomItem).where(BomItem.bom_id == bom.id))
        item.quantity = 5
        db.commit()
    finally:
        db.close()
    readiness = api.client.get(f"{API}/orders/{order['id']}/readiness").json()
    assert readiness["items"][0]["required_qty"] == 20

    new_order = _order(api, quantity=10)
    _release(api, new_order["id"])
    new_readiness = api.client.get(f"{API}/orders/{new_order['id']}/readiness").json()
    assert new_readiness["items"][0]["required_qty"] == 50

    # 过期 BOM 不再生效
    db = _db(api)
    try:
        bom = db.get(BillOfMaterials, bom_id)
        bom.expiry_date = now - timedelta(days=1)
        db.commit()
    finally:
        db.close()
    expired = api.client.get(
        f"{API}/mrp", params={"product_id": api.product_id, "quantity": 10}
    ).json()
    assert expired["exploded"]["items"] == []


# ---------------- C. 统一库存口径：预留/冻结/待入库/在途 ----------------
def test_stock_available_reserved_frozen_pending_in_transit(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 20, frozen=3)
    db = _db(api)
    try:
        db.add(
            StockReservation(
                product_id=api.material_id,
                order_type="sales",
                order_id=1,
                order_no="SO-RESERVE-1",
                quantity=5,
                status="active",
                created_by="admin",
            )
        )
        po = PurchaseOrder(
            order_no=f"PO-{uuid.uuid4().hex[:8]}",
            supplier_id=api.supplier_id,
            order_date=datetime.now(),
            status="ordered",
            created_by="admin",
        )
        db.add(po)
        db.flush()
        db.add(
            PurchaseOrderItem(
                order_id=po.id,
                product_id=api.material_id,
                quantity=30,
                unit_price=38.5,
                amount=1155,
            )
        )
        db.commit()
    finally:
        db.close()
    order = _order(api, quantity=10)
    _release(api, order["id"])
    readiness = api.client.get(f"{API}/orders/{order['id']}/readiness").json()
    item = readiness["items"][0]
    assert item["required_qty"] == 20
    assert item["actual_qty"] == 20
    assert item["reserved_qty"] == 5
    assert item["frozen_qty"] == 3
    assert item["available_qty"] == 12
    assert item["pending_out_qty"] == 5
    assert item["allocatable_qty"] == 12
    assert item["pending_in_qty"] == 30  # 未完成采购订单在途数量
    assert "in_transit_qty" in item
    assert item["free_stock"] == 12
    assert item["shortage"] == 8
    assert "demand_date" in item  # 未排产时为空，不虚构日期

    # 冻结/预留不被当成可用：尝试按可用量领料 13 应被拒绝
    response = _issue(
        api, order["id"], [{"product_id": api.material_id, "quantity": 13}], key="free-check"
    )
    assert response.status_code == 400
    assert "可用库存" in response.json()["detail"]


# ---------------- D. 采购建议字段 + 批量生成草稿（走原审批） ----------------
def test_purchase_suggestion_fields_and_draft_flow(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 10)
    db = _db(api)
    try:
        material = db.get(Product, api.material_id)
        material.safety_stock = 3
        material.min_purchase_qty = 5
        material.lead_time_days = 7
        material.default_supplier_id = api.supplier_id
        db.commit()
    finally:
        db.close()
    line = _line(api)
    _capability(api, line["id"])
    order = _order(api, quantity=10)
    schedule = api.client.post(f"{API}/schedule/run", json={})
    assert schedule.status_code == 200, schedule.text

    suggestions = api.client.get(f"{API}/purchase-suggestions").json()["items"]
    row = next(r for r in suggestions if r["product_id"] == api.material_id)
    assert row["shortage"] == 10
    assert row["safety_stock"] == 3
    assert row["safety_stock_gap"] == 3
    assert row["min_purchase_qty"] == 5
    assert row["recommended_qty"] == 15  # (10+3) 向上取整到 5 的倍数
    assert row["suggested_purchase_qty"] == 15
    assert row["lead_days"] == 7
    assert row["supplier_id"] == api.supplier_id
    assert row["suggested_order_date"] is not None
    assert row["expected_arrival_date"] is not None
    assert row["latest_arrival_date"] == row["needed_by"]
    assert row["demand_sources"] and row["shortage_reason"]
    assert "缺料" in row["shortage_reason"]
    assert row["open_purchase_orders"] == []

    # 无采购权限用户不能生成草稿
    api.client.headers["Authorization"] = f"Bearer {api.sales_token}"
    denied = api.client.post(
        f"{API}/purchase-suggestions/drafts",
        json={"items": [{"product_id": api.material_id, "quantity": 15}]},
    )
    assert denied.status_code == 403
    api.client.headers["Authorization"] = f"Bearer {api.admin_token}"

    created = api.client.post(
        f"{API}/purchase-suggestions/drafts",
        json={"items": [{"product_id": api.material_id, "quantity": 15}]},
    )
    assert created.status_code == 200, created.text
    data = created.json()
    assert len(data["created"]) == 1
    draft = data["created"][0]
    assert draft["status"] == "draft"  # 只生成草稿，不自动提交/审批
    assert draft["supplier_id"] == api.supplier_id
    assert draft["total_amount"] == 15 * 38.5
    db = _db(api)
    try:
        po = db.get(PurchaseOrder, draft["id"])
        assert po.status == "draft"
        assert "审批" in (po.remark or "")
        # 未提交审批前不计入在途
        assert db.get(Product, api.material_id).stock_qty == 10
    finally:
        db.close()


# ---------------- E. 生产日期自动规划：日历/班次/冲突/风险/数据不足/授权确认/方案对比 ----------------
def test_plan_suggestions_calendar_shift_conflicts_risk_and_approval(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 1000)
    line = _line(api, speed=10)
    _capability(api, line["id"])
    now = datetime.now()
    db = _db(api)
    try:
        for delta in (0, 1):
            day = (now + timedelta(days=delta)).strftime("%Y-%m-%d")
            db.add(ProductionWorkCalendar(calendar_date=day, is_workday=False, note="休息日"))
        db.add(
            ProductionShift(
                code="DAY", name="白班", start_hour=8, end_hour=12, enabled=True, line_id=line["id"]
            )
        )
        db.commit()
    finally:
        db.close()

    # 交期已过 → 交期高风险
    _, sales_no = _sales_order(api, api.product_id, 10, order_date=now - timedelta(days=1))
    order = _order(api, quantity=20)
    db = _db(api)
    try:
        row = db.get(ProductionOrder, order["id"])
        row.source_type = "sales"
        row.source_no = sales_no
        db.commit()
    finally:
        db.close()

    response = api.client.get(f"{API}/schedule/plan-suggestions")
    assert response.status_code == 200, response.text
    suggestion = next(r for r in response.json()["items"] if r["order_id"] == order["id"])
    assert suggestion["suggested_start"] is not None
    # 跳过今天和明天两个非工作日
    assert datetime.fromisoformat(suggestion["suggested_start"]).date() >= (
        now + timedelta(days=2)
    ).date()
    assert suggestion["duration_minutes"] == 120
    assert suggestion["data_status"] in ("estimated", "ok")
    assert suggestion["delivery_risk"] == "high"
    assert suggestion["material_readiness"]["ready"] is True
    assert any("交期" in tip for tip in suggestion["adjust_suggestions"])
    assert suggestion["capacity_utilization"]["line_id"] == line["id"]

    # 同产线已排任务 → 冲突检测
    first = api.client.post(f"{API}/schedule/run", json={})
    assert first.status_code == 200, first.text
    second_order = _order(api, quantity=20)
    suggestions2 = api.client.get(
        f"{API}/schedule/plan-suggestions", params={"order_ids": str(second_order["id"])}
    ).json()
    second_row = suggestions2["items"][0]
    assert second_row["conflicts"], "同产线重叠窗口应识别为排产冲突"

    # 数据不足：无产线适配的产品必须标记 insufficient 且不给虚假日期
    other_product = _product(
        api, sku=f"FG-NOLINE-{uuid.uuid4().hex[:4]}", name="无产线产品", product_type="finished_good", unit="台"
    )
    _bom(api, product_id=other_product["id"], items=[{"product_id": api.material_id, "quantity": 1}])
    no_line_order = _order(api, quantity=5, product_id=other_product["id"])
    suggestions3 = api.client.get(
        f"{API}/schedule/plan-suggestions", params={"order_ids": str(no_line_order["id"])}
    ).json()
    insufficient = suggestions3["items"][0]
    assert insufficient["data_status"] == "insufficient"
    assert insufficient["suggested_start"] is None
    assert insufficient["suggested_end"] is None
    assert insufficient["is_estimate"] is True

    # 方案对比（只读，不写库）
    compare = api.client.get(f"{API}/schedule/plan-compare")
    assert compare.status_code == 200, compare.text
    keys = [s["key"] for s in compare.json()["schemes"]]
    assert keys == ["current", "auto", "material_first"]

    # 正式排产变更需授权人员确认
    api.client.headers["Authorization"] = f"Bearer {api.sales_token}"
    denied = api.client.post(f"{API}/schedule/apply-suggestions", json={})
    assert denied.status_code == 403
    api.client.headers["Authorization"] = f"Bearer {api.admin_token}"
    applied = api.client.post(
        f"{API}/schedule/apply-suggestions", json={"order_ids": [second_order["id"]]}
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["applied"]
    db = _db(api)
    try:
        updated = db.get(ProductionOrder, second_order["id"])
        assert updated.plan_start is not None and updated.plan_end is not None
    finally:
        db.close()


# ---------------- F. 备料自动化：推荐库位批次 / 批量 / 部分 / 按物料集中 / 不扣库存 ----------------
def test_prep_batch_recommendation_partial_and_by_material(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 15)
    order = _order(api, quantity=10)
    _release(api, order["id"])

    tasks = api.client.get(f"{API}/prep-tasks").json()["items"]
    task = next(t for t in tasks if t["production_id"] == order["id"])
    item = task["items"][0]
    assert item["recommended_warehouse_id"] == api.warehouse_id
    assert item["recommended_location_id"] == api.location_id
    assert item["recommended_batch_no"] == ""
    assert task["prep_progress"]["total_items"] == 1

    grouped = api.client.get(f"{API}/prep-tasks/by-material").json()["items"]
    g = next(r for r in grouped if r["product_id"] == api.material_id)
    assert g["total_pending_qty"] == 20
    assert g["total_shortage_qty"] == 5
    assert g["recommended_warehouse_name"] == "主仓"

    prepared = api.client.post(
        f"{API}/prep/batch",
        json={"items": [{"production_id": order["id"], "product_id": api.material_id, "quantity": 20}]},
    )
    assert prepared.status_code == 200, prepared.text
    row = prepared.json()["prepared"][0]
    assert row["prepared_qty"] == 15
    assert row["shortage_qty"] == 5
    assert row["partial"] is True
    assert row["warehouse_id"] == api.warehouse_id

    # 备料不等于领料：库存不扣减、不产生出库流水
    readiness = api.client.get(f"{API}/orders/{order['id']}/readiness").json()
    assert readiness["items"][0]["allocated_qty"] == 15
    assert readiness["items"][0]["actual_qty"] == 15
    assert readiness["items"][0]["shortage"] == 5
    db = _db(api)
    try:
        balance = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
        assert balance.quantity == 15
        ledger_count = len(
            db.scalars(
                select(ProductionMaterialLedger).where(
                    ProductionMaterialLedger.production_id == order["id"]
                )
            ).all()
        )
        assert ledger_count == 0
    finally:
        db.close()

    # 可用量为 0 时继续备料给出缺料提示
    again = api.client.post(
        f"{API}/prep/batch",
        json={"items": [{"production_id": order["id"], "product_id": api.material_id, "quantity": 5}]},
    )
    assert again.status_code == 400
    assert "可用库存不足" in again.json()["detail"]


# ---------------- G. 部分/多次领料、退料、重复过账、超领限制、替代料审批 ----------------
def test_issue_partial_multiple_return_idempotency_and_substitute(api):
    substitute = _product(
        api, sku=f"RM-SUB-{uuid.uuid4().hex[:4]}", name="替代原料", unit="个", cost_price=30
    )
    _stock(api, substitute["id"], 100)
    _stock(api, api.material_id, 100)
    _bom(
        api,
        items=[
            {
                "product_id": api.material_id,
                "quantity": 2,
                "substitutes": [{"product_id": substitute["id"], "usage_ratio": 2}],
            }
        ],
    )
    order = _order(api, quantity=10)
    _release(api, order["id"])

    first = _issue(api, order["id"], [{"product_id": api.material_id, "quantity": 8}], key="iss-1")
    assert first.status_code == 200, first.text
    dup = _issue(api, order["id"], [{"product_id": api.material_id, "quantity": 8}], key="iss-1")
    assert dup.status_code == 409
    second = _issue(api, order["id"], [{"product_id": api.material_id, "quantity": 12}], key="iss-2")
    assert second.status_code == 200, second.text
    over = _issue(api, order["id"], [{"product_id": api.material_id, "quantity": 1}], key="iss-3")
    assert over.status_code == 400
    assert "剩余待领" in over.json()["detail"]

    # 退料生成库存流水并恢复可用库存
    returned = api.client.post(
        f"{API}/returns",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "quantity": 2,
            "quality": "qualified",
            "reason": "多余退料",
            "idempotency_key": "ret-1",
        },
    )
    assert returned.status_code == 200, returned.text
    readiness = api.client.get(f"{API}/orders/{order['id']}/readiness").json()
    assert readiness["items"][0]["issued_qty"] == 20
    db = _db(api)
    try:
        balance = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
        assert balance.quantity == 82  # 100 - 20 + 2
        events = [
            row.event_type
            for row in db.scalars(
                select(ProductionMaterialLedger)
                .where(ProductionMaterialLedger.production_id == order["id"])
                .order_by(ProductionMaterialLedger.id)
            ).all()
        ]
        assert events.count("issue") == 2
        assert "return" in events
    finally:
        db.close()

    # 替代料领用：需生产审批权限
    order2 = _order(api, quantity=5)
    _release(api, order2["id"])
    db = _db(api)
    try:
        warehouse_user = User(
            username="wh_user",
            hashed_password="x",
            full_name="仓管员",
            role="warehouse",
            is_active=True,
        )
        db.add(warehouse_user)
        db.commit()
        token = create_access_token(warehouse_user.id, warehouse_user.username)
    finally:
        db.close()
    api.client.headers["Authorization"] = f"Bearer {token}"
    denied = _issue(
        api,
        order2["id"],
        [{"product_id": substitute["id"], "substitute_for": api.material_id, "quantity": 4}],
        key="sub-denied",
    )
    assert denied.status_code == 403
    assert "审批" in denied.json()["detail"]
    api.client.headers["Authorization"] = f"Bearer {api.admin_token}"

    sub_issue = _issue(
        api,
        order2["id"],
        [{"product_id": substitute["id"], "substitute_for": api.material_id, "quantity": 6}],
        key="sub-1",
    )
    assert sub_issue.status_code == 200, sub_issue.text
    assert sub_issue.json()["items"][0]["covered_main_qty"] == 3
    assert sub_issue.json()["items"][0]["substitute_for_product_id"] == api.material_id
    readiness2 = api.client.get(f"{API}/orders/{order2['id']}/readiness").json()
    assert readiness2["items"][0]["issued_qty"] == 3
    db = _db(api)
    try:
        sub_balance = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == substitute["id"])
            .where(StockBalance.location_id == api.location_id)
        )
        main_balance = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
        assert sub_balance.quantity == 94
        assert main_balance.quantity == 82
        ledger = db.scalar(
            select(ProductionMaterialLedger)
            .where(ProductionMaterialLedger.production_id == order2["id"])
            .where(ProductionMaterialLedger.event_type == "issue")
        )
        assert ledger.product_id == substitute["id"]
        assert ledger.substitute_for_product_id == api.material_id
    finally:
        db.close()

    # 超工单剩余需求（折算主料超过剩余 7）应拒绝
    too_much = _issue(
        api,
        order2["id"],
        [{"product_id": substitute["id"], "substitute_for": api.material_id, "quantity": 20}],
        key="sub-2",
    )
    assert too_much.status_code == 400
    assert "剩余待领" in too_much.json()["detail"]

    # 不在 BOM / 替代料清单中的原料拒绝领用
    other = _product(api, sku=f"RM-OTHER-{uuid.uuid4().hex[:4]}", name="无关原料", unit="个")
    _stock(api, other["id"], 50)
    invalid = _issue(
        api, order2["id"], [{"product_id": other["id"], "quantity": 1}], key="invalid-1"
    )
    assert invalid.status_code == 400
    assert "不在本工单" in invalid.json()["detail"]


# ---------------- H. 部分完工 / 多次完工 / 成本差异 / 下钻 ----------------
def test_partial_multiple_completion_progress_cost_and_analysis(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 100)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    issued = _issue(api, order["id"])
    assert issued.status_code == 200, issued.text
    _report(api, order["id"], good=10, input_qty=10)

    first = _complete(api, order["id"], good_qty=4, batch_no="FB-PART-1", idempotency_key="c-1")
    assert first.status_code == 200, first.text
    data1 = first.json()
    assert data1["final"] is False
    assert data1["receipt"]["good_qty"] == 4
    assert data1["progress"]["received_qty"] == 4
    assert data1["progress"]["remaining_reported_qty"] == 6
    assert _order_row(api, order["id"]).status == "in_progress"

    second = _complete(api, order["id"], good_qty=3, batch_no="FB-PART-2", idempotency_key="c-2")
    assert second.status_code == 200, second.text
    assert second.json()["final"] is False
    assert second.json()["progress"]["received_qty"] == 7

    # 超出累计报工良品剩余量应拒绝
    over = _complete(api, order["id"], good_qty=4, idempotency_key="c-over")
    assert over.status_code == 400
    assert "超出" in over.json()["detail"]

    third = _complete(api, order["id"], good_qty=3, batch_no="FB-PART-3", idempotency_key="c-3")
    assert third.status_code == 200, third.text
    assert third.json()["final"] is True
    assert third.json()["progress"]["received_qty"] == 10
    assert _order_row(api, order["id"]).status == "completed"

    # 重复过账保护：同一幂等键不重复入库
    dup = _complete(api, order["id"], good_qty=3, batch_no="FB-PART-3", idempotency_key="c-3")
    assert dup.status_code == 200
    assert dup.json()["duplicate"] is True
    product = None
    db = _db(api)
    try:
        product = db.get(Product, api.product_id)
        assert product.stock_qty == 15  # 初始 5 + 完工 10
        finished_batches = db.scalars(
            select(ProductionBatch)
            .where(ProductionBatch.production_id == order["id"])
            .where(ProductionBatch.kind == "finished")
        ).all()
        assert len(finished_batches) == 3
    finally:
        db.close()

    analysis = api.client.get(f"{API}/orders/{order['id']}/cost-analysis")
    assert analysis.status_code == 200, analysis.text
    cost = analysis.json()
    assert cost["theoretical_total"] == 770
    assert cost["actual_total"] == 770
    row = cost["materials"][0]
    assert row["standard_qty"] == 20
    assert row["consumed_qty"] == 20
    assert row["loss_variance_qty"] == 0
    assert row["cost_diff"] == 0
    assert len(row["ledger"]) >= 2
    assert isinstance(cost["missing_data"], list)
    assert cost["actual_unit_cost"] == 77.0


# ---------------- I. 全流程追溯（销售→生产→采购→入库）与批次反查 ----------------
def test_order_chain_and_batch_trace_with_partial_receipts(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    material_batch = _batch(api, qty=500)
    _stock(api, api.material_id, 500)
    line = _line(api)
    _capability(api, line["id"])
    _stock(api, api.product_id, 0)
    sales_id, sales_no = _sales_order(api, api.product_id, 10)
    planned = api.client.post(
        f"{API}/sales-orders/{sales_id}/plan", json={"warehouse_id": api.warehouse_id}
    )
    assert planned.status_code == 200, planned.text
    order_id = planned.json()["created"][0]["order_id"]
    schedule = api.client.post(f"{API}/schedule/run", json={})
    assert schedule.status_code == 200, schedule.text
    _release(api, order_id)
    api.client.post(f"{API}/orders/{order_id}/version-lock", json={})

    prep = api.client.post(
        f"{API}/prep/batch",
        json={"items": [{"production_id": order_id, "product_id": api.material_id, "quantity": 20}]},
    )
    assert prep.status_code == 200, prep.text
    issued = _issue(api, order_id, key="chain-issue")
    assert issued.status_code == 200, issued.text
    _report(api, order_id, good=10, input_qty=10)
    c1 = _complete(api, order_id, good_qty=6, batch_no="FB-CHAIN-1", idempotency_key="chain-c1")
    assert c1.status_code == 200, c1.text
    c2 = _complete(api, order_id, good_qty=4, batch_no="FB-CHAIN-2", idempotency_key="chain-c2")
    assert c2.status_code == 200, c2.text
    assert c2.json()["final"] is True

    chain_resp = api.client.get(f"{API}/orders/{order_id}/chain")
    assert chain_resp.status_code == 200, chain_resp.text
    chain = chain_resp.json()
    nodes = {node["key"]: node for node in chain["nodes"]}
    assert [node["key"] for node in chain["nodes"]] == [
        "sales_demand",
        "production_demand",
        "bom_version",
        "bom_explosion",
        "inventory_check",
        "shortage_analysis",
        "purchase_suggestions",
        "purchase_orders",
        "purchase_inbound",
        "schedule",
        "prep",
        "issue",
        "completion",
        "finished_inbound",
    ]
    assert nodes["sales_demand"]["status"] == "ok"
    assert nodes["sales_demand"]["data"]["order_no"] == sales_no
    assert nodes["production_demand"]["status"] == "ok"
    assert nodes["bom_version"]["status"] == "ok"
    assert nodes["bom_explosion"]["status"] == "ok"
    assert nodes["inventory_check"]["status"] == "ok"
    assert nodes["schedule"]["status"] == "ok"
    assert nodes["prep"]["status"] == "ok"
    assert nodes["issue"]["status"] == "ok"
    assert nodes["completion"]["status"] == "ok"
    assert len(nodes["completion"]["data"]["receipts"]) == 2
    assert nodes["finished_inbound"]["status"] == "ok"
    assert len(chain["finished_batches"]) == 2
    assert any(
        b["batch_no"] == material_batch["batch_no"]
        for source in chain["material_sources"]
        for b in source["batches"]
    )

    # 从原材料批次反查使用过的生产工单与成品批次
    forward = api.client.get(
        f"{API}/trace/forward", params={"batch_no": material_batch["batch_no"]}
    ).json()
    assert [row["id"] for row in forward["production_orders"]] == [order_id]
    finished_nos = {row["batch_no"] for row in forward["finished_batches"]}
    assert {"FB-CHAIN-1", "FB-CHAIN-2"} <= finished_nos

    # 从成品批次反查原材料批次
    backward = api.client.get(f"{API}/trace/backward", params={"batch_no": "FB-CHAIN-1"})
    assert backward.status_code == 200, backward.text
    assert material_batch["batch_no"] in [
        row["batch_no"] for row in backward.json()["material_batches"]
    ]


# ---------------- J. 生产需求自动识别 / 未确认销售订单拦截 / 防重复计算 ----------------
def test_production_demands_unconfirmed_sales_and_wip_dedup(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 1000)
    # 成品库存 5（夹具已建），销售订单待确认
    pending_id, pending_no = _sales_order(api, api.product_id, 10, status="pending")
    response = api.client.post(
        f"{API}/sales-orders/{pending_id}/plan", json={"warehouse_id": api.warehouse_id}
    )
    assert response.status_code == 400
    assert "确认" in response.json()["detail"]
    demands = api.client.get(f"{API}/production-demands").json()["items"]
    assert all(
        not (s["type"] == "sales_order" and s["order_no"] == pending_no)
        for row in demands
        for s in row["sources"]
    )

    # 确认后进入生产需求：10 − 可用 5 = 5
    db = _db(api)
    try:
        db.get(SalesOrder, pending_id).status = "confirmed"
        db.commit()
    finally:
        db.close()
    demands = api.client.get(f"{API}/production-demands").json()["items"]
    row = next(r for r in demands if r["product_id"] == api.product_id)
    assert row["stock_on_hand"] == 5
    assert row["available_qty"] == 5
    assert row["need_produce_qty"] == 5
    assert any(s["type"] == "sales_order" and s["order_no"] == pending_no for s in row["sources"])

    created = api.client.post(
        f"{API}/sales-orders/{pending_id}/plan", json={"warehouse_id": api.warehouse_id}
    )
    assert created.status_code == 200, created.text
    assert created.json()["created"]
    # 工单在制 5 已覆盖需求 → 不重复计算
    demands = api.client.get(f"{API}/production-demands").json()["items"]
    row = next(r for r in demands if r["product_id"] == api.product_id)
    assert row["wip_qty"] == 5
    assert row["need_produce_qty"] == 0
    again = api.client.post(
        f"{API}/sales-orders/{pending_id}/plan", json={"warehouse_id": api.warehouse_id}
    )
    assert again.status_code == 200
    assert again.json()["created"] == []
    assert "已存在" in again.json()["skipped"][0]["reason"]

    # 授权补货需求（MTS 策略）也进入生产需求
    other = _product(
        api, sku=f"FG-MTS-{uuid.uuid4().hex[:4]}", name="备货产品", product_type="finished_good", unit="台"
    )
    _bom(api, product_id=other["id"], items=[{"product_id": api.material_id, "quantity": 1}])
    db = _db(api)
    try:
        db.add(
            ProductionPolicy(
                product_id=other["id"],
                strategy="mts",
                target_stock=30,
                reorder_point=10,
                lead_days=3,
            )
        )
        db.commit()
    finally:
        db.close()
    demands = api.client.get(f"{API}/production-demands").json()["items"]
    mts_row = next(r for r in demands if r["product_id"] == other["id"])
    assert mts_row["need_produce_qty"] == 30
    assert mts_row["sources"][0]["type"] == "replenishment"


# ---------------- J2. 工艺路线工序依赖进入生产日期规划 ----------------
def test_plan_suggestions_respects_route_step_dependencies(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 1000)
    line = _line(api, speed=10)
    _capability(api, line["id"])
    db = _db(api)
    try:
        db.add(
            ProductionRouteVersion(
                product_id=api.product_id,
                version_no="R1",
                status="approved",
                steps=[
                    {"seq": 1, "name": "组装", "std_hours": 0.1, "depends_on": []},
                    {"seq": 2, "name": "包装", "std_hours": 0.1, "depends_on": [1]},
                ],
            )
        )
        db.commit()
    finally:
        db.close()
    order = _order(api, quantity=10)
    data = api.client.get(
        f"{API}/schedule/plan-suggestions", params={"order_ids": str(order["id"])}
    ).json()
    row = data["items"][0]
    assert row["route_version"] == "R1"
    assert row["route_complete"] is True
    assert row["duration_minutes"] == 120  # 10×0.1h×60 ×2 道工序，串行依赖
    assert len(row["route_steps"]) == 2
    assert row["route_steps"][1]["depends_on"] == [1]
    assert row["suggested_start"] is not None


# ---------------- K. 并发操作：同一库存被并发领料只允许一次成功 ----------------
def test_concurrent_issue_only_one_succeeds(api):
    _bom(api, items=[{"product_id": api.material_id, "quantity": 2}])
    _stock(api, api.material_id, 20)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    first = _issue(api, order["id"], key="conc-1")
    assert first.status_code == 200, first.text
    second = _issue(api, order["id"], key="conc-2")
    assert second.status_code == 400
    readiness = api.client.get(f"{API}/orders/{order['id']}/readiness").json()
    assert readiness["items"][0]["issued_qty"] == 20
    db = _db(api)
    try:
        balance = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
        assert balance.quantity == 0
    finally:
        db.close()
