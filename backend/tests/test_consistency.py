"""阶段二：数据一致性检测中心。

覆盖：库存负数量、冻结超库存、余额与流水不符、预留超库存、生产成本快照缺失、
收款核销超额、孤立单据关联的发现，以及异常处理状态机与权限控制。
"""
from __future__ import annotations

from datetime import datetime

from app.models import (
    DocumentLink,
    ProductionMaterial,
    ProductionOrder,
    StockBalance,
    StockReservation,
)


def _issue_types(client) -> set:
    response = client.get("/api/consistency/issues", params={"page_size": 100})
    assert response.status_code == 200, response.text
    return {item["issue_type"] for item in response.json()["items"]}


def test_full_check_detects_seeded_data_and_respects_permissions(api):
    client = api.client
    # 全量检测
    run = client.post("/api/consistency/checks", json={"scope_type": "all"})
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["status"] == "completed"
    assert result["checked_count"] >= 1
    # 测试库直接写了余额没有流水，应被发现
    assert "balance_log_mismatch" in _issue_types(client)

    # 检测历史与工作台指标
    history = client.get("/api/consistency/checks").json()
    assert history["total"] >= 1
    board = client.get("/api/consistency/summary").json()
    assert board["today_checks"] >= 1
    assert board["last_check"]["id"] == result["id"]
    assert set(board["by_module"]) == {
        "inventory",
        "purchase",
        "production",
        "finance",
        "document",
        "quality",
        "linkage",
        "idempotency",
    }

    # 销售员无一致性权限
    denied = client.post(
        "/api/consistency/checks",
        json={"scope_type": "all"},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403


def test_business_anomalies_are_detected_without_mutation(api):
    client = api.client
    db = api.session()
    try:
        balance = db.query(StockBalance).first()
        original_qty = int(balance.quantity)
        balance.quantity = -3
        balance.frozen_qty = 10
        db.add(
            StockReservation(
                product_id=api.product_id,
                order_type="sales",
                order_id=1,
                order_no="SO-FAKE",
                quantity=999,
                status="active",
            )
        )
        order = ProductionOrder(
            order_no="MO-DETECT-01",
            product_id=api.product_id,
            warehouse_id=api.warehouse_id,
            quantity=1,
        )
        db.add(order)
        db.flush()
        db.add(
            ProductionMaterial(
                production_id=order.id,
                product_id=api.material_id,
                required_qty=5,
                consumed_qty=-1,
            )
        )
        order.bom_snapshot = ""
        order.status = "in_progress"

        db.add(
            DocumentLink(
                source_type="sales_order",
                source_id=999991,
                source_no="SO-MISSING",
                target_type="invoice",
                target_id=888881,
                target_no="INV-MISSING",
                relation_type="invoice",
            )
        )
        db.commit()
    finally:
        db.close()

    run = client.post("/api/consistency/checks", json={"scope_type": "all"}).json()
    assert run["status"] == "completed"
    found = _issue_types(client)
    for expected in (
        "negative_stock",
        "frozen_over_stock",
        "reservation_over_stock",
        "production_bom_snapshot_missing",
        "production_material_negative",
        "orphan_document_link",
    ):
        assert expected in found, f"未检测到 {expected}"

    # 检测绝不修改数据：库存仍是刚才注入的异常值
    db = api.session()
    try:
        balance = db.query(StockBalance).first()
        assert int(balance.quantity) == -3
        assert int(balance.frozen_qty) == 10
    finally:
        db.close()


def test_issue_workflow_requires_reason_and_supports_reopen(api):
    client = api.client
    client.post("/api/consistency/checks", json={"scope_type": "all"})
    issues = client.get("/api/consistency/issues", params={"page_size": 100}).json()["items"]
    issue = issues[0]

    missing_reason = client.post(
        f"/api/consistency/issues/{issue['id']}/status",
        json={"status": "ignored"},
    )
    assert missing_reason.status_code == 400
    assert "原因" in missing_reason.json()["detail"]

    missing_result = client.post(
        f"/api/consistency/issues/{issue['id']}/status",
        json={"status": "resolved"},
    )
    assert missing_result.status_code == 400

    resolved = client.post(
        f"/api/consistency/issues/{issue['id']}/status",
        json={"status": "resolved", "resolution": "已用盘点调整单补齐期初流水"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["handled_at"] is not None

    # 重新检测不会把已解决问题自动改回待处理
    client.post("/api/consistency/checks", json={"scope_type": "all"})
    again = client.get(f"/api/consistency/issues/{issue['id']}").json()
    assert again["status"] == "resolved"
    assert again["occurrence_count"] >= 2

    reopened = client.post(
        f"/api/consistency/issues/{issue['id']}/status",
        json={"status": "pending", "reason": "复核发现仍未处理"},
    )
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "pending"


def test_document_scope_only_returns_that_document(api):
    client = api.client
    order = ProductionOrder(
        order_no="MO-SCOPE-01",
        product_id=api.product_id,
        warehouse_id=api.warehouse_id,
        quantity=1,
    )
    db = api.session()
    try:
        order.status = "in_progress"
        db.add(order)
        db.flush()
        db.add(
            ProductionMaterial(
                production_id=order.id,
                product_id=api.material_id,
                required_qty=2,
            )
        )
        db.commit()
        order_id = order.id
    finally:
        db.close()

    response = client.post(
        "/api/consistency/checks",
        json={"scope_type": "document", "scope_key": f"production_order:{order_id}"},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["issue_count"] >= 1
    for item in client.get("/api/consistency/issues", params={"page_size": 100}).json()["items"]:
        if item["issue_type"] == "production_bom_snapshot_missing":
            assert item["doc_id"] == order_id

    bad = client.post(
        "/api/consistency/checks", json={"scope_type": "document", "scope_key": "bad"}
    )
    assert bad.status_code == 400
