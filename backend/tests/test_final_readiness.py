"""正式上线前最终验收：真实业务数据灾备恢复演练 + 安全加固验证。

1. 灾备演练使用完整业务表（客户/供应商/商品/仓库/库存余额/库存流水/销售订单/采购订单/凭证分录）
   与真实附件文件：备份 -> 校验 -> 模拟数据损坏与附件丢失 -> 恢复 -> 逐项核对数据与附件 ->
   恢复后继续写入新业务，证明系统恢复后可继续运行。
2. 安全加固：SECRET_KEY 不得使用公开默认值；登录连续失败达到上限后临时锁定，成功后清零。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models import (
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
    User,
    Voucher,
    VoucherLine,
    Warehouse,
)
from app.security import create_access_token, decode_token, hash_password
from app.services import backup


class _EngineStub:
    def __init__(self):
        self.disposed = 0

    def dispose(self):
        self.disposed += 1


def _seed_full_business(db_file: Path, uploads: Path) -> dict:
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        admin = User(
            username="admin",
            hashed_password=hash_password("Admin@123"),
            full_name="管理员",
            role="admin",
            is_active=True,
        )
        warehouse = Warehouse(code="WH-01", name="主仓", is_default=True)
        supplier = Supplier(name="灾备测试供应商")
        customer = Customer(name="灾备测试客户", level="A")
        product = Product(
            sku="SKU-DRILL-1",
            name="灾备测试商品",
            unit="件",
            cost_price=10,
            sale_price=20,
            stock_qty=120,
            safety_stock=5,
        )
        db.add_all([admin, warehouse, supplier, customer, product])
        db.flush()
        location = StorageLocation(warehouse_id=warehouse.id, code="A-01", name="A 区")
        db.add(location)
        db.flush()
        db.add(
            StockBalance(
                product_id=product.id,
                warehouse_id=warehouse.id,
                location_id=location.id,
                quantity=120,
            )
        )
        # 库存流水合计必须等于库存余额：150 入库 - 30 出库 = 120
        db.add_all(
            [
                StockLog(
                    product_id=product.id,
                    warehouse_id=warehouse.id,
                    location_id=location.id,
                    change_type="in",
                    biz_type="采购入库",
                    ref_no="IN-DRILL-1",
                    change_qty=150,
                    stock_before=0,
                    stock_after=150,
                    created_by="admin",
                ),
                StockLog(
                    product_id=product.id,
                    warehouse_id=warehouse.id,
                    location_id=location.id,
                    change_type="out",
                    biz_type="销售出库",
                    ref_no="OUT-DRILL-1",
                    change_qty=-30,
                    stock_before=150,
                    stock_after=120,
                    created_by="admin",
                ),
            ]
        )
        sales = SalesOrder(
            order_no="SO-DRILL-1",
            customer_id=customer.id,
            status="confirmed",
            total_amount=200,
            created_by="admin",
        )
        purchase = PurchaseOrder(
            order_no="PO-DRILL-1",
            supplier_id=supplier.id,
            status="ordered",
            total_amount=100,
            created_by="admin",
        )
        db.add_all([sales, purchase])
        db.flush()
        db.add_all(
            [
                SalesOrderItem(
                    order_id=sales.id, product_id=product.id, quantity=10, unit_price=20, amount=200
                ),
                PurchaseOrderItem(
                    order_id=purchase.id, product_id=product.id, quantity=10, unit_price=10, amount=100
                ),
            ]
        )
        voucher = Voucher(
            voucher_no="V-DRILL-1",
            period=datetime.now().strftime("%Y-%m"),
            summary="灾备演练凭证",
            total_debit=200,
            total_credit=200,
            status="posted",
            source_type="sales",
            source_no="SO-DRILL-1",
            created_by="admin",
        )
        db.add(voucher)
        db.flush()
        db.add_all(
            [
                VoucherLine(
                    voucher_id=voucher.id,
                    account_code="1122",
                    account_name="应收账款",
                    debit=200,
                    credit=0,
                    partner_name=customer.name,
                ),
                VoucherLine(
                    voucher_id=voucher.id,
                    account_code="6001",
                    account_name="主营业务收入",
                    debit=0,
                    credit=200,
                ),
            ]
        )
        db.commit()
        ids = {
            "product_id": product.id,
            "customer_id": customer.id,
            "sales_id": sales.id,
            "purchase_id": purchase.id,
            "voucher_id": voucher.id,
        }
    finally:
        db.close()
        engine.dispose()

    attachment = uploads / "onboarding" / "t1" / "202612" / "contract.txt"
    attachment.parent.mkdir(parents=True, exist_ok=True)
    attachment.write_text("灾备演练原始附件内容", encoding="utf-8")
    return ids


def _count(db_file: Path, model) -> int:
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        with engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(model.__table__)).scalar() or 0)
    finally:
        engine.dispose()


def test_full_business_backup_restore_drill(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    uploads = data_dir / "uploads"
    uploads.mkdir()
    db_file = data_dir / "erp.db"
    ids = _seed_full_business(db_file, uploads)

    engine_stub = _EngineStub()
    monkeypatch.setattr(backup, "DATA_DIR", data_dir)
    monkeypatch.setattr(backup, "_db_path", lambda: db_file)
    monkeypatch.setattr(backup, "engine", engine_stub)
    monkeypatch.setattr(backup.settings, "UPLOAD_DIR", uploads, raising=False)

    info = backup.create_backup()
    verified = backup.verify_backup(info["name"])
    assert verified["verified"] is True
    assert info["file_count"] == 1

    # 模拟数据库损坏/数据丢失：清空核心业务表，并删除/篡改附件
    conn = sqlite3.connect(str(db_file))
    try:
        for table in (
            "voucher_lines",
            "vouchers",
            "sales_order_items",
            "sales_orders",
            "purchase_order_items",
            "purchase_orders",
            "stock_logs",
            "stock_balances",
            "products",
            "customers",
            "suppliers",
        ):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
    finally:
        conn.close()
    for file in list(uploads.rglob("*")):
        if file.is_file():
            file.unlink()
    assert _count(db_file, Customer) == 0

    backup.restore_backup(info["name"])
    assert engine_stub.disposed == 1

    # 逐项验证客户、订单、库存流水、财务凭证、附件与租户隔离目录均恢复
    assert _count(db_file, Customer) == 1
    assert _count(db_file, Supplier) == 1
    assert _count(db_file, Product) == 1
    assert _count(db_file, SalesOrder) == 1
    assert _count(db_file, SalesOrderItem) == 1
    assert _count(db_file, PurchaseOrder) == 1
    assert _count(db_file, PurchaseOrderItem) == 1
    assert _count(db_file, StockLog) == 2
    assert _count(db_file, Voucher) == 1
    assert _count(db_file, VoucherLine) == 2
    restored_attachment = uploads / "onboarding" / "t1" / "202612" / "contract.txt"
    assert restored_attachment.read_text(encoding="utf-8") == "灾备演练原始附件内容"

    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == ids["product_id"]))
        log_sum = db.scalar(
            select(func.coalesce(func.sum(StockLog.change_qty), 0)).where(
                StockLog.product_id == ids["product_id"]
            )
        )
        assert balance is not None and int(balance.quantity) == 120
        assert int(log_sum) == 120

        voucher = db.get(Voucher, ids["voucher_id"])
        assert voucher is not None and voucher.voucher_no == "V-DRILL-1"
        lines = db.scalars(select(VoucherLine).where(VoucherLine.voucher_id == voucher.id)).all()
        assert sum(line.debit for line in lines) == sum(line.credit for line in lines) == 200

        # 恢复后继续正常经营：新增客户并提交
        db.add(Customer(name="恢复后新增客户", level="B"))
        db.commit()
        assert db.scalar(select(func.count()).select_from(Customer)) == 2
    finally:
        db.close()
        engine.dispose()


def test_secret_key_is_not_public_default_and_token_roundtrip():
    assert settings.SECRET_KEY != "dev-secret-key-please-change-in-production"
    assert len(settings.SECRET_KEY) >= 32
    token = create_access_token(1, "admin")
    payload = decode_token(token)
    assert payload is not None and payload["username"] == "admin"


def test_login_throttle_locks_after_repeated_failures(api, monkeypatch):
    from app.routers import auth as auth_router

    monkeypatch.setattr(auth_router, "_LOGIN_MAX_FAILURES", 3)
    client = api.client
    for _ in range(3):
        response = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert response.status_code == 401
    blocked = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert blocked.status_code == 429
    assert blocked.headers.get("retry-after") == "300"
    # 被锁定期间即使密码正确也拒绝，避免暴力破解
    locked = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
    assert locked.status_code == 429


def test_login_success_clears_failure_counter(api, monkeypatch):
    from app.routers import auth as auth_router

    monkeypatch.setattr(auth_router, "_LOGIN_MAX_FAILURES", 3)
    db = api.session()
    try:
        user = db.scalar(select(User).where(User.username == "admin"))
        user.hashed_password = hash_password("Admin@123")
        db.commit()
    finally:
        db.close()

    client = api.client
    for _ in range(2):
        assert (
            client.post("/api/auth/login", json={"username": "admin", "password": "bad"}).status_code
            == 401
        )
    ok = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
    assert ok.status_code == 200
    # 成功后失败计数清零，不会因之前少量失败被误锁
    again = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
    assert again.status_code == 200
