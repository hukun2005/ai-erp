"""PR-04 仓储闭环：按范围盘点任务、调拨审批门禁、批次冻结权限。

运行方式（在 backend 目录下）：
    .venv\\Scripts\\python.exe -m pytest tests/test_pr04_warehouse_closure.py -v
"""
from __future__ import annotations

import sqlite3

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.models import StorageLocation, User, Warehouse
from app.routers.transfers import ensure_transfer_approval_columns
from app.security import create_access_token


def _headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.username)}"}


def _make_user(session, username: str, role: str) -> User:
    user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _rule(client, doc_type: str = "transfer", permission: str = "transfer:approve") -> None:
    response = client.post(
        "/api/approval-rules",
        json={
            "doc_type": doc_type,
            "name": "调拨审批",
            "enabled": True,
            "min_amount": 0,
            "max_amount": None,
            "level": 1,
            "permission": permission,
            "level_name": "财务复核",
            "mode": "single",
            "approvers": "",
            "conditions": {},
        },
    )
    assert response.status_code == 200, response.text


def _second_warehouse(session):
    warehouse = Warehouse(code="SUB", name="分仓", is_active=True)
    session.add(warehouse)
    session.flush()
    location = StorageLocation(warehouse_id=warehouse.id, code="B-01", name="B 区", is_active=True)
    session.add(location)
    session.commit()
    session.refresh(warehouse)
    session.refresh(location)
    return warehouse, location


def _create_transfer(client, api, headers, to_warehouse_id, to_location_id, quantity=2):
    response = client.post(
        "/api/transfers",
        headers=headers,
        json={
            "from_warehouse_id": api.warehouse_id,
            "to_warehouse_id": to_warehouse_id,
            "remark": "PR-04 测试",
            "items": [
                {
                    "product_id": api.product_id,
                    "quantity": quantity,
                    "from_location_id": api.location_id,
                    "to_location_id": to_location_id,
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _stock_qty(client, headers, sku: str = "SKU-1001") -> int:
    data = client.get("/api/inventory/stock", headers=headers, params={"keyword": sku, "page_size": 50}).json()
    rows = [row for row in data["items"] if row["sku"] == sku]
    assert rows, f"未找到库存行 {sku}"
    return rows[0]["stock_qty"]


def test_transfer_approval_gates_send(api):
    """配置调拨审批后：不能直接发出，仓管无审批权，财务通过后系统自动发出。"""
    session = api.session()
    warehouse_user = _make_user(session, "wh01", "warehouse")
    finance_user = _make_user(session, "fin01", "finance")
    wh_headers = _headers(warehouse_user)
    fin_headers = _headers(finance_user)
    target, target_location = _second_warehouse(session)
    _rule(api.client)

    order = _create_transfer(api.client, api, wh_headers, target.id, target_location.id)
    order_id = order["id"]

    listing = api.client.get("/api/transfers", headers=wh_headers).json()
    assert listing["transfer_approval_enabled"] is True

    # 配了规则后直接发出被拦截，不允许绕过审批
    blocked = api.client.post(
        f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "send"}
    )
    assert blocked.status_code == 400, blocked.text
    assert "审批" in blocked.text

    submitted = api.client.post(
        f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "submit"}
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending"
    assert submitted.json()["approval_required"] == 1
    assert _stock_qty(api.client, wh_headers) == 5

    # 仓管只有调拨管理权限，没有 transfer:approve，不能审批
    denied = api.client.post(
        f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "approve"}
    )
    assert denied.status_code == 403, denied.text

    approved = api.client.post(
        f"/api/transfers/{order_id}/status", headers=fin_headers, json={"action": "approve"}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "in_transit"
    assert _stock_qty(api.client, wh_headers) == 3

    completed = api.client.post(
        f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "complete"}
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"

    detail = api.client.get(f"/api/inventory/stock/{api.product_id}", headers=wh_headers).json()
    distribution = {
        (row["warehouse_id"], row["location_id"]): row["quantity"] for row in detail["distribution"]
    }
    assert distribution[(api.warehouse_id, api.location_id)] == 3
    assert distribution[(target.id, target_location.id)] == 2


def test_transfer_without_rules_can_send_directly(api):
    """老账套没有调拨审批规则时保持原行为：草稿可直接发出。"""
    session = api.session()
    warehouse_user = _make_user(session, "wh02", "warehouse")
    headers = _headers(warehouse_user)
    target, target_location = _second_warehouse(session)

    order = _create_transfer(api.client, api, headers, target.id, target_location.id)
    sent = api.client.post(
        f"/api/transfers/{order['id']}/status", headers=headers, json={"action": "send"}
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "in_transit"
    assert _stock_qty(api.client, headers) == 3


def test_transfer_reject_and_cancel_pending(api):
    """驳回回到草稿且不动库存；待审批单据可直接取消。"""
    session = api.session()
    warehouse_user = _make_user(session, "wh03", "warehouse")
    finance_user = _make_user(session, "fin03", "finance")
    wh_headers = _headers(warehouse_user)
    fin_headers = _headers(finance_user)
    target, target_location = _second_warehouse(session)
    _rule(api.client)
    order = _create_transfer(api.client, api, wh_headers, target.id, target_location.id)
    order_id = order["id"]

    for _ in range(2):
        submitted = api.client.post(
            f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "submit"}
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "pending"

        rejected = api.client.post(
            f"/api/transfers/{order_id}/status",
            headers=fin_headers,
            json={"action": "reject", "comment": "数量需复核"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "draft"
        assert rejected.json()["approval_approved"] == 0
        assert _stock_qty(api.client, wh_headers) == 5

    submitted = api.client.post(
        f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "submit"}
    )
    assert submitted.status_code == 200, submitted.text
    cancelled = api.client.post(
        f"/api/transfers/{order_id}/status", headers=wh_headers, json={"action": "cancel"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert _stock_qty(api.client, wh_headers) == 5


def test_generate_stocktake_by_category_and_location(api):
    """按分类/库位生成草稿盘点任务：只冻结账面数量，不改库存。"""
    client = api.client
    generated = client.post(
        "/api/stocktakes/generate",
        json={
            "warehouse_id": api.warehouse_id,
            "categories": ["电动工具"],
            "location_ids": [api.location_id],
        },
    )
    assert generated.status_code == 200, generated.text
    data = generated.json()
    assert data["status"] == "draft"
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["product_id"] == api.product_id
    assert item["book_qty"] == 5
    assert item["actual_qty"] is None
    assert "电动工具" in data["remark"]
    assert _stock_qty(client, client.headers) == 5

    empty = client.post(
        "/api/stocktakes/generate",
        json={"warehouse_id": api.warehouse_id, "categories": ["不存在的分类"]},
    )
    assert empty.status_code == 400, empty.text
    assert "没有可盘点的库存" in empty.text

    session = api.session()
    _target, target_location = _second_warehouse(session)
    foreign = client.post(
        "/api/stocktakes/generate",
        json={"warehouse_id": api.warehouse_id, "location_ids": [target_location.id]},
    )
    assert foreign.status_code == 400, foreign.text
    assert "不属于仓库" in foreign.text


def test_transfer_schema_guard_adds_missing_columns(tmp_path):
    """老库没走到启动迁移时，调拨接口的兜底补列要能自愈且可重复执行。"""
    path = tmp_path / "legacy_transfer.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE transfer_orders (
                id INTEGER PRIMARY KEY,
                transfer_no VARCHAR(40),
                from_warehouse_id INTEGER,
                to_warehouse_id INTEGER,
                status VARCHAR(20),
                remark TEXT,
                created_by VARCHAR(50),
                created_at DATETIME,
                sent_at DATETIME,
                completed_at DATETIME
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    engine = create_engine(f"sqlite:///{path}")
    session = sessionmaker(bind=engine)()
    try:
        assert "approval_required" not in {
            column["name"] for column in inspect(engine).get_columns("transfer_orders")
        }
        ensure_transfer_approval_columns(session)
        columns = {column["name"] for column in inspect(engine).get_columns("transfer_orders")}
        assert {"approval_required", "approval_approved"} <= columns
        # 幂等：再次调用不报错、不重复加列
        ensure_transfer_approval_columns(session)
    finally:
        session.close()


def test_batch_freeze_requires_inventory_adjust(api):
    """批次冻结/解冻沿用库存冻结入口：需要 inventory:adjust，只改可用量不写库存流水。"""
    client = api.client
    balance = client.get(f"/api/inventory/stock/{api.product_id}").json()["distribution"][0]
    balance_id = balance["balance_id"]

    denied = client.post(
        "/api/inventory/frozen",
        headers={"Authorization": f"Bearer {api.sales_token}"},
        json={"balance_id": balance_id, "quantity": 2, "reason": "客诉调查"},
    )
    assert denied.status_code == 403, denied.text

    frozen = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 2, "reason": "客诉调查"},
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["frozen_qty"] == 2
    assert frozen.json()["available_qty"] == 3

    snapshot = client.get(f"/api/inventory/realtime/{api.product_id}").json()
    assert snapshot["summary"]["frozen_qty"] == 2
    assert snapshot["summary"]["actual_qty"] == 5
    # 冻结不伪造出入库流水
    assert snapshot["logs"] == []

    released = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 0, "reason": "客诉关闭解冻"},
    )
    assert released.status_code == 200, released.text
    assert released.json()["frozen_qty"] == 0
    assert released.json()["available_qty"] == 5
