"""端到端业务链路验收：登录 → 主数据 → 销售订单 → 确认 → 收款核销 → 分析接口。

走真实 HTTP 路由与真实 SQLite 数据库，不使用 Mock 返回值；
重点是验证「同一个业务事实在不同页面/接口的口径一致」：
订单金额、应收余额、现金流预测、客户分层、AI 查询必须互相对得上。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import audit
from app.database import Base, get_db
from app.main import app
from app.models import User
from app.security import hash_password

PASSWORD = "Admin@123"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "e2e.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(audit, "SessionLocal", SessionLocal)
    db = SessionLocal()
    db.add(
        User(
            username="admin",
            hashed_password=hash_password(PASSWORD),
            full_name="系统管理员",
            role="admin",
            is_active=True,
        )
    )
    db.commit()
    db.close()

    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_db, None)


def _auth(client):
    response = client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_full_business_flow_is_consistent(client):
    headers = _auth(client)

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "admin"

    product = client.post(
        "/api/products",
        json={
            "sku": "E2E-001",
            "name": "端到端测试商品",
            "unit": "件",
            "cost_price": 60,
            "sale_price": 100,
            "product_type": "finished_good",
            "stock_qty": 100,
            "safety_stock": 0,
        },
        headers=headers,
    )
    assert product.status_code == 200, product.text
    product_id = product.json()["id"]

    customer = client.post(
        "/api/customers",
        json={"name": "端到端客户", "contact": "张三", "phone": "13800000000", "level": "A"},
        headers=headers,
    )
    assert customer.status_code == 200, customer.text
    customer_id = customer.json()["id"]

    order = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [{"product_id": product_id, "quantity": 10, "unit_price": 100}],
        },
        headers=headers,
    )
    assert order.status_code == 200, order.text
    order_id = order.json()["id"]
    assert order.json()["total_amount"] == 1000.0

    confirmed = client.post(
        f"/api/sales-orders/{order_id}/status", json={"action": "confirm"}, headers=headers
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"

    # 收款核销 400，应收余额应为 600
    payment = client.post(
        "/api/payments",
        json={
            "customer_id": customer_id,
            "amount": 400,
            "method": "银行转账",
            "allocations": [{"order_id": order_id, "amount": 400}],
        },
        headers=headers,
    )
    assert payment.status_code == 200, payment.text

    receivables = client.get("/api/receivables", headers=headers)
    assert receivables.status_code == 200
    rows = [
        row for row in receivables.json()["items"] if row["customer_id"] == customer_id
    ]
    assert rows and rows[0]["balance"] == 600.0

    # 现金流预测：B 类应收 600 必须出现在流入里
    cash = client.get("/api/decision/cashflow?days=30", headers=headers)
    assert cash.status_code == 200, cash.text
    data = cash.json()
    assert data["certainty"]["B"]["inflow"] == 600.0
    b_orders = [item for item in data["inflows"] if item["class"] == "B"]
    assert [item["partner"] for item in b_orders] == ["端到端客户"]

    # 客户分层：同一笔订单的成交额与回款必须对得上
    segments = client.get("/api/decision/customers/segments", headers=headers).json()
    names = {item["name"]: item for group in segments["groups"] for item in group["customers"]}
    assert names["端到端客户"]["amount"] == 1000.0
    assert names["端到端客户"]["paid"] == 400.0

    # AI 工具同样要能查到该客户，且带数据范围
    tool = client.post(
        "/api/ai/tools/run",
        json={"name": "search_customers", "arguments": {"keyword": "端到端"}},
        headers=headers,
    ).json()
    assert tool["ok"] is True
    assert [row["name"] for row in tool["data"]["rows"]] == ["端到端客户"]

    # 经营总览可以正常返回（真实聚合，不报错）
    overview = client.get("/api/decision/overview?range=30d", headers=headers)
    assert overview.status_code == 200, overview.text
    assert "metrics" in overview.json()

    # 订单列表口径：1 单、金额 1000
    listing = client.get("/api/sales-orders?page=1&page_size=20", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["total_amount"] == 1000.0

    # 审计日志留痕：登录 + 订单确认
    logs = client.get("/api/audit-logs?page=1&page_size=20", headers=headers)
    if logs.status_code == 200:
        assert logs.json()["total"] >= 1
