"""客户智能画像、价值分层、流失预警与销售机会推荐。

全部分析基于真实交易记录（订单、收款、退货），分层规则显式可解释：
高价值 / 稳定 / 潜力 / 普通 / 沉睡 / 高风险。规则阈值集中在
SEGMENT_RULES 中，便于按企业规模调整。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import (
    Customer,
    Payment,
    PaymentAllocation,
    Product,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
)
from . import analytics, receivables as ar_service
from . import finance_calc as fc

SEGMENT_RULES = {
    "high_value_amount": 20000.0,  # 累计交易额达到该值视为高价值
    "stable_orders": 3,  # 近 90 天订单数
    "stable_amount": 5000.0,
    "dormant_days": 90,
    "churn_days": 180,
}
SEGMENT_LABELS = {
    "high_value": "高价值客户",
    "stable": "稳定客户",
    "potential": "潜力客户",
    "normal": "普通客户",
    "dormant": "沉睡客户",
    "high_risk": "高风险客户",
}


def _allowed_customer_ids(db: Session, owner: str | None) -> set[int] | None:
    """own 范围返回本人负责的客户 ID 集合；all 范围返回 None 表示不限制。

    「客户归属决定交易可见性」：客户在谁的负责范围内，其订单、回款、退货、
    应收与商品结构都只对该负责人可见，避免只过滤客户主表却泄露全公司交易。
    """
    if not owner:
        return None
    return set(db.scalars(select(Customer.id).where(Customer.owner == owner)).all())


def _scope_receivables(items: list[dict], customer_ids: set[int] | None) -> list[dict]:
    if customer_ids is None:
        return items
    return [item for item in items if int(item["customer_id"]) in customer_ids]


def _order_stats(db: Session, customer_ids: set[int] | None = None) -> dict[int, dict]:
    if customer_ids is not None and not customer_ids:
        return {}
    stmt = (
        select(
            SalesOrder.customer_id,
            func.count(SalesOrder.id),
            func.coalesce(func.sum(SalesOrder.total_amount), 0),
            func.min(SalesOrder.order_date),
            func.max(SalesOrder.order_date),
        )
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
        .group_by(SalesOrder.customer_id)
    )
    if customer_ids is not None:
        stmt = stmt.where(SalesOrder.customer_id.in_(customer_ids))
    rows = db.execute(stmt).all()
    return {
        int(cid): {
            "orders": int(count or 0),
            "amount": fc.money(amount or 0),
            "first_order": first,
            "last_order": last,
        }
        for cid, count, amount, first, last in rows
    }


def _payment_stats(db: Session, customer_ids: set[int] | None = None) -> dict[int, dict]:
    if customer_ids is not None and not customer_ids:
        return {}
    stmt = (
        select(
            SalesOrder.customer_id,
            Payment.pay_date,
            SalesOrder.order_date,
            PaymentAllocation.amount,
        )
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .join(SalesOrder, SalesOrder.id == PaymentAllocation.order_id)
        .where(Payment.status == "posted")
    )
    if customer_ids is not None:
        stmt = stmt.where(SalesOrder.customer_id.in_(customer_ids))
    rows = db.execute(stmt).all()
    result: dict[int, dict] = {}
    for cid, pay_date, order_date, amount in rows:
        item = result.setdefault(int(cid), {"paid": 0.0, "days": []})
        item["paid"] += float(amount or 0)
        if pay_date and order_date:
            days = (pay_date.date() - order_date.date()).days
            if 0 <= days <= 365:
                item["days"].append(days)
    for item in result.values():
        days = item.pop("days")
        item["avg_days"] = round(sum(days) / len(days), 1) if days else None
        item["paid"] = fc.money(item["paid"])
    return result


def _return_stats(db: Session, customer_ids: set[int] | None = None) -> dict[int, float]:
    if customer_ids is not None and not customer_ids:
        return {}
    stmt = (
        select(SalesReturn.customer_id, func.coalesce(func.sum(SalesReturn.total_amount), 0))
        .where(SalesReturn.status == "confirmed")
        .group_by(SalesReturn.customer_id)
    )
    if customer_ids is not None:
        stmt = stmt.where(SalesReturn.customer_id.in_(customer_ids))
    rows = db.execute(stmt).all()
    return {int(cid): fc.money(amount or 0) for cid, amount in rows}


def _product_stats(
    db: Session,
    customer_id: int | None = None,
    customer_ids: set[int] | None = None,
) -> dict[int, list[dict]]:
    if customer_ids is not None and not customer_ids:
        return {}
    stmt = (
        select(
            SalesOrder.customer_id,
            SalesOrderItem.product_id,
            Product.name,
            Product.sku,
            func.sum(SalesOrderItem.quantity),
            func.coalesce(func.sum(SalesOrderItem.amount), 0),
            func.max(SalesOrder.order_date),
        )
        .join(SalesOrderItem, SalesOrderItem.order_id == SalesOrder.id)
        .join(Product, Product.id == SalesOrderItem.product_id)
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
    )
    if customer_id:
        stmt = stmt.where(SalesOrder.customer_id == customer_id)
    if customer_ids is not None:
        stmt = stmt.where(SalesOrder.customer_id.in_(customer_ids))
    stmt = stmt.group_by(SalesOrder.customer_id, SalesOrderItem.product_id, Product.name, Product.sku)
    rows = db.execute(stmt).all()
    result: dict[int, list[dict]] = {}
    for cid, pid, name, sku, qty, amount, last_order in rows:
        result.setdefault(int(cid), []).append(
            {
                "product_id": int(pid),
                "name": name,
                "sku": sku,
                "quantity": int(qty or 0),
                "amount": fc.money(amount or 0),
                "last_order": last_order.date().isoformat() if isinstance(last_order, datetime) else str(last_order),
            }
        )
    for products in result.values():
        products.sort(key=lambda item: item["amount"], reverse=True)
    return result


def _cycle_days(stats: dict) -> float | None:
    if stats["orders"] < 2 or not stats.get("first_order") or not stats.get("last_order"):
        return None
    first = stats["first_order"].date() if isinstance(stats["first_order"], datetime) else stats["first_order"]
    last = stats["last_order"].date() if isinstance(stats["last_order"], datetime) else stats["last_order"]
    span = max((last - first).days, 1)
    return round(span / (stats["orders"] - 1), 1)


def _recent_amounts(db: Session, customer_ids: set[int] | None = None) -> dict[int, float]:
    """近 30 天交易额环比增长率：用于识别「潜力客户」。"""
    if customer_ids is not None and not customer_ids:
        return {}
    today = date.today()
    last_start = today - timedelta(days=29)
    prev_start, prev_end = today - timedelta(days=59), today - timedelta(days=30)
    stmt = (
        select(
            SalesOrder.customer_id,
            func.sum(
                case(
                    (
                        func.date(SalesOrder.order_date) >= last_start.isoformat(),
                        SalesOrder.total_amount,
                    ),
                    else_=0,
                )
            ),
            func.sum(
                case(
                    (
                        (func.date(SalesOrder.order_date) >= prev_start.isoformat())
                        & (func.date(SalesOrder.order_date) <= prev_end.isoformat()),
                        SalesOrder.total_amount,
                    ),
                    else_=0,
                )
            ),
        )
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
        .group_by(SalesOrder.customer_id)
    )
    if customer_ids is not None:
        stmt = stmt.where(SalesOrder.customer_id.in_(customer_ids))
    rows = db.execute(stmt).all()
    return {
        int(cid): fc.growth_percent(float(last or 0), float(prev or 0))
        for cid, last, prev in rows
        if float(prev or 0) > 0
    }


def _classify(
    stats: dict,
    receivable: dict | None,
    returned: float,
    today: date,
    recent_growth: float | None = None,
) -> tuple[str, list[str]]:
    if stats["orders"] == 0:
        if receivable and receivable.get("balance", 0) > 0:
            return "high_risk", ["有应收余额但从未下单，需核对往来"]
        return "normal", ["暂无交易记录"]
    last_order = stats["last_order"]
    last_date = last_order.date() if isinstance(last_order, datetime) else last_order
    idle = (today - last_date).days
    order_amount = stats["amount"]
    if receivable and int(receivable.get("age_days") or 0) > 60:
        return "high_risk", [f"应收账龄 {receivable['age_days']} 天，超过 60 天"]
    if order_amount > 0 and returned / order_amount > 0.1:
        return "high_risk", [f"退货金额占交易额 {returned / order_amount * 100:.1f}%"]
    if idle > SEGMENT_RULES["churn_days"]:
        return "high_risk", [f"已 {idle} 天未下单，流失风险高"]
    if idle > SEGMENT_RULES["dormant_days"]:
        return "dormant", [f"已 {idle} 天未下单"]
    if order_amount >= SEGMENT_RULES["high_value_amount"]:
        return "high_value", [f"累计交易额 {order_amount:,.2f}"]
    if stats["orders"] >= SEGMENT_RULES["stable_orders"] and order_amount >= SEGMENT_RULES["stable_amount"]:
        return "stable", [f"累计 {stats['orders']} 单，交易额 {order_amount:,.2f}"]
    if recent_growth is not None and recent_growth >= 30 and stats["orders"] >= 2:
        return "potential", [f"近 30 天交易额环比增长 {recent_growth:.1f}%"]
    return "normal", ["交易规模一般"]


def _customers(db: Session, owner: str | None) -> list[Customer]:
    stmt = select(Customer)
    if owner:
        stmt = stmt.where(Customer.owner == owner)
    return list(db.scalars(stmt).all())


def segments(db: Session, today: date | None = None, owner: str | None = None) -> dict:
    today = today or date.today()
    customers = _customers(db, owner)
    customer_ids = _allowed_customer_ids(db, owner)
    stats_map = _order_stats(db, customer_ids)
    payment_map = _payment_stats(db, customer_ids)
    return_map = _return_stats(db, customer_ids)
    ar_map = {
        item["customer_id"]: item
        for item in _scope_receivables(ar_service.customer_receivables(db), customer_ids)
    }
    product_map = _product_stats(db, customer_ids=customer_ids)
    growth_map = _recent_amounts(db, customer_ids)

    groups: dict[str, list[dict]] = {key: [] for key in SEGMENT_LABELS}
    for customer in customers:
        stats = stats_map.get(
            customer.id,
            {"orders": 0, "amount": 0.0, "first_order": None, "last_order": None},
        )
        receivable = ar_map.get(customer.id)
        segment, reasons = _classify(
            stats,
            receivable,
            return_map.get(customer.id, 0.0),
            today,
            growth_map.get(customer.id),
        )
        last_order = stats["last_order"]
        last_date = last_order.date() if isinstance(last_order, datetime) else last_order
        groups[segment].append(
            {
                "customer_id": customer.id,
                "name": customer.name,
                "level": customer.level,
                "segment": segment,
                "segment_label": SEGMENT_LABELS[segment],
                "orders": stats["orders"],
                "amount": stats["amount"],
                "avg_order": fc.money(stats["amount"] / stats["orders"]) if stats["orders"] else 0.0,
                "last_order": last_date.isoformat() if last_date else None,
                "idle_days": (today - last_date).days if last_date else None,
                "receivable": receivable["balance"] if receivable else 0.0,
                "paid": payment_map.get(customer.id, {}).get("paid", 0.0),
                "top_product": (product_map.get(customer.id) or [{}])[0].get("name", ""),
                "reasons": reasons,
            }
        )
    for items in groups.values():
        items.sort(key=lambda item: item["amount"], reverse=True)
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rules": SEGMENT_RULES,
        "groups": [
            {
                "key": key,
                "label": SEGMENT_LABELS[key],
                "count": len(groups[key]),
                "amount": fc.money(sum(item["amount"] for item in groups[key])),
                "customers": groups[key],
            }
            for key in SEGMENT_LABELS
        ],
        "total": len(customers),
    }


def churn_risks(db: Session, today: date | None = None, owner: str | None = None) -> list[dict]:
    today = today or date.today()
    customer_ids = _allowed_customer_ids(db, owner)
    stats_map = _order_stats(db, customer_ids)
    product_map = _product_stats(db, customer_ids=customer_ids)
    risks: list[dict] = []
    for customer in _customers(db, owner):
        stats = stats_map.get(customer.id)
        if not stats or stats["orders"] < 2 or not stats["last_order"]:
            continue
        cycle = _cycle_days(stats)
        last_date = stats["last_order"].date() if isinstance(stats["last_order"], datetime) else stats["last_order"]
        idle = (today - last_date).days
        if cycle is None or idle < max(cycle * 2, 30):
            continue
        level = "high" if idle >= max(cycle * 3, 90) else "medium"
        top_products = product_map.get(customer.id, [])[:2]
        follow_up = (last_date + timedelta(days=int(cycle))).isoformat()
        risks.append(
            {
                "customer_id": customer.id,
                "customer": customer.name,
                "level": level,
                "idle_days": idle,
                "cycle_days": cycle,
                "last_order": last_date.isoformat(),
                "orders": stats["orders"],
                "amount": stats["amount"],
                "reasons": [
                    f"已 {idle} 天未下单，历史平均采购周期 {cycle:.0f} 天",
                    f"历史累计交易 {stats['orders']} 单 / {stats['amount']:,.2f}",
                ],
                "suggest_follow_up": follow_up,
                "suggest_content": (
                    f"回访确认近期需求，重点推荐："
                    + "、".join(item["name"] for item in top_products)
                    if top_products
                    else "回访确认近期需求与库存情况"
                ),
            }
        )
    risks.sort(key=lambda item: (item["level"] != "high", -item["amount"]))
    return risks


def opportunities(
    db: Session, today: date | None = None, owner: str | None = None
) -> list[dict]:
    """销售机会：复购、补货、交叉销售与促销候选，全部带交易依据。"""
    today = today or date.today()
    customer_ids = _allowed_customer_ids(db, owner)
    stats_map = _order_stats(db, customer_ids)
    product_map = _product_stats(db, customer_ids=customer_ids)
    seller_stmt = (
        select(SalesOrderItem.product_id, Product.name, func.sum(SalesOrderItem.quantity))
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .join(Product, Product.id == SalesOrderItem.product_id)
        .where(SalesOrder.status.in_(analytics.VALID_SALES_STATUS))
        .group_by(SalesOrderItem.product_id, Product.name)
        .order_by(func.sum(SalesOrderItem.quantity).desc())
        .limit(10)
    )
    if customer_ids is not None:
        seller_stmt = seller_stmt.where(SalesOrder.customer_id.in_(customer_ids))
    rows = db.execute(seller_stmt).all()
    best_sellers = [
        {"product_id": int(pid), "name": name, "quantity": int(qty or 0)} for pid, name, qty in rows
    ]

    result: list[dict] = []
    for customer in _customers(db, owner):
        stats = stats_map.get(customer.id)
        if not stats or stats["orders"] == 0:
            continue
        last_date = stats["last_order"].date() if isinstance(stats["last_order"], datetime) else stats["last_order"]
        idle = (today - last_date).days
        cycle = _cycle_days(stats) or 30
        bought = product_map.get(customer.id, [])
        bought_ids = {item["product_id"] for item in bought}
        reasons: list[str] = []
        offers: list[dict] = []

        if idle >= cycle * 0.8 and bought:
            top = bought[0]
            offers.append(
                {
                    "type": "repurchase",
                    "product_id": top["product_id"],
                    "product": top["name"],
                    "basis": f"历史购买 {top['quantity']} 件 / {top['amount']:,.2f}，"
                    f"已 {idle} 天未下单（平均周期 {cycle:.0f} 天）",
                }
            )
            reasons.append("复购窗口已到")
        cross = [item for item in best_sellers if item["product_id"] not in bought_ids][:2]
        for item in cross:
            offers.append(
                {
                    "type": "cross_sell",
                    "product_id": item["product_id"],
                    "product": item["name"],
                    "basis": f"该商品近期销量 {item['quantity']}（同一数据范围），客户尚未采购",
                }
            )
        if offers:
            priority = "high" if stats["amount"] >= SEGMENT_RULES["high_value_amount"] else "medium"
            result.append(
                {
                    "customer_id": customer.id,
                    "customer": customer.name,
                    "priority": priority,
                    "idle_days": idle,
                    "amount": stats["amount"],
                    "reasons": reasons,
                    "offers": offers[:3],
                }
            )

    for item in segments(db, today, owner)["groups"]:
        if item["key"] not in ("dormant", "high_risk"):
            continue
        for customer in item["customers"][:5]:
            if customer["amount"] <= 0:
                continue
            result.append(
                {
                    "customer_id": customer["customer_id"],
                    "customer": customer["name"],
                    "priority": "medium" if item["key"] == "dormant" else "high",
                    "idle_days": customer["idle_days"],
                    "amount": customer["amount"],
                    "reasons": customer["reasons"],
                    "offers": [
                        {
                            "type": "reactivation",
                            "product": customer["top_product"],
                            "basis": "沉睡/高风险客户，优先恢复联系",
                        }
                    ],
                }
            )
    result.sort(key=lambda item: (item["priority"] != "high", -item["amount"]))
    seen = set()
    unique = []
    for item in result:
        if item["customer_id"] in seen:
            continue
        seen.add(item["customer_id"])
        unique.append(item)
    return unique


def profile(
    db: Session, customer_id: int, today: date | None = None, owner: str | None = None
) -> dict:
    today = today or date.today()
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise ValueError("客户不存在")
    if owner and (customer.owner or "") != owner:
        raise PermissionError("数据范围限制：只能查看本人负责的客户")
    customer_ids = _allowed_customer_ids(db, owner)
    stats_map = _order_stats(db, customer_ids)
    stats = stats_map.get(
        customer_id, {"orders": 0, "amount": 0.0, "first_order": None, "last_order": None}
    )
    payment = _payment_stats(db, customer_ids).get(customer_id, {"paid": 0.0, "avg_days": None})
    returned = _return_stats(db, customer_ids).get(customer_id, 0.0)
    receivable = next(
        (
            item
            for item in _scope_receivables(ar_service.customer_receivables(db), customer_ids)
            if item["customer_id"] == customer_id
        ),
        None,
    )
    products = _product_stats(db, customer_id, customer_ids).get(customer_id, [])
    segment, reasons = _classify(
        stats, receivable, returned, today, _recent_amounts(db, customer_ids).get(customer_id)
    )
    last_order = stats["last_order"]
    last_date = last_order.date() if isinstance(last_order, datetime) else last_order
    cycle = _cycle_days(stats)
    return {
        "customer": {
            "id": customer.id,
            "name": customer.name,
            "level": customer.level,
            "contact": customer.contact,
            "phone": customer.phone,
            "owner": customer.owner,
            "credit_limit": customer.credit_limit,
        },
        "segment": segment,
        "segment_label": SEGMENT_LABELS[segment],
        "segment_reasons": reasons,
        "trade": {
            "orders": stats["orders"],
            "total_amount": stats["amount"],
            "avg_order": fc.money(stats["amount"] / stats["orders"]) if stats["orders"] else 0.0,
            "first_order": stats["first_order"].date().isoformat() if stats["first_order"] else None,
            "last_order": last_date.isoformat() if last_date else None,
            "idle_days": (today - last_date).days if last_date else None,
            "cycle_days": cycle,
        },
        "payment": {
            **payment,
            "receivable": receivable["balance"] if receivable else 0.0,
            "ar_age_days": receivable["age_days"] if receivable else 0,
        },
        "returns": {
            "amount": returned,
            "rate": fc.ratio_percent(returned, stats["amount"]) if stats["amount"] else 0.0,
        },
        "top_products": products[:5],
        "opportunities": [
            item for item in opportunities(db, today, owner) if item["customer_id"] == customer_id
        ],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
