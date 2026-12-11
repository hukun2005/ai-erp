"""真实数据量性能基线：构造业务数据并测量关键接口耗时。

用法：
    cd backend
    python scripts/bench_perf.py                # 默认数据量
    python scripts/bench_perf.py --sales 2000   # 自定义规模

输出每项接口的中位/最慢耗时（毫秒）与行数，不做任何「目标值填充」，
环境限制如实打印（CPU / 数据量 / SQLite）。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import audit  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Customer,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
    User,
)
from app.security import create_access_token, hash_password  # noqa: E402


def build_dataset(session, args) -> dict:
    started = time.perf_counter()
    admin = User(username="admin", hashed_password=hash_password("Admin@123"),
                 full_name="管理员", role="admin", is_active=True)
    session.add(admin)
    session.flush()

    products = [
        Product(sku=f"SKU-{i:05d}", name=f"商品{i:05d}", unit="件",
                cost_price=10 + i % 50, sale_price=20 + i % 80,
                stock_qty=1000, safety_stock=100)
        for i in range(args.products)
    ]
    session.add_all(products)
    session.flush()

    customers = [
        Customer(name=f"客户{i:04d}", owner="admin" if i % 2 else f"sales{i % 5}",
                 level="A" if i % 5 == 0 else "B")
        for i in range(args.customers)
    ]
    suppliers = [Supplier(name=f"供应商{i:04d}") for i in range(args.suppliers)]
    session.add_all(customers + suppliers)
    session.flush()

    base_day = datetime.now() - timedelta(days=120)
    sales_orders = [
        SalesOrder(
            order_no=f"SO-{i:06d}",
            customer_id=customers[i % len(customers)].id,
            status="confirmed" if i % 4 else "completed",
            order_date=base_day + timedelta(days=i % 110),
            total_amount=100.0 + i % 900,
            created_by="admin" if i % 2 else f"sales{i % 5}",
        )
        for i in range(args.sales)
    ]
    session.add_all(sales_orders)
    session.flush()

    batch = []
    for i, order in enumerate(sales_orders):
        for j in range(args.items_per_order):
            batch.append(
                SalesOrderItem(order_id=order.id,
                               product_id=products[(i + j) % len(products)].id,
                               quantity=1 + j, unit_price=10.0 + j, amount=(1 + j) * (10.0 + j))
            )
    session.add_all(batch)

    purchase_orders = [
        PurchaseOrder(
            order_no=f"PO-{i:06d}",
            supplier_id=suppliers[i % len(suppliers)].id,
            status="received" if i % 3 else "ordered",
            order_date=base_day + timedelta(days=i % 110),
            total_amount=200.0 + i % 700,
            created_by="admin",
        )
        for i in range(args.purchases)
    ]
    session.add_all(purchase_orders)
    session.flush()

    po_batch = []
    for i, order in enumerate(purchase_orders):
        for j in range(args.items_per_order):
            po_batch.append(
                PurchaseOrderItem(order_id=order.id,
                                  product_id=products[(i + j) % len(products)].id,
                                  quantity=1 + j, unit_price=8.0 + j, amount=(1 + j) * (8.0 + j))
            )
    session.add_all(po_batch)
    session.commit()
    elapsed = time.perf_counter() - started
    return {
        "products": args.products,
        "customers": args.customers,
        "suppliers": args.suppliers,
        "sales_orders": args.sales,
        "purchase_orders": args.purchases,
        "order_items": len(batch) + len(po_batch),
        "build_seconds": round(elapsed, 1),
        "admin_id": admin.id,
    }


def measure(client, headers, method, path, payload=None, runs=3):
    samples = []
    last = None
    for _ in range(runs):
        started = time.perf_counter()
        if method == "GET":
            response = client.get(path, headers=headers)
        else:
            response = client.post(path, json=payload, headers=headers)
        samples.append((time.perf_counter() - started) * 1000)
        last = response
    return {
        "path": f"{method} {path}",
        "status": last.status_code,
        "median_ms": round(statistics.median(samples), 1),
        "max_ms": round(max(samples), 1),
        "bytes": len(last.content),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--products", type=int, default=1000)
    parser.add_argument("--customers", type=int, default=500)
    parser.add_argument("--suppliers", type=int, default=200)
    parser.add_argument("--sales", type=int, default=5000)
    parser.add_argument("--purchases", type=int, default=5000)
    parser.add_argument("--items-per-order", type=int, default=5)
    args = parser.parse_args()

    tmpdir = tempfile.mkdtemp(prefix="erp-bench-")
    db_path = os.path.join(tmpdir, "bench.db")
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False, "timeout": 60}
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
    audit.SessionLocal = SessionLocal

    session = SessionLocal()
    meta = build_dataset(session, args)
    token = create_access_token(meta["admin_id"], "admin")
    headers = {"Authorization": f"Bearer {token}"}
    print(json.dumps({
        "env": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "db": "sqlite",
            "db_size_mb": round(os.path.getsize(db_path) / 1024 / 1024, 1),
        },
        "dataset": meta,
    }, ensure_ascii=False, indent=2))

    client = TestClient(app)
    cases = [
        ("GET", "/api/decision/overview?range=30d", None),
        ("GET", "/api/decision/customers/segments", None),
        ("GET", "/api/decision/suppliers/scores", None),
        ("GET", "/api/decision/cashflow?days=90", None),
        ("GET", "/api/decision/demand?horizon=30", None),
        ("GET", "/api/receivables", None),
        ("GET", "/api/sales-orders?page=1&page_size=50", None),
        ("POST", "/api/ai/tools/run",
         {"name": "search_customers", "arguments": {"limit": 20}}),
    ]
    results = []
    for method, path, payload in cases:
        results.append(measure(client, headers, method, path, payload))
    print(json.dumps({"results": results}, ensure_ascii=False, indent=2))

    session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
