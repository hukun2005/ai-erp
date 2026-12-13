"""企业业务流程首页：按真实单据节点汇总数量、待办与异常。

只做只读聚合，不缓存、不写入；所有数字都能点开对应列表核对来源单据。
不使用假数据：某节点没有数据时返回 0，而不是随机演示值。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    AlertLog,
    BillOfMaterials,
    InboundOrder,
    OutboundOrder,
    Product,
    ProductionOrder,
    PurchaseOrder,
    SalesOrder,
    StockBalance,
    StockReservation,
)

OPEN_SALES_STATUS = ("draft", "pending", "confirmed")
OPEN_PURCHASE_STATUS = ("draft", "pending", "ordered")
OPEN_PRODUCTION_STATUS = ("draft", "released", "in_progress")


def _count(db: Session, model, *conditions) -> int:
    stmt = select(func.count()).select_from(model)
    for condition in conditions:
        stmt = stmt.where(condition)
    return int(db.scalar(stmt) or 0)


def _node(key: str, title: str, path: str, badges: List[dict], exceptions: List[dict]) -> dict:
    return {
        "key": key,
        "title": title,
        "path": path,
        "badges": badges,
        "exceptions": exceptions,
        "pending": sum(int(badge.get("value") or 0) for badge in badges if badge.get("pending")),
        "exception_count": sum(int(row.get("value") or 0) for row in exceptions),
    }


def overview(db: Session) -> dict:
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    soon = datetime.now() + timedelta(days=30)
    stale_before = datetime.now() - timedelta(days=7)

    sales_pending = _count(db, SalesOrder, SalesOrder.status == "pending")
    sales_confirmed = _count(db, SalesOrder, SalesOrder.status == "confirmed")
    sales_today = _count(db, SalesOrder, SalesOrder.order_date >= today)

    outbound_waiting = _count(db, OutboundOrder, OutboundOrder.status == "draft")
    outbound_shipped_today = _count(
        db, OutboundOrder, OutboundOrder.shipped_at >= today
    )

    purchase_pending = _count(db, PurchaseOrder, PurchaseOrder.status == "pending")
    purchase_ordered = _count(db, PurchaseOrder, PurchaseOrder.status == "ordered")
    purchase_open = _count(db, PurchaseOrder, PurchaseOrder.status.in_(OPEN_PURCHASE_STATUS))
    purchase_stale = _count(
        db,
        PurchaseOrder,
        PurchaseOrder.status == "ordered",
        PurchaseOrder.order_date < stale_before,
    )

    inbound_draft = _count(db, InboundOrder, InboundOrder.status == "draft")
    inbound_today = _count(db, InboundOrder, InboundOrder.confirmed_at >= today)

    production_released = _count(db, ProductionOrder, ProductionOrder.status == "released")
    production_running = _count(db, ProductionOrder, ProductionOrder.status == "in_progress")
    production_late = _count(
        db,
        ProductionOrder,
        ProductionOrder.status.in_(("released", "in_progress")),
        ProductionOrder.plan_start.is_not(None),
        ProductionOrder.plan_start < today,
    )
    production_done_today = _count(db, ProductionOrder, ProductionOrder.completed_at >= today)

    low_stock = _count(
        db,
        Product,
        Product.is_active == True,  # noqa: E712
        Product.safety_stock > 0,
        Product.stock_qty <= Product.safety_stock,
        Product.stock_qty > 0,
    )
    out_of_stock = _count(
        db, Product, Product.is_active == True, Product.stock_qty <= 0  # noqa: E712
    )
    frozen_rows = _count(db, StockReservation, StockReservation.status == "active")
    expiring = _count(
        db,
        StockBalance,
        StockBalance.quantity > 0,
        StockBalance.expiry_date.is_not(None),
        StockBalance.expiry_date <= soon,
    )

    bom_active = _count(db, BillOfMaterials, BillOfMaterials.status == "active")
    finished_products = _count(
        db, Product, Product.product_type == "finished_good", Product.is_active == True  # noqa: E712
    )
    with_bom = db.scalar(
        select(func.count(func.distinct(BillOfMaterials.product_id))).where(
            BillOfMaterials.status == "active"
        )
    ) or 0
    no_bom = max(int(finished_products) - int(with_bom), 0)

    alerts_today = _count(db, AlertLog, AlertLog.triggered_at >= today)

    nodes = [
        _node(
            "sales",
            "销售订单",
            "/sales-orders",
            [
                {"label": "待审批", "value": sales_pending, "level": "warning", "pending": True},
                {"label": "待出库", "value": sales_confirmed, "level": "primary", "pending": True},
                {"label": "今日新增", "value": sales_today, "level": "info"},
            ],
            [],
        ),
        _node(
            "outbound",
            "出库发货",
            "/outbounds",
            [
                {"label": "待发货", "value": outbound_waiting, "level": "warning", "pending": True},
                {"label": "今日已发", "value": outbound_shipped_today, "level": "success"},
            ],
            [],
        ),
        _node(
            "purchase",
            "采购订单",
            "/purchase-orders",
            [
                {"label": "待审批", "value": purchase_pending, "level": "warning", "pending": True},
                {"label": "已下单待入", "value": purchase_ordered, "level": "primary"},
                {"label": "进行中", "value": purchase_open, "level": "info"},
            ],
            [
                {
                    "label": "超 7 天未到货",
                    "value": purchase_stale,
                    "level": "danger",
                    "path": "/purchase-orders?status=ordered",
                }
            ],
        ),
        _node(
            "inbound",
            "采购入库",
            "/inbounds",
            [
                {"label": "待入库", "value": inbound_draft, "level": "warning", "pending": True},
                {"label": "今日入库", "value": inbound_today, "level": "success"},
            ],
            [],
        ),
        _node(
            "production",
            "生产执行",
            "/production",
            [
                {"label": "待开工", "value": production_released, "level": "warning", "pending": True},
                {"label": "生产中", "value": production_running, "level": "primary", "pending": True},
                {"label": "今日完工", "value": production_done_today, "level": "success"},
            ],
            [
                {
                    "label": "计划开工已过",
                    "value": production_late,
                    "level": "danger",
                    "path": "/production",
                }
            ],
        ),
        _node(
            "inventory",
            "库存",
            "/inventory",
            [
                {"label": "低于安全库存", "value": low_stock, "level": "warning", "pending": True},
                {"label": "缺货", "value": out_of_stock, "level": "danger", "pending": True},
                {"label": "预留占用", "value": frozen_rows, "level": "info"},
            ],
            [
                {
                    "label": "30 天内到期批次",
                    "value": expiring,
                    "level": "warning",
                    "path": "/inventory",
                }
            ],
        ),
        _node(
            "bom",
            "BOM",
            "/boms",
            [
                {"label": "生效 BOM", "value": bom_active, "level": "success"},
                {"label": "成品数", "value": finished_products, "level": "info"},
            ],
            [
                {
                    "label": "成品无生效 BOM",
                    "value": no_bom,
                    "level": "warning",
                    "path": "/boms",
                }
            ],
        ),
        _node(
            "ai",
            "AI 预警",
            "/inbox",
            [{"label": "今日预警", "value": alerts_today, "level": "info"}],
            [
                {
                    "label": "低库存/缺货商品",
                    "value": low_stock + out_of_stock,
                    "level": "warning",
                    "path": "/alert-logs",
                }
            ],
        ),
    ]
    return {
        "generated_at": datetime.now(),
        "nodes": nodes,
        "summary": {
            "pending_total": sum(node["pending"] for node in nodes),
            "exception_total": sum(node["exception_count"] for node in nodes),
        },
    }
