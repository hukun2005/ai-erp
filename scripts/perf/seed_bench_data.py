"""生成 PostgreSQL 性能基准数据（质量提升 10.0 · P1）。

安全约束：只允许在库名包含 bench 的独立基准库执行，禁止对正式/演示/生产库灌数据。
用法：
    DATABASE_URL="postgresql+psycopg2://postgres@127.0.0.1:55432/ai_erp_bench" \
        python scripts/perf/seed_bench_data.py --products 2000 --orders 20000
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SCHEDULER_ENABLED", "0")
os.environ.setdefault("AI_ERP_SEED_DEMO", "1")

from sqlalchemy import func, insert, select, text  # noqa: E402

from app.database import SessionLocal, engine, ensure_schema  # noqa: E402
from app.models import (  # noqa: E402
    Customer,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
    StockLog,
    StorageLocation,
    Supplier,
    Warehouse,
)
from app.seed import seed  # noqa: E402
from app.services import gl as gl_service  # noqa: E402


def _chunks(rows, size=2000):
    for index in range(0, len(rows), size):
        yield rows[index : index + size]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--products", type=int, default=2000)
    parser.add_argument("--orders", type=int, default=20000)
    parser.add_argument("--purchases", type=int, default=8000)
    parser.add_argument("--stock-logs", type=int, default=100000)
    args = parser.parse_args()

    url = os.environ.get("DATABASE_URL", "")
    if "bench" not in url.lower():
        raise SystemExit(f"拒绝执行：DATABASE_URL 必须指向独立的 bench 库，当前为 {url!r}")

    random.seed(20270102)
    now = dt.datetime.now()
    ensure_schema()
    db = SessionLocal()
    try:
        seed(db)
        gl_service.seed_accounts(db)

        warehouse = db.scalar(select(Warehouse).order_by(Warehouse.id))
        if warehouse is None:
            warehouse = Warehouse(code="BENCH-WH", name="基准仓", is_default=True)
            db.add(warehouse)
            db.commit()
            db.refresh(warehouse)
        location = db.scalar(
            select(StorageLocation).where(StorageLocation.warehouse_id == warehouse.id).order_by(StorageLocation.id)
        )
        if location is None:
            location = StorageLocation(warehouse_id=warehouse.id, code="B-01", name="基准库位")
            db.add(location)
            db.commit()
            db.refresh(location)

        existing_products = db.scalar(select(func.count()).select_from(Product)) or 0
        new_products = []
        for i in range(args.products):
            new_products.append(
                {
                    "sku": f"BENCH-P-{existing_products + i + 1:06d}",
                    "name": f"基准商品 {i + 1}",
                    "category": f"基准分类{(i % 20) + 1}",
                    "product_type": "finished_good",
                    "unit": "件",
                    "cost_price": round(5 + (i % 50) * 0.5, 2),
                    "avg_cost": round(5 + (i % 50) * 0.5, 2),
                    "sale_price": round(10 + (i % 80) * 0.75, 2),
                    "stock_qty": 100,
                    "is_active": True,
                    "batch_managed": False,
                    "serial_managed": False,
                    "created_at": now,
                    "updated_at": now,
                }
            )
        for chunk in _chunks(new_products):
            db.execute(insert(Product), chunk)

        customers = [
            {
                "name": f"基准客户 {i + 1}",
                "contact": f"联系人{i + 1}",
                "phone": f"1380000{i:04d}"[:30],
                "level": "ABC"[i % 3],
                "credit_limit": 100000.0,
                "owner": "admin",
                "created_at": now,
            }
            for i in range(600)
        ]
        for chunk in _chunks(customers):
            db.execute(insert(Customer), chunk)
        suppliers = [
            {
                "name": f"基准供应商 {i + 1}",
                "contact": f"供应联系人{i + 1}",
                "phone": f"1390000{i:04d}"[:30],
                "supply_category": "原料",
                "created_at": now,
            }
            for i in range(200)
        ]
        for chunk in _chunks(suppliers):
            db.execute(insert(Supplier), chunk)
        db.commit()

        product_ids = list(db.scalars(select(Product.id).order_by(Product.id)).all())
        customer_ids = list(db.scalars(select(Customer.id).order_by(Customer.id)).all())
        supplier_ids = list(db.scalars(select(Supplier.id).order_by(Supplier.id)).all())

        balanced_ids = set(db.scalars(select(StockBalance.product_id)).all())
        balances = [
            {
                "product_id": pid,
                "warehouse_id": warehouse.id,
                "location_id": location.id,
                "batch_no": "",
                "expiry_date": None,
                "quantity": 100,
                "frozen_qty": 0,
                "unit_cost": 10.0,
                "updated_at": now,
            }
            for pid in product_ids
            if pid not in balanced_ids
        ]
        for chunk in _chunks(balances):
            db.execute(insert(StockBalance), chunk)

        statuses = ["draft", "confirmed", "completed", "completed", "cancelled"]
        sales_orders = []
        sales_items = []
        for i in range(args.orders):
            order_date = now - dt.timedelta(days=random.randint(0, 365), seconds=random.randint(0, 86399))
            cid = random.choice(customer_ids)
            total = 0.0
            items = []
            for _ in range(2):
                pid = random.choice(product_ids)
                qty = random.randint(1, 20)
                price = round(random.uniform(5, 200), 2)
                amount = round(qty * price, 2)
                total += amount
                items.append({"product_id": pid, "quantity": qty, "unit_price": price, "amount": amount})
            order = {
                "order_no": f"BSO{order_date:%Y%m%d}{i:07d}",
                "customer_id": cid,
                "status": random.choice(statuses),
                "order_date": order_date,
                "total_amount": round(total, 2),
                "tax_rate": 0.0,
                "discount_amount": 0.0,
                "remark": "bench",
                "created_by": "admin",
                "created_at": order_date,
                "row_version": 1,
            }
            sales_orders.append(order)
            for item in items:
                sales_items.append({"order_no": order["order_no"], **item})

        for chunk in _chunks(sales_orders):
            db.execute(insert(SalesOrder), chunk)
        order_ids = dict(
            db.execute(select(SalesOrder.order_no, SalesOrder.id).where(SalesOrder.order_no.like("BSO%"))).all()
        )
        rows = [
            {"order_id": order_ids[item["order_no"]], **{k: v for k, v in item.items() if k != "order_no"}}
            for item in sales_items
        ]
        for chunk in _chunks(rows):
            db.execute(insert(SalesOrderItem), chunk)

        purchases = []
        purchase_items = []
        for i in range(args.purchases):
            order_date = now - dt.timedelta(days=random.randint(0, 365), seconds=random.randint(0, 86399))
            sid = random.choice(supplier_ids)
            total = 0.0
            items = []
            for _ in range(2):
                pid = random.choice(product_ids)
                qty = random.randint(1, 50)
                price = round(random.uniform(2, 80), 2)
                amount = round(qty * price, 2)
                total += amount
                items.append({"product_id": pid, "quantity": qty, "unit_price": price, "amount": amount})
            order = {
                "order_no": f"BPO{order_date:%Y%m%d}{i:07d}",
                "supplier_id": sid,
                "status": random.choice(["draft", "ordered", "received", "received"]),
                "order_date": order_date,
                "total_amount": round(total, 2),
                "tax_rate": 0.0,
                "remark": "bench",
                "created_by": "admin",
                "created_at": order_date,
                "row_version": 1,
            }
            purchases.append(order)
            for item in items:
                purchase_items.append({"order_no": order["order_no"], **item})
        for chunk in _chunks(purchases):
            db.execute(insert(PurchaseOrder), chunk)
        porder_ids = dict(
            db.execute(select(PurchaseOrder.order_no, PurchaseOrder.id).where(PurchaseOrder.order_no.like("BPO%"))).all()
        )
        prows = [
            {"order_id": porder_ids[item["order_no"]], **{k: v for k, v in item.items() if k != "order_no"}}
            for item in purchase_items
        ]
        for chunk in _chunks(prows):
            db.execute(insert(PurchaseOrderItem), chunk)

        logs = []
        for i in range(args.stock_logs):
            created = now - dt.timedelta(days=random.randint(0, 180), seconds=random.randint(0, 86399))
            change = random.choice([-3, -2, -1, 1, 2, 3])
            logs.append(
                {
                    "product_id": random.choice(product_ids),
                    "warehouse_id": warehouse.id,
                    "location_id": location.id,
                    "batch_no": "",
                    "change_type": "in" if change > 0 else "out",
                    "biz_type": "基准流水",
                    "ref_no": f"BLOG{i:08d}",
                    "change_qty": change,
                    "stock_before": 100,
                    "stock_after": 100 + change,
                    "reason": "bench",
                    "created_by": "admin",
                    "created_at": created,
                }
            )
        for chunk in _chunks(logs, 5000):
            db.execute(insert(StockLog), chunk)
        db.commit()

        db.execute(text("ANALYZE"))
        db.commit()

        print("基准数据就绪：")
        for table in ("products", "customers", "suppliers", "sales_orders", "sales_order_items", "purchase_orders", "stock_balances", "stock_logs"):
            count = db.scalar(text(f"SELECT count(*) FROM {table}"))
            print(f"  {table}: {count}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
