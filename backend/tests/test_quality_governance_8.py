"""质量治理 8.0 回归测试：历史成本、退货成本、库存口径、灾备恢复与 Webhook 幂等。"""
from __future__ import annotations

import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import (
    AccountPeriod,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
    SalesReturnItem,
    StockBalance,
    StockReservation,
    User,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.services import backup, inventory_center, outbound, returns, webhooks
from app.services import gl as gl_service
from app.services import period as period_service


# ================= 财务：历史成本与退货成本 =================
def _seed_sales_and_ship(api):
    db = api.session()
    try:
        product = db.get(Product, api.product_id)
        product.avg_cost = 10.0
        product.cost_price = 10.0
        product.stock_qty = 10
        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == product.id))
        balance.quantity = 10
        balance.unit_cost = 10.0
        order = SalesOrder(
            order_no="SO-GOV-8-001",
            customer_id=api.customer_id,
            status="confirmed",
            order_date=datetime.now(),
            total_amount=100.0,
            created_by="sales",
        )
        item = SalesOrderItem(
            product_id=product.id, quantity=5, unit_price=20.0, amount=100.0
        )
        order.items.append(item)
        db.add(order)
        db.commit()
        admin = db.query(User).filter_by(username="admin").first()
        admin_ctx = SimpleNamespace(username=admin.username, role="admin", id=admin.id)
        out = outbound.create_outbound(
            db,
            order,
            user=admin_ctx,
            warehouse_id=api.warehouse_id,
            items=[{"order_item_id": item.id, "quantity": 5}],
        )
        outbound.ship(db, out, admin_ctx)
        db.commit()
        return {"order_id": order.id, "outbound_id": out.id, "admin": admin_ctx}
    finally:
        db.close()


def test_historical_gross_profit_does_not_change_with_current_cost(api):
    ctx = _seed_sales_and_ship(api)
    resp = api.client.get("/api/finance/overview")
    assert resp.status_code == 200, resp.text
    before = resp.json()
    assert before["revenue"] == 100.0
    assert before["cost"] == 50.0
    assert before["actual_cost"] == 50.0
    assert before["gross_profit"] == 50.0
    assert before["cost_source"] == "outbound_cost_amount"
    # 出库成本已落盘到 OutboundItem.cost_amount，能够追溯到出库业务
    db = api.session()
    try:
        from app.models import OutboundItem

        item = db.scalar(select(OutboundItem).where(OutboundItem.outbound_id == ctx["outbound_id"]))
        assert item.unit_cost == 10.0
        assert item.cost_amount == 50.0
        product = db.get(Product, api.product_id)
        # 商品当前成本大幅变化，历史销售成本/毛利不得随之变化
        product.cost_price = 999.0
        product.avg_cost = 999.0
        db.commit()
    finally:
        db.close()

    after = api.client.get("/api/finance/overview").json()
    assert after["revenue"] == 100.0
    assert after["cost"] == 50.0
    assert after["gross_profit"] == 50.0
    assert after["estimated_cost"] == 4995.0  # 预计成本按当前均价单独展示
    assert after["estimated_gross_profit"] == 100.0 - 4995.0

    trend = api.client.get("/api/finance/trend?days=7").json()
    today = trend[-1]
    assert today["revenue"] == 100.0
    assert today["cost"] == 50.0
    assert today["profit"] == 50.0


def test_sales_return_reverses_original_outbound_cost_and_inventory_value(api):
    _seed_sales_and_ship(api)
    db = api.session()
    try:
        product = db.get(Product, api.product_id)
        product.cost_price = 999.0
        product.avg_cost = 999.0
        ret = SalesReturn(
            return_no="SR-GOV-8-001",
            order_id=db.scalar(select(SalesOrder.id).where(SalesOrder.order_no == "SO-GOV-8-001")),
            customer_id=api.customer_id,
            warehouse_id=api.warehouse_id,
            status="draft",
            total_amount=40.0,
            created_by="admin",
        )
        ret.items.append(
            SalesReturnItem(
                product_id=product.id, quantity=2, unit_price=20.0, amount=40.0
            )
        )
        db.add(ret)
        db.commit()
        admin = db.query(User).filter_by(username="admin").first()
        admin_ctx = SimpleNamespace(username=admin.username, role="admin", id=admin.id)
        returns.confirm_sales_return(db, ret, admin_ctx)
        db.commit()
        db.refresh(ret)
        line = ret.items[0]
        # 退货成本取原出库成本 10 元/件，而不是当前 999 元
        assert line.unit_cost == 10.0
        assert line.cost_amount == 20.0
        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == product.id))
        assert balance.unit_cost == 10.0
    finally:
        db.close()

    overview = api.client.get("/api/finance/overview").json()
    assert overview["sales_returns"] == 40.0
    assert overview["net_revenue"] == 60.0
    # 实际成本 = 出库 50 − 退货回冲 20
    assert overview["cost"] == 30.0
    assert overview["gross_profit"] == 70.0
    # 库存 7 件 × 批次成本层 10 元（不是商品当前 999 元）
    assert overview["inventory_value"] == 70.0


def test_closed_period_blocks_voucher_write(api):
    db = api.session()
    try:
        period = datetime.now().strftime("%Y-%m")
        db.add(AccountPeriod(period=period, status="closed"))
        db.commit()
        assert gl_service.period_closed(db, period) is True
        with pytest.raises(HTTPException) as exc:
            period_service.ensure_open(db, period)
        assert exc.value.status_code == 400
    finally:
        db.close()


def test_finance_consistency_detects_voucher_imbalance_and_missing_cost(api):
    from app.models import OutboundItem, OutboundOrder, Voucher
    from app.services import consistency

    db = api.session()
    bypass_fk = db.get_bind().dialect.name == "postgresql"
    try:
        if bypass_fk:
            # 构造历史孤儿出库单用于验证一致性检测（PostgreSQL 外键约束默认拒绝写入）
            db.execute(text("SET session_replication_role = replica"))
        db.add(
            Voucher(
                voucher_no="记-GOV-0001",
                period=datetime.now().strftime("%Y-%m"),
                summary="不平衡测试凭证",
                total_debit=100.0,
                total_credit=90.0,
                status="posted",
                source_type="manual",
                created_by="admin",
            )
        )
        out = OutboundOrder(
            outbound_no="OB-GOV-8-001",
            sales_order_id=1,
            customer_id=api.customer_id,
            warehouse_id=api.warehouse_id,
            status="shipped",
            shipped_at=datetime.now(),
            total_quantity=1,
            total_amount=100.0,
            created_by="admin",
        )
        db.add(out)
        db.flush()
        db.add(
            OutboundItem(
                outbound_id=out.id,
                product_id=api.product_id,
                quantity=1,
                unit_price=100.0,
                amount=100.0,
                unit_cost=0.0,
                cost_amount=0.0,
            )
        )
        db.commit()
        result = consistency.check_finance(db)
        types = {item["issue_type"] for item in result["issues"]}
        assert "voucher_imbalance" in types
        assert "outbound_cost_missing" in types
        imbalance = next(i for i in result["issues"] if i["issue_type"] == "voucher_imbalance")
        assert imbalance["risk_amount"] == 10.0
        assert imbalance["doc_no"] == "记-GOV-0001"
    except Exception:
        db.rollback()
        raise
    finally:
        if bypass_fk:
            db.execute(text("SET session_replication_role = origin"))
            db.commit()
        db.close()


# ================= 库存口径不变量 =================
def test_inventory_available_excludes_reserved_frozen_and_pending_in(api):
    db = api.session()
    try:
        product = db.get(Product, api.product_id)
        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == product.id))
        balance.frozen_qty = 1
        db.add(
            StockReservation(
                product_id=product.id,
                order_type="sales",
                order_id=9001,
                order_no="SO-RES-1",
                quantity=2,
                status="active",
                created_by="sales",
            )
        )
        db.add(
            PurchaseOrder(
                order_no="PO-GOV-8-001",
                supplier_id=api.supplier_id,
                status="ordered",
                total_amount=0,
                created_by="admin",
            )
        )
        db.flush()
        po = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-GOV-8-001"))
        db.add(
            PurchaseOrderItem(
                order_id=po.id, product_id=api.material_id, quantity=10, unit_price=1, amount=10
            )
        )
        db.commit()

        snapshot = inventory_center.product_snapshot(db, product.id)
        summary = snapshot["summary"]
        assert summary["actual_qty"] == 5
        assert summary["reserved_qty"] == 2
        assert summary["frozen_qty"] == 1
        assert summary["available_qty"] == 2

        material = inventory_center.product_snapshot(db, api.material_id)
        assert material["summary"]["pending_in_qty"] == 10
        # 采购在途/待入库不得计入当前可用库存
        assert material["summary"]["available_qty"] == 0

        # 冻结库存不得被普通出库绕过：实物 5、冻结 1，可动用仅 4
        with pytest.raises(HTTPException):
            from app.services.stock import deduct_stock

            deduct_stock(db, product, 5, reason="测试冻结拦截")
    finally:
        db.close()


# ================= 灾备：校验、防穿越、回滚、维护状态 =================
class _EngineStub:
    def __init__(self):
        self.disposed = 0

    def dispose(self):
        self.disposed += 1


@pytest.fixture()
def backup_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_file = data_dir / "erp.db"
    uploads = data_dir / "uploads"
    uploads.mkdir()
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO customers (name) VALUES ('升级前客户')")
    conn.commit()
    conn.close()
    engine = _EngineStub()
    monkeypatch.setattr(backup, "DATA_DIR", data_dir)
    monkeypatch.setattr(backup, "_db_path", lambda: db_file)
    monkeypatch.setattr(backup, "engine", engine)
    monkeypatch.setattr(backup.settings, "UPLOAD_DIR", uploads, raising=False)
    return {"db": db_file, "uploads": uploads, "engine": engine, "data_dir": data_dir}


def _customer_names(db_file):
    conn = sqlite3.connect(str(db_file))
    try:
        return [row[0] for row in conn.execute("SELECT name FROM customers ORDER BY id")]
    finally:
        conn.close()


def test_backup_manifest_sha256_and_verify(backup_env):
    (backup_env["uploads"] / "photo.txt").write_text("原始附件", encoding="utf-8")
    info = backup.create_backup()
    assert info["format_version"] == 2
    assert len(info["sha256"]) == 64
    assert info["file_count"] == 1
    assert backup.list_backups()[0]["has_manifest"] is True

    verified = backup.verify_backup(info["name"])
    assert verified["verified"] is True
    assert verified["has_manifest"] is True
    assert verified["archive_sha256"] == info["sha256"]
    assert verified["db_sha256"] == info["db_sha256"]

    # 篡改备份内的数据库（保留原 manifest）必须被 SHA-256 校验拒绝
    with zipfile.ZipFile(backup.backup_dir() / info["name"]) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    tampered = backup_env["data_dir"] / "tampered.db"
    shutil.copy2(backup_env["db"], tampered)
    conn = sqlite3.connect(str(tampered))
    conn.execute("INSERT INTO customers (name) VALUES ('被篡改客户')")
    conn.commit()
    conn.close()
    with zipfile.ZipFile(backup.backup_dir() / "tampered.zip", "w") as zf:
        for name, data in members.items():
            zf.writestr(name, tampered.read_bytes() if name == "erp.db" else data)
    with pytest.raises(ValueError, match="SHA-256"):
        backup.verify_backup("tampered.zip")


def test_restore_rejects_zip_slip_without_writing_outside(backup_env, tmp_path):
    info = backup.create_backup()
    with zipfile.ZipFile(backup.backup_dir() / info["name"]) as zf:
        db_bytes = zf.read("erp.db")
    evil_zip = backup.backup_dir() / "slip.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../evil.txt", "should-not-exist")
        zf.writestr("erp.db", db_bytes)
    with pytest.raises(ValueError, match="路径穿越"):
        backup.verify_backup("slip.zip")
    with pytest.raises(ValueError, match="路径穿越"):
        backup.restore_backup("slip.zip")
    assert not (backup_env["data_dir"] / "evil.txt").exists()
    assert not (tmp_path / "evil.txt").exists()


def test_restore_failure_rolls_back_database_and_uploads(backup_env, monkeypatch):
    (backup_env["uploads"] / "photo.txt").write_text("备份时附件", encoding="utf-8")
    info = backup.create_backup()

    # 备份后继续产生业务数据
    conn = sqlite3.connect(str(backup_env["db"]))
    conn.execute("INSERT INTO customers (name) VALUES ('备份后新增客户')")
    conn.commit()
    conn.close()
    (backup_env["uploads"] / "photo.txt").write_text("恢复前附件", encoding="utf-8")
    (backup_env["uploads"] / "extra.txt").write_text("恢复前新增附件", encoding="utf-8")

    original_install = backup._install_uploads
    calls = {"n": 0}

    def flaky_install(source, target):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("模拟附件替换失败")
        return original_install(source, target)

    monkeypatch.setattr(backup, "_install_uploads", flaky_install)
    with pytest.raises(ValueError, match="已自动回滚"):
        backup.restore_backup(info["name"])

    # 数据库和附件都回到恢复前状态，不能出现 DB 已恢复但附件未恢复
    assert _customer_names(backup_env["db"]) == ["升级前客户", "备份后新增客户"]
    assert (backup_env["uploads"] / "photo.txt").read_text(encoding="utf-8") == "恢复前附件"
    assert (backup_env["uploads"] / "extra.txt").exists()
    assert backup.is_maintenance() is False
    # 恢复前已自动生成安全快照
    names = [row["name"] for row in backup.list_backups()]
    assert info["name"] in names
    assert len(names) >= 2


def test_restore_maintenance_mode_blocks_business_writes(api):
    backup._set_maintenance(True, "测试恢复中")
    try:
        blocked = api.client.post("/api/products", json={"sku": "X", "name": "X"})
        assert blocked.status_code == 503
        assert "恢复" in blocked.json()["detail"]
        health = api.client.get("/api/health")
        assert health.status_code != 503
    finally:
        backup._set_maintenance(False)


def test_backup_mirror_sha256_and_retention(backup_env, tmp_path, monkeypatch):
    mirror = tmp_path / "mirror"
    monkeypatch.setattr(backup.settings, "BACKUP_MIRROR_DIR", str(mirror), raising=False)
    monkeypatch.setattr(backup.settings, "BACKUP_RETENTION_COUNT", 2, raising=False)
    infos = [backup.create_backup() for _ in range(3)]
    assert all(info["mirrored"] for info in infos)
    primary = [p.name for p in backup.backup_dir().glob("*.zip")]
    mirrored = [p.name for p in mirror.glob("*.zip")]
    # 主目录与镜像目录都只保留最近 2 份，最旧一份同步清理
    assert len(primary) == 2 and len(mirrored) == 2
    assert infos[0]["name"] not in primary
    assert infos[0]["name"] not in mirrored
    latest = infos[-1]
    sidecar = (mirror / f"{latest['name']}.sha256").read_text(encoding="utf-8")
    assert latest["sha256"] in sidecar
    status = backup.backup_status()
    assert status["mirror_dir"] == str(mirror)
    assert status["last_error"] == ""
    assert status["last_backup_name"] == latest["name"]


# ================= Webhook：幂等唯一键、原子领取、签名防重放 =================
class _FakeResponse:
    status_code = 200
    text = "ok"


def test_webhook_dedupe_unique_and_replay_protected_signature(api, monkeypatch):
    calls = []

    def fake_post(url, content=None, headers=None, timeout=None):
        calls.append({"url": url, "headers": headers or {}, "content": content})
        return _FakeResponse()

    monkeypatch.setattr(webhooks.httpx, "post", fake_post)
    db = api.session()
    try:
        endpoint = webhooks.create_endpoint(
            db, "订单回调", "https://example.test/hook", ["sales_order.created"], "s3cret", "admin"
        )
        first = webhooks.emit(db, "sales_order.created", {"id": 1}, dedupe_key="sales_order:1:created")
        second = webhooks.emit(db, "sales_order.created", {"id": 1}, dedupe_key="sales_order:1:created")
        assert first["queued"] == 1
        assert second["queued"] == 0
        rows = db.scalars(
            select(WebhookDelivery).where(WebhookDelivery.endpoint_id == endpoint.id)
        ).all()
        assert len(rows) == 1
        assert rows[0].status == "success"
        assert len(calls) == 1
        headers = calls[0]["headers"]
        assert headers["X-ERP-Signature"] == webhooks.signature("s3cret", calls[0]["content"])
        ts = headers["X-ERP-Timestamp"]
        assert headers["X-ERP-Signature-V2"] == webhooks.signature(
            "s3cret", calls[0]["content"], ts
        )
        assert webhooks.verify_signature(
            "s3cret", calls[0]["content"], headers["X-ERP-Signature-V2"], ts
        )
        # 超过时间窗口的重放必须失败
        assert not webhooks.verify_signature(
            "s3cret", calls[0]["content"], headers["X-ERP-Signature-V2"], ts, now=time.time() + 3600
        )
        assert not webhooks.verify_signature(
            "wrong", calls[0]["content"], headers["X-ERP-Signature-V2"], ts
        )
    finally:
        db.close()


def test_open_api_rate_limit_shared_across_db_sessions(api):
    from app.models import ApiClient, ApiRateLimitCounter
    from app.services import open_api

    db = api.session()
    try:
        client, _raw = open_api.create_client(db, "共享限流客户端", ["stock:read"], 2, "admin")
        db.commit()
        client_id = client.id
    finally:
        db.close()

    # 模拟两个进程/实例：每次清空进程内桶，仅共享数据库计数
    for _ in range(2):
        open_api._rate_buckets.clear()
        session = api.session()
        try:
            row = session.get(ApiClient, client_id)
            open_api._check_rate_limit(session, row)
        finally:
            session.close()

    open_api._rate_buckets.clear()
    session = api.session()
    try:
        row = session.get(ApiClient, client_id)
        with pytest.raises(HTTPException) as exc:
            open_api._check_rate_limit(session, row)
        assert exc.value.status_code == 429
    finally:
        session.close()

    db = api.session()
    try:
        counter = db.scalar(select(ApiRateLimitCounter))
        assert counter is not None
        assert counter.count == 3
    finally:
        db.close()


def test_webhook_delivery_claim_prevents_duplicate_send(api, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    calls = []

    def slow_post(url, content=None, headers=None, timeout=None):
        calls.append(headers.get("X-ERP-Delivery"))
        started.set()
        release.wait(timeout=5)
        return _FakeResponse()

    monkeypatch.setattr(webhooks.httpx, "post", slow_post)
    db = api.session()
    try:
        endpoint = webhooks.create_endpoint(
            db, "并发回调", "https://example.test/hook", ["sales_order.created"], "s3cret", "admin"
        )
        webhooks.emit(
            db, "sales_order.created", {"id": 2}, dedupe_key="sales_order:2:created", deliver_now=False
        )
        delivery_id = db.scalar(
            select(WebhookDelivery.id).where(WebhookDelivery.endpoint_id == endpoint.id)
        )
    finally:
        db.close()

    worker_result = {}

    def worker():
        session = api.session()
        try:
            worker_result["result"] = webhooks.deliver_pending(session, limit=10)
        finally:
            session.close()

    thread = threading.Thread(target=worker)
    thread.start()
    assert started.wait(timeout=5), "第一个 worker 未开始投递"
    # 第一个 worker 正在发送时，第二个 worker 不应重复领取同一投递
    second_session = api.session()
    try:
        second = webhooks.deliver_pending(second_session, limit=10)
        assert second["checked"] == 0
    finally:
        second_session.close()
    release.set()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert len(calls) == 1
    assert worker_result["result"]["success"] == 1

    db = api.session()
    try:
        delivery = db.get(WebhookDelivery, delivery_id)
        assert delivery.status == "success"
        assert delivery.attempts == 1
    finally:
        db.close()
