"""AI 现金流预测与资金风险预警。

口径（对应任务书第五章）：
- 当前实际资金：总账 1001/1002 余额，没有凭证时退回银行流水净额；
- 已确认收付款：已有订单、按历史回款/付款周期推算的到期日；
- 预计收付款：超出历史周期仍未结清的部分，单独标记为「预计」；
- 预测资金：以上三部分滚动后的余额，永远不当作实际余额展示。

所有数字来自应收应付与历史收付款，不调用大模型。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Customer,
    Payment,
    PaymentAllocation,
    PurchaseOrder,
    SalesOrder,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from . import payables as ap_service, receivables as ar_service
from . import decision_center
from . import finance_calc as fc

DEFAULT_COLLECTION_DAYS = 30
DEFAULT_PAYMENT_DAYS = 30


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


def avg_collection_days(db: Session, owner: str | None = None) -> float:
    stmt = (
        select(Payment.pay_date, SalesOrder.order_date)
        .join(PaymentAllocation, PaymentAllocation.payment_id == Payment.id)
        .join(SalesOrder, SalesOrder.id == PaymentAllocation.order_id)
        .where(Payment.status == "posted")
    )
    if owner:
        stmt = stmt.where(Payment.created_by == owner)
    rows = db.execute(stmt).all()
    days = []
    for pay_date, order_date in rows:
        if not pay_date or not order_date:
            continue
        delta = (pay_date.date() - order_date.date()).days
        if 0 <= delta <= 365:
            days.append(delta)
    return round(sum(days) / len(days), 1) if days else DEFAULT_COLLECTION_DAYS


def avg_payment_days(db: Session, owner: str | None = None) -> float:
    stmt = (
        select(SupplierPayment.pay_date, PurchaseOrder.order_date)
        .join(
            SupplierPaymentAllocation,
            SupplierPaymentAllocation.payment_id == SupplierPayment.id,
        )
        .join(PurchaseOrder, PurchaseOrder.id == SupplierPaymentAllocation.order_id)
        .where(SupplierPayment.status == "posted")
    )
    if owner:
        stmt = stmt.where(SupplierPayment.created_by == owner)
    rows = db.execute(stmt).all()
    days = []
    for pay_date, order_date in rows:
        if not pay_date or not order_date:
            continue
        delta = (pay_date.date() - order_date.date()).days
        if 0 <= delta <= 365:
            days.append(delta)
    return round(sum(days) / len(days), 1) if days else DEFAULT_PAYMENT_DAYS


def _due_items(
    db: Session, horizon: int, today: date, owner: str | None = None
) -> tuple[list[dict], list[dict]]:
    """把应收应付换算成到期日与金额，区分周期内（已确认）与周期外（预计）。"""
    collect_cycle = avg_collection_days(db, owner)
    pay_cycle = avg_payment_days(db, owner)
    horizon_end = today + timedelta(days=horizon)
    customer_ids = _scope_customer_ids(db, owner)
    supplier_ids = _scope_supplier_ids(db, owner)
    scope_note = "" if owner is None else "（仅本人负责的数据）"

    inflows: list[dict] = []
    for item in ar_service.customer_receivables(db):
        if customer_ids is not None and int(item.get("customer_id") or 0) not in customer_ids:
            continue
        age = int(item.get("age_days") or 0)
        remaining = max(int(collect_cycle - age), 0)
        due = today + timedelta(days=remaining)
        inflows.append(
            {
                "partner": item["customer"],
                "partner_id": item.get("customer_id"),
                "amount": fc.money(item["balance"]),
                "due_date": due.isoformat(),
                "confirmed": due <= horizon_end,
                "age_days": age,
                "basis": f"应收账龄 {age} 天，历史平均回款周期 {collect_cycle} 天{scope_note}",
            }
        )

    outflows: list[dict] = []
    for item in ap_service.supplier_payables(db):
        if supplier_ids is not None and int(item.get("supplier_id") or 0) not in supplier_ids:
            continue
        age = int(item.get("age_days") or 0)
        remaining = max(int(pay_cycle - age), 0)
        due = today + timedelta(days=remaining)
        outflows.append(
            {
                "partner": item["supplier"],
                "partner_id": item.get("supplier_id"),
                "amount": fc.money(item["balance"]),
                "due_date": due.isoformat(),
                "confirmed": due <= horizon_end,
                "age_days": age,
                "basis": f"应付账龄 {age} 天，历史平均付款周期 {pay_cycle} 天{scope_note}",
            }
        )
    return inflows, outflows


def forecast(
    db: Session, horizon: int = 30, today: date | None = None, owner: str | None = None
) -> dict:
    """按 7/30/90 天输出滚动现金流预测。

    owner 非空时只统计本人负责的应收应付，并且**不返回企业银行余额**：
    非财务范围用户拿不到公司资金余额，预测只能基于自己范围内的往来。
    """
    horizon = max(1, min(int(horizon), 365))
    today = today or date.today()
    if owner is None:
        cash = decision_center.cash_position(db)
    else:
        cash = {"balance": 0.0, "source": "restricted", "label": "无企业资金余额查看权限"}
    inflows, outflows = _due_items(db, horizon, today, owner)

    # 分桶：7 天按天、30 天按周、90 天按半月，避免前端出现上百个柱子
    if horizon <= 7:
        bucket_days = 1
    elif horizon <= 30:
        bucket_days = 7
    else:
        bucket_days = 15

    buckets: list[dict] = []
    balance = cash["balance"]
    cursor = 0
    while cursor < horizon:
        start = today + timedelta(days=cursor)
        end = min(today + timedelta(days=cursor + bucket_days - 1), today + timedelta(days=horizon - 1))
        confirmed_in = sum(
            item["amount"]
            for item in inflows
            if item["confirmed"] and start.isoformat() <= item["due_date"] <= end.isoformat()
        )
        estimated_in = sum(
            item["amount"]
            for item in inflows
            if not item["confirmed"] and start.isoformat() <= item["due_date"] <= end.isoformat()
        )
        confirmed_out = sum(
            item["amount"]
            for item in outflows
            if item["confirmed"] and start.isoformat() <= item["due_date"] <= end.isoformat()
        )
        estimated_out = sum(
            item["amount"]
            for item in outflows
            if not item["confirmed"] and start.isoformat() <= item["due_date"] <= end.isoformat()
        )
        net = fc.money(confirmed_in + estimated_in - confirmed_out - estimated_out)
        balance = fc.money(balance + net)
        buckets.append(
            {
                "label": start.strftime("%m-%d") if bucket_days == 1 else f"{start.strftime('%m-%d')}~{end.strftime('%m-%d')}",
                "start": start.isoformat(),
                "end": end.isoformat(),
                "confirmed_inflow": fc.money(confirmed_in),
                "estimated_inflow": fc.money(estimated_in),
                "confirmed_outflow": fc.money(confirmed_out),
                "estimated_outflow": fc.money(estimated_out),
                "net": net,
                "closing_balance": balance,
            }
        )
        cursor += bucket_days

    min_balance = min((b["closing_balance"] for b in buckets), default=cash["balance"])
    gap_bucket = next((b for b in buckets if b["closing_balance"] < 0), None)
    total_in = sum(item["amount"] for item in inflows)
    total_out = sum(item["amount"] for item in outflows)
    return {
        "horizon_days": horizon,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "opening_balance": cash["balance"],
        "balance_source": cash["source"],
        "balance_label": cash["label"],
        "buckets": buckets,
        "summary": {
            "expected_inflow": fc.money(total_in),
            "expected_outflow": fc.money(total_out),
            "net": fc.money(total_in - total_out),
            "closing_balance": buckets[-1]["closing_balance"] if buckets else cash["balance"],
            "min_balance": min_balance,
            "gap_amount": fc.money(-min_balance) if min_balance < 0 else 0.0,
            "gap_date": gap_bucket["end"] if gap_bucket else None,
        },
        "inflows": sorted(inflows, key=lambda item: item["due_date"]),
        "outflows": sorted(outflows, key=lambda item: item["due_date"]),
        "assumptions": {
            "collection_cycle_days": avg_collection_days(db, owner),
            "payment_cycle_days": avg_payment_days(db, owner),
            "data_scope": "全部数据" if owner is None else "仅本人负责的数据",
        },
        "certainty_note": "当前余额为实际资金；confirmed 为预测期内已确认到期，estimated 为超出历史周期的预计部分；"
        "预测余额不得当作实际余额使用，也不能直接触发付款。",
    }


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
    """资金风险预警：每项都给出预计时间、金额、依据与建议。"""
    today = today or date.today()
    result: list[dict] = []
    forecast_30 = forecast(db, 30, today, owner)
    summary = forecast_30["summary"]
    if summary["gap_amount"] > 0:
        result.append(
            {
                "type": "cash_gap",
                "title": "未来 30 天可能出现资金缺口",
                "level": "high",
                "expected_date": summary["gap_date"],
                "amount": summary["gap_amount"],
                "evidence": [
                    f"当前资金 {forecast_30['opening_balance']:,.2f}",
                    f"预计回款 {summary['expected_inflow']:,.2f}",
                    f"预计付款 {summary['expected_outflow']:,.2f}",
                    f"最低余额 {summary['min_balance']:,.2f}",
                ],
                "suggestion": "优先催收逾期应收，与供应商协商分批付款；缺口部分提前安排融资",
            }
        )

    customer_ids = _scope_customer_ids(db, owner)
    ar_items = [
        item
        for item in ar_service.customer_receivables(db)
        if customer_ids is None or int(item.get("customer_id") or 0) in customer_ids
    ]
    overdue = [item for item in ar_items if int(item.get("age_days") or 0) > 30]
    if overdue:
        amount = sum(item["balance"] for item in overdue)
        result.append(
            {
                "type": "receivable_delay",
                "title": f"{len(overdue)} 个客户回款延迟",
                "level": "high" if any(int(i.get("age_days") or 0) > 60 for i in overdue) else "medium",
                "expected_date": today.isoformat(),
                "amount": fc.money(amount),
                "evidence": [
                    f"逾期客户数：{len(overdue)}",
                    f"逾期应收合计：{amount:,.2f}",
                    "最长账龄：" + f"{max(int(i.get('age_days') or 0) for i in overdue)} 天",
                ],
                "suggestion": "按账龄从长到短安排催收，对超 60 天客户暂停新订单发货",
            }
        )

    outflows = forecast_30["outflows"]
    if outflows:
        total = sum(item["amount"] for item in outflows) or 1
        top = max(outflows, key=lambda item: item["amount"])
        share = top["amount"] / total
        if share >= 0.4 and len(outflows) > 1:
            result.append(
                {
                    "type": "payable_concentration",
                    "title": "大额应付集中到期",
                    "level": "medium",
                    "expected_date": top["due_date"],
                    "amount": top["amount"],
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
                "evidence": [
                    f"近 30 天净现金流：{last['net']:,.2f}",
                    f"前 30 天净现金流：{prev['net']:,.2f}",
                    f"变化：{fc.growth_percent(last['net'], prev['net']):.1f}%",
                ],
                "suggestion": "复核采购节奏与回款政策，优先保证现金流入",
            }
        )

    purchase_30, _ = decision_center._purchases(db, last30_start, today, owner)
    purchase_prev, _ = decision_center._purchases(db, prev30_start, prev30_end, owner)
    if purchase_prev > 0 and purchase_30 > purchase_prev * 1.3:
        result.append(
            {
                "type": "purchase_over_budget",
                "title": "采购支出明显高于上期",
                "level": "medium",
                "expected_date": today.isoformat(),
                "amount": fc.money(purchase_30 - purchase_prev),
                "evidence": [
                    f"近 30 天采购：{purchase_30:,.2f}",
                    f"前 30 天采购：{purchase_prev:,.2f}",
                ],
                "suggestion": "核对采购计划与在途库存，避免重复采购占用资金",
            }
        )
    return result


def suggestions(db: Session, today: date | None = None, owner: str | None = None) -> list[dict]:
    """资金管理建议：只生成建议，不执行任何付款或转账。"""
    today = today or date.today()
    advice: list[dict] = []
    customer_ids = _scope_customer_ids(db, owner)
    ar_items = sorted(
        (
            item
            for item in ar_service.customer_receivables(db)
            if customer_ids is None or int(item.get("customer_id") or 0) in customer_ids
        ),
        key=lambda item: item.get("age_days", 0),
        reverse=True,
    )
    for item in ar_items[:3]:
        if int(item.get("age_days") or 0) <= 30:
            continue
        advice.append(
            {
                "type": "collection",
                "title": f"优先催收：{item['customer']}",
                "detail": f"应收 {item['balance']:,.2f}，账龄 {item['age_days']} 天；"
                "建议本周发送对账单并电话确认付款时间",
                "impact_amount": fc.money(item["balance"]),
            }
        )
    forecast_30 = forecast(db, 30, today, owner)
    if forecast_30["summary"]["gap_amount"] > 0:
        advice.append(
            {
                "type": "payment_priority",
                "title": "资金缺口应对方案",
                "detail": "按「供应商重要性 + 逾期成本」排序付款：先付关键供应商与即将逾期款项，"
                "其余协商延期；同时加快应收催收",
                "impact_amount": forecast_30["summary"]["gap_amount"],
            }
        )
    if not advice:
        advice.append(
            {
                "type": "healthy",
                "title": "资金状况暂无明显风险",
                "detail": "保持现有回款与付款节奏，继续关注 30 天预测余额",
                "impact_amount": 0.0,
            }
        )
    return advice
