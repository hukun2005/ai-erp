"""财务模块：营收成本、毛利与应收分析。"""
from __future__ import annotations
from typing import Optional

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import (
    Customer,
    OutboundItem,
    OutboundOrder,
    Product,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
    SalesReturnItem,
)
from ..services import analytics
from ..services import payables as ap_service
from ..services import receivables as ar_service

router = APIRouter(prefix="/api/finance", tags=["财务"], dependencies=[Depends(require_perm("finance:view"))])

# 实际销售成本只认已出库/已签收出库单行上结转的 cost_amount（出库时按移动加权/FIFO 落盘），
# 不再使用商品当前 cost_price 重算历史毛利。
ACTUAL_OUTBOUND_STATUSES = ("shipped", "signed")


def _outbound_date():
    return func.coalesce(
        OutboundOrder.ship_date, OutboundOrder.shipped_at, OutboundOrder.created_at
    )


def _return_date():
    return func.coalesce(SalesReturn.confirmed_at, SalesReturn.created_at)


def _period_filter(stmt, date_expr, start: str, end: Optional[str]):
    stmt = stmt.where(func.date(date_expr) >= start)
    if end:
        stmt = stmt.where(func.date(date_expr) <= end)
    return stmt


def _actual_outbound_cost(db: Session, start: str, end: Optional[str] = None) -> float:
    stmt = _period_filter(
        select(func.coalesce(func.sum(OutboundItem.cost_amount), 0))
        .join(OutboundOrder, OutboundOrder.id == OutboundItem.outbound_id)
        .where(OutboundOrder.status.in_(ACTUAL_OUTBOUND_STATUSES)),
        _outbound_date(),
        start,
        end,
    )
    return round(float(db.scalar(stmt) or 0), 2)


def _sales_return_amount(db: Session, start: str, end: Optional[str] = None) -> float:
    stmt = _period_filter(
        select(func.coalesce(func.sum(SalesReturn.total_amount), 0)).where(
            SalesReturn.status == "confirmed"
        ),
        _return_date(),
        start,
        end,
    )
    return round(float(db.scalar(stmt) or 0), 2)


def _sales_return_cost(db: Session, start: str, end: Optional[str] = None) -> float:
    stmt = _period_filter(
        select(func.coalesce(func.sum(SalesReturnItem.cost_amount), 0))
        .join(SalesReturn, SalesReturn.id == SalesReturnItem.return_id)
        .where(SalesReturn.status == "confirmed"),
        _return_date(),
        start,
        end,
    )
    return round(float(db.scalar(stmt) or 0), 2)


def _actual_cost_of_period(db: Session, start: str, end: Optional[str] = None) -> float:
    """实际销售成本 = 期间实际出库结转成本 − 期间已确认销售退货成本回冲。"""
    return round(
        _actual_outbound_cost(db, start, end) - _sales_return_cost(db, start, end), 2
    )


def _estimated_cost_of_orders(db: Session, start: str, end: Optional[str] = None) -> float:
    """预计销售成本：期间有效订单数量 × 当前移动均价（无均价时退回参考成本），仅作参考。"""
    unit_cost = func.coalesce(func.nullif(Product.avg_cost, 0), Product.cost_price, 0)
    stmt = (
        select(func.coalesce(func.sum(SalesOrderItem.quantity * unit_cost), 0))
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .join(Product, Product.id == SalesOrderItem.product_id)
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
    )
    stmt = _period_filter(stmt, SalesOrder.order_date, start, end)
    return round(float(db.scalar(stmt) or 0), 2)


@router.get("/overview", summary="财务概览")
def overview(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    start = (datetime.now() - timedelta(days=days - 1)).date().isoformat()
    revenue = db.scalar(
        select(func.coalesce(func.sum(SalesOrder.total_amount), 0))
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
        .where(func.date(SalesOrder.order_date) >= start)
    ) or 0
    revenue = round(float(revenue), 2)
    sales_returns = _sales_return_amount(db, start)
    net_revenue = round(revenue - sales_returns, 2)
    # 实际成本来自出库单结转（历史不可变）；预计成本按当前均价估算，两者分开展示
    cost = _actual_cost_of_period(db, start)
    estimated_cost = _estimated_cost_of_orders(db, start)
    profit = round(revenue - cost, 2)
    estimated_profit = round(revenue - estimated_cost, 2)
    margin = round(profit / revenue * 100, 1) if revenue else 0.0

    order_count = db.scalar(
        select(func.count()).select_from(SalesOrder)
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
        .where(func.date(SalesOrder.order_date) >= start)
    ) or 0

    # 真实应收 = 已确认订单 − 已确认退货 − 已核销收款
    receivable = ar_service.receivable_total(db)
    # 真实应付 = 已入库采购 − 已确认采购退货 − 已付款
    payable = ap_service.payable_total(db)

    inventory_value = analytics.inventory_value(db)
    return {
        "period_days": days,
        "revenue": revenue,
        "sales_returns": sales_returns,
        "net_revenue": net_revenue,
        "cost": cost,
        "actual_cost": cost,
        "estimated_cost": estimated_cost,
        "gross_profit": profit,
        "actual_gross_profit": profit,
        "estimated_gross_profit": estimated_profit,
        "gross_margin": margin,
        "cost_source": "outbound_cost_amount",
        "order_count": int(order_count),
        "avg_order_value": round(revenue / order_count, 2) if order_count else 0.0,
        "receivable": round(float(receivable), 2),
        "payable": round(float(payable), 2),
        "inventory_value": inventory_value,
        "inventory_turnover_days": (
            round(inventory_value / (cost / days), 1) if cost else 0.0
        ),
    }


@router.get("/trend", summary="收入成本利润趋势")
def trend(days: int = Query(30, ge=7, le=90), db: Session = Depends(get_db)):
    start = (datetime.now() - timedelta(days=days - 1)).date()
    revenue_rows = db.execute(
        select(func.date(SalesOrder.order_date).label("day"), func.sum(SalesOrder.total_amount))
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
        .where(func.date(SalesOrder.order_date) >= start.isoformat())
        .group_by(func.date(SalesOrder.order_date))
    ).all()
    start_text = start.isoformat()
    outbound_cost_rows = db.execute(
        _period_filter(
            select(func.date(_outbound_date()).label("day"), func.sum(OutboundItem.cost_amount))
            .join(OutboundOrder, OutboundOrder.id == OutboundItem.outbound_id)
            .where(OutboundOrder.status.in_(ACTUAL_OUTBOUND_STATUSES)),
            _outbound_date(),
            start_text,
            None,
        ).group_by(func.date(_outbound_date()))
    ).all()
    return_cost_rows = db.execute(
        _period_filter(
            select(func.date(_return_date()).label("day"), func.sum(SalesReturnItem.cost_amount))
            .join(SalesReturn, SalesReturn.id == SalesReturnItem.return_id)
            .where(SalesReturn.status == "confirmed"),
            _return_date(),
            start_text,
            None,
        ).group_by(func.date(_return_date()))
    ).all()
    estimated_rows = db.execute(
        _period_filter(
            select(
                func.date(SalesOrder.order_date).label("day"),
                func.sum(
                    SalesOrderItem.quantity
                    * func.coalesce(func.nullif(Product.avg_cost, 0), Product.cost_price, 0)
                ),
            )
            .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
            .join(Product, Product.id == SalesOrderItem.product_id)
            .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS)),
            SalesOrder.order_date,
            start_text,
            None,
        ).group_by(func.date(SalesOrder.order_date))
    ).all()
    revenue_map = {str(d): float(v or 0) for d, v in revenue_rows}
    outbound_map = {str(d): float(v or 0) for d, v in outbound_cost_rows}
    return_map = {str(d): float(v or 0) for d, v in return_cost_rows}
    estimated_map = {str(d): float(v or 0) for d, v in estimated_rows}

    result = []
    for i in range(days):
        day = (start + timedelta(days=i)).isoformat()
        revenue = round(revenue_map.get(day, 0.0), 2)
        cost = round(outbound_map.get(day, 0.0) - return_map.get(day, 0.0), 2)
        estimated_cost = round(estimated_map.get(day, 0.0), 2)
        result.append(
            {
                "date": day,
                "revenue": revenue,
                "cost": cost,
                "estimated_cost": estimated_cost,
                "profit": round(revenue - cost, 2),
                "estimated_profit": round(revenue - estimated_cost, 2),
            }
        )
    return result


@router.get("/receivables", summary="应收账龄分析")
def receivables(db: Session = Depends(get_db)):
    """真实应收：已确认订单 − 已核销收款，口径与「应收与对账」页面一致。"""
    items = ar_service.customer_receivables(db)
    buckets = {"0-30天": 0.0, "31-60天": 0.0, "60天以上": 0.0}
    for item in items:
        buckets[item["bucket"]] = round(buckets[item["bucket"]] + item["balance"], 2)
    return {
        "total": round(sum(buckets.values()), 2),
        "buckets": [{"name": key, "value": value} for key, value in buckets.items()],
        "items": [
            {
                "customer_id": item["customer_id"],
                "customer_name": item["customer"],
                "level": item["level"],
                "amount": item["balance"],
                "orders": item["orders"],
                "age_days": item["age_days"],
                "bucket": item["bucket"],
            }
            for item in items
        ],
    }
