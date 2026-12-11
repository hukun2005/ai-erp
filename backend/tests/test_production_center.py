"""智能生产协同中心端到端测试。

覆盖：产线产能、自动排程与冻结、加急三方案、MRP 缺料与采购建议、物料预留与备料、
领料/消耗/退料、超领审批与发料、损坏处理、报工、完工入库成本、异常中心、学习分析、权限隔离。
所有断言都基于真实数据库与真实库存流水，不使用 Mock 数据。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models import (
    BillOfMaterials,
    BomItem,
    Product,
    ProductionOrder,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
)

API = "/api/production-center"


def _db(api):
    return api.session()


def _bom(api, *, material_qty=2, stock=1000, base_qty=1, version="V1", product_id=None):
    db = _db(api)
    try:
        product_id = product_id or api.product_id
        bom = BillOfMaterials(
            bom_no=f"BOM-{uuid.uuid4().hex[:10]}",
            product_id=product_id,
            name="测试 BOM",
            base_qty=base_qty,
            status="active",
            version=version,
            created_by="admin",
        )
        db.add(bom)
        db.flush()
        db.add(BomItem(bom_id=bom.id, product_id=api.material_id, quantity=material_qty))
        row = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
        if row:
            row.quantity = stock
        else:
            db.add(
                StockBalance(
                    product_id=api.material_id,
                    warehouse_id=api.warehouse_id,
                    location_id=api.location_id,
                    quantity=stock,
                )
            )
        material = db.get(Product, api.material_id)
        material.stock_qty = stock
        db.commit()
        return bom.id
    finally:
        db.close()


def _line(api, *, speed=10, allow_overtime=True, name="总装一线"):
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
            "allow_overtime": allow_overtime,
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
            "remark": "测试工单",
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


def _report(api, order_id, good=10, **extra):
    payload = {
        "good_qty": good,
        "defect_qty": extra.get("defect_qty", 0),
        "rework_qty": extra.get("rework_qty", 0),
        "scrap_qty": extra.get("scrap_qty", 0),
        "loss_qty": extra.get("loss_qty", 0),
        "input_qty": extra.get("input_qty", good),
        "operator": "张三",
        "shift": "白班",
    }
    if extra.get("idempotency_key"):
        payload["idempotency_key"] = extra["idempotency_key"]
    return api.client.post(f"{API}/orders/{order_id}/report", json=payload)


def _stock(api, product_id):
    db = _db(api)
    try:
        product = db.get(Product, product_id)
        return int(product.stock_qty or 0)
    finally:
        db.close()


def _order_row(api, order_id):
    db = _db(api)
    try:
        return db.get(ProductionOrder, order_id)
    finally:
        db.close()


# ---------------- A. 产线与产能 ----------------
def test_line_capability_and_maintenance(api):
    line = _line(api)
    assert line["capacity_minutes_per_day"] == 480
    capability = _capability(api, line["id"])
    assert capability["product_id"] == api.product_id

    response = api.client.post(
        f"{API}/lines/{line['id']}/maintenances",
        json={
            "start_at": "2030-01-01T08:00:00",
            "end_at": "2030-01-01T12:00:00",
            "kind": "maintenance",
            "reason": "年度保养",
        },
    )
    assert response.status_code == 200, response.text
    maintenance = response.json()
    assert maintenance["reason"] == "年度保养"

    utilization = api.client.get(f"{API}/lines/{line['id']}/utilization").json()
    assert utilization["capacity_minutes"] > 0
    assert utilization["rate"] == 0

    removed = api.client.delete(f"{API}/lines/maintenances/{maintenance['id']}")
    assert removed.status_code == 200


# ---------------- B. 自动排程 / 版本 / 冻结 ----------------
def test_auto_schedule_assigns_lines_and_versions(api):
    _bom(api)
    line = _line(api, speed=10)
    _capability(api, line["id"])
    order = _order(api, quantity=20)

    result = api.client.post(f"{API}/schedule/run", json={"reason": "首次排程"}).json()
    assert result["dry_run"] is False
    assert result["version"] == 1
    assert len(result["assignments"]) == 1
    assert result["assignments"][0]["line_name"] == "总装一线"
    assert result["summary"]["total_hours"] == 2.0

    row = _order_row(api, order["id"])
    assert row.status == "planned"
    assert row.plan_start is not None and row.plan_end > row.plan_start
    assert row.line_id == line["id"]

    versions = api.client.get(f"{API}/plan-versions").json()
    assert versions[0]["version"] == 1
    assert len(versions[0]["items"]) == 1


def test_schedule_dry_run_does_not_write(api):
    _bom(api)
    line = _line(api)
    _capability(api, line["id"])
    order = _order(api)
    result = api.client.post(f"{API}/schedule/run", json={"dry_run": True}).json()
    assert result["dry_run"] is True and len(result["assignments"]) == 1
    assert _order_row(api, order["id"]).plan_start is None


def test_frozen_order_not_moved_by_reschedule(api):
    _bom(api)
    line = _line(api)
    _capability(api, line["id"])
    order = _order(api, quantity=10)
    api.client.post(f"{API}/schedule/run", json={})
    before = _order_row(api, order["id"]).plan_start
    api.client.post(f"{API}/orders/{order['id']}/freeze", json={"frozen": True})
    api.client.post(f"{API}/schedule/reschedule", json={"reason": "测试冻结"})
    after = _order_row(api, order["id"]).plan_start
    assert after == before


def test_line_without_speed_is_skipped_not_faked(api):
    _bom(api)
    line = _line(api, speed=0)
    _capability(api, line["id"])
    _order(api)
    result = api.client.post(f"{API}/schedule/run", json={}).json()
    assert result["assignments"] == []
    assert "产能" in result["skipped"][0]["reason"]


# ---------------- C. 加急三方案 ----------------
def test_urgent_analysis_three_options(api):
    _bom(api, stock=1000)
    line = _line(api, speed=10)
    _capability(api, line["id"])
    result = api.client.post(
        f"{API}/schedule/urgent/analyze", json={"product_id": api.product_id, "quantity": 3}
    )
    assert result.status_code == 200, result.text
    payload = result.json()
    keys = [row["key"] for row in payload["options"]]
    assert keys == ["stock", "reorder", "capacity"]
    assert payload["options"][0]["deliver_now"] == 3
    assert payload["options"][1]["available"] is True
    assert payload["material"]["ready"] is True


def test_urgent_apply_low_risk_creates_order(api):
    _bom(api, stock=1000)
    line = _line(api)
    _capability(api, line["id"])
    result = api.client.post(
        f"{API}/schedule/urgent/apply",
        json={
            "product_id": api.product_id,
            "quantity": 2,
            "warehouse_id": api.warehouse_id,
            "option": "reorder",
            "reason": "客户加急",
        },
    )
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["status"] == "created"
    row = _order_row(api, payload["order_id"])
    assert row.priority == 10 and row.source_type == "urgent" and row.status == "planned"


# ---------------- D. MRP ----------------
def test_mrp_shortage_and_purchase_suggestion(api):
    _bom(api, material_qty=2, stock=100)
    order = _order(api, quantity=60)
    _release(api, order["id"])

    readiness = api.client.get(f"{API}/orders/{order['id']}/readiness").json()
    assert readiness["ready"] is False
    assert readiness["shortages"][0]["shortage"] == 20

    mrp_view = api.client.get(f"{API}/mrp", params={"production_id": order["id"]}).json()
    assert mrp_view["items"][0]["required_qty"] == 120
    assert mrp_view["items"][0]["stock_on_hand"] == 100

    shortages = api.client.get(f"{API}/shortages").json()
    assert shortages["count"] == 1

    suggestions = api.client.get(f"{API}/purchase-suggestions").json()["items"]
    assert suggestions[0]["shortage"] == 20
    assert suggestions[0]["estimated_cost"] > 0
    assert suggestions[0]["on_time_rate"] is None


def test_multi_level_bom_explosion(api):
    db = _db(api)
    try:
        semi = Product(sku="SEMI-1", name="半成品组件", unit="个", product_type="finished_good")
        leaf = Product(sku="LEAF-1", name="钢材", unit="kg", product_type="raw_material")
        db.add_all([semi, leaf])
        db.flush()
        semi_bom = BillOfMaterials(
            bom_no="BOM-SEMI", product_id=semi.id, base_qty=1, status="active", version="V1"
        )
        db.add(semi_bom)
        db.flush()
        db.add(BomItem(bom_id=semi_bom.id, product_id=leaf.id, quantity=3))
        top_bom = BillOfMaterials(
            bom_no="BOM-TOP", product_id=api.product_id, base_qty=1, status="active", version="V1"
        )
        db.add(top_bom)
        db.flush()
        db.add(BomItem(bom_id=top_bom.id, product_id=semi.id, quantity=2))
        db.add(
            StockBalance(
                product_id=leaf.id,
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                quantity=100,
            )
        )
        db.commit()
        leaf_id = leaf.id
    finally:
        db.close()

    response = api.client.get(
        f"{API}/mrp", params={"product_id": api.product_id, "quantity": 10}
    )
    assert response.status_code == 200, response.text
    items = response.json()["exploded"]["items"]
    assert len(items) == 1
    assert items[0]["product_id"] == leaf_id
    assert items[0]["required_qty"] == 60


# ---------------- E. 预留与备料 ----------------
def test_allocation_prevents_double_reservation(api):
    _bom(api, material_qty=2, stock=20)
    order = _order(api, quantity=10)
    response = api.client.post(
        f"{API}/allocations",
        json={"production_id": order["id"], "product_id": api.material_id, "quantity": 20},
    )
    assert response.status_code == 200, response.text

    second = api.client.post(
        f"{API}/allocations",
        json={"production_id": order["id"], "product_id": api.material_id, "quantity": 1},
    )
    assert second.status_code == 400
    assert "可用量不足" in second.json()["detail"]

    board = api.client.get(f"{API}/allocations/board").json()
    material_row = next(row for row in board["items"] if row["product_id"] == api.material_id)
    assert material_row["allocated"] == 20
    assert material_row["free"] == 0

    _release(api, order["id"])
    prep = api.client.get(f"{API}/prep-tasks").json()["items"]
    assert prep[0]["items"][0]["prep_status"] == "已齐套"

    released = api.client.post(f"{API}/allocations/{response.json()['id']}/release")
    assert released.json()["status"] == "released"


# ---------------- F. 领料与幂等 ----------------
def test_issue_materials_deducts_stock_and_writes_ledger(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    before = _stock(api, api.material_id)

    response = _issue(api, order["id"], key=f"issue-{order['id']}")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["items"][0]["quantity"] == 20
    assert _stock(api, api.material_id) == before - 20

    ledger = api.client.get(f"{API}/orders/{order['id']}/ledger").json()
    events = [row["event_type"] for row in ledger["ledger"]]
    assert events == ["issue"]
    assert ledger["summary"][0]["issued_qty"] == 20

    duplicate = _issue(api, order["id"], key=f"issue-{order['id']}")
    assert duplicate.status_code == 409
    assert _stock(api, api.material_id) == before - 20


def test_issue_over_remaining_is_rejected(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    response = _issue(api, order["id"], items=[{"product_id": api.material_id, "quantity": 25}])
    assert response.status_code == 400
    assert "超出" in response.json()["detail"]


# ---------------- G. 报工与消耗 ----------------
def test_report_requires_balanced_quantities(api):
    _bom(api)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    bad = _report(api, order["id"], good=8, input_qty=10)
    assert bad.status_code == 400
    assert "不平衡" in bad.json()["detail"]

    ok = _report(api, order["id"], good=8, defect_qty=1, rework_qty=1, input_qty=10)
    assert ok.status_code == 200, ok.text
    assert ok.json()["report"]["good_qty"] == 8
    assert ok.json()["report"]["input_qty"] == 10

    row = _order_row(api, order["id"])
    assert row.status == "in_progress" and row.reported_qty == 10 and row.defect_qty == 1


def test_report_idempotency(api):
    _bom(api)
    order = _order(api)
    _release(api, order["id"])
    key = f"report-{order['id']}"
    first = _report(api, order["id"], idempotency_key=key)
    second = _report(api, order["id"], idempotency_key=key)
    assert first.json()["duplicate"] is False
    assert second.json()["duplicate"] is True
    assert _order_row(api, order["id"]).reported_qty == 10


def test_consume_uses_bom_and_actual_input(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    _report(api, order["id"], good=10)

    response = api.client.post(f"{API}/orders/{order['id']}/consume", json={"input_qty": 10})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["items"][0]["consumed_qty"] == 20
    summary = payload["summary"][0]
    assert summary["line_balance"] == 0
    assert summary["balance_ok"] is True


# ---------------- H. 超领全流程 ----------------
def _overissue(api, order_id, qty, reason="process_over_loss"):
    return api.client.post(
        f"{API}/overissues",
        json={
            "production_id": order_id,
            "product_id": api.material_id,
            "apply_qty": qty,
            "reason_code": reason,
            "reason_text": "工艺损耗超标",
            "urgency": "normal",
        },
    )


def test_overissue_flow_request_approve_issue_return(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    stock_after_issue = _stock(api, api.material_id)

    created = _overissue(api, order["id"], 1)
    assert created.status_code == 200, created.text
    row = created.json()
    assert row["status"] == "draft" and row["risk_level"] == "low"

    submitted = api.client.post(f"{API}/overissues/{row['id']}/submit").json()
    assert submitted["status"] == "submitted"

    approved = api.client.post(
        f"{API}/overissues/{row['id']}/approve", json={"approved_qty": 1}
    ).json()
    assert approved["status"] == "approved" and approved["approved_qty"] == 1

    issued = api.client.post(
        f"{API}/overissues/{row['id']}/issue",
        json={"quantity": 1, "warehouse_id": api.warehouse_id},
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["status"] == "issued"
    assert _stock(api, api.material_id) == stock_after_issue - 1

    returned = api.client.post(
        f"{API}/returns",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "quantity": 1,
            "quality": "qualified",
            "overissue_id": row["id"],
            "warehouse_id": api.warehouse_id,
            "reason": "超领未使用退回",
        },
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["stock_entered"] is True
    assert _stock(api, api.material_id) == stock_after_issue
    detail = api.client.get(f"{API}/overissues/{row['id']}").json()
    assert detail["status"] == "completed"
    assert detail["returned_qty"] == 1


def test_high_risk_overissue_requires_approval(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    row = _overissue(api, order["id"], 100).json()
    assert row["risk_level"] == "high"

    submitted = api.client.post(f"{API}/overissues/{row['id']}/submit").json()
    assert submitted["status"] == "warehouse_review"
    assert submitted["auto_approved"] is False

    rejected = api.client.post(
        f"{API}/overissues/{row['id']}/reject", json={"reason": "超出合理损耗"}
    ).json()
    assert rejected["status"] == "rejected"

    issued = api.client.post(
        f"{API}/overissues/{row['id']}/issue",
        json={"quantity": 1, "warehouse_id": api.warehouse_id},
    )
    assert issued.status_code == 400


def test_overissue_issue_cannot_exceed_approved(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    row = _overissue(api, order["id"], 1).json()
    api.client.post(f"{API}/overissues/{row['id']}/submit")
    api.client.post(f"{API}/overissues/{row['id']}/approve", json={"approved_qty": 1})
    response = api.client.post(
        f"{API}/overissues/{row['id']}/issue",
        json={"quantity": 5, "warehouse_id": api.warehouse_id},
    )
    assert response.status_code == 400
    assert "批准数量" in response.json()["detail"]


# ---------------- I. 损坏与退料 ----------------
def test_line_damage_and_scrap_confirmation(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    stock_before = _stock(api, api.material_id)

    damaged = api.client.post(
        f"{API}/damages",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "quantity": 2,
            "location": "line",
            "reason_code": "process_damage",
            "reason_text": "加工时压坏",
        },
    )
    assert damaged.status_code == 200, damaged.text
    assert _stock(api, api.material_id) == stock_before  # 产线损坏不重复扣仓库

    over = api.client.post(
        f"{API}/damages",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "quantity": 100,
            "location": "line",
            "reason_code": "process_damage",
        },
    )
    assert over.status_code == 400

    confirmed = api.client.post(f"{API}/damages/{damaged.json()['id']}/confirm", json={})
    assert confirmed.json()["status"] == "confirmed_scrap"
    assert confirmed.json()["scrap_qty"] == 2

    ledger = api.client.get(f"{API}/orders/{order['id']}/ledger").json()
    summary = ledger["summary"][0]
    assert summary["damaged_qty"] == 2
    assert summary["scrapped_qty"] == 2
    assert summary["balance_ok"] is True


def test_warehouse_damage_deducts_stock(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    before = _stock(api, api.material_id)
    response = api.client.post(
        f"{API}/damages",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "quantity": 3,
            "location": "warehouse",
            "warehouse_id": api.warehouse_id,
            "reason_code": "warehouse_damage",
        },
    )
    assert response.status_code == 200, response.text
    assert _stock(api, api.material_id) == before - 3


def test_pending_return_not_available_until_released(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    before = _stock(api, api.material_id)

    response = api.client.post(
        f"{API}/returns",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "quantity": 5,
            "quality": "pending",
            "warehouse_id": api.warehouse_id,
            "reason": "材质待复检",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["stock_entered"] is False
    assert _stock(api, api.material_id) == before

    released = api.client.post(f"{API}/returns/{response.json()['id']}/release")
    assert released.status_code == 200, released.text
    assert released.json()["stock_entered"] is True
    assert _stock(api, api.material_id) == before + 5

    again = api.client.post(f"{API}/returns/{response.json()['id']}/release")
    assert again.status_code == 400


# ---------------- J. 完工入库与成本 ----------------
def test_complete_receipts_finished_goods_and_cost(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    _report(api, order["id"], good=9, defect_qty=1, input_qty=10)
    before_finished = _stock(api, api.product_id)

    response = api.client.post(f"{API}/orders/{order['id']}/complete", json={})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["receipt"]["good_qty"] == 9
    assert payload["receipt"]["defect_qty"] == 1
    assert payload["cost"]["net_material_cost"] == pytest.approx(20 * 38.5, rel=1e-6)
    assert payload["cost"]["total_cost"] == pytest.approx(770.0, rel=1e-6)
    assert _stock(api, api.product_id) == before_finished + 9

    row = _order_row(api, order["id"])
    assert row.status == "completed" and row.completed_at is not None

    duplicate = api.client.post(f"{API}/orders/{order['id']}/complete", json={})
    assert duplicate.json()["duplicate"] is True
    assert _stock(api, api.product_id) == before_finished + 9


def test_complete_without_report_is_rejected(api):
    _bom(api)
    order = _order(api)
    _release(api, order["id"])
    response = api.client.post(f"{API}/orders/{order['id']}/complete", json={})
    assert response.status_code == 400
    assert "报工" in response.json()["detail"]


def test_complete_returns_unused_materials(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    stock_after_issue = _stock(api, api.material_id)
    _report(api, order["id"], good=5, input_qty=5)

    response = api.client.post(f"{API}/orders/{order['id']}/complete", json={})
    assert response.status_code == 200, response.text
    # 领 20，投产 5 只消耗 11（含 2% 工艺损耗向上取整），剩余 9 自动退回
    assert _stock(api, api.material_id) == stock_after_issue + 9
    assert response.json()["cost"]["net_material_cost"] == pytest.approx(11 * 38.5, rel=1e-6)


# ---------------- K. 取消工单退料 ----------------
def test_cancel_order_returns_line_materials(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    before = _stock(api, api.material_id)
    response = api.client.post(
        f"{API}/orders/{order['id']}/cancel", json={"reason": "客户取消"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["returned"]["returned_qty"] == 20
    assert _stock(api, api.material_id) == before + 20
    assert _order_row(api, order["id"]).status == "cancelled"


# ---------------- L. 销售订单生产需求 ----------------
def test_sales_order_analysis_and_plan(api):
    _bom(api, material_qty=2, stock=1000)
    db = _db(api)
    try:
        sales = SalesOrder(
            order_no="SO-TEST-1",
            customer_id=api.customer_id,
            status="confirmed",
            total_amount=1500,
        )
        db.add(sales)
        db.flush()
        db.add(
            SalesOrderItem(
                order_id=sales.id,
                product_id=api.product_id,
                quantity=10,
                unit_price=150,
                amount=1500,
            )
        )
        db.commit()
        sales_id = sales.id
    finally:
        db.close()

    analysis = api.client.get(f"{API}/sales-orders/{sales_id}/analysis").json()
    assert analysis["items"][0]["deliver_now"] == 5
    assert analysis["items"][0]["need_produce"] == 5

    plan = api.client.post(f"{API}/sales-orders/{sales_id}/plan", json={})
    assert plan.status_code == 200, plan.text
    created = plan.json()["created"]
    assert len(created) == 1
    order_row = _order_row(api, created[0]["order_id"])
    assert order_row.quantity == 5 and order_row.source_type == "sales"

    again = api.client.post(f"{API}/sales-orders/{sales_id}/plan", json={}).json()
    assert again["created"] == []
    assert "已存在" in again["skipped"][0]["reason"]


# ---------------- M. 异常中心 ----------------
def test_exception_scan_and_resolve(api):
    _bom(api, material_qty=2, stock=10)
    order = _order(api, quantity=100)
    _release(api, order["id"])

    scan = api.client.post(f"{API}/exceptions/scan")
    assert scan.status_code == 200, scan.text
    payload = scan.json()
    assert payload["stats"]["open_total"] >= 1

    items = api.client.get(f"{API}/exceptions").json()["items"]
    shortage = next(row for row in items if row["exception_type"] == "material_shortage")
    assert shortage["production_id"] == order["id"]
    assert "缺" in shortage["detail"] or "齐套" in shortage["detail"]

    resolved = api.client.post(
        f"{API}/exceptions/{shortage['id']}/resolve", json={"note": "已补料"}
    )
    assert resolved.json()["status"] == "resolved"


# ---------------- N. 学习分析 / 总览 ----------------
def test_learning_and_overview_use_real_results(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    _report(api, order["id"], good=8, defect_qty=2, input_qty=10)
    api.client.post(f"{API}/orders/{order['id']}/complete", json={})

    learning = api.client.get(f"{API}/learning").json()
    assert learning["samples"] == 1
    assert learning["products"][0]["samples"] == 1
    assert learning["products"][0]["confidence"] == "low"
    assert learning["products"][0]["avg_yield"] == 80.0
    # 单个样本不足以总结规律，系统不应编造改进建议
    assert learning["suggestions"] == []

    overview = api.client.get(f"{API}/overview").json()
    assert overview["active_work_orders"] == 0
    assert overview["today_actual_qty"] == 10
    assert overview["line_utilization"] == 0

    variance = api.client.get(f"{API}/orders/{order['id']}/variance").json()
    assert variance["plan"]["quantity"] == 10
    assert variance["actual"]["good_qty"] == 8
    assert variance["yield_rate"] == 80.0

    board = api.client.get(f"{API}/schedule/board").json()
    assert isinstance(board["lines"], list)
    today = api.client.get(f"{API}/today-schedule").json()
    assert isinstance(today["items"], list)


# ---------------- O. 权限隔离 ----------------
def test_schedule_requires_permission(api):
    response = api.client.post(
        f"{API}/schedule/run",
        json={},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert response.status_code == 403

    settings = api.client.put(
        f"{API}/settings",
        json={"freeze_days": 0},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert settings.status_code == 403


def test_approve_requires_approval_permission(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    row = _overissue(api, order["id"], 100).json()
    api.client.post(f"{API}/overissues/{row['id']}/submit")
    response = api.client.post(
        f"{API}/overissues/{row['id']}/approve",
        json={"approved_qty": 100},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert response.status_code == 403


# ---------------- P. 产线故障与重排 ----------------
def test_line_fault_triggers_maintenance_and_reschedule(api):
    _bom(api, stock=1000)
    line = _line(api)
    _capability(api, line["id"])
    _order(api)
    api.client.post(f"{API}/schedule/run", json={})

    response = api.client.post(
        f"{API}/lines/{line['id']}/fault",
        json={"kind": "fault", "hours": 2, "reason": "主轴异响"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["line_status"] == "fault"

    maintenances = api.client.get(
        f"{API}/lines/maintenances", params={"line_id": line["id"]}
    ).json()
    assert maintenances[0]["kind"] == "downtime"


# ---------------- Q. 采购协同数据真实 ----------------
def test_supplier_performance_does_not_fabricate_rates(api):
    payload = api.client.get(f"{API}/suppliers/performance").json()
    assert "items" in payload
    for row in payload["items"]:
        assert row["on_time_rate"] is None
        assert "未记录承诺到货日期" in row["data_note"]


# ---------------- R. 计划版本恢复 ----------------
def test_plan_version_restore_keeps_started_orders(api):
    import datetime as dt

    _bom(api, stock=1000)
    line = _line(api)
    _capability(api, line["id"])
    moving = _order(api, quantity=10)
    started = _order(api, quantity=10, priority=8)
    api.client.post(f"{API}/schedule/run", json={})
    versions = api.client.get(f"{API}/plan-versions").json()
    version = versions[0]

    db = _db(api)
    try:
        moving_row = db.get(ProductionOrder, moving["id"])
        moving_row.plan_start = moving_row.plan_start + dt.timedelta(hours=5)
        started_row = db.get(ProductionOrder, started["id"])
        started_row.status = "in_progress"
        started_row.started_at = dt.datetime.now()
        db.commit()
        snapshot = next(
            item["plan_start"] for item in version["items"] if item["order_id"] == moving["id"]
        )
    finally:
        db.close()

    result = api.client.post(f"{API}/plan-versions/{version['id']}/restore", json={"reason": "回滚测试"})
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["restored_from"] == version["version"]
    assert payload["version"] == version["version"] + 1
    assert len(payload["applied"]) == 1
    assert any("已开工" in row["reason"] for row in payload["skipped"])

    db = _db(api)
    try:
        restored = db.get(ProductionOrder, moving["id"])
        assert restored.plan_start.isoformat(timespec="minutes") == snapshot
        in_progress = db.get(ProductionOrder, started["id"])
        assert in_progress.status == "in_progress"
    finally:
        db.close()


# ---------------- S. 风险等级由服务端计算 ----------------
def test_overissue_risk_cannot_be_lowered_by_client(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    response = api.client.post(
        f"{API}/overissues",
        json={
            "production_id": order["id"],
            "product_id": api.material_id,
            "apply_qty": 100,
            "reason_code": "other",
            "risk_level": "low",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["risk_level"] == "high"


def test_auto_approve_low_risk_overissue(api):
    _bom(api, material_qty=2, stock=1000)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    settings = api.client.put(f"{API}/settings", json={"auto_approve_overissue": True})
    assert settings.status_code == 200, settings.text
    row = _overissue(api, order["id"], 1).json()
    submitted = api.client.post(f"{API}/overissues/{row['id']}/submit").json()
    assert submitted["status"] == "approved"
    assert submitted["auto_approved"] is True
    assert submitted["approved_qty"] == 1
