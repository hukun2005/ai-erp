"""AI 现金流预测 v2：确定性 / 概率性 / 趋势三分层 + 三情景 + 可回溯准确率。

口径（对应任务书第四章）：
- A 类确定性资金：真实银行/现金余额（总账 1001/1002，无凭证时退回银行流水净额）。
  系统目前没有「发票到期日」「付款计划」模型，因此已开单但未到期/未收付的部分
  一律不进入 A 类，避免把预测当成已确定资金。
- B 类概率性资金：已有应收/应付余额，按「客户/供应商维度历史回款（付款）天数」
  推算到期日，并给出风险等级与置信度；同日不会把所有客户压到同一天。
- C 类趋势预测：近 90 天日均新签订单（销售）/ 采购额，按天均摊到预测区间，
  代表尚未发生的新增业务，不与 B 类的已开单应收应付重复计算。

三种情景只作用于 B/C 类，A 类永远不打折：
- 保守：回款推迟 20%、按 85% 回收；趋势收入 ×0.8，趋势支出 ×1.1
- 基准：按模型原值
- 乐观：回款提前 15%；趋势收入 ×1.2，趋势支出 ×1.0

所有数字来自业务单据与统计模型，不调用大模型；大模型只解释建议。
"""
from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Customer,
    OpeningBalance,
    Payment,
    PaymentAllocation,
    PredictionSnapshot,
    PurchaseOrder,
    PurchaseReturn,
    SalesOrder,
    SalesReturn,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from . import decision_center
from . import finance_calc as fc

MODEL_VERSION = "cashflow_v2_scope_scenario"
DEFAULT_COLLECTION_DAYS = 30
DEFAULT_PAYMENT_DAYS = 30
# 明细最多返回 200 条，避免大数据量下响应体失控；总额与分桶仍是全量口径
MAX_DETAIL_ITEMS = 200
AR_STATUS = ("confirmed", "completed")
AP_STATUS = ("received",)

# 情景假设集中在这里，前端展示的说明与计算使用同一份配置，不出现「看起来精确」的暗改系数
SCENARIOS: dict[str, dict] = {
    "conservative": {
        "label": "保守",
        "collection_delay": 1.2,
        "collection_haircut": 0.85,
        "payment_delay": 1.0,
        "trend_inflow": 0.8,
        "trend_outflow": 1.1,
        "assumption": "回款平均推迟 20% 且只按 85% 收回，新增销售按 80% 估算，采购支出按 110% 估算",
    },
    "base": {
        "label": "基准",
        "collection_delay": 1.0,
        "collection_haircut": 1.0,
        "payment_delay": 1.0,
        "trend_inflow": 1.0,
        "trend_outflow": 1.0,
        "assumption": "按历史客户回款天数与近 90 天日均业务量原值估算",
    },
    "optimistic": {
        "label": "乐观",
        "collection_delay": 0.85,
        "collection_haircut": 1.0,
        "payment_delay": 0.9,
        "trend_inflow": 1.2,
        "trend_outflow": 1.0,
        "assumption": "回款提前 15%、全额收回，新增销售按 120% 估算，采购支出按原值",
    },
}


# ---------------- 数据范围 ----------------
def _scope_customer_ids(db: Session, owner: str | None) -> set[int] | None:
    """own 范围下应收客户集合（客户归属决定可见性）；all 范围不限制。"""
    if not owner:
        return None
    return set(db.scalars(select(Customer.id).where(Customer.owner == owner)).all())


def _scope_supplier_ids(db: Session, owner: str | None) -> set[int] | None:
    """own 范围下供应商集合（由本人采购单反推）；all 范围不限制。"""
    if not owner:
        return None
    return set(
        db.scalars(
            select(PurchaseOrder.supplier_id).where(PurchaseOrder.created_by == owner).distinct()
        ).all()
    )


def _open_receivables(
    db: Session, today: date, customer_ids: set[int] | None
) -> list[dict]:
    """按销售订单逐单计算未收余额：金额 − 已核销收款 − 已确认退货 + 客户期初应收。

    按单据口径而不是客户汇总口径，才能真正做到「一张单只进一次预测」，
    并让账龄、预计回款日落在具体订单上。
    """
    customer_names = {int(cid): name for cid, name in db.execute(select(Customer.id, Customer.name)).all()}
    paid = {
        int(oid): float(amount or 0)
        for oid, amount in db.execute(
            select(PaymentAllocation.order_id, func.sum(PaymentAllocation.amount))
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(Payment.status == "posted")
            .group_by(PaymentAllocation.order_id)
        ).all()
    }
    returned = {
        int(oid): float(amount or 0)
        for oid, amount in db.execute(
            select(SalesReturn.order_id, func.sum(SalesReturn.total_amount))
            .where(SalesReturn.status == "confirmed")
            .group_by(SalesReturn.order_id)
        ).all()
    }
    rows = db.execute(
        select(
            SalesOrder.id,
            SalesOrder.order_no,
            SalesOrder.customer_id,
            SalesOrder.order_date,
            SalesOrder.total_amount,
        ).where(SalesOrder.status.in_(AR_STATUS))
    ).all()
    items: list[dict] = []
    for order_id, order_no, customer_id, order_date, total in rows:
        cid = int(customer_id)
        if customer_ids is not None and cid not in customer_ids:
            continue
        remaining = round(
            float(total or 0) - paid.get(int(order_id), 0.0) - returned.get(int(order_id), 0.0), 2
        )
        if remaining <= 0.005:
            continue
        order_day = order_date.date() if isinstance(order_date, datetime) else order_date
        items.append(
            {
                "customer_id": cid,
                "customer": customer_names.get(cid, f"客户{cid}"),
                "order_no": order_no,
                "order_date": order_day,
                "amount": fc.money(remaining),
                "age_days": max((today - order_day).days, 0),
                "source": "销售订单未收余额",
            }
        )
    # 期初应收没有单据，单独作为一条，账龄从期初日期计算
    for opening in db.scalars(
        select(OpeningBalance).where(OpeningBalance.partner_type == "customer")
    ).all():
        cid = int(opening.partner_id)
        if customer_ids is not None and cid not in customer_ids:
            continue
        if float(opening.amount or 0) <= 0.005:
            continue
        balance_day = (
            opening.balance_date.date()
            if isinstance(opening.balance_date, datetime)
            else opening.balance_date
        )
        items.append(
            {
                "customer_id": cid,
                "customer": customer_names.get(cid, f"客户{cid}"),
                "order_no": "期初应收",
                "order_date": balance_day,
                "amount": fc.money(opening.amount),
                "age_days": max((today - balance_day).days, 0),
                "source": "期初应收余额",
            }
        )
    return items


def _open_payables(db: Session, today: date, supplier_ids: set[int] | None) -> list[dict]:
    """按采购订单逐单计算未付余额：金额 − 已核销付款 − 已确认退货 + 供应商期初应付。"""
    from ..models import Supplier

    supplier_names = {
        int(sid): name for sid, name in db.execute(select(Supplier.id, Supplier.name)).all()
    }
    paid = {
        int(oid): float(amount or 0)
        for oid, amount in db.execute(
            select(SupplierPaymentAllocation.order_id, func.sum(SupplierPaymentAllocation.amount))
            .join(SupplierPayment, SupplierPayment.id == SupplierPaymentAllocation.payment_id)
            .where(SupplierPayment.status == "posted")
            .group_by(SupplierPaymentAllocation.order_id)
        ).all()
    }
    returned = {
        int(oid): float(amount or 0)
        for oid, amount in db.execute(
            select(PurchaseReturn.order_id, func.sum(PurchaseReturn.total_amount))
            .where(PurchaseReturn.status == "confirmed")
            .group_by(PurchaseReturn.order_id)
        ).all()
    }
    rows = db.execute(
        select(
            PurchaseOrder.id,
            PurchaseOrder.order_no,
            PurchaseOrder.supplier_id,
            PurchaseOrder.order_date,
            PurchaseOrder.total_amount,
        ).where(PurchaseOrder.status.in_(AP_STATUS))
    ).all()
    items: list[dict] = []
    for order_id, order_no, supplier_id, order_date, total in rows:
        sid = int(supplier_id)
        if supplier_ids is not None and sid not in supplier_ids:
            continue
        remaining = round(
            float(total or 0) - paid.get(int(order_id), 0.0) - returned.get(int(order_id), 0.0), 2
        )
        if remaining <= 0.005:
            continue
        order_day = order_date.date() if isinstance(order_date, datetime) else order_date
        items.append(
            {
                "supplier_id": sid,
                "supplier": supplier_names.get(sid, f"供应商{sid}"),
                "order_no": order_no,
                "order_date": order_day,
                "amount": fc.money(remaining),
                "age_days": max((today - order_day).days, 0),
                "source": "采购订单未付余额",
            }
        )
    for opening in db.scalars(
        select(OpeningBalance).where(OpeningBalance.partner_type == "supplier")
    ).all():
        sid = int(opening.partner_id)
        if supplier_ids is not None and sid not in supplier_ids:
            continue
        if float(opening.amount or 0) <= 0.005:
            continue
        balance_day = (
            opening.balance_date.date()
            if isinstance(opening.balance_date, datetime)
            else opening.balance_date
        )
        items.append(
            {
                "supplier_id": sid,
                "supplier": supplier_names.get(sid, f"供应商{sid}"),
                "order_no": "期初应付",
                "order_date": balance_day,
                "amount": fc.money(opening.amount),
                "age_days": max((today - balance_day).days, 0),
                "source": "期初应付余额",
            }
        )
    return items


# ---------------- 历史回款 / 付款模型 ----------------
def _profile(days: list[int]) -> dict:
    """把一组天数压成可解释的画像：样本数、均值、中位、离散度与置信度。"""
    if not days:
        return {"samples": 0, "avg_days": None, "median_days": None, "cv": None, "confidence": 0.2}
    avg = sum(days) / len(days)
    median = statistics.median(days)
    cv = (statistics.pstdev(days) / avg) if avg else 0.0
    confidence = 0.35 + min(len(days), 10) / 10 * 0.45 - min(cv, 1.5) * 0.2
    return {
        "samples": len(days),
        "avg_days": round(avg, 1),
        "median_days": round(float(median), 1),
        "cv": round(cv, 2),
        "confidence": round(max(0.15, min(confidence, 0.9)), 2),
    }


def collection_history(
    db: Session, customer_ids: set[int] | None = None
) -> dict[int, dict]:
    """按客户统计历史回款天数（收款日 − 下单日），用于回款概率模型。"""
    if customer_ids is not None and not customer_ids:
        return {}
    stmt = (
        select(SalesOrder.customer_id, Payment.pay_date, SalesOrder.order_date)
        .join(PaymentAllocation, PaymentAllocation.payment_id == Payment.id)
        .join(SalesOrder, SalesOrder.id == PaymentAllocation.order_id)
        .where(Payment.status == "posted")
    )
    if customer_ids is not None:
        stmt = stmt.where(SalesOrder.customer_id.in_(customer_ids))
    buckets: dict[int, list[int]] = {}
    for cid, pay_date, order_date in db.execute(stmt).all():
        if not pay_date or not order_date:
            continue
        delta = (pay_date.date() - order_date.date()).days
        if 0 <= delta <= 365:
            buckets.setdefault(int(cid), []).append(delta)
    return {cid: _profile(days) for cid, days in buckets.items()}


def payment_history(
    db: Session, supplier_ids: set[int] | None = None
) -> dict[int, dict]:
    """按供应商统计历史付款天数（付款日 − 下单日）。"""
    if supplier_ids is not None and not supplier_ids:
        return {}
    stmt = (
        select(PurchaseOrder.supplier_id, SupplierPayment.pay_date, PurchaseOrder.order_date)
        .join(
            SupplierPaymentAllocation,
            SupplierPaymentAllocation.payment_id == SupplierPayment.id,
        )
        .join(PurchaseOrder, PurchaseOrder.id == SupplierPaymentAllocation.order_id)
        .where(SupplierPayment.status == "posted")
    )
    if supplier_ids is not None:
        stmt = stmt.where(PurchaseOrder.supplier_id.in_(supplier_ids))
    buckets: dict[int, list[int]] = {}
    for sid, pay_date, order_date in db.execute(stmt).all():
        if not pay_date or not order_date:
            continue
        delta = (pay_date.date() - order_date.date()).days
        if 0 <= delta <= 365:
            buckets.setdefault(int(sid), []).append(delta)
    return {sid: _profile(days) for sid, days in buckets.items()}


def avg_collection_days(db: Session, owner: str | None = None) -> float:
    """全局回款周期均值（无客户历史时的回退口径）。"""
    history = collection_history(db, _scope_customer_ids(db, owner))
    values = [item["avg_days"] for item in history.values() if item["avg_days"] is not None]
    return round(sum(values) / len(values), 1) if values else DEFAULT_COLLECTION_DAYS


def avg_payment_days(db: Session, owner: str | None = None) -> float:
    history = payment_history(db, _scope_supplier_ids(db, owner))
    values = [item["avg_days"] for item in history.values() if item["avg_days"] is not None]
    return round(sum(values) / len(values), 1) if values else DEFAULT_PAYMENT_DAYS


# ---------------- B 类：概率性应收应付 ----------------
def _risk_level(age: int, cycle: float) -> str:
    if age > max(cycle * 2, 60):
        return "high"
    if age > cycle:
        return "medium"
    return "low"


def _b_inflows(
    db: Session, today: date, customer_ids: set[int] | None
) -> list[dict]:
    history = collection_history(db, customer_ids)
    fallback = DEFAULT_COLLECTION_DAYS
    if history:
        values = [item["median_days"] for item in history.values() if item["median_days"] is not None]
        fallback = round(sum(values) / len(values), 1) if values else fallback
    items: list[dict] = []
    for order in _open_receivables(db, today, customer_ids):
        profile = history.get(int(order["customer_id"])) or _profile([])
        cycle = profile["median_days"] or profile["avg_days"] or fallback
        age = int(order["age_days"])
        delay = max(int(round(cycle - age)), 0)
        due = today + timedelta(days=delay)
        items.append(
            {
                "class": "B",
                "direction": "in",
                "partner": order["customer"],
                "partner_id": order["customer_id"],
                "order_no": order["order_no"],
                "amount": order["amount"],
                "due_date": due.isoformat(),
                "delay_days": delay,
                "age_days": age,
                "risk_level": _risk_level(age, cycle),
                "confidence": profile["confidence"],
                "source": order["source"] + " + 客户历史回款",
                "basis": (
                    f"{order['order_no']} 未收 {order['amount']:,.2f}，账龄 {age} 天；"
                    f"该客户历史回款中位 {profile['median_days'] or '—'} 天、"
                    f"样本 {profile['samples']} 笔，预计 {due.isoformat()} 回款"
                ),
                "documents": [
                    {
                        "type": "sales_order",
                        "no": order["order_no"],
                        "id": order["customer_id"],
                        "name": order["customer"],
                    }
                ],
            }
        )
    return items


def _b_outflows(
    db: Session, today: date, supplier_ids: set[int] | None
) -> list[dict]:
    history = payment_history(db, supplier_ids)
    fallback = DEFAULT_PAYMENT_DAYS
    if history:
        values = [item["median_days"] for item in history.values() if item["median_days"] is not None]
        fallback = round(sum(values) / len(values), 1) if values else fallback
    items: list[dict] = []
    for order in _open_payables(db, today, supplier_ids):
        profile = history.get(int(order["supplier_id"])) or _profile([])
        cycle = profile["median_days"] or profile["avg_days"] or fallback
        age = int(order["age_days"])
        delay = max(int(round(cycle - age)), 0)
        due = today + timedelta(days=delay)
        items.append(
            {
                "class": "B",
                "direction": "out",
                "partner": order["supplier"],
                "partner_id": order["supplier_id"],
                "order_no": order["order_no"],
                "amount": order["amount"],
                "due_date": due.isoformat(),
                "delay_days": delay,
                "age_days": age,
                "risk_level": _risk_level(age, cycle),
                "confidence": profile["confidence"],
                "source": order["source"] + " + 供应商历史付款",
                "basis": (
                    f"{order['order_no']} 未付 {order['amount']:,.2f}，账龄 {age} 天；"
                    f"该供应商历史付款中位 {profile['median_days'] or '—'} 天、"
                    f"样本 {profile['samples']} 笔，预计 {due.isoformat()} 付款"
                ),
                "documents": [
                    {
                        "type": "purchase_order",
                        "no": order["order_no"],
                        "id": order["supplier_id"],
                        "name": order["supplier"],
                    }
                ],
            }
        )
    return items


# ---------------- C 类：趋势 ----------------
def _trend_rates(db: Session, today: date, owner: str | None, window: int = 90) -> dict:
    """近 N 天日均销售额与采购额，作为新增业务趋势；与已开单应收应付不重复。"""
    start = today - timedelta(days=window - 1)
    revenue, _ = decision_center._sales(db, start, today, owner)
    purchase, _ = decision_center._purchases(db, start, today, owner)
    return {
        "window_days": window,
        "daily_revenue": revenue / window,
        "daily_purchase": purchase / window,
        "revenue_total": revenue,
        "purchase_total": purchase,
    }


# ---------------- 预测构建 ----------------
def _bucket_size(horizon: int) -> int:
    if horizon <= 7:
        return 1
    if horizon <= 30:
        return 7
    return 15


def _build_scenario(
    today: date,
    horizon: int,
    opening: float,
    b_in: list[dict],
    b_out: list[dict],
    trend: dict,
    scenario: dict,
) -> dict:
    bucket_days = _bucket_size(horizon)
    daily_in = float(trend["daily_revenue"]) * scenario["trend_inflow"]
    daily_out = float(trend["daily_purchase"]) * scenario["trend_outflow"]

    buckets: list[dict] = []
    balance = opening
    cursor = 0
    while cursor < horizon:
        start = today + timedelta(days=cursor)
        span = min(bucket_days, horizon - cursor)
        end = start + timedelta(days=span - 1)

        b_inflow = 0.0
        for item in b_in:
            shifted = today + timedelta(days=round(item["delay_days"] * scenario["collection_delay"]))
            if start <= shifted <= end:
                b_inflow += item["amount"] * scenario["collection_haircut"]
        b_outflow = 0.0
        for item in b_out:
            shifted = today + timedelta(days=round(item["delay_days"] * scenario["payment_delay"]))
            if start <= shifted <= end:
                b_outflow += item["amount"]
        c_inflow = daily_in * span
        c_outflow = daily_out * span
        net = fc.money(b_inflow + c_inflow - b_outflow - c_outflow)
        balance = fc.money(balance + net)
        buckets.append(
            {
                "label": (
                    start.strftime("%m-%d")
                    if bucket_days == 1
                    else f"{start.strftime('%m-%d')}~{end.strftime('%m-%d')}"
                ),
                "start": start.isoformat(),
                "end": end.isoformat(),
                # 兼容旧前端字段：A 类已体现在期初余额，因此 confirmed 为 0
                "confirmed_inflow": 0.0,
                "estimated_inflow": fc.money(b_inflow + c_inflow),
                "confirmed_outflow": 0.0,
                "estimated_outflow": fc.money(b_outflow + c_outflow),
                "a_inflow": 0.0,
                "b_inflow": fc.money(b_inflow),
                "c_inflow": fc.money(c_inflow),
                "b_outflow": fc.money(b_outflow),
                "c_outflow": fc.money(c_outflow),
                "net": net,
                "closing_balance": balance,
            }
        )
        cursor += bucket_days

    total_in = sum(b["estimated_inflow"] for b in buckets)
    total_out = sum(b["estimated_outflow"] for b in buckets)
    min_balance = min((b["closing_balance"] for b in buckets), default=opening)
    gap_bucket = next((b for b in buckets if b["closing_balance"] < 0), None)
    return {
        "buckets": buckets,
        "summary": {
            "expected_inflow": fc.money(total_in),
            "expected_outflow": fc.money(total_out),
            "net": fc.money(total_in - total_out),
            "closing_balance": buckets[-1]["closing_balance"] if buckets else opening,
            "min_balance": min_balance,
            "gap_amount": fc.money(-min_balance) if min_balance < 0 else 0.0,
            "gap_date": gap_bucket["end"] if gap_bucket else None,
        },
    }


def forecast(
    db: Session, horizon: int = 30, today: date | None = None, owner: str | None = None
) -> dict:
    """按 7/30/90 天输出 A/B/C 分层 + 三情景滚动现金流预测。"""
    horizon = max(1, min(int(horizon), 365))
    today = today or date.today()
    if owner is None:
        cash = decision_center.cash_position(db)
    else:
        # 非财务范围拿不到企业资金余额，期初按 0 处理并在字段上明示
        cash = {"balance": 0.0, "source": "restricted", "label": "无企业资金余额查看权限"}

    customer_ids = _scope_customer_ids(db, owner)
    supplier_ids = _scope_supplier_ids(db, owner)
    b_in = _b_inflows(db, today, customer_ids)
    b_out = _b_outflows(db, today, supplier_ids)
    trend = _trend_rates(db, today, owner)

    scenarios = {
        key: {
            "label": cfg["label"],
            "assumption": cfg["assumption"],
            **_build_scenario(today, horizon, cash["balance"], b_in, b_out, trend, cfg),
        }
        for key, cfg in SCENARIOS.items()
    }
    base = scenarios["base"]

    b_inflow_total = sum(item["amount"] for item in b_in)
    b_outflow_total = sum(item["amount"] for item in b_out)
    c_inflow_total = fc.money(trend["daily_revenue"] * horizon)
    c_outflow_total = fc.money(trend["daily_purchase"] * horizon)
    confidences = [item["confidence"] for item in b_in + b_out]
    avg_confidence = round(sum(confidences) / len(confidences), 2) if confidences else 0.2

    return {
        "horizon_days": horizon,
        "model": MODEL_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "opening_balance": cash["balance"],
        "balance_source": cash["source"],
        "balance_label": cash["label"],
        "data_scope": "全部数据" if owner is None else "仅本人负责的数据",
        "certainty": {
            "A": {
                "label": "确定性资金",
                "inflow": cash["balance"],
                "outflow": 0.0,
                "items": 1 if owner is None else 0,
                "note": "真实银行/现金余额；系统暂无发票到期日与付款计划模型，已开单未收付一律不计入 A 类",
            },
            "B": {
                "label": "概率性资金",
                "inflow": fc.money(b_inflow_total),
                "outflow": fc.money(b_outflow_total),
                "items": len(b_in) + len(b_out),
                "avg_confidence": avg_confidence,
                "note": "应收应付按客户/供应商历史回款付款天数推算，含风险等级与置信度",
            },
            "C": {
                "label": "趋势预测",
                "inflow": c_inflow_total,
                "outflow": c_outflow_total,
                "items": 2,
                "window_days": trend["window_days"],
                "note": "按近 90 天日均新签订单与采购估算，与 B 类已开单金额不重复",
            },
        },
        "scenarios": scenarios,
        # 以下字段保持与 v1 前端兼容，取基准情景
        "buckets": base["buckets"],
        "summary": base["summary"],
        "inflows": sorted(b_in, key=lambda item: item["due_date"])[:MAX_DETAIL_ITEMS]
        + [
            {
                "class": "C",
                "direction": "in",
                "partner": "趋势销售",
                "amount": c_inflow_total,
                "due_date": (today + timedelta(days=horizon)).isoformat(),
                "risk_level": "medium",
                "confidence": 0.3,
                "source": "近 90 天日均销售额",
                "basis": f"近 {trend['window_days']} 天日均销售 "
                f"{trend['daily_revenue']:,.2f}，按 {horizon} 天均摊（新增业务，不含 B 类已开单应收）",
                "documents": [],
            }
        ],
        "outflows": sorted(b_out, key=lambda item: item["due_date"])[:MAX_DETAIL_ITEMS]
        + [
            {
                "class": "C",
                "direction": "out",
                "partner": "趋势采购",
                "amount": c_outflow_total,
                "due_date": (today + timedelta(days=horizon)).isoformat(),
                "risk_level": "medium",
                "confidence": 0.3,
                "source": "近 90 天日均采购额",
                "basis": f"近 {trend['window_days']} 天日均采购 "
                f"{trend['daily_purchase']:,.2f}，按 {horizon} 天均摊（新增业务，不含 B 类已开单应付）",
                "documents": [],
            }
        ],
        "assumptions": {
            "collection_cycle_days": avg_collection_days(db, owner),
            "payment_cycle_days": avg_payment_days(db, owner),
            "trend_window_days": trend["window_days"],
            "daily_revenue": round(trend["daily_revenue"], 2),
            "daily_purchase": round(trend["daily_purchase"], 2),
            "data_scope": "全部数据" if owner is None else "仅本人负责的数据",
            "scenarios": {key: cfg["assumption"] for key, cfg in SCENARIOS.items()},
        },
        "certainty_note": (
            "A 类 confirmed 是真实资金余额；B 类 estimated 为按历史回款/付款天数推算的概率性资金；"
            "C 类 forecast 为趋势估算的新增业务。预测余额不得当作实际余额，也不能触发付款或入账。"
        ),
        "item_count": {"inflows": len(b_in), "outflows": len(b_out)},
        "items_truncated": len(b_in) > MAX_DETAIL_ITEMS or len(b_out) > MAX_DETAIL_ITEMS,
    }


# ---------------- 预测留痕与准确率 ----------------
def record_forecast(
    db: Session, horizon: int = 30, today: date | None = None, owner: str | None = None
) -> PredictionSnapshot:
    """保存一次基准情景预测，到期后用真实资金余额回填误差。"""
    today = today or date.today()
    data = forecast(db, horizon, today, owner)
    detail = {
        "scenarios": {key: value["summary"] for key, value in data["scenarios"].items()},
        "certainty": data["certainty"],
        "balance_source": data["balance_source"],
        "opening_balance": data["opening_balance"],
    }
    snapshot = PredictionSnapshot(
        kind="cashflow",
        target_type="cashflow",
        target_id=0,
        model=MODEL_VERSION,
        owner=owner or "",
        horizon_days=horizon,
        period_start=datetime.combine(today, datetime.min.time()),
        period_end=datetime.combine(today + timedelta(days=horizon), datetime.min.time()),
        predicted=data["scenarios"]["base"]["summary"]["closing_balance"],
        data_days=horizon,
        confidence=data["certainty"]["B"]["avg_confidence"],
        detail=json.dumps(detail, ensure_ascii=False),
    )
    db.add(snapshot)
    db.commit()
    db.refresh(snapshot)
    return snapshot


def evaluate_forecasts(
    db: Session, today: date | None = None, owner: str | None = None
) -> dict:
    """回填已结束周期的现金流预测误差，未结束的周期绝不参与统计。"""
    today = today or date.today()
    pending_stmt = select(PredictionSnapshot).where(
        PredictionSnapshot.kind == "cashflow",
        PredictionSnapshot.actual == None,  # noqa: E711
        PredictionSnapshot.period_end <= datetime.combine(today, datetime.max.time()),
    )
    if owner:
        pending_stmt = pending_stmt.where(PredictionSnapshot.owner == owner)
    pending = db.scalars(pending_stmt).all()
    actual_balance = decision_center.cash_position(db)["balance"]
    skipped = 0
    for snapshot in pending:
        if snapshot.owner:
            # 范围受限的预测无法拿到企业真实余额，保留未回填并标记，不伪造实际值
            skipped += 1
            continue
        snapshot.actual = float(actual_balance)
        denominator = max(abs(snapshot.predicted), abs(float(actual_balance)), 1.0)
        snapshot.error = round(abs(snapshot.predicted - float(actual_balance)) / denominator, 4)
    db.commit()

    closed_stmt = select(PredictionSnapshot).where(
        PredictionSnapshot.kind == "cashflow",
        PredictionSnapshot.actual != None,  # noqa: E711
    )
    if owner:
        closed_stmt = closed_stmt.where(PredictionSnapshot.owner == owner)
    closed = db.scalars(closed_stmt).all()
    if not closed:
        return {
            "samples": 0,
            "accuracy": None,
            "skipped_scope_limited": skipped,
            "note": "还没有到期的现金流预测，暂时无法评估准确率（未结束周期不参与统计）",
        }

    mape = sum(snapshot.error or 0 for snapshot in closed) / len(closed)
    by_horizon: dict[int, list[float]] = {}
    for snapshot in closed:
        by_horizon.setdefault(snapshot.horizon_days, []).append(snapshot.error or 0)
    return {
        "samples": len(closed),
        "mape": round(mape, 4),
        "accuracy": fc.clampi((1 - mape) * 100),
        "skipped_scope_limited": skipped,
        "by_horizon": [
            {
                "horizon_days": horizon,
                "samples": len(errors),
                "accuracy": fc.clampi((1 - sum(errors) / len(errors)) * 100),
            }
            for horizon, errors in sorted(by_horizon.items())
        ],
        "note": "误差 = |预测期末余额 − 实际资金余额| / max(|预测|, |实际|, 1)；只统计已结束周期",
        "evaluated_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------- 风险预警 ----------------
def _net_cash(db: Session, start: date, end: date, owner: str | None = None) -> dict:
    pay_stmt = select(func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.status == "posted",
        func.date(Payment.pay_date) >= start.isoformat(),
        func.date(Payment.pay_date) <= end.isoformat(),
    )
    out_stmt = select(func.coalesce(func.sum(SupplierPayment.amount), 0)).where(
        SupplierPayment.status == "posted",
        func.date(SupplierPayment.pay_date) >= start.isoformat(),
        func.date(SupplierPayment.pay_date) <= end.isoformat(),
    )
    if owner:
        pay_stmt = pay_stmt.where(Payment.created_by == owner)
        out_stmt = out_stmt.where(SupplierPayment.created_by == owner)
    inflow = db.scalar(pay_stmt) or 0
    outflow = db.scalar(out_stmt) or 0
    return {
        "inflow": fc.money(inflow),
        "outflow": fc.money(outflow),
        "net": fc.money(float(inflow) - float(outflow)),
    }


def risks(db: Session, today: date | None = None, owner: str | None = None) -> list[dict]:
    """资金风险预警：7/30/90 天缺口、大额逾期、应付集中、现金流恶化、采购超资金。"""
    today = today or date.today()
    result: list[dict] = []

    for horizon in (7, 30, 90):
        data = forecast(db, horizon, today, owner)
        summary = data["summary"]
        if summary["gap_amount"] <= 0:
            continue
        result.append(
            {
                "type": f"cash_gap_{horizon}d",
                "title": f"未来 {horizon} 天可能出现资金缺口",
                "level": "high" if horizon <= 30 else "medium",
                "expected_date": summary["gap_date"],
                "amount": summary["gap_amount"],
                "source": f"现金流预测（{horizon} 天，基准情景）",
                "documents": [
                    item for item in data["outflows"] if item["class"] == "B"
                ][:5],
                "evidence": [
                    f"当前资金 {data['opening_balance']:,.2f}",
                    f"B 类预计回款 {data['certainty']['B']['inflow']:,.2f}",
                    f"B 类预计付款 {data['certainty']['B']['outflow']:,.2f}",
                    f"C 类趋势净额 {data['certainty']['C']['inflow'] - data['certainty']['C']['outflow']:,.2f}",
                    f"最低余额 {summary['min_balance']:,.2f}",
                ],
                "suggestion": "优先催收高风险应收，与供应商协商分批付款；缺口部分提前安排融资",
            }
        )

    customer_ids = _scope_customer_ids(db, owner)
    overdue_map: dict[int, dict] = {}
    for order in _open_receivables(db, today, customer_ids):
        if int(order["age_days"]) <= 30:
            continue
        bucket = overdue_map.setdefault(
            int(order["customer_id"]),
            {"customer_id": order["customer_id"], "customer": order["customer"], "balance": 0.0,
             "age_days": 0, "orders": []},
        )
        bucket["balance"] = round(bucket["balance"] + float(order["amount"]), 2)
        bucket["age_days"] = max(bucket["age_days"], int(order["age_days"]))
        bucket["orders"].append(order["order_no"])
    overdue = sorted(overdue_map.values(), key=lambda item: item["balance"], reverse=True)
    if overdue:
        amount = sum(item["balance"] for item in overdue)
        top = overdue[0]
        result.append(
            {
                "type": "receivable_delay",
                "title": f"{len(overdue)} 个客户回款延迟",
                "level": "high" if any(int(i.get("age_days") or 0) > 60 for i in overdue) else "medium",
                "expected_date": today.isoformat(),
                "amount": fc.money(amount),
                "source": "未结销售订单账龄",
                "documents": [
                    {
                        "type": "customer",
                        "id": item.get("customer_id"),
                        "name": item["customer"],
                        "orders": item["orders"][:5],
                        "age_days": item.get("age_days"),
                    }
                    for item in overdue[:5]
                ],
                "evidence": [
                    f"逾期客户数：{len(overdue)}",
                    f"逾期应收合计：{amount:,.2f}",
                    f"最大逾期客户：{top['customer']}（{top['balance']:,.2f}，账龄 {top.get('age_days')} 天）",
                ],
                "suggestion": "按账龄从长到短安排催收，对超 60 天客户暂停新订单发货",
            }
        )

    base_forecast = forecast(db, 30, today, owner)
    outflows = [item for item in base_forecast["outflows"] if item["class"] == "B"]
    if len(outflows) > 1:
        total = sum(item["amount"] for item in outflows) or 1
        top = max(outflows, key=lambda item: item["amount"])
        share = top["amount"] / total
        if share >= 0.4:
            result.append(
                {
                    "type": "payable_concentration",
                    "title": "大额应付集中到期",
                    "level": "medium",
                    "expected_date": top["due_date"],
                    "amount": top["amount"],
                    "source": "应付账龄 + 供应商历史付款",
                    "documents": top.get("documents", []),
                    "evidence": [
                        f"最大应付对象：{top['partner']}",
                        f"金额：{top['amount']:,.2f}",
                        f"占预计付款 {share * 100:.0f}%",
                    ],
                    "suggestion": "与主要供应商协商账期，避免单日资金集中支出",
                }
            )

    last30_start = today - timedelta(days=29)
    prev30_start = today - timedelta(days=59)
    prev30_end = today - timedelta(days=30)
    last = _net_cash(db, last30_start, today, owner)
    prev = _net_cash(db, prev30_start, prev30_end, owner)
    if prev["net"] > 0 and last["net"] < prev["net"] * 0.7:
        result.append(
            {
                "type": "cashflow_deterioration",
                "title": "经营性现金流持续恶化",
                "level": "medium",
                "expected_date": today.isoformat(),
                "amount": fc.money(prev["net"] - last["net"]),
                "source": "近 60 天实际收付款",
                "documents": [],
                "evidence": [
                    f"近 30 天净现金流：{last['net']:,.2f}",
                    f"前 30 天净现金流：{prev['net']:,.2f}",
                    f"变化：{fc.growth_percent(last['net'], prev['net']):.1f}%",
                ],
                "suggestion": "复核采购节奏与回款政策，优先保证现金流入",
            }
        )

    purchase_30, _ = decision_center._purchases(db, last30_start, today, owner)
    if owner is None and base_forecast["balance_source"] != "restricted":
        cash_balance = base_forecast["opening_balance"]
        if purchase_30 > cash_balance > 0:
            result.append(
                {
                    "type": "purchase_over_cash",
                    "title": "近 30 天采购支出超过账面资金",
                    "level": "high",
                    "expected_date": today.isoformat(),
                    "amount": fc.money(purchase_30 - cash_balance),
                    "source": "采购订单 + 资金余额",
                    "documents": [],
                    "evidence": [
                        f"近 30 天采购：{purchase_30:,.2f}",
                        f"当前资金：{cash_balance:,.2f}（{base_forecast['balance_label']}）",
                    ],
                    "suggestion": "复核采购计划与在途库存，避免重复采购占用资金",
                }
            )
    return result


def suggestions(db: Session, today: date | None = None, owner: str | None = None) -> list[dict]:
    """资金管理建议：只生成建议，不执行任何付款或转账。"""
    today = today or date.today()
    advice: list[dict] = []
    data = forecast(db, 30, today, owner)

    b_items = sorted(
        (item for item in data["inflows"] if item["class"] == "B"),
        key=lambda item: item.get("age_days", 0),
        reverse=True,
    )
    for item in b_items[:3]:
        if int(item.get("age_days") or 0) <= 30:
            continue
        advice.append(
            {
                "type": "collection",
                "title": f"优先催收：{item['partner']}",
                "detail": f"应收 {item['amount']:,.2f}，账龄 {item['age_days']} 天，"
                f"风险 {item['risk_level']}，预计 {item['due_date']} 回款；"
                "建议本周发送对账单并电话确认付款时间",
                "impact_amount": item["amount"],
            }
        )

    base_gap = data["summary"]["gap_amount"]
    conservative_gap = data["scenarios"]["conservative"]["summary"]["gap_amount"]
    if base_gap > 0 or conservative_gap > 0:
        advice.append(
            {
                "type": "payment_priority",
                "title": "资金缺口应对方案",
                "detail": "按「供应商重要性 + 逾期成本」排序付款：先付关键供应商与即将逾期款项，"
                "其余协商延期；同时加快应收催收。"
                f"基准情景缺口 {base_gap:,.2f}，保守情景缺口 {conservative_gap:,.2f}",
                "impact_amount": max(base_gap, conservative_gap),
            }
        )
    if not advice:
        advice.append(
            {
                "type": "healthy",
                "title": "资金状况暂无明显风险",
                "detail": "保持现有回款与付款节奏，继续关注 30 天预测余额与保守情景",
                "impact_amount": 0.0,
            }
        )
    return advice
