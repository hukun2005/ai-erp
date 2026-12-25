"""企业交付审计 6.0：库存写路径的真实并发与重复提交回归。

这些用例通过真实 FastAPI 路由和各自独立的 SQLAlchemy Session 并发访问临时
SQLite 数据库，不依赖前端禁用按钮，也不接触业务数据库。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import func, select

from app.models import (
    InboundOrder,
    OutboundOrder,
    Product,
    SalesOrder,
    StockBalance,
    StockLog,
    StockReservation,
)


def _parallel_post(client, paths: list[str], payload: dict) -> list[tuple[int, str]]:
    """让请求在同一屏障后并发发出，捕获传输层异常以便断言不出现 5xx。"""
    barrier = Barrier(len(paths))

    def post(path: str):
        barrier.wait(timeout=10)
        try:
            response = client.post(path, json=payload)
            return response.status_code, response.text[:240]
        except Exception as exc:  # 测试必须把并发锁失败显式记为失败而不是中断收集
            return 599, f"{type(exc).__name__}: {exc}"[:240]

    with ThreadPoolExecutor(max_workers=len(paths)) as pool:
        return list(pool.map(post, paths))


def _set_stock(api, product_id: int, quantity: int) -> None:
    """只设置隔离临时库中的测试库存，并保持余额与商品汇总一致。"""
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
                product_id=product_id,
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                batch_no="",
                quantity=quantity,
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


def _create_inbound(api, quantity: int) -> dict:
    response = api.client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "location_id": api.location_id,
            "items": [
                {
                    "product_id": api.material_id,
                    "quantity": quantity,
                    "unit_price": 10.0,
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_sales_order(api, customer_id: int, quantity: int) -> dict:
    response = api.client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [
                {"product_id": api.product_id, "quantity": quantity, "unit_price": 10.0}
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _customer(api, name: str) -> int:
    response = api.client.post(
        "/api/customers", json={"name": name, "level": "B", "credit_limit": 0}
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _inventory(api, product_id: int) -> tuple[int, int, int]:
    session = api.session()
    try:
        quantity = session.scalar(
            select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
                StockBalance.product_id == product_id
            )
        )
        product = session.get(Product, product_id)
        reserved = session.scalar(
            select(func.coalesce(func.sum(StockReservation.quantity), 0))
            .where(StockReservation.product_id == product_id)
            .where(StockReservation.status == "active")
        )
        return int(quantity or 0), int(product.stock_qty or 0), int(reserved or 0)
    finally:
        session.close()


def test_concurrent_inbound_confirm_of_same_document_posts_once(api):
    _set_stock(api, api.material_id, 0)
    inbound = _create_inbound(api, 20)

    results = _parallel_post(
        api.client, [f"/api/inbounds/{inbound['id']}/status"] * 2, {"action": "confirm"}
    )

    assert sum(200 <= status < 300 for status, _ in results) == 1, results
    assert all(status < 500 for status, _ in results), results
    assert _inventory(api, api.material_id)[:2] == (20, 20)
    session = api.session()
    try:
        logs = session.scalars(
            select(StockLog)
            .where(StockLog.biz_type == "入库单")
            .where(StockLog.ref_no == inbound["inbound_no"])
        ).all()
        assert len(logs) == 1
        assert session.get(InboundOrder, inbound["id"]).status == "confirmed"
    finally:
        session.close()


def test_concurrent_distinct_inbounds_both_increment_without_lost_update(api):
    """两个独立入库单并发提交：100 + 50 + 50 必须最终为 200，流水首尾连续。"""
    _set_stock(api, api.material_id, 100)
    first = _create_inbound(api, 50)
    second = _create_inbound(api, 50)
    paths = [
        f"/api/inbounds/{first['id']}/status",
        f"/api/inbounds/{second['id']}/status",
    ]
    results = _parallel_post(api.client, paths, {"action": "confirm"})

    assert all(200 <= status < 300 for status, _ in results), results
    assert _inventory(api, api.material_id)[:2] == (200, 200)
    session = api.session()
    try:
        logs = session.scalars(
            select(StockLog)
            .where(StockLog.biz_type == "入库单")
            .where(StockLog.ref_no.in_((first["inbound_no"], second["inbound_no"])))
            .order_by(StockLog.id)
        ).all()
        assert len(logs) == 2
        assert [row.change_qty for row in logs] == [50, 50]
        assert [row.stock_before for row in logs] == [100, 150]
        assert [row.stock_after for row in logs] == [150, 200]
    finally:
        session.close()


def test_concurrent_ship_of_same_outbound_deducts_once(api):
    _set_stock(api, api.product_id, 100)
    customer_id = _customer(api, "并发出库客户")
    order = _create_sales_order(api, customer_id, 10)
    confirmed = api.client.post(
        f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    item_id = confirmed.json()["items"][0]["id"]
    created = api.client.post(
        "/api/outbounds",
        json={
            "sales_order_id": order["id"],
            "warehouse_id": api.warehouse_id,
            "items": [{"order_item_id": item_id, "quantity": 10}],
        },
    )
    assert created.status_code == 200, created.text
    outbound = created.json()

    results = _parallel_post(
        api.client,
        [f"/api/outbounds/{outbound['id']}/status"] * 2,
        {"action": "ship"},
    )

    assert sum(200 <= status < 300 for status, _ in results) == 1, results
    assert all(status < 500 for status, _ in results), results
    assert _inventory(api, api.product_id)[:2] == (90, 90)
    session = api.session()
    try:
        logs = session.scalars(
            select(StockLog)
            .where(StockLog.biz_type == "销售出库")
            .where(StockLog.ref_no == outbound["outbound_no"])
        ).all()
        assert len(logs) == 1
        assert session.get(OutboundOrder, outbound["id"]).status == "shipped"
    finally:
        session.close()


def test_concurrent_cancel_of_shipped_outbound_restocks_once(api):
    _set_stock(api, api.product_id, 100)
    customer_id = _customer(api, "并发撤出库客户")
    order = _create_sales_order(api, customer_id, 10)
    confirmed = api.client.post(
        f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    item_id = confirmed.json()["items"][0]["id"]
    created = api.client.post(
        "/api/outbounds",
        json={
            "sales_order_id": order["id"],
            "warehouse_id": api.warehouse_id,
            "items": [{"order_item_id": item_id, "quantity": 10}],
        },
    )
    assert created.status_code == 200, created.text
    outbound = created.json()
    shipped = api.client.post(
        f"/api/outbounds/{outbound['id']}/status", json={"action": "ship"}
    )
    assert shipped.status_code == 200, shipped.text

    results = _parallel_post(
        api.client,
        [f"/api/outbounds/{outbound['id']}/status"] * 2,
        {"action": "cancel"},
    )

    assert sum(200 <= status < 300 for status, _ in results) == 1, results
    assert all(status < 500 for status, _ in results), results
    assert _inventory(api, api.product_id)[:2] == (100, 100)
    session = api.session()
    try:
        logs = session.scalars(
            select(StockLog)
            .where(StockLog.biz_type == "销售出库取消回库")
            .where(StockLog.ref_no == outbound["outbound_no"])
        ).all()
        assert len(logs) == 1
        assert session.get(OutboundOrder, outbound["id"]).status == "cancelled"
    finally:
        session.close()


def test_concurrent_order_confirmation_does_not_over_reserve(api):
    _set_stock(api, api.product_id, 100)
    customer_id = _customer(api, "并发预留客户")
    first = _create_sales_order(api, customer_id, 70)
    second = _create_sales_order(api, customer_id, 70)

    results = _parallel_post(
        api.client,
        [
            f"/api/sales-orders/{first['id']}/status",
            f"/api/sales-orders/{second['id']}/status",
        ],
        {"action": "confirm"},
    )

    assert sum(200 <= status < 300 for status, _ in results) == 1, results
    assert all(status < 500 for status, _ in results), results
    quantity, stock, reserved = _inventory(api, api.product_id)
    assert (quantity, stock, reserved) == (100, 100, 70)
    session = api.session()
    try:
        statuses = sorted(
            session.get(SalesOrder, order_id).status for order_id in (first["id"], second["id"])
        )
        assert statuses == ["confirmed", "draft"]
    finally:
        session.close()


def test_concurrent_return_confirmation_restocks_once(api):
    _set_stock(api, api.product_id, 100)
    customer_id = _customer(api, "并发退货客户")
    order = _create_sales_order(api, customer_id, 10)
    confirmed = api.client.post(
        f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    item_id = confirmed.json()["items"][0]["id"]
    outbound = api.client.post(
        "/api/outbounds",
        json={
            "sales_order_id": order["id"],
            "warehouse_id": api.warehouse_id,
            "items": [{"order_item_id": item_id, "quantity": 10}],
        },
    )
    assert outbound.status_code == 200, outbound.text
    shipped = api.client.post(
        f"/api/outbounds/{outbound.json()['id']}/status", json={"action": "ship"}
    )
    assert shipped.status_code == 200, shipped.text
    created = api.client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "warehouse_id": api.warehouse_id,
            "location_id": api.location_id,
            "items": [{"product_id": api.product_id, "quantity": 8, "unit_price": 10.0}],
        },
    )
    assert created.status_code == 200, created.text
    sales_return = created.json()

    results = _parallel_post(
        api.client,
        [f"/api/returns/sales/{sales_return['id']}/status"] * 2,
        {"action": "confirm"},
    )

    assert sum(200 <= status < 300 for status, _ in results) == 1, results
    assert all(status < 500 for status, _ in results), results
    assert _inventory(api, api.product_id)[:2] == (98, 98)
    session = api.session()
    try:
        logs = session.scalars(
            select(StockLog)
            .where(StockLog.biz_type == "销售退货入库")
            .where(StockLog.ref_no == sales_return["return_no"])
        ).all()
        assert len(logs) == 1
    finally:
        session.close()


def test_order_reservation_excludes_frozen_stock(api):
    _set_stock(api, api.product_id, 100)
    session = api.session()
    try:
        balance = session.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.product_id)
            .where(StockBalance.batch_no == "")
        )
        balance.frozen_qty = 30
        session.commit()
    finally:
        session.close()
    customer_id = _customer(api, "冻结库存校验客户")

    too_large = _create_sales_order(api, customer_id, 80)
    denied = api.client.post(
        f"/api/sales-orders/{too_large['id']}/status", json={"action": "confirm"}
    )
    assert denied.status_code == 400, denied.text
    assert "可用库存不足" in denied.text

    within_available = _create_sales_order(api, customer_id, 70)
    accepted = api.client.post(
        f"/api/sales-orders/{within_available['id']}/status", json={"action": "confirm"}
    )
    assert accepted.status_code == 200, accepted.text
    assert _inventory(api, api.product_id) == (100, 100, 70)
