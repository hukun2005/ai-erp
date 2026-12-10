"""AI 操作安全测试：分级、审批、幂等与审计权限。"""
from __future__ import annotations


def test_action_levels_are_exposed(api):
    data = api.client.get("/api/ai/actions/levels").json()
    levels = {item["level"]: item for item in data["levels"]}
    assert set(levels) == {"L1", "L2", "L3"}
    assert "query" in levels["L1"]["actions"]
    assert "draft_purchase_order" in levels["L2"]["actions"]
    assert "execute_payment" in levels["L3"]["actions"]


def test_l1_action_is_allowed_and_logged(api):
    response = api.client.post(
        "/api/ai/actions",
        json={"action_type": "query", "tool_name": "sales_summary", "params": {"range": "30d"}},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["allowed"] is True
    assert data["action_level"] == "L1"
    assert data["approval_required"] is False

    logs = api.client.get("/api/ai/actions").json()["items"]
    assert any(item["action_type"] == "query" and item["id"] == data["log_id"] for item in logs)


def test_l3_action_requires_manual_approval(api):
    response = api.client.post(
        "/api/ai/actions",
        json={"action_type": "execute_payment", "params": {"amount": 1000, "customer_id": api.customer_id}},
    ).json()
    assert response["action_level"] == "L3"
    assert response["approval_required"] is True
    assert response["allowed"] is False
    assert response["status"] == "pending_approval"

    # 非管理角色不能审批
    denied = api.client.post(
        f"/api/ai/actions/{response['log_id']}/decide",
        json={"approve": True},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403

    approved = api.client.post(
        f"/api/ai/actions/{response['log_id']}/decide",
        json={"approve": True, "comment": "财务复核通过"},
    )
    assert approved.status_code == 200
    assert approved.json()["allowed"] is True


def test_unknown_action_defaults_to_l3(api):
    data = api.client.post(
        "/api/ai/actions", json={"action_type": "some_new_capability"}
    ).json()
    assert data["action_level"] == "L3"
    assert data["approval_required"] is True


def test_duplicate_request_is_blocked(api):
    payload = {
        "action_type": "draft_purchase_order",
        "idempotency_key": "purchase-suggestion-20261210-001",
        "params": {"product_id": api.material_id, "quantity": 10},
    }
    first = api.client.post("/api/ai/actions", json=payload).json()
    assert first["allowed"] is True
    second = api.client.post("/api/ai/actions", json=payload).json()
    assert second["duplicated"] is True
    assert second["allowed"] is False
    assert "重复" in second["message"]


def test_audit_log_requires_audit_permission(api):
    denied = api.client.get(
        "/api/ai/actions",
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403
    assert "audit:view" in denied.json()["detail"]


def test_decision_record_lifecycle(api):
    created = api.client.post(
        "/api/decision/decisions",
        json={
            "title": "给高风险客户安排回访",
            "category": "customer",
            "level": "warning",
            "summary": "客户 45 天未下单",
            "suggestion": "本周电话回访并推荐复购商品",
            "expected_effect": "两周内恢复下单",
        },
    ).json()
    accepted = api.client.patch(
        f"/api/decision/decisions/{created['id']}", json={"status": "accepted"}
    ).json()
    assert accepted["status"] == "accepted"
    executed = api.client.patch(
        f"/api/decision/decisions/{created['id']}", json={"status": "executed"}
    ).json()
    assert executed["status"] == "executed"
    verified = api.client.patch(
        f"/api/decision/decisions/{created['id']}",
        json={
            "status": "verified",
            "actual_effect": 900,
            "expected_amount": 1000,
            "cost": 50,
            "result": "客户已复购",
        },
    ).json()
    assert verified["status"] == "verified"
    assert verified["accuracy"] == 90

    stats = api.client.get("/api/decision/decisions/effectiveness").json()
    assert stats["verified"] >= 1
    assert stats["avg_accuracy"] is not None
