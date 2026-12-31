"""企业级规模与并发实测脚本。

默认 full 档构造真实关联数据：
- 商品/物料 10,000
- 客户/供应商 5,000/5,000
- 库存余额 100,000、库存流水 100,000
- 销售订单 20,000（每条 2 行）
- 采购订单 20,000（每条 2 行）
- 生产订单 10,000
- 发票/财务记录 50,000

数据写进临时 SQLite 文件，不污染业务库。脚本会输出每个查询接口的
中位数/P95/P99/最大耗时，以及 10/25/50/100 并发读请求的结果。

用法（在 backend 目录下）：
    python scripts/bench_enterprise_scale.py --profile smoke
    python scripts/bench_enterprise_scale.py --profile full
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import audit  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Customer,
    Invoice,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
    StockBalance,
    StockLog,
    StorageLocation,
    User,
    Warehouse,
)
from app.security import create_access_token, hash_password  # noqa: E402

CHUNK = 2000
PROFILES = {
    "smoke": {
        "products": 300,
        "customers": 100,
        "suppliers": 100,
        "stock_balances": 3000,
        "stock_logs": 3000,
        "sales": 500,
        "purchases": 500,
        "production": 300,
        "finance": 1000,
        "workers": [5, 10],
        "runs": 3,
        "requests_per_worker": 2,
    },
    "full": {
        "products": 10000,
        "customers": 5000,
        "suppliers": 5000,
        "stock_balances": 100000,
        "stock_logs": 100000,
        "sales": 20000,
        "purchases": 20000,
        "production": 10000,
        "finance": 50000,
        "workers": [10, 25, 50, 100],
        "runs": 10,
        "requests_per_worker": 2,
    },
    # 正式上线验收基线：覆盖任务书要求的最低数据量
    # （1,000 客户、10,000 商品、10,000 订单明细、50,000 库存流水）
    "readiness": {
        "products": 10000,
        "customers": 1000,
        "suppliers": 1000,
        "stock_balances": 20000,
        "stock_logs": 50000,
        "sales": 5000,
        "purchases": 5000,
        "production": 2000,
        "finance": 10000,
        "workers": [5, 10, 20],
        "runs": 5,
        "requests_per_worker": 2,
    },
}


def _commit_chunks(session, rows) -> None:
    for start in range(0, len(rows), CHUNK):
        session.add_all(rows[start : start + CHUNK])
        session.commit()


def _create_products(session, count: int) -> list[int]:
    ids: list[int] = []
    for start in range(0, count, CHUNK):
        rows = [
            Product(
                sku=f"SKU-BENCH-{i:05d}",
                name=f"压测商品{i:05d}",
                unit="件",
                product_type="finished_good" if i % 3 == 0 else "raw_material",
                cost_price=10 + i % 50,
                sale_price=20 + i % 80,
                stock_qty=1000,
                safety_stock=100,
            )
            for i in range(start, min(start + CHUNK, count))
        ]
        session.add_all(rows)
        session.flush()
        ids.extend(row.id for row in rows)
        session.commit()
    return ids


def build_dataset(session, args) -> dict:
    started = time.perf_counter()
    admin = User(
        username="admin",
        hashed_password=hash_password("Admin@123"),
        full_name="压测管理员",
        role="admin",
        is_active=True,
    )
    session.add(admin)
    session.flush()

    warehouse = Warehouse(code="BENCH-WH", name="压力测试仓", is_default=True)
    session.add(warehouse)
    session.flush()
    location = StorageLocation(warehouse_id=warehouse.id, code="BENCH-LOC", name="默认库位")
    session.add(location)
    session.flush()

    product_ids = _create_products(session, args.products)
    customers = []
    for start in range(0, args.customers, CHUNK):
        rows = [
            Customer(
                name=f"压测客户{i:05d}",
                owner="admin" if i % 2 else f"sales{i % 5}",
                level="A" if i % 5 == 0 else "B",
            )
            for i in range(start, min(start + CHUNK, args.customers))
        ]
        session.add_all(rows)
        session.flush()
        customers.extend(row.id for row in rows)
        session.commit()

    suppliers = []
    for start in range(0, args.suppliers, CHUNK):
        rows = [
            Supplier(name=f"压测供应商{i:05d}")
            for i in range(start, min(start + CHUNK, args.suppliers))
        ]
        session.add_all(rows)
        session.flush()
        suppliers.extend(row.id for row in rows)
        session.commit()

    base_day = datetime.now() - timedelta(days=400)
    sales_items = 0
    for start in range(0, args.sales, CHUNK):
        orders = [
            SalesOrder(
                order_no=f"SO-BENCH-{i:06d}",
                customer_id=customers[i % len(customers)],
                status="confirmed" if i % 4 else "completed",
                order_date=base_day + timedelta(days=i % 380),
                total_amount=100.0 + i % 900,
                created_by="admin" if i % 2 else f"sales{i % 5}",
            )
            for i in range(start, min(start + CHUNK, args.sales))
        ]
        session.add_all(orders)
        session.flush()
        items = []
        for offset, order in enumerate(orders):
            for j in range(2):
                items.append(
                    SalesOrderItem(
                        order_id=order.id,
                        product_id=product_ids[(start + offset + j) % len(product_ids)],
                        quantity=1 + j,
                        unit_price=10.0 + j,
                        amount=(1 + j) * (10.0 + j),
                    )
                )
        session.add_all(items)
        sales_items += len(items)
        session.commit()

    purchase_items = 0
    for start in range(0, args.purchases, CHUNK):
        orders = [
            PurchaseOrder(
                order_no=f"PO-BENCH-{i:06d}",
                supplier_id=suppliers[i % len(suppliers)],
                status="received" if i % 3 else "ordered",
                order_date=base_day + timedelta(days=i % 380),
                total_amount=200.0 + i % 700,
                created_by="admin",
            )
            for i in range(start, min(start + CHUNK, args.purchases))
        ]
        session.add_all(orders)
        session.flush()
        items = []
        for offset, order in enumerate(orders):
            for j in range(2):
                items.append(
                    PurchaseOrderItem(
                        order_id=order.id,
                        product_id=product_ids[(start + offset + j) % len(product_ids)],
                        quantity=1 + j,
                        unit_price=8.0 + j,
                        amount=(1 + j) * (8.0 + j),
                    )
                )
        session.add_all(items)
        purchase_items += len(items)
        session.commit()

    for start in range(0, args.stock_balances, CHUNK):
        rows = [
            StockBalance(
                product_id=product_ids[i % len(product_ids)],
                warehouse_id=warehouse.id,
                location_id=location.id,
                batch_no=f"B{i // len(product_ids):03d}",
                quantity=10 + i % 20,
                unit_cost=5.0 + i % 10,
            )
            for i in range(start, min(start + CHUNK, args.stock_balances))
        ]
        session.add_all(rows)
        session.commit()

    for start in range(0, args.stock_logs, CHUNK):
        rows = [
            StockLog(
                product_id=product_ids[i % len(product_ids)],
                warehouse_id=warehouse.id,
                location_id=location.id,
                batch_no=f"B{i // len(product_ids):03d}",
                change_type="in",
                biz_type="采购入库",
                ref_no=f"BENCH-IN-{i:07d}",
                change_qty=1,
                stock_before=i % 100,
                stock_after=i % 100 + 1,
                reason="性能测试数据",
                created_by="bench",
                created_at=base_day + timedelta(minutes=i % 100000),
            )
            for i in range(start, min(start + CHUNK, args.stock_logs))
        ]
        session.add_all(rows)
        session.commit()

    for start in range(0, args.production, CHUNK):
        rows = [
            ProductionOrder(
                order_no=f"MO-BENCH-{i:06d}",
                product_id=product_ids[i % len(product_ids)],
                warehouse_id=warehouse.id,
                quantity=1 + i % 10,
                status="draft",
                remark="性能测试数据",
                created_by="bench",
            )
            for i in range(start, min(start + CHUNK, args.production))
        ]
        session.add_all(rows)
        session.commit()

    for start in range(0, args.finance, CHUNK):
        rows = [
            Invoice(
                invoice_no=f"INV-BENCH-{i:07d}",
                direction="sales",
                partner_name=f"压测客户{i % len(customers):05d}",
                order_no=f"SO-BENCH-{i % max(args.sales, 1):06d}",
                amount=100.0,
                tax_rate=13.0,
                tax_amount=13.0,
                total_amount=113.0,
                status="issued",
                issue_date=base_day + timedelta(days=i % 380),
                created_by="bench",
            )
            for i in range(start, min(start + CHUNK, args.finance))
        ]
        session.add_all(rows)
        session.commit()

    elapsed = time.perf_counter() - started
    return {
        "products": args.products,
        "customers": args.customers,
        "suppliers": args.suppliers,
        "stock_balances": args.stock_balances,
        "stock_logs": args.stock_logs,
        "sales_orders": args.sales,
        "purchase_orders": args.purchases,
        "production_orders": args.production,
        "finance_records": args.finance,
        "sales_items": sales_items,
        "purchase_items": purchase_items,
        "total_rows": (
            args.products + args.customers + args.suppliers + args.stock_balances
            + args.stock_logs + args.sales + args.purchases + args.production
            + args.finance + sales_items + purchase_items
        ),
        "build_seconds": round(elapsed, 1),
        "admin_id": admin.id,
        "warehouse_id": warehouse.id,
        "location_id": location.id,
    }


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


def _stats(latencies: list[float], errors: int) -> dict:
    if not latencies:
        return {"requests": 0, "errors": errors, "error_rate": 1.0}
    return {
        "requests": len(latencies),
        "errors": errors,
        "error_rate": round(errors / len(latencies), 4),
        "mean_ms": round(statistics.fmean(latencies), 1),
        "p50_ms": round(_percentile(latencies, 0.50), 1),
        "p95_ms": round(_percentile(latencies, 0.95), 1),
        "p99_ms": round(_percentile(latencies, 0.99), 1),
        "max_ms": round(max(latencies), 1),
    }


def measure(client, headers, path: str, runs: int) -> dict:
    samples: list[float] = []
    errors = 0
    last = None
    for _ in range(runs):
        started = time.perf_counter()
        response = client.get(path, headers=headers)
        samples.append((time.perf_counter() - started) * 1000)
        last = response
        if response.status_code != 200:
            errors += 1
    return {
        "path": path,
        "status": last.status_code if last else 0,
        "bytes": len(last.content) if last else 0,
        **_stats(samples, errors),
    }


def measure_concurrency(client, headers, paths: list[str], workers: int, per_worker: int) -> dict:
    def fetch(index: int):
        path = paths[index % len(paths)]
        started = time.perf_counter()
        response = client.get(path, headers=headers)
        return (time.perf_counter() - started) * 1000, response.status_code

    total = workers * per_worker
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(fetch, range(total)))
    latencies = [row[0] for row in rows]
    errors = sum(1 for _, status in rows if status != 200)
    return {"workers": workers, "per_worker": per_worker, "paths": paths, **_stats(latencies, errors)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="smoke")
    parser.add_argument("--keep-db", action="store_true", help="保留临时数据库文件")
    args = parser.parse_args()
    profile = dict(PROFILES[args.profile])
    values = argparse.Namespace(**profile)
    tmpdir = tempfile.mkdtemp(prefix="erp-enterprise-bench-")
    db_path = os.path.join(tmpdir, "bench.db")
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 60},
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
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
    try:
        meta = build_dataset(session, values)
    finally:
        session.close()

    token = create_access_token(meta["admin_id"], "admin")
    headers = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)
    # 普通业务查询与复杂报表分开压测：驾驶舱总览需要聚合全量订单/异常/健康评分，
    # 混入普通列表并发会掩盖普通查询的真实延迟。
    paths = [
        "/api/products?page=1&page_size=50",
        "/api/sales-orders?page=1&page_size=50",
        "/api/purchase-orders?page=1&page_size=50",
        "/api/production-center/orders?page=1&page_size=50",
        "/api/invoices?page=1&page_size=50",
        "/api/inventory/stock?page=1&page_size=50",
        "/api/inventory/logs?page=1&page_size=50",
    ]
    complex_paths = ["/api/decision/overview?range=30d"]

    result = {
        "env": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "db": "sqlite",
            "db_size_mb": round(os.path.getsize(db_path) / 1024 / 1024, 1),
        },
        "profile": args.profile,
        "dataset": meta,
        "sequential": [measure(client, headers, path, values.runs) for path in paths],
        "complex_sequential": [
            measure(client, headers, path, values.runs) for path in complex_paths
        ],
        "concurrency": [
            measure_concurrency(
                client,
                headers,
                paths,
                workers,
                values.requests_per_worker,
            )
            for workers in values.workers
        ],
        "complex_concurrency": [
            measure_concurrency(
                client,
                headers,
                complex_paths,
                workers,
                values.requests_per_worker,
            )
            for workers in [5]
        ],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    app.dependency_overrides.pop(get_db, None)
    if not args.keep_db:
        try:
            os.remove(db_path)
        except OSError:
            pass
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
