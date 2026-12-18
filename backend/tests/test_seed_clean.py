"""首次启动初始化：默认是空白业务环境，演示数据必须显式开启。"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Customer, Product, PurchaseOrder, SalesOrder, Supplier, User, Warehouse
from app.security import verify_password
from app.seed import seed


def _session(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'seed.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def test_default_seed_only_creates_clean_admin_and_warehouse(tmp_path, monkeypatch):
    monkeypatch.delenv("AI_ERP_SEED_DEMO", raising=False)
    db = _session(tmp_path)
    try:
        seed(db)
        users = db.query(User).order_by(User.id).all()
        assert [(user.username, user.role) for user in users] == [
            ("admin", "admin"),
            ("wh01", "warehouse"),
        ]
        assert verify_password("admin123", users[0].hashed_password)
        assert verify_password("123456", users[1].hashed_password)
        assert db.query(Product).count() == 0
        assert db.query(Customer).count() == 0
        assert db.query(Supplier).count() == 0
        assert db.query(Warehouse).count() == 0
        assert db.query(SalesOrder).count() == 0
        assert db.query(PurchaseOrder).count() == 0
    finally:
        db.close()


def test_demo_seed_remains_available_for_explicit_test_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_ERP_SEED_DEMO", "1")
    db = _session(tmp_path)
    try:
        seed(db)
        users = {user.username: user.role for user in db.query(User).all()}
        assert {"admin", "sales01", "sales02", "buyer01", "wh01", "fin01"} <= set(users)
        assert db.query(Product).count() > 0
        assert db.query(Customer).count() > 0
    finally:
        db.close()
