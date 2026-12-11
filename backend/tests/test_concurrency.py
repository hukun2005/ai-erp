"""并发访问验收：多用户同时读取/调用 AI 工具，验证不串数据、不报错、权限不失效。

使用多线程 + 独立会话（每个请求独立 Session），会话之间不共享 ORM 对象。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import audit
from app.database import Base, get_db
from app.main import app
from app.models import Customer, Product, SalesOrder, SalesOrderItem, User
from app.security import create_access_token, hash_password


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'concurrency.db').as_posix()}",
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
    users = {
        name: User(username=name, hashed_password=hash_password("Passw0rd!"), full_name=name,
                   role=role, is_active=True)
        for name, role in (("admin", "admin"), ("sales_a", "sales"), ("sales_b", "sales"))
    }
    db.add_all(users.values())
    product = Product(sku="C-1", name="并发商品", unit="件", cost_price=1, sale_price=2,
                      stock_qty=0, safety_stock=0)
    db.add(product)
    db.flush()
    for index, (owner, name) in enumerate((("sales_a", "并发客户A"), ("sales_b", "并发客户B"))):
        customer = Customer(name=name, owner=owner, level="A")
        db.add(customer)
        db.flush()
        order = SalesOrder(
            order_no=f"SO-C-{index}",
            customer_id=customer.id,
            status="confirmed",
            order_date=datetime.now() - timedelta(days=3),
            total_amount=100.0 * (index + 1),
            created_by=owner,
        )
        db.add(order)
        db.flush()
        db.add(SalesOrderItem(order_id=order.id, product_id=product.id, quantity=1,
                              unit_price=100, amount=100))
    db.commit()
    tokens = {name: create_access_token(user.id, user.username) for name, user in users.items()}
    client = TestClient(app)
    yield {"client": client, "tokens": tokens}
    app.dependency_overrides.pop(get_db, None)


def test_concurrent_reads_do_not_mix_scopes(env):
    client = env["client"]

    def fetch(name: str):
        headers = {"Authorization": f"Bearer {env['tokens'][name]}"}
        segments = client.get("/api/decision/customers/segments", headers=headers)
        tool = client.post(
            "/api/ai/tools/run",
            json={"name": "search_customers", "arguments": {}},
            headers=headers,
        )
        return name, segments, tool

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(fetch, ["sales_a", "sales_b"] * 6))

    assert all(segments.status_code == 200 for _, segments, _ in results)
    assert all(tool.status_code == 200 and tool.json()["ok"] for _, _, tool in results)
    for name, segments, tool in results:
        own = "并发客户A" if name == "sales_a" else "并发客户B"
        other = "并发客户B" if name == "sales_a" else "并发客户A"
        names = [item["name"] for group in segments.json()["groups"] for item in group["customers"]]
        assert names == [own], (name, names)
        tool_names = [row["name"] for row in tool.json()["data"]["rows"]]
        assert tool_names == [own], (name, tool_names)
        assert other not in str(segments.json())


def test_concurrent_dashboard_requests_are_stable(env):
    client = env["client"]

    def fetch(index: int):
        headers = {"Authorization": f"Bearer {env['tokens']['admin']}"}
        if index % 3 == 0:
            return client.get("/api/decision/overview?range=30d", headers=headers)
        if index % 3 == 1:
            return client.get("/api/decision/cashflow?days=30", headers=headers)
        return client.get("/api/decision/anomalies?days=30", headers=headers)

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(fetch, range(24)))

    assert all(response.status_code == 200 for response in responses), [
        (response.status_code, response.text[:120]) for response in responses if response.status_code != 200
    ]
