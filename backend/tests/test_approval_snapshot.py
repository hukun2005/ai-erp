"""PR-C 审批版本快照与重新审批回归。"""
from __future__ import annotations

from datetime import datetime

from app.models import ApprovalRule, SalesOrder, SalesOrderItem


def _create_order(session, api, order_no: str, total: float, created_by: str = "sales"):
    order = SalesOrder(
        order_no=order_no,
        customer_id=api.customer_id,
        status="draft",
        order_date=datetime.now(),
        total_amount=total,
        created_by=created_by,
    )
    order.items.append(
        SalesOrderItem(product_id=api.product_id, quantity=2, unit_price=total / 2, amount=total)
    )
    session.add(order)
    session.commit()
    session.refresh(order)
    return order


def _sales_headers(api):
    return {"Authorization": f"Bearer {api.sales_token}"}


def test_submit_creates_snapshot_and_approval_closes_it(api):
    session = api.session()
    order = _create_order(session, api, "SO-SNAP-1", 100.0)

    response = api.client.post(
        f"/api/sales-orders/{order.id}/status",
        json={"action": "submit"},
        headers=_sales_headers(api),
    )
    assert response.status_code == 200

    snapshots = api.client.get(f"/api/approvals/sales/{order.id}/snapshots").json()
    assert snapshots["total"] == 1
    snapshot = snapshots["items"][0]
    assert snapshot["version"] == 1
    assert snapshot["status"] == "in_flight"
    assert snapshot["business"]["amount"] == 100.0
    assert snapshot["business"]["order_no"] == "SO-SNAP-1"
    assert snapshot["flow"]["doc_type"] == "sales"

    response = api.client.post(
        f"/api/sales-orders/{order.id}/status", json={"action": "approve"}
    )
    assert response.status_code == 200
    snapshots = api.client.get(f"/api/approvals/sales/{order.id}/snapshots").json()
    assert snapshots["items"][-1]["status"] == "approved"


def test_rule_change_does_not_alter_in_flight_snapshot(api):
    session = api.session()
    order = _create_order(session, api, "SO-SNAP-2", 500.0)
    api.client.post(
        f"/api/sales-orders/{order.id}/status",
        json={"action": "submit"},
        headers=_sales_headers(api),
    )
    before = api.client.get(f"/api/approvals/sales/{order.id}/snapshots").json()["items"][0]

    session.add(
        ApprovalRule(
            doc_type="sales", name="高额二级审批", enabled=True,
            min_amount=0, max_amount=None, level=2, permission="finance:manage",
        )
    )
    session.commit()

    after = api.client.get(f"/api/approvals/sales/{order.id}/snapshots").json()["items"][0]
    assert after["flow"] == before["flow"]
    assert after["amount"] == before["amount"]


def test_change_impact_detects_critical_changes(api):
    session = api.session()
    order = _create_order(session, api, "SO-SNAP-3", 300.0)
    api.client.post(
        f"/api/sales-orders/{order.id}/status",
        json={"action": "submit"},
        headers=_sales_headers(api),
    )

    critical = api.client.post(
        f"/api/approvals/sales/{order.id}/change-impact",
        json={"changes": {"total_amount": 800.0}},
    )
    assert critical.status_code == 200
    assert critical.json()["required"] is True
    assert critical.json()["reasons"][0]["field"] == "total_amount"

    harmless = api.client.post(
        f"/api/approvals/sales/{order.id}/change-impact",
        json={"changes": {"remark": "补充说明"}},
    )
    assert harmless.json()["required"] is False

    same_amount = api.client.post(
        f"/api/approvals/sales/{order.id}/change-impact",
        json={"changes": {"total_amount": 300.0}},
    )
    assert same_amount.json()["required"] is False


def test_reopen_requires_manage_permission_and_creates_new_version(api):
    session = api.session()
    order = _create_order(session, api, "SO-SNAP-4", 120.0)
    api.client.post(
        f"/api/sales-orders/{order.id}/status",
        json={"action": "submit"},
        headers=_sales_headers(api),
    )
    api.client.post(f"/api/sales-orders/{order.id}/status", json={"action": "approve"})

    denied = api.client.post(
        f"/api/approvals/sales/{order.id}/reopen",
        json={"reason": "金额调整"},
        headers=_sales_headers(api),
    )
    assert denied.status_code == 403

    response = api.client.post(
        f"/api/approvals/sales/{order.id}/reopen", json={"reason": "金额调整"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "pending"

    items = api.client.get(f"/api/approvals/sales/{order.id}/snapshots").json()["items"]
    # 历史保留：第一版仍标记为已通过，新版本重新进入在途审批
    assert [row["status"] for row in items] == ["approved", "in_flight"]
    assert items[-1]["reason"] == "reapproval:金额调整"
    assert items[-1]["version"] == 2
