"""供应商智能评分、价格趋势与采购建议。

评分只用系统里已有的真实数据：采购价格、采购退货、入库及时性、询价响应与
合作规模。没有数据的维度标记为「数据不足」，不补默认高分，也不允许只看
最低报价选供应商。
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    InboundOrder,
    Product,
    PurchaseInquiry,
    PurchaseInquiryQuote,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReturn,
    Supplier,
)
from . import finance_calc as fc
from .replenishment import get_replenishment

WEIGHTS = {
    "quality": 25,
    "delivery": 25,
    "price": 25,
    "cooperation": 15,
    "response": 10,
}
LEVELS = ((85, "优秀"), (70, "良好"), (55, "一般"), (40, "需改进"), (0, "高风险"))


def _level(score: float) -> str:
    for threshold, label in LEVELS:
        if score >= threshold:
            return label
    return "高风险"


def _score_quality(return_amount: float, received_amount: float) -> tuple[float, str, dict]:
    if received_amount <= 0:
        return 60.0, "insufficient", {"received_amount": 0}
    rate = return_amount / received_amount * 100
    if rate <= 0:
        score = 100.0
    elif rate <= 2:
        score = 90.0
    elif rate <= 5:
        score = 75.0
    elif rate <= 10:
        score = 55.0
    else:
        score = 30.0
    return score, "ok", {"return_amount": fc.money(return_amount), "received_amount": fc.money(received_amount),
                         "return_rate": round(rate, 2)}


def _score_delivery(lead_times: list[int], total_received: int, total_ordered: int) -> tuple[float, str, dict]:
    if not lead_times and total_received == 0:
        return 60.0, "insufficient", {"received": total_received, "ordered": total_ordered}
    if lead_times:
        baseline = sorted(lead_times)[len(lead_times) // 2]
        on_time = sum(1 for days in lead_times if days <= max(baseline * 1.25, baseline + 3))
        ratio = on_time / len(lead_times)
        score = 40 + 60 * ratio
    else:
        ratio = 0.0
        score = 50.0
    if total_ordered:
        score = min(score, 40 + 60 * (total_received / total_ordered))
    return score, "ok", {
        "avg_lead_days": round(sum(lead_times) / len(lead_times), 1) if lead_times else None,
        "on_time_ratio": round(ratio * 100, 1),
        "received": total_received,
        "ordered": total_ordered,
    }


def _score_price(prices: list[float], trend_change: float | None) -> tuple[float, str, dict]:
    prices = [p for p in prices if p > 0]
    if len(prices) < 2:
        return 60.0, "insufficient", {"samples": len(prices), "trend": trend_change}
    mean = sum(prices) / len(prices)
    variance = sum((p - mean) ** 2 for p in prices) / len(prices)
    cv = (variance ** 0.5) / mean if mean else 0
    score = fc.clampi(100 - cv * 200, 30, 100)
    if trend_change is not None and trend_change > 10:
        score -= 10
    return float(score), "ok", {
        "samples": len(prices),
        "avg_price": round(mean, 2),
        "stability_cv": round(cv, 3),
        "trend": round(trend_change, 1) if trend_change is not None else None,
    }


def _score_response(hours: list[float]) -> tuple[float, str, dict]:
    if not hours:
        return 60.0, "insufficient", {"samples": 0}
    avg = sum(hours) / len(hours)
    if avg <= 24:
        score = 95.0
    elif avg <= 48:
        score = 85.0
    elif avg <= 72:
        score = 70.0
    elif avg <= 168:
        score = 50.0
    else:
        score = 30.0
    return score, "ok", {"samples": len(hours), "avg_response_hours": round(avg, 1)}


def _visible_supplier_ids(db: Session, owner: str | None) -> set[int] | None:
    """own 范围下供应商可见性由本人采购单反推；all 范围返回 None 不限制。

    供应商主表没有负责人字段，采购员只能看到自己下过单的供应商，
    评分/价格/履约统计也必须只基于本人采购单，避免看到其他采购员的采购价。
    """
    if not owner:
        return None
    rows = db.scalars(
        select(PurchaseOrder.supplier_id).where(PurchaseOrder.created_by == owner).distinct()
    ).all()
    return {int(sid) for sid in rows}


def score_suppliers(
    db: Session, today: date | None = None, owner: str | None = None
) -> list[dict]:
    today = today or date.today()
    supplier_ids = _visible_supplier_ids(db, owner)
    if supplier_ids is not None and not supplier_ids:
        return []
    supplier_stmt = select(Supplier)
    if supplier_ids is not None:
        supplier_stmt = supplier_stmt.where(Supplier.id.in_(supplier_ids))
    suppliers = db.scalars(supplier_stmt).all()
    if not suppliers:
        return []

    def scoped(stmt):
        return stmt if owner is None else stmt.where(PurchaseOrder.created_by == owner)

    received_rows = db.execute(
        scoped(
            select(PurchaseOrder.supplier_id, func.sum(PurchaseOrder.total_amount), func.count(PurchaseOrder.id))
            .where(PurchaseOrder.status == "received")
            .group_by(PurchaseOrder.supplier_id)
        )
    ).all()
    received_map = {int(sid): (float(amount or 0), int(count or 0)) for sid, amount, count in received_rows}

    ordered_rows = db.execute(
        scoped(
            select(PurchaseOrder.supplier_id, func.count(PurchaseOrder.id))
            .where(PurchaseOrder.status != "cancelled")
            .group_by(PurchaseOrder.supplier_id)
        )
    ).all()
    ordered_map = {int(sid): int(count or 0) for sid, count in ordered_rows}

    return_stmt = (
        select(PurchaseReturn.supplier_id, func.sum(PurchaseReturn.total_amount))
        .where(PurchaseReturn.status == "confirmed")
        .group_by(PurchaseReturn.supplier_id)
    )
    if owner is not None:
        return_stmt = return_stmt.where(PurchaseReturn.created_by == owner)
    return_rows = db.execute(return_stmt).all()
    return_map = {int(sid): float(amount or 0) for sid, amount in return_rows}

    price_stmt = (
        select(
            PurchaseOrder.supplier_id,
            PurchaseOrder.order_date,
            PurchaseOrderItem.unit_price,
            PurchaseOrderItem.quantity,
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrder.status.in_(("received", "ordered")))
        .order_by(PurchaseOrder.order_date)
    )
    if owner is not None:
        price_stmt = price_stmt.where(PurchaseOrder.created_by == owner)
    price_rows = db.execute(price_stmt).all()
    price_by_supplier: dict[int, list[tuple[datetime, float, int]]] = {}
    for sid, order_date, unit_price, quantity in price_rows:
        price_by_supplier.setdefault(int(sid), []).append((order_date, float(unit_price or 0), int(quantity or 0)))

    lead_stmt = (
        select(InboundOrder.supplier_id, InboundOrder.receipt_date, PurchaseOrder.order_date)
        .join(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
        .where(InboundOrder.status == "confirmed")
    )
    if owner is not None:
        lead_stmt = lead_stmt.where(PurchaseOrder.created_by == owner)
    lead_rows = db.execute(lead_stmt).all()
    lead_by_supplier: dict[int, list[int]] = {}
    for sid, receipt_date, order_date in lead_rows:
        if not receipt_date or not order_date:
            continue
        days = (receipt_date.date() - order_date.date()).days
        if days >= 0:
            lead_by_supplier.setdefault(int(sid), []).append(days)

    quote_stmt = (
        select(
            PurchaseInquiryQuote.supplier_id,
            PurchaseInquiryQuote.created_at,
            PurchaseInquiry.created_at,
        )
        .join(PurchaseInquiry, PurchaseInquiry.id == PurchaseInquiryQuote.inquiry_id)
    )
    if owner is not None:
        quote_stmt = quote_stmt.where(PurchaseInquiry.created_by == owner)
    quote_rows = db.execute(quote_stmt).all()
    response_by_supplier: dict[int, list[float]] = {}
    for sid, quote_at, inquiry_at in quote_rows:
        if not quote_at or not inquiry_at:
            continue
        hours = (quote_at - inquiry_at).total_seconds() / 3600
        if hours >= 0:
            response_by_supplier.setdefault(int(sid), []).append(hours)

    max_amount = max((value[0] for value in received_map.values()), default=0)
    results: list[dict] = []
    for supplier in suppliers:
        received_amount, received_count = received_map.get(supplier.id, (0.0, 0))
        total_ordered = ordered_map.get(supplier.id, 0)
        prices = [price for _dt, price, _qty in price_by_supplier.get(supplier.id, []) if price > 0]
        trend = None
        if len(prices) >= 4:
            half = len(prices) // 2
            first = sum(prices[:half]) / half
            last = sum(prices[half:]) / (len(prices) - half)
            trend = fc.growth_percent(last, first)

        dims: list[dict] = []
        q_score, q_status, q_data = _score_quality(return_map.get(supplier.id, 0.0), received_amount)
        dims.append({"key": "quality", "label": "商品质量（退货率）", "score": q_score,
                     "status": q_status, "data": q_data})
        d_score, d_status, d_data = _score_delivery(
            lead_by_supplier.get(supplier.id, []), received_count, total_ordered
        )
        dims.append({"key": "delivery", "label": "交付准时率", "score": d_score,
                     "status": d_status, "data": d_data})
        p_score, p_status, p_data = _score_price(prices, trend)
        dims.append({"key": "price", "label": "价格稳定性与趋势", "score": p_score,
                     "status": p_status, "data": p_data})
        coop_score = 40 + 60 * (received_amount / max_amount) if max_amount > 0 else 40
        dims.append({"key": "cooperation", "label": "合作规模", "score": coop_score, "status": "ok",
                     "data": {"received_amount": fc.money(received_amount), "orders": received_count}})
        r_score, r_status, r_data = _score_response(response_by_supplier.get(supplier.id, []))
        dims.append({"key": "response", "label": "询价响应速度", "score": r_score,
                     "status": r_status, "data": r_data})

        available = [d for d in dims if d["status"] == "ok" and d["key"] in WEIGHTS]
        weight_sum = sum(WEIGHTS[d["key"]] for d in available)
        overall = (
            sum(d["score"] * WEIGHTS[d["key"]] for d in available) / weight_sum if weight_sum else None
        )
        results.append(
            {
                "supplier_id": supplier.id,
                "supplier": supplier.name,
                "category": supplier.supply_category,
                "score": fc.clampi(overall) if overall is not None else None,
                "level": _level(overall) if overall is not None else "数据不足",
                "coverage": fc.ratio_percent(weight_sum, sum(WEIGHTS.values())),
                "dimensions": dims,
                "purchase_amount": fc.money(received_amount),
                "orders": total_ordered,
                "suggestion": _supplier_suggestion(overall, dims),
            }
        )
    results.sort(key=lambda item: (item["score"] is None, -(item["score"] or 0)))
    return results


def _supplier_suggestion(overall: float | None, dims: list[dict]) -> str:
    if overall is None:
        return "数据不足，建议先积累采购与到货记录再评分"
    weak = [d for d in dims if d["status"] == "ok" and d["score"] < 55]
    if not weak:
        return "表现稳定，可列为优先合作供应商"
    labels = "、".join(d["label"] for d in weak[:2])
    return f"{labels}偏弱，建议要求整改或引入备选供应商"


def price_trends(db: Session, product_id: int, owner: str | None = None) -> dict:
    """单个商品的历史采购价格：按供应商对比，并给出涨跌提示。"""
    stmt = (
        select(
            PurchaseOrder.supplier_id,
            Supplier.name,
            PurchaseOrder.order_date,
            PurchaseOrderItem.unit_price,
            PurchaseOrderItem.quantity,
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrderItem.product_id == product_id, PurchaseOrder.status != "cancelled")
        .order_by(PurchaseOrder.order_date)
    )
    if owner is not None:
        stmt = stmt.where(PurchaseOrder.created_by == owner)
    rows = db.execute(stmt).all()
    product = db.get(Product, product_id)
    by_supplier: dict[int, dict] = {}
    for sid, name, order_date, unit_price, quantity in rows:
        item = by_supplier.setdefault(
            int(sid),
            {"supplier_id": int(sid), "supplier": name, "prices": [], "qty": 0},
        )
        item["prices"].append(float(unit_price or 0))
        item["qty"] += int(quantity or 0)
    suppliers = []
    for item in by_supplier.values():
        prices = [p for p in item["prices"] if p > 0]
        if not prices:
            continue
        change = None
        if len(prices) >= 2:
            change = fc.growth_percent(prices[-1], prices[0])
        suppliers.append(
            {
                "supplier_id": item["supplier_id"],
                "supplier": item["supplier"],
                "latest_price": round(prices[-1], 2),
                "min_price": round(min(prices), 2),
                "max_price": round(max(prices), 2),
                "avg_price": round(sum(prices) / len(prices), 2),
                "change": change,
                "samples": len(prices),
                "quantity": item["qty"],
            }
        )
    suppliers.sort(key=lambda item: item["latest_price"])
    return {
        "product_id": product_id,
        "product": product.name if product else "",
        "sku": product.sku if product else "",
        "suppliers": suppliers,
        "lowest": suppliers[0] if suppliers else None,
        "highest": suppliers[-1] if suppliers else None,
        "note": "比较已按同一商品维度进行；不同规格/单位/税率需人工确认可比性",
    }


def purchase_suggestions(db: Session, lead_time: int = 15, owner: str | None = None) -> list[dict]:
    """在补货建议上叠加供应商评分，给出推荐供应商与备选。"""
    suggestions = get_replenishment(db, lead_time, owner)
    if not suggestions:
        return []
    scores = {item["supplier_id"]: item for item in score_suppliers(db, owner=owner)}
    for suggestion in suggestions:
        supplier = scores.get(suggestion.get("supplier_id") or 0)
        suggestion["supplier_score"] = supplier["score"] if supplier else None
        suggestion["supplier_level"] = supplier["level"] if supplier else "未评分"
        suggestion["alternatives"] = [
            {
                "supplier_id": item["supplier_id"],
                "supplier": item["supplier"],
                "score": item["score"],
                "level": item["level"],
            }
            for item in list(scores.values())
            if item["supplier_id"] != suggestion.get("supplier_id") and item["score"]
        ][:3]
    suggestions.sort(
        key=lambda item: (
            item["priority"] != "高",
            -(item.get("supplier_score") or 0),
            item["days_of_cover"] or 0,
        )
    )
    return suggestions
