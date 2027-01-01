"""PostgreSQL 并发事务专项测试（仅 TEST_DATABASE_URL 指向 PostgreSQL 时运行）。

覆盖：
- 并发生成单号不撞唯一约束（销售订单、手工凭证）；
- 同一库存并发出库不超卖、不重复扣减；
- 同一订单并发重复审批只生效一次；
- 死锁/序列化失败有限重试辅助逻辑。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.db_tx import is_retryable_tx_error, run_with_tx_retry
from app.models import OutboundOrder, Product, StockBalance, StockLog, User, Voucher
from app.security import create_access_token
from tests.conftest import TEST_ON_POSTGRES

pytestmark = pytest.mark.skipif(not TEST_ON_POSTGRES, reason="仅在 PostgreSQL 测试库运行")


def _parallel(client, method: str, paths: list[str], payloads: list[dict]) -> list[tuple[int, str]]:
    barrier = Barrier(len(paths))

    def call(item):
        index, path = item
        barrier.wait(timeout=15)
        try:
            response = client.request(method, path, json=payloads[index])
            return response.status_code, response.text[:240]
        except Exception as exc:  # noqa: BLE001
            return 599, f"{type(exc).__name__}: {exc}"[:240]

    with ThreadPoolExecutor(max_workers=len(paths)) as pool:
        return list(pool.map(call, enumerate(paths)))


def _set_stock(api, product_id: int, quantity: int) -> None:
    session = api.session()
    try:
        balance = session.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == product_id)
            .where(StockBalance.warehouse_id == api.warehouse_id)
            .where(StockBalance.location_id == api.location_id)
            .where(StockBalance.batch_no == "")
        )
        if balance is None:
            balance = StockBalance(
                product_id=product_id, warehouse_id=api.warehouse_id,
                location_id=api.location_id, batch_no="", quantity=quantity,
            )
            session.add(balance)
        else:
            balance.quantity = quantity
            balance.frozen_qty = 0
        product = session.get(Product, product_id)
        product.stock_qty = quantity
        session.commit()
    finally:
        session.close()


def test_concurrent_sales_order_numbers_unique(api):
    payloads = [
        {"customer_id": api.customer_id, "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 10.0}],
         "remark": f"pg-concurrent-sales-{i}"}
        for i in range(8)
    ]
    results = _parallel(api.client, "POST", ["/api/sales-orders"] * 8, payloads)
    assert [status for status, _ in results] == [200] * 8, results
    order_nos = [api.client.get("/api/sales-orders", params={"page_size": 50}).json()]
    session = api.session()
    try:
        from app.models import SalesOrder

        numbers = session.scalars(select(SalesOrder.order_no)).all()
        assert len(numbers) == 8
        assert len(set(numbers)) == 8
    finally:
        session.close()
    assert order_nos


def test_concurrent_manual_vouchers_unique_and_balanced(api):
    session = api.session()
    try:
        from app.services import gl

        gl.seed_accounts(session)
    finally:
        session.close()
    payloads = [
        {
            "voucher_date": "2026-12-15T00:00:00",
            "summary": f"PG 并发过账 {i}",
            "lines": [
                {"account_code": "1001", "summary": "借：库存现金", "debit": 100.0 + i, "credit": 0.0},
                {"account_code": "5001", "summary": "贷：主营业务收入", "debit": 0.0, "credit": 100.0 + i},
            ],
        }
        for i in range(8)
    ]
    results = _parallel(api.client, "POST", ["/api/ledger/vouchers"] * 8, payloads)
    assert [status for status, _ in results] == [200] * 8, results
    session = api.session()
    try:
        vouchers = session.scalars(select(Voucher)).all()
        assert len(vouchers) == 8
        assert len({v.voucher_no for v in vouchers}) == 8
        for voucher in vouchers:
            assert abs(voucher.total_debit - voucher.total_credit) < 0.005
    finally:
        session.close()


def test_concurrent_outbound_ship_no_oversell(api):
    # 先把库存设为 8 以便 8 张订单确认占用成功，建好出库单后压到 5 制造并发争抢
    _set_stock(api, api.product_id, 8)
    outbound_ids: list[int] = []
    for i in range(8):
        created = api.client.post(
            "/api/sales-orders",
            json={
                "customer_id": api.customer_id,
                "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 10.0}],
                "remark": f"pg-oversell-{i}",
            },
        )
        assert created.status_code == 200, created.text
        order = created.json()
        confirmed = api.client.post(f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"})
        assert confirmed.status_code == 200, confirmed.text
        outbound = api.client.post(
            "/api/outbounds",
            json={"sales_order_id": order["id"], "items": [{"order_item_id": order["items"][0]["id"], "quantity": 1}]},
        )
        assert outbound.status_code == 200, outbound.text
        outbound_ids.append(outbound.json()["id"])
    _set_stock(api, api.product_id, 5)

    results = _parallel(
        api.client, "POST", [f"/api/outbounds/{oid}/status" for oid in outbound_ids],
        [{"action": "ship"}] * len(outbound_ids),
    )
    statuses = [status for status, _ in results]
    assert statuses.count(200) == 5, results
    assert all(status in (200, 400, 409) for status in statuses), results
    assert not any(status >= 500 for status in statuses), results

    session = api.session()
    try:
        balance = session.scalar(
            select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(StockBalance.product_id == api.product_id)
        )
        product = session.get(Product, api.product_id)
        log_total = session.scalar(
            select(func.coalesce(func.sum(StockLog.change_qty), 0)).where(StockLog.product_id == api.product_id)
        )
        shipped = session.scalar(
            select(func.count(OutboundOrder.id)).where(OutboundOrder.status.in_(("shipped", "signed")))
        )
        assert int(balance) == 0
        assert int(product.stock_qty) == 0
        assert int(log_total) == -5
        assert int(shipped) == 5
        negative = session.scalar(select(func.count(StockBalance.id)).where(StockBalance.quantity < 0))
        assert int(negative) == 0
    finally:
        session.close()


def test_concurrent_duplicate_approval_only_once(api):
    session = api.session()
    try:
        approver = User(
            username="approver_pg", hashed_password="x", full_name="审批人", role="admin", is_active=True
        )
        session.add(approver)
        session.commit()
        approver_token = create_access_token(approver.id, approver.username)
    finally:
        session.close()
    created = api.client.post(
        "/api/sales-orders",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 10.0}],
            "remark": "pg-dup-approve",
        },
    )
    assert created.status_code == 200, created.text
    order_id = created.json()["id"]
    submitted = api.client.post(f"/api/sales-orders/{order_id}/status", json={"action": "submit"})
    assert submitted.status_code == 200, submitted.text

    headers = {"Authorization": f"Bearer {approver_token}"}
    barrier = Barrier(5)

    def approve(_index):
        barrier.wait(timeout=15)
        try:
            response = api.client.post(
                f"/api/sales-orders/{order_id}/status", json={"action": "approve"}, headers=headers
            )
            return response.status_code, response.text[:240]
        except Exception as exc:  # noqa: BLE001
            return 599, str(exc)[:240]

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(approve, range(5)))
    statuses = [status for status, _ in results]
    assert statuses.count(200) == 1, results
    assert not any(status >= 500 for status in statuses), results
    detail = api.client.get(f"/api/sales-orders/{order_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "confirmed"


class _FakePgError(Exception):
    def __init__(self, pgcode: str):
        super().__init__(f"pg error {pgcode}")
        self.pgcode = pgcode


def test_retry_helper_retries_deadlock_and_serialization_only():
    assert is_retryable_tx_error(OperationalError("stmt", {}, _FakePgError("40P01")))
    assert is_retryable_tx_error(OperationalError("stmt", {}, _FakePgError("40001")))
    assert not is_retryable_tx_error(OperationalError("stmt", {}, _FakePgError("23505")))
    assert not is_retryable_tx_error(ValueError("boom"))

    attempts = {"count": 0}

    def flaky():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise OperationalError("stmt", {}, _FakePgError("40P01"))
        return "ok"

    assert run_with_tx_retry(None, flaky, max_attempts=3, base_delay=0.001) == "ok"
    assert attempts["count"] == 3

    attempts["count"] = 0

    def always_deadlock():
        attempts["count"] += 1
        raise OperationalError("stmt", {}, _FakePgError("40P01"))

    with pytest.raises(OperationalError):
        run_with_tx_retry(None, always_deadlock, max_attempts=3, base_delay=0.001)
    assert attempts["count"] == 3

    def unique_violation():
        raise OperationalError("stmt", {}, _FakePgError("23505"))

    with pytest.raises(OperationalError):
        run_with_tx_retry(None, unique_violation, max_attempts=3, base_delay=0.001)
