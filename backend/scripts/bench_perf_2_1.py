"""2.1 十万级数据性能实测脚本。

与 2.0 的 `bench_perf.py` 区别：
- 默认数据量提升到十万级（订单 + 明细合计 > 10 万行）；
- 除经营统计外，重点测动态视图列表/搜索/详情和打印数据预览；
- 每个接口采样 10 次，报告真实的中位数、P95（最近秩）与最大值，不做目标值填充。

用法：
    cd backend
    python scripts/bench_perf_2_1.py                 # 默认十万级
    python scripts/bench_perf_2_1.py --sales 50000   # 自定义规模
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

CHUNK = 1000


def build_dataset(session, args) -> dict:
    """分块写入，避免一次性 10 万对象占满内存。"""
    started = time.perf_counter()
    admin = User(
        username="admin",
        hashed_password=hash_password("Admin@123"),
        full_name="管理员",
        role="admin",
        is_active=True,
    )
    session.add(admin)
    session.flush()

    products = [
        Product(
            sku="SKU-%05d" % i,
            name="商品%05d" % i,
            unit="件",
            cost_price=10 + i % 50,
            sale_price=20 + i % 80,
            stock_qty=1000,
            safety_stock=100,
        )
        for i in range(args.products)
    ]
    session.add_all(products)
    session.flush()
    product_ids = [item.id for item in products]

    customers = [
        Customer(
            name="客户%04d" % i,
            owner="admin" if i % 2 else "sales%d" % (i % 5),
            level="A" if i % 5 == 0 else "B",
        )
        for i in range(args.customers)
    ]
    suppliers = [Supplier(name="供应商%04d" % i) for i in range(args.suppliers)]
    session.add_all(customers + suppliers)
    session.flush()
    customer_ids = [item.id for item in customers]
    supplier_ids = [item.id for item in suppliers]

    base_day = datetime.now() - timedelta(days=365)
    sales_items = 0
    first_order_id = 0
    for start in range(0, args.sales, CHUNK):
        chunk = [
            SalesOrder(
                order_no="SO-%06d" % i,
                customer_id=customer_ids[i % len(customer_ids)],
                status="confirmed" if i % 4 else "completed",
                order_date=base_day + timedelta(days=i % 360),
                total_amount=100.0 + i % 900,
                created_by="admin" if i % 2 else "sales%d" % (i % 5),
            )
            for i in range(start, min(start + CHUNK, args.sales))
        ]
        session.add_all(chunk)
        session.flush()
        if start == 0:
            first_order_id = chunk[0].id
        batch = []
        for offset, order in enumerate(chunk):
            for j in range(args.items_per_order):
                batch.append(
                    SalesOrderItem(
                        order_id=order.id,
                        product_id=product_ids[(start + offset + j) % len(product_ids)],
                        quantity=1 + j,
                        unit_price=10.0 + j,
                        amount=(1 + j) * (10.0 + j),
                    )
                )
        session.add_all(batch)
        sales_items += len(batch)
        session.commit()

    purchase_items = 0
    for start in range(0, args.purchases, CHUNK):
        chunk = [
            PurchaseOrder(
                order_no="PO-%06d" % i,
                supplier_id=supplier_ids[i % len(supplier_ids)],
                status="received" if i % 3 else "ordered",
                order_date=base_day + timedelta(days=i % 360),
                total_amount=200.0 + i % 700,
                created_by="admin",
            )
            for i in range(start, min(start + CHUNK, args.purchases))
        ]
        session.add_all(chunk)
        session.flush()
        batch = []
        for offset, order in enumerate(chunk):
            for j in range(args.items_per_order):
                batch.append(
                    PurchaseOrderItem(
                        order_id=order.id,
                        product_id=product_ids[(start + offset + j) % len(product_ids)],
                        quantity=1 + j,
                        unit_price=8.0 + j,
                        amount=(1 + j) * (8.0 + j),
                    )
                )
        session.add_all(batch)
        purchase_items += len(batch)
        session.commit()

    elapsed = time.perf_counter() - started
    return {
        "products": len(products),
        "customers": len(customers),
        "suppliers": len(suppliers),
        "sales_orders": args.sales,
        "purchase_orders": args.purchases,
        "sales_items": sales_items,
        "purchase_items": purchase_items,
        "total_business_rows": args.sales + args.purchases + sales_items + purchase_items,
        "build_seconds": round(elapsed, 1),
        "admin_id": admin.id,
        "first_sales_order_id": first_order_id,
    }


def measure(client, headers, path, *, runs=10):
    samples = []
    last = None
    for _ in range(runs):
        started = time.perf_counter()
        response = client.get(path, headers=headers)
        samples.append((time.perf_counter() - started) * 1000)
        last = response
    ordered = sorted(samples)
    p95_index = min(len(ordered) - 1, max(0, int(round(0.95 * len(ordered))) - 1))
    return {
        "path": path,
        "status": last.status_code,
        "runs": runs,
        "median_ms": round(statistics.median(ordered), 1),
        "p95_ms": round(ordered[p95_index], 1),
        "max_ms": round(ordered[-1], 1),
        "bytes": len(last.content),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--products", type=int, default=2000)
    parser.add_argument("--customers", type=int, default=1000)
    parser.add_argument("--suppliers", type=int, default=300)
    parser.add_argument("--sales", type=int, default=30000)
    parser.add_argument("--purchases", type=int, default=20000)
    parser.add_argument("--items-per-order", type=int, default=2)
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()

    tmpdir = tempfile.mkdtemp(prefix="erp-bench21-")
    db_path = os.path.join(tmpdir, "bench21.db")
    engine = create_engine(
        "sqlite:///%s" % db_path, connect_args={"check_same_thread": False, "timeout": 60}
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
    headers = {"Authorization": "Bearer %s" % token}
    print(
        json.dumps(
            {
                "env": {
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                    "db": "sqlite",
                    "db_size_mb": round(os.path.getsize(db_path) / 1024 / 1024, 1),
                },
                "dataset": meta,
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    client = TestClient(app)
    order_id = meta["first_sales_order_id"]
    cases = [
        "/api/sales-orders?page=1&page_size=50",
        "/api/dynamic-view/sales_order?page=1&page_size=50",
        "/api/dynamic-view/sales_order/preview",
        "/api/dynamic-view/sales_order?keyword=SO-000500&page=1&page_size=50",
        "/api/print-center/data?module_key=sales_order&biz_id=%d" % order_id,
        "/api/decision/overview?range=30d",
    ]
    results = [measure(client, headers, path, runs=args.runs) for path in cases]
    print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
