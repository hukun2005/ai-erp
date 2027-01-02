"""AI 经营决策中心：经营指标、健康评分、异常检测与每日经营报告。

设计原则（对应任务书第四章）：
1. 指标全部来自真实业务表，不依赖大模型；
2. 评分是明确的规则公式，可解释、可追溯，不允许模型随意生成分数；
3. 数据不足时返回「数据不足」，不编造结论；
4. 金额统一走 finance_calc，与应收应付、财务报表口径一致；
5. 所有查询接受 owner（数据范围）与 include_finance（字段级财务权限）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import (
    BankStatement,
    Customer,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
    Voucher,
    VoucherLine,
)
from . import analytics, payables as ap_service, receivables as ar_service
from . import finance_calc as fc

VALID_SALES = analytics.VALID_SALES_STATUS
PURCHASE_STATUS = ("received", "ordered")

RANGE_CHOICES: dict[str, str] = {
    "today": "今日",
    "7d": "最近 7 天",
    "30d": "最近 30 天",
    "90d": "最近 90 天",
    "month": "本月",
    "quarter": "本季度",
    "year": "本年度",
    "custom": "自定义",
}


# ---------------- 时间区间 ----------------
def resolve_range(
    range_key: str = "30d",
    start: str | date | None = None,
    end: str | date | None = None,
    today: date | None = None,
) -> tuple[date, date]:
    """把前端选择的区间解析成闭区间 (start, end)。"""
    today = today or date.today()
    key = range_key or "30d"
    if key == "custom":
        start_date = _parse_date(start) or today
        end_date = _parse_date(end) or today
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        return start_date, end_date
    if key == "today":
        return today, today
    if key == "7d":
        return today - timedelta(days=6), today
    if key == "90d":
        return today - timedelta(days=89), today
    if key == "month":
        return today.replace(day=1), today
    if key == "quarter":
        quarter_start_month = (today.month - 1) // 3 * 3 + 1
        return today.replace(month=quarter_start_month, day=1), today
    if key == "year":
        return today.replace(month=1, day=1), today
    return today - timedelta(days=29), today


def _parse_date(value) -> date | None:
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _shift(start: date, end: date) -> tuple[date, date]:
    """取等长的上一周期，用于环比。"""
    span = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    return prev_end - timedelta(days=span - 1), prev_end


def _date_between(column, start: date, end: date):
    return (func.date(column) >= start.isoformat()) & (func.date(column) <= end.isoformat())


# ---------------- 核心指标 ----------------
def _sales(db: Session, start: date, end: date, owner: str | None) -> tuple[float, int]:
    stmt = select(
        func.coalesce(func.sum(SalesOrder.total_amount), 0),
        func.count(SalesOrder.id),
    ).where(SalesOrder.status.in_(VALID_SALES), _date_between(SalesOrder.order_date, start, end))
    if owner:
        stmt = stmt.where(SalesOrder.created_by == owner)
    amount, count = db.execute(stmt).one()
    return fc.money(amount), int(count or 0)


def _purchases(db: Session, start: date, end: date, owner: str | None) -> tuple[float, int]:
    stmt = select(
        func.coalesce(func.sum(PurchaseOrder.total_amount), 0),
        func.count(PurchaseOrder.id),
    ).where(
        PurchaseOrder.status.in_(PURCHASE_STATUS),
        _date_between(PurchaseOrder.order_date, start, end),
    )
    if owner:
        stmt = stmt.where(PurchaseOrder.created_by == owner)
    amount, count = db.execute(stmt).one()
    return fc.money(amount), int(count or 0)


def _sales_cost(db: Session, start: date, end: date, owner: str | None) -> float:
    """销货成本：数量 × 移动加权成本（缺失回退成本价）。"""
    stmt = (
        select(
            SalesOrderItem.quantity,
            Product.avg_cost,
            Product.cost_price,
        )
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .join(Product, Product.id == SalesOrderItem.product_id)
        .where(SalesOrder.status.in_(VALID_SALES), _date_between(SalesOrder.order_date, start, end))
    )
    if owner:
        stmt = stmt.where(SalesOrder.created_by == owner)
    total = 0.0
    for quantity, avg_cost, cost_price in db.execute(stmt).all():
        unit_cost = float(avg_cost or 0) or float(cost_price or 0)
        total += float(quantity or 0) * unit_cost
    return fc.money(total)


def inventory_value(db: Session) -> float:
    total = 0.0
    for avg_cost, cost_price, stock_qty in db.execute(
        select(Product.avg_cost, Product.cost_price, Product.stock_qty).where(
            Product.is_active == True  # noqa: E712
        )
    ).all():
        unit_cost = float(avg_cost or 0) or float(cost_price or 0)
        total += unit_cost * float(stock_qty or 0)
    return fc.money(total)


def cash_position(db: Session) -> dict:
    """当前资金：优先取总账现金/银行存款余额，没有凭证时退回银行流水净额。"""
    rows = db.execute(
        select(
            func.coalesce(func.sum(VoucherLine.debit - VoucherLine.credit), 0),
        )
        .join(Voucher, Voucher.id == VoucherLine.voucher_id)
        .where(
            Voucher.status == "posted",
            VoucherLine.account_code.in_(("1001", "1002")),
        )
    ).one()
    gl_balance = fc.money(rows[0] or 0)
    if db.scalar(select(func.count()).select_from(Voucher).where(Voucher.status == "posted")):
        return {"balance": gl_balance, "source": "ledger", "label": "总账现金及银行存款"}

    inflow = db.scalar(
        select(func.coalesce(func.sum(BankStatement.amount), 0)).where(
            BankStatement.direction == "in"
        )
    ) or 0
    outflow = db.scalar(
        select(func.coalesce(func.sum(BankStatement.amount), 0)).where(
            BankStatement.direction == "out"
        )
    ) or 0
    balance = fc.money(float(inflow) - float(outflow))
    return {
        "balance": balance,
        "source": "bank_statements" if (inflow or outflow) else "none",
        "label": "银行流水净额" if (inflow or outflow) else "无资金数据",
    }


def core_metrics(
    db: Session,
    start: date,
    end: date,
    owner: str | None = None,
    include_finance: bool = True,
) -> dict:
    """区间核心指标；include_finance=False 时不返回利润、资金、应收应付。"""
    revenue, order_count = _sales(db, start, end, owner)
    purchase_amount, purchase_count = _purchases(db, start, end, owner)
    cost = _sales_cost(db, start, end, owner)
    result = {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "sales": {
            "revenue": revenue,
            "orders": order_count,
            "avg_order": fc.money(revenue / order_count) if order_count else 0.0,
        },
        "purchase": {"amount": purchase_amount, "orders": purchase_count},
        "inventory": {
            "value": inventory_value(db),
            "sku_count": int(
                db.scalar(
                    select(func.count()).select_from(Product).where(Product.is_active == True)  # noqa: E712
                )
                or 0
            ),
            "low_stock_count": analytics.low_stock_count(db),
        },
        "customers": {
            "total": int(db.scalar(select(func.count()).select_from(Customer)) or 0),
        },
    }
    if include_finance:
        profit = fc.gross_profit(revenue, cost)
        cash = cash_position(db)
        result["finance"] = {
            "cost": cost,
            "gross_profit": profit,
            "gross_margin": fc.margin_percent(profit, revenue),
            "receivable": fc.money(ar_service.receivable_total(db)),
            "payable": fc.money(ap_service.payable_total(db)),
            "cash": cash["balance"],
            "cash_source": cash["source"],
            "cash_label": cash["label"],
        }
    return result


# ---------------- 经营健康评分 ----------------
WEIGHTS = {
    "sales": 15,
    "profit": 15,
    "cashflow": 15,
    "inventory": 12,
    "receivable": 10,
    "payable": 8,
    "customer": 10,
    "supplier": 8,
    "risk": 7,
}


def _dimension(key, label, weight, score, formula, evidence, deductions, suggestions, status="ok"):
    return {
        "key": key,
        "label": label,
        "weight": weight,
        "score": None if status != "ok" else fc.clampi(score),
        "status": status,  # ok / insufficient
        "formula": formula,
        "evidence": evidence,
        "deductions": deductions,
        "suggestions": suggestions,
    }


def health_score(
    db: Session,
    owner: str | None = None,
    include_finance: bool = True,
    today: date | None = None,
    anomalies: list[dict] | None = None,
    precomputed: dict | None = None,
) -> dict:
    today = today or date.today()
    last30 = (today - timedelta(days=29), today)
    prev30 = _shift(*last30)
    snap = precomputed or {}
    if snap.get("revenue") is not None and snap.get("prev_revenue") is not None and snap.get("cost") is not None:
        revenue = snap["revenue"]
        prev_revenue = snap["prev_revenue"]
        orders = snap.get("orders", 0)
        cost = snap["cost"]
    else:
        revenue, orders = _sales(db, *last30, owner)
        prev_revenue, _ = _sales(db, *prev30, owner)
        cost = _sales_cost(db, *last30, owner)
    growth = fc.growth_percent(revenue, prev_revenue)
    profit = fc.gross_profit(revenue, cost)
    margin = fc.margin_percent(profit, revenue)
    purchase_amount = snap.get("purchase_amount")
    if purchase_amount is None:
        purchase_amount, _ = _purchases(db, *last30, owner)
    dims: list[dict] = []

    # 1) 销售健康度
    if revenue <= 0 and prev_revenue <= 0:
        dims.append(
            _dimension(
                "sales", "销售健康度", WEIGHTS["sales"], 0,
                "近 30 天销售额环比增长率", {"revenue": 0, "previous": 0},
                ["近 60 天没有有效销售数据"], ["先录入销售订单或确认现有草稿"], "insufficient",
            )
        )
    else:
        score = 70
        if growth >= 20:
            score = 95
        elif growth >= 10:
            score = 85
        elif growth >= 0:
            score = 70
        elif growth >= -10:
            score = 55
        elif growth >= -25:
            score = 38
        else:
            score = 20
        deductions = [] if growth >= 0 else [f"近 30 天销售额环比下降 {abs(growth):.1f}%"]
        dims.append(
            _dimension(
                "sales", "销售健康度", WEIGHTS["sales"], score,
                "近 30 天销售额环比增长率：≥20% 95 分，0~10% 70 分，≤-25% 20 分",
                {"revenue": revenue, "previous_revenue": prev_revenue, "growth": growth, "orders": orders},
                deductions,
                ["关注下滑客户与主力商品销量", "用促销或回访拉回订单"] if growth < 0 else [],
            )
        )

    # 2) 利润健康度
    if not include_finance:
        pass
    elif revenue <= 0:
        dims.append(
            _dimension(
                "profit", "利润健康度", WEIGHTS["profit"], 0,
                "毛利率 =（销售额 − 销货成本）/ 销售额", {"revenue": 0},
                ["没有可计算的收入"], ["补充销售订单后再评估"], "insufficient",
            )
        )
    else:
        if margin >= 30:
            score = 95
        elif margin >= 20:
            score = 82
        elif margin >= 10:
            score = 68
        elif margin >= 5:
            score = 52
        elif margin >= 0:
            score = 40
        else:
            score = 15
        dims.append(
            _dimension(
                "profit", "利润健康度", WEIGHTS["profit"], score,
                "毛利率：≥30% 95 分，20%~30% 82 分，10%~20% 68 分，<0 15 分",
                {"revenue": revenue, "cost": cost, "gross_profit": profit, "margin": margin},
                [f"毛利率仅 {margin:.1f}%"] if margin < 10 else [],
                ["复核商品成本与售价", "压缩低毛利商品占比"] if margin < 10 else [],
            )
        )

    # 3) 现金流健康度
    if include_finance:
        cash = snap.get("cash") or cash_position(db)
        payable = snap.get("payable")
        if payable is None:
            payable = fc.money(ap_service.payable_total(db))
        if cash["source"] == "none":
            dims.append(
                _dimension(
                    "cashflow", "现金流健康度", WEIGHTS["cashflow"], 0,
                    "现金余额 / 应付账款覆盖率", {"cash": 0},
                    ["没有总账凭证或银行流水，无法评估资金"], ["导入银行流水或生成记账凭证"], "insufficient",
                )
            )
        else:
            coverage = cash["balance"] / payable if payable > 0 else (1.0 if cash["balance"] > 0 else 0.0)
            if payable <= 0:
                score = 90 if cash["balance"] > 0 else 20
            elif coverage >= 2:
                score = 95
            elif coverage >= 1.2:
                score = 82
            elif coverage >= 0.8:
                score = 65
            elif coverage >= 0.4:
                score = 45
            else:
                score = 25
            dims.append(
                _dimension(
                    "cashflow", "现金流健康度", WEIGHTS["cashflow"], score,
                    "现金余额 ÷ 应付账款；≥2 倍 95 分，<0.4 倍 25 分",
                    {"cash": cash["balance"], "payable": payable, "coverage": round(coverage, 2),
                     "source": cash["label"]},
                    [f"现有资金仅能覆盖应付账款的 {coverage * 100:.0f}%"] if payable and coverage < 0.8 else [],
                    ["优先催收快到期的应收", "与供应商协商付款节奏"] if payable and coverage < 0.8 else [],
                )
            )

    # 4) 库存健康度
    inv_value = snap.get("inv_value")
    if inv_value is None:
        inv_value = inventory_value(db)
    active_products = snap.get("active_products")
    if active_products is None:
        active_products = int(
            db.scalar(select(func.count()).select_from(Product).where(Product.is_active == True)) or 0  # noqa: E712
        )
    low_stock = snap.get("low_stock")
    if low_stock is None:
        low_stock = analytics.low_stock_count(db)
    if inv_value <= 0 or active_products == 0:
        dims.append(
            _dimension(
                "inventory", "库存健康度", WEIGHTS["inventory"], 0,
                "年化库存周转率 = 近 30 天销货成本 ÷ 库存价值 × 12", {"inventory_value": inv_value},
                ["没有库存或商品数据"], ["先建立商品与库存"], "insufficient",
            )
        )
    else:
        turnover = cost / inv_value * 12 if inv_value else 0
        if turnover >= 8:
            score = 95
        elif turnover >= 5:
            score = 82
        elif turnover >= 3:
            score = 65
        elif turnover >= 1.5:
            score = 45
        else:
            score = 30
        stockout_ratio = low_stock / active_products
        score -= stockout_ratio * 25
        dims.append(
            _dimension(
                "inventory", "库存健康度", WEIGHTS["inventory"], score,
                "年化周转率 − 低于安全库存商品占比 × 25",
                {"inventory_value": inv_value, "annual_turnover": round(turnover, 2),
                 "low_stock_count": low_stock, "active_products": active_products},
                [f"{low_stock} 个商品低于安全库存"] if low_stock else [],
                ["优先补货销量高且低于安全库存的商品", "清理长期滞销库存"] if low_stock else [],
            )
        )

    # 5) 应收健康度
    if include_finance:
        ar_items = snap.get("ar_items")
        if ar_items is None:
            ar_items = ar_service.customer_receivables(db)
        ar_total = fc.money(sum(item["balance"] for item in ar_items))
        if revenue <= 0 and ar_total <= 0:
            dims.append(
                _dimension(
                    "receivable", "应收健康度", WEIGHTS["receivable"], 0,
                    "应收余额 ÷ 近 30 天销售额", {"receivable": 0},
                    ["暂无可评估的应收"], ["产生销售订单后再评估"], "insufficient",
                )
            )
        else:
            ratio = ar_total / revenue if revenue > 0 else 2.0
            if ratio <= 0.2:
                score = 95
            elif ratio <= 0.4:
                score = 82
            elif ratio <= 0.7:
                score = 65
            elif ratio <= 1.2:
                score = 45
            else:
                score = 25
            overdue = [item for item in ar_items if item.get("age_days", 0) > 60]
            score -= min(len(overdue) * 6, 24)
            dims.append(
                _dimension(
                    "receivable", "应收健康度", WEIGHTS["receivable"], score,
                    "应收余额 ÷ 近 30 天销售额；超 60 天客户每个扣 6 分",
                    {"receivable": ar_total, "revenue": revenue, "overdue_customers": len(overdue)},
                    [f"{len(overdue)} 个客户应收超过 60 天"] if overdue else [],
                    ["按账龄优先催收老客户", "对高风险客户收紧信用额度"] if overdue else [],
                )
            )

    # 6) 应付健康度
    if include_finance:
        ap_items = snap.get("ap_items")
        if ap_items is None:
            ap_items = ap_service.supplier_payables(db)
        ap_total = fc.money(sum(item["balance"] for item in ap_items))
        if purchase_amount <= 0 and ap_total <= 0:
            dims.append(
                _dimension(
                    "payable", "应付健康度", WEIGHTS["payable"], 0,
                    "应付余额 ÷ 近 30 天采购额", {"payable": 0},
                    ["暂无可评估的应付"], ["产生采购订单后再评估"], "insufficient",
                )
            )
        else:
            ratio = ap_total / purchase_amount if purchase_amount > 0 else 2.0
            if ratio <= 0.5:
                score = 95
            elif ratio <= 1:
                score = 80
            elif ratio <= 1.5:
                score = 65
            elif ratio <= 2.5:
                score = 45
            else:
                score = 25
            dims.append(
                _dimension(
                    "payable", "应付健康度", WEIGHTS["payable"], score,
                    "应付余额 ÷ 近 30 天采购额；≤0.5 倍 95 分，>2.5 倍 25 分",
                    {"payable": ap_total, "purchase": purchase_amount},
                    ["应付规模明显高于月采购额"] if ratio > 1.5 else [],
                    ["核对付款计划", "与供应商确认账期"] if ratio > 1.5 else [],
                )
            )

    # 7) 客户健康度
    customer_base = select(func.count()).select_from(Customer)
    customer_active = select(func.count(func.distinct(SalesOrder.customer_id))).where(
        SalesOrder.status.in_(VALID_SALES),
        _date_between(SalesOrder.order_date, today - timedelta(days=89), today),
    )
    if owner:
        customer_base = customer_base.where(Customer.owner == owner)
        customer_active = customer_active.where(SalesOrder.created_by == owner)
    total_customers = int(db.scalar(customer_base) or 0)
    active_customers = int(db.scalar(customer_active) or 0)
    if total_customers == 0:
        dims.append(
            _dimension(
                "customer", "客户健康度", WEIGHTS["customer"], 0,
                "近 90 天有下单客户 ÷ 客户总数", {"customers": 0},
                ["没有客户数据"], ["先建立客户档案"], "insufficient",
            )
        )
    else:
        active_ratio = active_customers / total_customers
        score = 30 + 65 * active_ratio
        dims.append(
            _dimension(
                "customer", "客户健康度", WEIGHTS["customer"], score,
                "30 + 65 ×（近 90 天活跃客户 ÷ 客户总数）",
                {"total": total_customers, "active_90d": active_customers},
                [f"近 90 天活跃客户仅 {active_customers}/{total_customers}"] if active_ratio < 0.5 else [],
                ["安排沉睡客户回访", "给活跃客户推荐复购商品"] if active_ratio < 0.5 else [],
            )
        )

    # 8) 供应商健康度
    supplier_count = int(db.scalar(select(func.count()).select_from(Supplier)) or 0)
    received = int(
        db.scalar(
            select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.status == "received")
        )
        or 0
    )
    ordered = int(
        db.scalar(
            select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.status == "ordered")
        )
        or 0
    )
    if supplier_count == 0:
        dims.append(
            _dimension(
                "supplier", "供应商健康度", WEIGHTS["supplier"], 0,
                "已入库采购单 ÷（已入库 + 在途采购单）", {"suppliers": 0},
                ["没有供应商数据"], ["先建立供应商档案"], "insufficient",
            )
        )
    else:
        fulfilment = received / (received + ordered) if (received + ordered) else 0.7
        score = 40 + 55 * fulfilment
        dims.append(
            _dimension(
                "supplier", "供应商健康度", WEIGHTS["supplier"], score,
                "40 + 55 × 采购单履约率（已入库 ÷ 全部采购单）",
                {"suppliers": supplier_count, "received": received, "ordered": ordered},
                [f"{ordered} 张采购单仍在途"] if ordered > 3 else [],
                ["跟进长期未入库的采购单", "评估供应商交付周期"] if ordered > 3 else [],
            )
        )

    # 9) 经营风险
    if anomalies is None:
        anomalies = detect_anomalies(db, days=30, owner=owner, include_finance=include_finance)
    high = sum(1 for a in anomalies if a["level"] == "high")
    medium = sum(1 for a in anomalies if a["level"] == "medium")
    dims.append(
        _dimension(
            "risk", "经营风险", WEIGHTS["risk"], 100 - high * 15 - medium * 8,
            "100 − 高风险数 × 15 − 中风险数 × 8",
            {"high": high, "medium": medium, "total": len(anomalies)},
            [f"{high} 项高风险、{medium} 项中风险"] if high or medium else [],
            ["按风险等级优先处理今日预警"] if high else [],
        )
    )

    available = [d for d in dims if d["status"] == "ok"]
    coverage = fc.ratio_percent(sum(d["weight"] for d in available), sum(d["weight"] for d in dims))
    if not available:
        overall, grade, status = None, "数据不足", "insufficient"
    else:
        weighted = sum(d["score"] * d["weight"] for d in available) / sum(d["weight"] for d in available)
        overall = fc.clampi(weighted)
        grade = _grade(overall)
        status = "ok" if coverage >= 50 else "partial"
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "overall": overall,
        "grade": grade,
        "status": status,
        "coverage": coverage,
        "dimensions": dims,
        "method": "规则评分：每个维度有明确公式，只使用真实业务数据；覆盖率低于 50% 时不输出总分",
    }


def _grade(score: int) -> str:
    if score >= 85:
        return "优秀"
    if score >= 70:
        return "良好"
    if score >= 55:
        return "一般"
    if score >= 40:
        return "需关注"
    return "高风险"


# ---------------- 异常检测 ----------------
TYPE_LABELS = {
    "sales_drop": "销售额异常下降",
    "cost_rise": "商品成本异常上涨",
    "margin_drop": "毛利率异常下降",
    "stock_backlog": "库存异常积压",
    "stockout": "库存不足/缺货",
    "customer_churn": "客户采购频率下降",
    "receivable_overdue": "客户欠款逾期",
    "payable_overdue": "应付长期未结",
    "purchase_delay": "采购单长期未入库",
    "order_stale": "订单长期未完成",
    "cash_gap": "现金流可能不足",
    "financial_anomaly": "财务数据异常",
}


def _anomaly(
    type_key, level, obj, object_id, occurred_at, amount, reason, suggestion, evidence, approval=False
):
    return {
        "id": f"{type_key}-{object_id or 0}",
        "type": type_key,
        "type_label": TYPE_LABELS.get(type_key, type_key),
        "level": level,
        "object": obj,
        "object_id": object_id,
        "occurred_at": occurred_at,
        "amount": fc.money(amount),
        "reason": reason,
        "suggestion": suggestion,
        "evidence": evidence,
        "approval_required": approval,
        "source": "rule",
    }


def detect_anomalies(
    db: Session,
    days: int = 30,
    owner: str | None = None,
    include_finance: bool = True,
    today: date | None = None,
    ar_items: list[dict] | None = None,
    ap_items: list[dict] | None = None,
    cash: dict | None = None,
    payable: float | None = None,
) -> list[dict]:
    today = today or date.today()
    anomalies: list[dict] = []

    # 1) 销售额异常下降（近 7 天 vs 前 7 天）
    cur_start, cur_end = today - timedelta(days=6), today
    prev_start, prev_end = today - timedelta(days=13), today - timedelta(days=7)
    cur_sales, cur_orders = _sales(db, cur_start, cur_end, owner)
    prev_sales, _ = _sales(db, prev_start, prev_end, owner)
    if prev_sales >= 500 and cur_sales < prev_sales * 0.7:
        drop = fc.growth_percent(cur_sales, prev_sales)
        anomalies.append(
            _anomaly(
                "sales_drop", "high" if drop <= -50 else "medium", "整体销售", None,
                cur_end.isoformat(), prev_sales - cur_sales,
                f"近 7 天销售额 {cur_sales:,.2f}，前 7 天 {prev_sales:,.2f}，环比 {drop:.1f}%",
                "排查主力客户订单与热销商品，确认是否为需求下滑或订单流失",
                [f"近 7 天销售额：{cur_sales:.2f}", f"前 7 天销售额：{prev_sales:.2f}",
                 f"近 7 天订单数：{cur_orders}", f"环比：{drop:.1f}%"],
            )
        )

    # 2) 商品成本异常上涨（近 30 天 vs 前 30 天采购均价）
    start30, start60 = today - timedelta(days=29), today - timedelta(days=59)
    price_rows = db.execute(
        select(
            PurchaseOrderItem.product_id,
            Product.name,
            func.sum(PurchaseOrderItem.quantity),
            func.sum(PurchaseOrderItem.amount),
            func.sum(
                case(
                    (_date_between(PurchaseOrder.order_date, start30, today), PurchaseOrderItem.amount),
                    else_=0,
                )
            ),
            func.sum(
                case(
                    (_date_between(PurchaseOrder.order_date, start60, start30 - timedelta(days=1)),
                     PurchaseOrderItem.amount),
                    else_=0,
                )
            ),
            func.sum(
                case(
                    (_date_between(PurchaseOrder.order_date, start30, today), PurchaseOrderItem.quantity),
                    else_=0,
                )
            ),
            func.sum(
                case(
                    (_date_between(PurchaseOrder.order_date, start60, start30 - timedelta(days=1)),
                     PurchaseOrderItem.quantity),
                    else_=0,
                )
            ),
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .join(Product, Product.id == PurchaseOrderItem.product_id)
        .where(
            PurchaseOrder.status.in_(PURCHASE_STATUS),
            PurchaseOrder.order_date >= datetime.combine(start60, datetime.min.time()),
        )
        .group_by(PurchaseOrderItem.product_id, Product.name)
    ).all()
    for pid, name, _qty, _amt, amt_cur, amt_prev, qty_cur, qty_prev in (
        price_rows if owner is None else []
    ):
        if not qty_cur or not qty_prev or float(qty_prev) <= 0 or float(qty_cur) <= 0:
            continue
        price_cur = float(amt_cur or 0) / float(qty_cur)
        price_prev = float(amt_prev or 0) / float(qty_prev)
        if price_prev <= 0:
            continue
        change = fc.growth_percent(price_cur, price_prev)
        if change >= 15:
            anomalies.append(
                _anomaly(
                    "cost_rise", "high" if change >= 30 else "medium", name, pid,
                    today.isoformat(), (price_cur - price_prev) * float(qty_cur),
                    f"采购均价由 {price_prev:.2f} 涨至 {price_cur:.2f}，上涨 {change:.1f}%",
                    "与供应商重新议价，或评估替代供应商与售价调整",
                    [f"近 30 天采购均价：{price_cur:.2f}", f"前 30 天采购均价：{price_prev:.2f}",
                     f"涨幅：{change:.1f}%", f"近 30 天采购数量：{float(qty_cur):.0f}"],
                )
            )

    # 3) 毛利率异常下降（近 7 天 vs 前 7 天）
    if include_finance:
        cur_cost = _sales_cost(db, cur_start, cur_end, owner)
        prev_cost = _sales_cost(db, prev_start, prev_end, owner)
        cur_margin = fc.margin_percent(fc.gross_profit(cur_sales, cur_cost), cur_sales)
        prev_margin = fc.margin_percent(fc.gross_profit(prev_sales, prev_cost), prev_sales)
        if prev_sales >= 500 and prev_margin - cur_margin >= 8:
            anomalies.append(
                _anomaly(
                    "margin_drop", "high" if prev_margin - cur_margin >= 15 else "medium",
                    "整体毛利", None, cur_end.isoformat(),
                    (prev_margin - cur_margin) / 100 * cur_sales,
                    f"毛利率由 {prev_margin:.1f}% 降至 {cur_margin:.1f}%",
                    "核查成本上涨、折扣与低价订单，避免增收不增利",
                    [f"近 7 天毛利率：{cur_margin:.1f}%", f"前 7 天毛利率：{prev_margin:.1f}%",
                     f"近 7 天销售额：{cur_sales:.2f}"],
                )
            )

    # 4) 库存积压 / 5) 缺货
    sales_rows = db.execute(
        select(
            SalesOrderItem.product_id,
            func.sum(SalesOrderItem.quantity),
        )
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .where(
            SalesOrder.status.in_(VALID_SALES),
            _date_between(SalesOrder.order_date, today - timedelta(days=59), today),
        )
        .group_by(SalesOrderItem.product_id)
    ).all()
    sold_60 = {int(pid): int(qty or 0) for pid, qty in sales_rows}
    product_rows = (
        db.execute(
            select(
                Product.id,
                Product.name,
                Product.avg_cost,
                Product.cost_price,
                Product.stock_qty,
                Product.safety_stock,
            ).where(Product.is_active == True)  # noqa: E712
        ).all()
        if owner is None
        else []
    )
    for pid, pname, avg_cost, cost_price, stock_qty, safety_stock in product_rows:
        unit_cost = float(avg_cost or 0) or float(cost_price or 0)
        stock_value = unit_cost * float(stock_qty or 0)
        daily = sold_60.get(pid, 0) / 60
        if stock_qty <= 0 and safety_stock > 0:
            anomalies.append(
                _anomaly(
                    "stockout", "high", pname, pid, today.isoformat(),
                    unit_cost * safety_stock,
                    f"当前库存 {stock_qty}，低于安全库存 {safety_stock}",
                    "立即补货，并检查是否有订单已占用库存",
                    [f"当前库存：{stock_qty}", f"安全库存：{safety_stock}",
                     f"近 60 天销量：{sold_60.get(pid, 0)}"],
                )
            )
        elif daily > 0 and stock_qty / daily > 90 and stock_value >= 1000:
            cover = int(stock_qty / daily)
            anomalies.append(
                _anomaly(
                    "stock_backlog", "medium", pname, pid, today.isoformat(), stock_value,
                    f"按近 60 天日均销量，现有库存可支撑约 {cover} 天，占用资金 {stock_value:,.2f}",
                    "暂停补货，考虑促销或调拨到其他仓库",
                    [f"当前库存：{stock_qty}", f"日均销量：{daily:.2f}", f"可支撑天数：{cover}",
                     f"库存金额：{stock_value:.2f}"],
                )
            )
        elif sold_60.get(pid, 0) == 0 and stock_value >= 500:
            anomalies.append(
                _anomaly(
                    "stock_backlog", "medium", pname, pid, today.isoformat(), stock_value,
                    f"近 60 天没有销售，仍占用库存资金 {stock_value:,.2f}",
                    "评估滞销原因，考虑促销、退货或停止采购",
                    [f"当前库存：{stock_qty}", f"近 60 天销量：0", f"库存金额：{stock_value:.2f}"],
                )
            )

    # 6) 客户采购频率下降
    customer_rows_stmt = (
        select(
            Customer.id,
            Customer.name,
            func.count(SalesOrder.id),
            func.min(SalesOrder.order_date),
            func.max(SalesOrder.order_date),
        )
        .join(SalesOrder, SalesOrder.customer_id == Customer.id)
        .where(SalesOrder.status.in_(VALID_SALES))
        .group_by(Customer.id, Customer.name)
    )
    if owner:
        customer_rows_stmt = customer_rows_stmt.where(Customer.owner == owner)
    customer_rows = db.execute(customer_rows_stmt).all()
    for cid, name, count, first_order, last_order in customer_rows:
        if not last_order or count < 3:
            continue
        first_d = first_order.date() if isinstance(first_order, datetime) else first_order
        last_d = last_order.date() if isinstance(last_order, datetime) else last_order
        span = max((last_d - first_d).days, 1)
        cycle = max(span / max(count - 1, 1), 7)
        idle = (today - last_d).days
        if idle >= cycle * 2 and idle >= 30:
            anomalies.append(
                _anomaly(
                    "customer_churn", "high" if idle >= cycle * 3 else "medium", name, cid,
                    last_d.isoformat(), 0,
                    f"已 {idle} 天未下单，历史平均采购周期约 {cycle:.0f} 天",
                    "安排回访，确认需求变化并推荐复购商品",
                    [f"历史订单数：{count}", f"最近下单：{last_d.isoformat()}",
                     f"平均采购周期：{cycle:.0f} 天", f"已间隔：{idle} 天"],
                )
            )

    # 7) 客户欠款逾期 / 8) 应付长期未结
    if include_finance:
        for item in ar_items if ar_items is not None else ar_service.customer_receivables(db):
            age = int(item.get("age_days") or 0)
            if age > 30:
                anomalies.append(
                    _anomaly(
                        "receivable_overdue", "high" if age > 60 else "medium",
                        item["customer"], item.get("customer_id"), today.isoformat(),
                        item["balance"],
                        f"应收余额 {item['balance']:,.2f}，账龄 {age} 天",
                        "发送对账单并安排催收，必要时暂停发货",
                        [f"应收余额：{item['balance']:.2f}", f"账龄：{age} 天",
                         f"订单数：{item.get('orders', 0)}"],
                        approval=True,
                    )
                )
        for item in ap_items if ap_items is not None else ap_service.supplier_payables(db):
            age = int(item.get("age_days") or 0)
            if age > 60:
                anomalies.append(
                    _anomaly(
                        "payable_overdue", "medium", item["supplier"], item.get("supplier_id"),
                        today.isoformat(), item["balance"],
                        f"应付余额 {item['balance']:,.2f}，账龄 {age} 天",
                        "核对付款计划，避免影响供应商合作与信用",
                        [f"应付余额：{item['balance']:.2f}", f"账龄：{age} 天"],
                        approval=True,
                    )
                )

    # 9) 采购单长期未入库
    stale_purchase = (
        db.execute(
            select(
                PurchaseOrder.id,
                PurchaseOrder.order_no,
                PurchaseOrder.order_date,
                PurchaseOrder.total_amount,
            ).where(PurchaseOrder.status == "ordered")
        ).all()
        if owner is None
        else []
    )
    for order_id, order_no, order_date, total_amount in stale_purchase:
        order_date = order_date.date() if isinstance(order_date, datetime) else order_date
        idle = (today - order_date).days
        if idle > 30:
            anomalies.append(
                _anomaly(
                    "purchase_delay", "medium", order_no, order_id, order_date.isoformat(),
                    total_amount,
                    f"采购单已下单 {idle} 天仍未入库",
                    "联系供应商确认交付时间，必要时改走其他供应商",
                    [f"下单日期：{order_date.isoformat()}", f"已等待：{idle} 天",
                     f"采购金额：{total_amount:.2f}"],
                )
            )

    # 10) 订单长期未完成
    stale_stmt = select(
        SalesOrder.id, SalesOrder.order_no, SalesOrder.order_date, SalesOrder.total_amount, SalesOrder.status
    ).where(SalesOrder.status.in_(("pending", "confirmed")))
    if owner:
        stale_stmt = stale_stmt.where(SalesOrder.created_by == owner)
    for order_id, order_no, order_date, total_amount, status in db.execute(stale_stmt).all():
        order_date = order_date.date() if isinstance(order_date, datetime) else order_date
        idle = (today - order_date).days
        if idle > 30:
            anomalies.append(
                _anomaly(
                    "order_stale", "medium", order_no, order_id, order_date.isoformat(),
                    total_amount,
                    f"订单状态 {status}，已停留 {idle} 天",
                    "确认是否可交付；无法履约的订单及时取消或改期",
                    [f"订单日期：{order_date.isoformat()}", f"已停留：{idle} 天",
                     f"订单金额：{total_amount:.2f}"],
                )
            )

    # 11) 现金流可能不足
    if include_finance:
        cash = cash or cash_position(db)
        if payable is None:
            payable = fc.money(ap_service.payable_total(db))
        if cash["source"] != "none" and payable > 0 and cash["balance"] < payable:
            anomalies.append(
                _anomaly(
                    "cash_gap", "high", "公司资金", None, today.isoformat(),
                    payable - cash["balance"],
                    f"现有资金 {cash['balance']:,.2f} 低于应付账款 {payable:,.2f}",
                    "优先催收应收、协商应付账期，避免资金链断裂",
                    [f"资金余额：{cash['balance']:.2f}（{cash['label']}）",
                     f"应付账款：{payable:.2f}", f"缺口：{payable - cash['balance']:.2f}"],
                    approval=True,
                )
            )

    # 12) 财务数据异常
    negative = (
        db.execute(
            select(Product.id, Product.name, Product.stock_qty).where(
                Product.stock_qty < 0, Product.is_active == True  # noqa: E712
            )
        ).all()
        if owner is None
        else []
    )
    for pid, pname, stock_qty in negative:
        anomalies.append(
            _anomaly(
                "financial_anomaly", "high", pname, pid, today.isoformat(), 0,
                f"库存数量为负（{stock_qty}），账实不符",
                "立即盘点并查明原因，禁止在负库存下继续出库",
                [f"当前库存：{stock_qty}"],
            )
        )
    imbalance = (
        db.execute(
            select(Voucher.id, Voucher.voucher_no, Voucher.total_debit, Voucher.total_credit).where(
                Voucher.status == "posted",
                func.abs(Voucher.total_debit - Voucher.total_credit) > 0.01,
            )
        ).all()
        if owner is None
        else []
    )
    for voucher_id, voucher_no, debit, credit in imbalance:
        anomalies.append(
            _anomaly(
                "financial_anomaly", "high", voucher_no, voucher_id, today.isoformat(),
                abs(float(debit or 0) - float(credit or 0)),
                "记账凭证借贷不平衡",
                "立即检查凭证分录并更正，未更正前不得结账",
                [f"借方合计：{float(debit or 0):.2f}", f"贷方合计：{float(credit or 0):.2f}"],
            )
        )

    level_order = {"high": 0, "medium": 1, "low": 2}
    anomalies.sort(key=lambda item: (level_order.get(item["level"], 3), -abs(item["amount"] or 0)))
    return anomalies


# ---------------- 每日经营报告 ----------------
def daily_report(
    db: Session,
    day: date | None = None,
    owner: str | None = None,
    include_finance: bool = True,
) -> dict:
    day = day or date.today()
    prev = day - timedelta(days=1)
    today_metrics = core_metrics(db, day, day, owner, include_finance)
    prev_metrics = core_metrics(db, prev, prev, owner, include_finance)
    week_start = day - timedelta(days=6)
    week_metrics = core_metrics(db, week_start, day, owner, include_finance)

    revenue = today_metrics["sales"]["revenue"]
    prev_revenue = prev_metrics["sales"]["revenue"]
    sales_change = fc.growth_percent(revenue, prev_revenue)
    purchase_amount = today_metrics["purchase"]["amount"]
    prev_purchase = prev_metrics["purchase"]["amount"]
    purchase_change = fc.growth_percent(purchase_amount, prev_purchase)

    sections = [
        {
            "key": "sales",
            "title": "销售",
            "value": revenue,
            "previous": prev_revenue,
            "change": sales_change,
            "detail": f"今日销售额 {revenue:,.2f}，订单 {today_metrics['sales']['orders']} 单；"
            f"昨日 {prev_revenue:,.2f}，环比 {sales_change:+.1f}%",
        },
        {
            "key": "purchase",
            "title": "采购",
            "value": purchase_amount,
            "previous": prev_purchase,
            "change": purchase_change,
            "detail": f"今日采购 {purchase_amount:,.2f}，订单 {today_metrics['purchase']['orders']} 单；"
            f"昨日 {prev_purchase:,.2f}，环比 {purchase_change:+.1f}%",
        },
    ]
    if include_finance:
        finance_today = today_metrics["finance"]
        finance_prev = prev_metrics["finance"]
        profit = finance_today["gross_profit"]
        profit_change = fc.growth_percent(profit, finance_prev["gross_profit"])
        sections.append(
            {
                "key": "profit",
                "title": "毛利",
                "value": profit,
                "previous": finance_prev["gross_profit"],
                "change": profit_change,
                "detail": f"今日毛利 {profit:,.2f}，毛利率 {finance_today['gross_margin']:.1f}%；"
                f"昨日毛利 {finance_prev['gross_profit']:,.2f}",
            }
        )
        sections.append(
            {
                "key": "cash",
                "title": "资金",
                "value": finance_today["cash"],
                "previous": None,
                "change": None,
                "detail": f"当前资金 {finance_today['cash']:,.2f}（{finance_today['cash_label']}），"
                f"应收 {finance_today['receivable']:,.2f}，应付 {finance_today['payable']:,.2f}",
            }
        )

    # 只有近 7 天有业务才输出趋势结论，避免零数据时编造
    week_revenue = week_metrics["sales"]["revenue"]
    data_insufficient = week_revenue <= 0 and week_metrics["sales"]["orders"] == 0
    warnings: list[str] = []
    if data_insufficient:
        warnings.append("近 7 天没有有效销售数据，本报告仅展示库存与资金现状，不输出销售趋势结论")

    anomalies = detect_anomalies(db, days=30, owner=owner, include_finance=include_finance, today=day)
    priorities = [
        {
            "title": a["type_label"],
            "object": a["object"],
            "level": a["level"],
            "amount": a["amount"],
            "suggestion": a["suggestion"],
        }
        for a in anomalies[:5]
    ]
    confidence = 0.9 if not data_insufficient else 0.35
    if len(anomalies) == 0:
        confidence = min(confidence, 0.85)
    return {
        "report_date": day.isoformat(),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "data_sources": ["销售订单", "采购订单", "库存", "应收应付", "银行流水/总账"]
        if include_finance
        else ["销售订单", "采购订单", "库存"],
        "period": {"start": day.isoformat(), "end": day.isoformat()},
        "metrics": today_metrics,
        "sections": sections,
        "anomalies": anomalies[:10],
        "priorities": priorities,
        "warnings": warnings,
        "confidence": confidence,
        "confidence_label": "高" if confidence >= 0.8 else ("中" if confidence >= 0.5 else "低"),
        "data_insufficient": data_insufficient,
        "method": "规则统计 + 环比对比；异常来自确定性规则，不调用大模型生成数字",
    }


# ---------------- 经营驾驶舱总览 ----------------
def _health_snapshot(
    db: Session,
    metrics: dict,
    start_date: date,
    end_date: date,
    prev_revenue: float,
    owner: str | None,
    include_finance: bool,
) -> dict:
    """为 health_score 准备「近 30 天」口径快照。

    区间本身是最近 30 天时直接复用 overview 已算出的指标；其他区间才补算一次，
    避免 overview 内部把同一批聚合查询重复执行两遍。
    """
    today = date.today()
    last30 = (today - timedelta(days=29), today)
    if (start_date, end_date) == last30:
        finance = metrics.get("finance") or {}
        cash = (
            {"balance": finance.get("cash", 0.0), "source": finance.get("cash_source", ""), "label": finance.get("cash_label", "")}
            if include_finance
            else None
        )
        return {
            "revenue": metrics["sales"]["revenue"],
            "prev_revenue": prev_revenue,
            "cost": finance.get("cost", 0.0) if include_finance else 0.0,
            "purchase_amount": metrics["purchase"]["amount"],
            "inv_value": metrics["inventory"]["value"],
            "active_products": metrics["inventory"]["sku_count"],
            "low_stock": metrics["inventory"]["low_stock_count"],
            "cash": cash,
            "payable": finance.get("payable") if include_finance else None,
        }
    revenue, _ = _sales(db, *last30, owner)
    cost = _sales_cost(db, *last30, owner) if include_finance else 0.0
    purchase_amount, _ = _purchases(db, *last30, owner)
    active_products = int(
        db.scalar(select(func.count()).select_from(Product).where(Product.is_active == True)) or 0  # noqa: E712
    )
    return {
        "revenue": revenue,
        "prev_revenue": prev_revenue,
        "cost": cost,
        "purchase_amount": purchase_amount,
        "inv_value": inventory_value(db),
        "active_products": active_products,
        "low_stock": analytics.low_stock_count(db),
        "cash": cash_position(db) if include_finance else None,
        "payable": fc.money(ap_service.payable_total(db)) if include_finance else None,
    }


def overview(
    db: Session,
    range_key: str = "30d",
    start: str | None = None,
    end: str | None = None,
    owner: str | None = None,
    include_finance: bool = True,
) -> dict:
    start_date, end_date = resolve_range(range_key, start, end)
    prev_start, prev_end = _shift(start_date, end_date)
    metrics = core_metrics(db, start_date, end_date, owner, include_finance)
    # 环比只需要上一区间的销售额与采购额：只做两条轻量聚合，不再完整重算一遍 core_metrics
    # （库存价值、低库存、现金、应收应付都是「当前时点」指标，上一区间重复计算纯属浪费）
    prev_revenue, _prev_orders = _sales(db, prev_start, prev_end, owner)
    prev_purchase, _prev_purchase_orders = _purchases(db, prev_start, prev_end, owner)
    metrics["comparison"] = {
        "period": {"start": prev_start.isoformat(), "end": prev_end.isoformat()},
        "sales_revenue": prev_revenue,
        "sales_growth": fc.growth_percent(metrics["sales"]["revenue"], prev_revenue),
        "purchase_amount": prev_purchase,
        "purchase_growth": fc.growth_percent(
            metrics["purchase"]["amount"], prev_purchase
        ),
    }
    snapshot = _health_snapshot(db, metrics, start_date, end_date, prev_revenue, owner, include_finance)
    ar_items = ar_service.customer_receivables(db) if include_finance else None
    ap_items = ap_service.supplier_payables(db) if include_finance else None
    anomalies = detect_anomalies(
        db,
        days=30,
        owner=owner,
        include_finance=include_finance,
        ar_items=ar_items,
        ap_items=ap_items,
        cash=snapshot.get("cash"),
        payable=snapshot.get("payable"),
    )
    snapshot["ar_items"] = ar_items
    snapshot["ap_items"] = ap_items
    health = health_score(db, owner, include_finance, anomalies=anomalies, precomputed=snapshot)
    return {
        "range": range_key,
        "range_label": RANGE_CHOICES.get(range_key, range_key),
        "metrics": metrics,
        "health": health,
        "anomalies": anomalies[:10],
        "anomaly_summary": {
            "high": sum(1 for a in anomalies if a["level"] == "high"),
            "medium": sum(1 for a in anomalies if a["level"] == "medium"),
            "low": sum(1 for a in anomalies if a["level"] == "low"),
            "total": len(anomalies),
        },
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
