"""商品需求预测：统计模型负责算数，大模型只负责解释。

模型：加权移动平均（近 7 天 60% + 近 30 天 40%）+ 近 60 天线性趋势阻尼
+ 星期季节性系数。数据不足时降低置信度并明确标注，不强行输出精确数字。

每次预测可写入 prediction_snapshots，到期后用真实销量回填 actual，
计算误差与准确率，形成可验证的预测闭环。
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import PredictionSnapshot, Product, SalesOrder, SalesOrderItem
from . import finance_calc as fc

MODEL_VERSION = "wma7_30_trend_weekday_v1"
MIN_DATA_DAYS = 7


def _daily_sales(
    db: Session, product_id: int, start: date, end: date, owner: str | None = None
) -> dict[date, int]:
    stmt = (
        select(func.date(SalesOrder.order_date), func.sum(SalesOrderItem.quantity))
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .where(
            SalesOrderItem.product_id == product_id,
            SalesOrder.status.in_(("confirmed", "completed")),
            func.date(SalesOrder.order_date) >= start.isoformat(),
            func.date(SalesOrder.order_date) <= end.isoformat(),
        )
        .group_by(func.date(SalesOrder.order_date))
    )
    if owner:
        stmt = stmt.where(SalesOrder.created_by == owner)
    rows = db.execute(stmt).all()
    result: dict[date, int] = {}
    for day, qty in rows:
        parsed = day if isinstance(day, date) else datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
        result[parsed] = int(qty or 0)
    return result


def _slope(values: list[float]) -> float:
    """最小二乘斜率：每天变化量。"""
    n = len(values)
    if n < 2:
        return 0.0
    mean_x = (n - 1) / 2
    mean_y = sum(values) / n
    numerator = sum((i - mean_x) * (value - mean_y) for i, value in enumerate(values))
    denominator = sum((i - mean_x) ** 2 for i in range(n))
    return numerator / denominator if denominator else 0.0


def _weekday_factors(series: dict[date, int], today: date) -> tuple[dict[int, float], dict[int, int]]:
    by_weekday: dict[int, list[int]] = {i: [] for i in range(7)}
    for offset in range(90):
        day = today - timedelta(days=offset)
        if day in series:
            by_weekday[day.weekday()].append(series[day])
    overall = [value for values in by_weekday.values() for value in values]
    if not overall:
        return {i: 1.0 for i in range(7)}, {i: 0 for i in range(7)}
    mean = sum(overall) / len(overall)
    factors = {
        weekday: (sum(values) / len(values) / mean) if values and mean else 1.0
        for weekday, values in by_weekday.items()
    }
    counts = {weekday: len(values) for weekday, values in by_weekday.items()}
    return factors, counts


def forecast_product(
    db: Session,
    product_id: int,
    horizon_days: int = 30,
    today: date | None = None,
    owner: str | None = None,
) -> dict:
    today = today or date.today()
    horizon_days = max(1, min(int(horizon_days), 180))
    product = db.get(Product, product_id)
    if product is None:
        raise ValueError("商品不存在")

    start = today - timedelta(days=179)
    series = _daily_sales(db, product_id, start, today, owner)
    data_days = len(series)
    total_180 = sum(series.values())
    last7 = sum(series.get(today - timedelta(days=i), 0) for i in range(7))
    last30 = sum(series.get(today - timedelta(days=i), 0) for i in range(30))
    avg7 = last7 / 7
    avg30 = last30 / 30

    last60_values = [float(series.get(today - timedelta(days=i), 0)) for i in range(59, -1, -1)]
    slope = _slope(last60_values)
    if avg30 > 0:
        base = avg7 * 0.6 + avg30 * 0.4
    else:
        base = avg7
    # 趋势阻尼：最多把日销放大/压缩 30%，避免短期波动把预测拉飞
    trend_factor = max(-0.3, min(0.3, (slope * 30) / base if base > 0 else 0))
    daily_base = max(base * (1 + trend_factor), 0)
    weekday_factor, weekday_counts = _weekday_factors(series, today)

    daily: list[dict] = []
    predicted = 0.0
    for offset in range(1, horizon_days + 1):
        day = today + timedelta(days=offset)
        factor = weekday_factor.get(day.weekday(), 1.0) if weekday_counts.get(day.weekday(), 0) >= 2 else 1.0
        qty = daily_base * factor
        predicted += qty
        daily.append({"date": day.isoformat(), "quantity": round(qty, 2)})

    # 置信度：数据天数、波动程度、预测跨度共同决定
    values = [series.get(today - timedelta(days=i), 0) for i in range(min(30, 30))]
    mean30 = sum(values) / len(values) if values else 0
    if mean30 > 0:
        variance = sum((v - mean30) ** 2 for v in values) / len(values)
        cv = math.sqrt(variance) / mean30
    else:
        cv = 1.0
    confidence = 0.35 + min(data_days, 60) / 60 * 0.45
    confidence -= min(cv, 1.5) * 0.2
    confidence -= max(horizon_days - 30, 0) / 180 * 0.1
    confidence = round(max(0.1, min(confidence, 0.95)), 2)
    status = "ok" if data_days >= MIN_DATA_DAYS else "insufficient"

    stock = float(product.stock_qty or 0)
    days_of_cover = round(stock / (predicted / horizon_days), 1) if predicted > 0 else None
    suggested_reorder = max(math.ceil(predicted + product.safety_stock * 1.2 - stock), 0)
    return {
        "product_id": product.id,
        "sku": product.sku,
        "name": product.name,
        "unit": product.unit,
        "horizon_days": horizon_days,
        "model": MODEL_VERSION,
        "status": status,
        "predicted_quantity": round(predicted, 1),
        "daily_average": round(predicted / horizon_days, 2),
        "confidence": confidence,
        "confidence_label": "高" if confidence >= 0.75 else ("中" if confidence >= 0.5 else "低"),
        "inputs": {
            "avg_daily_7": round(avg7, 2),
            "avg_daily_30": round(avg30, 2),
            "trend_per_day": round(slope, 3),
            "trend_factor": round(trend_factor, 3),
            "data_days": data_days,
            "sales_180d": total_180,
            "coefficient_of_variation": round(cv, 2),
        },
        "stock": {
            "current": product.stock_qty,
            "safety_stock": product.safety_stock,
            "days_of_cover": days_of_cover,
            "suggested_reorder": suggested_reorder,
        },
        "daily": daily,
        "note": (
            "数据不足 7 天，预测仅供方向参考，请勿直接当作补货数量"
            if status != "ok"
            else "预测由统计模型计算，大模型只负责解释原因与生成建议"
        ),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def forecast_all(
    db: Session,
    horizon_days: int = 30,
    today: date | None = None,
    limit: int = 50,
    owner: str | None = None,
) -> dict:
    products = db.scalars(select(Product).where(Product.is_active == True)).all()  # noqa: E712
    items = []
    for product in products:
        items.append(forecast_product(db, product.id, horizon_days, today, owner))
    items.sort(key=lambda item: item["predicted_quantity"], reverse=True)
    return {
        "horizon_days": horizon_days,
        "model": MODEL_VERSION,
        "items": items[:limit],
        "summary": {
            "products": len(items),
            "insufficient": sum(1 for item in items if item["status"] != "ok"),
        },
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def record_snapshot(
    db: Session,
    product_id: int,
    horizon_days: int = 30,
    today: date | None = None,
    owner: str | None = None,
) -> PredictionSnapshot:
    today = today or date.today()
    result = forecast_product(db, product_id, horizon_days, today, owner)
    snapshot = PredictionSnapshot(
        kind="demand",
        target_type="product",
        target_id=product_id,
        model=result["model"],
        owner=owner or "",
        horizon_days=horizon_days,
        period_start=datetime.combine(today + timedelta(days=1), datetime.min.time()),
        period_end=datetime.combine(today + timedelta(days=horizon_days), datetime.min.time()),
        predicted=result["predicted_quantity"],
        data_days=result["inputs"]["data_days"],
        confidence=result["confidence"],
    )
    db.add(snapshot)
    db.commit()
    db.refresh(snapshot)
    return snapshot


def evaluate(db: Session, today: date | None = None, owner: str | None = None) -> dict:
    """回填已到期预测的真实值，并统计准确率（1 − MAPE）。

    owner 非空时只处理并统计该数据范围的快照，避免一个人的预测误差
    通过「准确率」接口泄露另一部分业务的数据表现。
    """
    today = today or date.today()
    pending_stmt = select(PredictionSnapshot).where(
        PredictionSnapshot.actual == None,  # noqa: E711
        PredictionSnapshot.period_end <= datetime.combine(today, datetime.max.time()),
    )
    if owner:
        pending_stmt = pending_stmt.where(PredictionSnapshot.owner == owner)
    pending = db.scalars(pending_stmt).all()
    for snapshot in pending:
        start = snapshot.period_start.date()
        end = snapshot.period_end.date()
        actual_stmt = (
            select(func.coalesce(func.sum(SalesOrderItem.quantity), 0))
            .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
            .where(
                SalesOrderItem.product_id == snapshot.target_id,
                SalesOrder.status.in_(("confirmed", "completed")),
                func.date(SalesOrder.order_date) >= start.isoformat(),
                func.date(SalesOrder.order_date) <= end.isoformat(),
            )
        )
        if snapshot.owner:
            actual_stmt = actual_stmt.where(SalesOrder.created_by == snapshot.owner)
        actual = db.scalar(actual_stmt) or 0
        snapshot.actual = float(actual)
        denominator = max(float(actual), snapshot.predicted, 1.0)
        snapshot.error = round(abs(snapshot.predicted - float(actual)) / denominator, 4)
    db.commit()

    closed_stmt = select(PredictionSnapshot).where(PredictionSnapshot.actual != None)  # noqa: E711
    if owner:
        closed_stmt = closed_stmt.where(PredictionSnapshot.owner == owner)
    closed = db.scalars(closed_stmt).all()
    if not closed:
        return {"samples": 0, "accuracy": None, "note": "还没有到期的预测，暂时无法评估准确率"}
    mape = sum(snapshot.error or 0 for snapshot in closed) / len(closed)
    by_product: dict[int, list[float]] = {}
    for snapshot in closed:
        by_product.setdefault(snapshot.target_id, []).append(snapshot.error or 0)
    return {
        "samples": len(closed),
        "mape": round(mape, 4),
        "accuracy": fc.clampi((1 - mape) * 100),
        "by_product": [
            {"product_id": pid, "samples": len(errors), "accuracy": fc.clampi((1 - sum(errors) / len(errors)) * 100)}
            for pid, errors in by_product.items()
        ],
        "evaluated_at": datetime.now().isoformat(timespec="seconds"),
    }
