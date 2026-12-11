"""生产协同中心最终扩展测试：批次追溯、BOM/工艺版本、设备维护、交接班、成本利润与 E2E。

全部断言基于真实 SQLite 数据库、真实材料台账与库存流水；不使用 Mock 业务数据。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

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


def _bom(api, *, material_qty=2, stock=1000, version="V1", product_id=None):
    db = _db(api)
    try:
        product_id = product_id or api.product_id
        bom = BillOfMaterials(
            bom_no=f"BOM-{uuid.uuid4().hex[:10]}",
            product_id=product_id,
            name="扩展测试 BOM",
            base_qty=1,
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
        db.get(Product, api.material_id).stock_qty = stock
        db.commit()
        return bom.id
    finally:
        db.close()


def _line(api, *, name="总装一线", speed=10):
    response = api.client.post(
        f"{API}/lines",
        json={
            "code": f"L-{uuid.uuid4().hex[:6]}",
            "name": name,
            "speed": speed,
            "shift_hours": 8,
            "shifts": 1,
            "efficiency": 1,
            "changeover_minutes": 0,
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


def _order(api, *, quantity=10, priority=5):
    response = api.client.post(
        f"{API}/orders",
        json={
            "product_id": api.product_id,
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
            "priority": priority,
            "remark": "扩展测试工单",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _release(api, order_id):
    response = api.client.post(f"{API}/orders/{order_id}/release")
    assert response.status_code == 200, response.text
    return response.json()


def _issue(api, order_id, key=None):
    response = api.client.post(
        f"{API}/orders/{order_id}/issue",
        json={
            "items": [],
            "warehouse_id": api.warehouse_id,
            "idempotency_key": key or f"issue-{uuid.uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _report(api, order_id, good=10, defect=0):
    response = api.client.post(
        f"{API}/orders/{order_id}/report",
        json={
            "input_qty": good + defect,
            "good_qty": good,
            "defect_qty": defect,
            "rework_qty": 0,
            "scrap_qty": 0,
            "idempotency_key": f"report-{uuid.uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _complete(api, order_id, batch_no=None):
    response = api.client.post(
        f"{API}/orders/{order_id}/complete",
        json={
            "batch_no": batch_no or f"FB-{uuid.uuid4().hex[:8]}",
            "idempotency_key": f"complete-{uuid.uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _batch(api, *, qty=500, batch_no=None, product_id=None, supplier=True):
    response = api.client.post(
        f"{API}/batches",
        json={
            "kind": "material",
            "product_id": product_id or api.material_id,
            "batch_no": batch_no or f"MB-{uuid.uuid4().hex[:8]}",
            "quantity": qty,
            "unit_cost": 38.5,
            "supplier_id": api.supplier_id if supplier else None,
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


def _version(api, items=None, version_no=None, product_id=None):
    """创建并走完 BOM 版本审批：草稿→审批中→已批准→已生效。"""
    payload = {
        "product_id": product_id or api.product_id,
        "version_no": version_no or f"V{uuid.uuid4().hex[:4]}",
        "change_reason": "测试版本",
        "items": items
        or [{"product_id": api.material_id, "quantity": 2, "loss_rate": 0}],
    }
    response = api.client.post(f"{API}/bom-versions", json=payload)
    assert response.status_code == 200, response.text
    row = response.json()
    for action in ("submit", "approve", "effective"):
        response = api.client.post(
            f"{API}/bom-versions/{row['id']}/status", json={"action": action}
        )
        assert response.status_code == 200, response.text
    return response.json()


def _production_flow(api, *, quantity=10, good=None, with_batch=True):
    """准备库存 → 建批次 → 建单 → 下达 → 领料 → 报工 → 完工。"""
    _bom(api)
    batch = _batch(api) if with_batch else None
    order = _order(api, quantity=quantity)
    _release(api, order["id"])
    _issue(api, order["id"])
    _report(api, order["id"], good=good if good is not None else quantity)
    result = _complete(api, order["id"])
    return {"batch": batch, "order": order, "complete": result}


# ================= A. 批次追溯 =================
def test_material_batch_forward_and_finished_backward_trace(api):
    flow = _production_flow(api)
    material_no = flow["batch"]["batch_no"]

    response = api.client.get(f"{API}/trace/forward", params={"batch_no": material_no})
    assert response.status_code == 200, response.text
    forward = response.json()
    assert forward["batch"]["quantity_remaining"] == 480  # 500 - 20 领料
    assert forward["batch"]["quantity_consumed"] == 20
    assert [item["id"] for item in forward["production_orders"]] == [flow["order"]["id"]]
    assert len(forward["finished_batches"]) == 1
    finished_no = forward["finished_batches"][0]["batch_no"]
    assert forward["steps"][0]["step"] == "inbound"
    movement_types = {item["movement_type"] for item in forward["movements"]}
    assert {"purchase_in", "issue", "consumption"} <= movement_types

    response = api.client.get(f"{API}/trace/backward", params={"batch_no": finished_no})
    assert response.status_code == 200, response.text
    backward = response.json()
    assert backward["production_order"]["id"] == flow["order"]["id"]
    assert [item["batch_no"] for item in backward["material_batches"]] == [material_no]
    assert backward["material_batches"][0]["supplier_name"] == "上海精工机械有限公司"
    assert backward["data_complete"] is True
    assert backward["material_events"]


def test_batch_freeze_requires_approval_permission(api):
    batch = _batch(api)
    headers = {"Authorization": f"Bearer {api.sales_token}"}
    response = api.client.post(
        f"{API}/batches/{batch['id']}/freeze", json={"reason": "客户投诉"}, headers=headers
    )
    assert response.status_code == 403
    response = api.client.post(
        f"{API}/batches/{batch['id']}/freeze", json={"reason": "客户投诉"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "frozen"


def test_impact_analysis_lists_affected_orders_and_cost(api):
    flow = _production_flow(api)
    response = api.client.get(
        f"{API}/trace/impact",
        params={"batch_no": flow["batch"]["batch_no"], "reason": "供应商来料异常"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["affected_orders"][0]["id"] == flow["order"]["id"]
    assert data["affected_production_qty"] == 500
    assert data["estimated_cost"] > 0
    assert data["suggestion"]


def test_batch_creation_rejects_duplicate_and_non_manage_role(api):
    batch = _batch(api, batch_no=f"MB-FIX-{uuid.uuid4().hex[:6]}")
    response = api.client.post(
        f"{API}/batches",
        json={"kind": "material", "product_id": api.material_id, "batch_no": batch["batch_no"], "quantity": 1},
    )
    assert response.status_code == 409
    headers = {"Authorization": f"Bearer {api.sales_token}"}
    response = api.client.post(
        f"{API}/batches",
        json={"kind": "material", "product_id": api.material_id, "quantity": 1},
        headers=headers,
    )
    assert response.status_code == 403


# ================= B. BOM / 工艺版本 =================
def test_bom_version_lock_isolates_old_order(api):
    _bom(api)
    v1 = _version(api, version_no="V1.0")
    order = _order(api)
    response = api.client.post(f"{API}/orders/{order['id']}/version-lock", json={})
    assert response.status_code == 200, response.text
    assert response.json()["bom_version_no"] == "V1.0"

    v2 = _version(
        api,
        version_no="V2.0",
        items=[{"product_id": api.material_id, "quantity": 3, "loss_rate": 0.02}],
    )
    assert v2["status"] == "effective"
    response = api.client.get(f"{API}/orders/{order['id']}/version-lock")
    assert response.json()["lock"]["bom_version_no"] == "V1.0"
    assert response.json()["lock"]["snapshot"]["items"][0]["quantity"] == 2

    new_order = _order(api)
    response = api.client.post(f"{API}/orders/{new_order['id']}/version-lock", json={})
    assert response.json()["bom_version_no"] == "V2.0"

    # 版本对比：用量与成本差额全部来自真实配置
    response = api.client.get(
        f"{API}/bom-versions/compare",
        params={"product_id": api.product_id, "left_id": v1["id"], "right_id": v2["id"]},
    )
    assert response.status_code == 200, response.text
    compare = response.json()
    assert compare["items"][0]["delta_qty"] == 1

    response = api.client.get(f"{API}/version-cost-analysis", params={"product_id": api.product_id})
    assert response.status_code == 200
    assert len(response.json()["versions"]) >= 2


def test_version_change_requires_approval_and_only_then_applies(api):
    _bom(api)
    _version(api, version_no="V1.0")
    order = _order(api)
    api.client.post(f"{API}/orders/{order['id']}/version-lock", json={})
    _release(api, order["id"])
    _issue(api, order["id"])
    v2 = _version(
        api,
        version_no="V2.0",
        items=[{"product_id": api.material_id, "quantity": 4, "loss_rate": 0}],
    )
    response = api.client.post(
        f"{API}/orders/{order['id']}/version-change",
        json={"bom_version_id": v2["id"], "reason": "客户变更规格"},
    )
    assert response.status_code == 200, response.text
    request = response.json()
    assert request["status"] == "pending"
    assert request["payload"]["diff"][0]["delta"] == 2

    headers = {"Authorization": f"Bearer {api.sales_token}"}
    response = api.client.post(
        f"{API}/version-changes/{request['id']}/decide", json={"approve": True}, headers=headers
    )
    assert response.status_code == 403

    response = api.client.post(
        f"{API}/version-changes/{request['id']}/decide",
        json={"approve": True, "comment": "同意变更"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    response = api.client.get(f"{API}/orders/{order['id']}/version-lock")
    assert response.json()["lock"]["bom_version_no"] == "V2.0"


def test_version_lock_rejects_started_order(api):
    _bom(api)
    _version(api, version_no="V1.0")
    order = _order(api)
    api.client.post(f"{API}/orders/{order['id']}/version-lock", json={})
    _release(api, order["id"])
    _issue(api, order["id"])
    response = api.client.post(
        f"{API}/orders/{order['id']}/version-lock", json={"force": True}
    )
    assert response.status_code == 400
    assert "变更" in response.json()["detail"]


# ================= C. 设备与维护 =================
def test_equipment_fault_analysis_and_low_risk_auto_plan(api):
    _bom(api)
    line1 = _line(api, name="一线")
    line2 = _line(api, name="二线")
    _capability(api, line1["id"])
    _capability(api, line2["id"])
    order = _order(api)
    _release(api, order["id"])
    db = _db(api)
    try:
        row = db.get(ProductionOrder, order["id"])
        row.line_id = line1["id"]
        db.commit()
    finally:
        db.close()
    response = api.client.post(
        f"{API}/equipments",
        json={"code": f"EQ-{uuid.uuid4().hex[:6]}", "name": "注塑机", "line_id": line1["id"], "hour_cost": 120},
    )
    assert response.status_code == 200, response.text
    equipment = response.json()
    response = api.client.post(
        f"{API}/equipments/{equipment['id']}/faults",
        json={"fault_type": "机械故障", "reason": "主轴异响", "downtime_minutes": 120},
    )
    assert response.status_code == 200, response.text
    fault = response.json()

    response = api.client.get(f"{API}/equipment-faults/{fault['id']}/schedule-analysis")
    assert response.status_code == 200, response.text
    analysis = response.json()
    assert analysis["affected_orders"][0]["id"] == order["id"]
    assert analysis["alternate_lines"]
    assert analysis["auto_executable"] is True

    response = api.client.post(f"{API}/equipment-faults/{fault['id']}/auto-plan")
    assert response.status_code == 200, response.text
    assert response.json()["applied"] == 1
    response = api.client.get(f"{API}/orders/{order['id']}")
    assert response.json()["line_id"] == line2["id"]
    response = api.client.post(
        f"{API}/equipment-faults/{fault['id']}/resolve", json={"repair_cost": 300}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "resolved"


def test_maintenance_plan_generates_tasks_idempotently(api):
    line = _line(api)
    response = api.client.post(
        f"{API}/equipments",
        json={"code": f"EQ-{uuid.uuid4().hex[:6]}", "name": "冲床", "line_id": line["id"]},
    )
    equipment = response.json()
    response = api.client.post(
        f"{API}/maintenance-plans",
        json={
            "equipment_id": equipment["id"],
            "cycle_days": 7,
            "next_due_at": (datetime.now() - timedelta(days=1)).isoformat(),
            "standard_minutes": 60,
        },
    )
    assert response.status_code == 200, response.text
    response = api.client.post(f"{API}/maintenance-tasks/generate-due", json={"lookahead_days": 0})
    assert response.json()["created"] == 1
    response = api.client.post(f"{API}/maintenance-tasks/generate-due", json={"lookahead_days": 0})
    assert response.json()["created"] == 0
    response = api.client.get(f"{API}/maintenance-tasks")
    tasks = response.json()
    assert len(tasks) == 1
    assert tasks[0]["status"] == "planned"

    # 产线任务属于中风险：必须先审批才能开始
    response = api.client.post(
        f"{API}/maintenance-tasks/{tasks[0]['id']}/status", json={"action": "start"}
    )
    assert response.status_code == 400
    api.client.post(
        f"{API}/maintenance-tasks/{tasks[0]['id']}/status", json={"action": "approve"}
    )
    response = api.client.post(
        f"{API}/maintenance-tasks/{tasks[0]['id']}/status", json={"action": "start"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "in_progress"


# ================= D. 交接班 =================
def test_shift_handover_reports_real_numbers_and_is_idempotent(api):
    _bom(api)
    line = _line(api)
    order = _order(api, quantity=10)
    _release(api, order["id"])
    _issue(api, order["id"])
    _report(api, order["id"], good=6, defect=1)
    db = _db(api)
    try:
        row = db.get(ProductionOrder, order["id"])
        row.line_id = line["id"]
        db.commit()
    finally:
        db.close()
    payload = {
        "shift_code": "24H",
        "line_id": line["id"],
        "shift_date": datetime.now().strftime("%Y-%m-%d"),
    }
    response = api.client.post(
        f"{API}/shifts",
        json={"code": "24H", "name": "全天班", "start_hour": 0, "end_hour": 0},
    )
    assert response.status_code == 200, response.text
    response = api.client.post(f"{API}/handovers/generate", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["duplicate"] is False
    handover = data["handover"]
    assert handover["summary"]["good_qty"] == 6
    assert handover["summary"]["planned_qty"] == 10
    assert handover["summary"]["material_issued"] == 20
    assert any(task["type"] == "continue_production" for task in handover["tasks"])
    assert handover["status"] == "generated"

    response = api.client.post(f"{API}/handovers/generate", json=payload)
    assert response.json()["duplicate"] is True
    assert response.json()["handover"]["handover_no"] == handover["handover_no"]

    response = api.client.post(
        f"{API}/handovers/{handover['id']}/confirm", json={"note": "已核对"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"


# ================= E. 成本与利润 =================
def test_cost_settlement_variance_and_final_permission(api):
    flow = _production_flow(api)
    order_id = flow["order"]["id"]
    response = api.client.post(
        f"{API}/orders/{order_id}/cost-items",
        json={"category": "labor", "quantity": 10, "unit_cost": 10, "remark": "装配工时"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["amount"] == 100

    response = api.client.post(f"{API}/orders/{order_id}/cost-settle", json={})
    assert response.status_code == 200, response.text
    settlement = response.json()
    assert settlement["status"] == "estimated"
    assert settlement["material_cost"] == 770  # 20 × 38.5
    assert settlement["labor_cost"] == 100
    assert settlement["total_cost"] == 870

    headers = {"Authorization": f"Bearer {api.sales_token}"}
    response = api.client.post(
        f"{API}/orders/{order_id}/cost-settle", json={"final": True}, headers=headers
    )
    assert response.status_code == 403
    response = api.client.post(f"{API}/orders/{order_id}/cost-settle", json={"final": True})
    assert response.status_code == 200
    assert response.json()["status"] == "final"

    response = api.client.get(f"{API}/orders/{order_id}/cost-variance")
    assert response.status_code == 200, response.text
    variance = response.json()
    assert variance["theoretical_total"] == 770
    assert variance["actual_total"] == 870
    assert variance["diff"] == 100


def test_sales_order_profit_requires_final_settlement(api):
    flow = _production_flow(api)
    db = _db(api)
    try:
        sales = SalesOrder(
            order_no=f"SO-{uuid.uuid4().hex[:8]}",
            customer_id=api.customer_id,
            status="confirmed",
            total_amount=2000,
            created_by="admin",
        )
        db.add(sales)
        db.flush()
        db.add(
            SalesOrderItem(
                order_id=sales.id,
                product_id=api.product_id,
                quantity=10,
                unit_price=200,
                amount=2000,
            )
        )
        order = db.get(ProductionOrder, flow["order"]["id"])
        order.source_order_id = sales.id
        db.commit()
        sales_id = sales.id
    finally:
        db.close()

    response = api.client.get(f"{API}/sales-orders/{sales_id}/profit")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["revenue"] == 2000
    assert data["cost"] > 0
    assert data["status"] == "estimated"

    api.client.post(f"{API}/orders/{flow['order']['id']}/cost-settle", json={"final": True})
    response = api.client.get(f"{API}/sales-orders/{sales_id}/profit")
    assert response.json()["status"] == "final"
    assert response.json()["profit"] == round(2000 - response.json()["cost"], 2)
    assert response.json()["margin"] is not None


# ================= F. 端到端 =================
def test_end_to_end_sales_production_trace_cost(api):
    """销售 → 计划 → 版本锁定 → 领料 → 报工 → 完工 → 批次追溯 → 成本 → 利润。"""
    _bom(api)
    material_batch = _batch(api)
    db = _db(api)
    try:
        sales = SalesOrder(
            order_no=f"SO-{uuid.uuid4().hex[:8]}",
            customer_id=api.customer_id,
            status="confirmed",
            total_amount=3000,
            created_by="admin",
        )
        db.add(sales)
        db.flush()
        db.add(
            SalesOrderItem(
                order_id=sales.id,
                product_id=api.product_id,
                quantity=10,
                unit_price=300,
                amount=3000,
            )
        )
        db.commit()
        sales_id = sales.id
    finally:
        db.close()

    response = api.client.post(
        f"{API}/sales-orders/{sales_id}/plan",
        json={"warehouse_id": api.warehouse_id},
    )
    assert response.status_code == 200, response.text
    created = response.json()["created"]
    assert created, response.text
    order_id = created[0]["order_id"]

    _release(api, order_id)
    api.client.post(f"{API}/orders/{order_id}/version-lock", json={})
    _issue(api, order_id)
    _report(api, order_id, good=10)
    finished = _complete(api, order_id)
    finished_no = finished["receipt"]["batch_no"]

    response = api.client.get(f"{API}/trace/backward", params={"batch_no": finished_no})
    backward = response.json()
    assert backward["production_order"]["id"] == order_id
    assert material_batch["batch_no"] in [row["batch_no"] for row in backward["material_batches"]]

    api.client.post(f"{API}/orders/{order_id}/cost-settle", json={"final": True})
    response = api.client.get(f"{API}/sales-orders/{sales_id}/profit")
    assert response.json()["revenue"] == 3000
    assert response.json()["cost"] > 0
    assert response.json()["status"] in ("final", "estimated")

    response = api.client.post(f"{API}/automation/scan")
    assert response.status_code == 200, response.text
    response = api.client.get(f"{API}/automation/brief")
    assert response.status_code == 200
    assert "open_exceptions" in response.json()
    response = api.client.get(f"{API}/automation/runs")
    assert response.json()
