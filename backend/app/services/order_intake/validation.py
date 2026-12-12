"""待确认订单的业务校验：价格、数量、库存、信用、交期与重复检测。

每条校验都返回「是否通过 + 原因」，前端按 error/warn/info 展示；
有 error 时禁止直接确认，有 warn 时仍可确认但会进入审批或提示风险。
"""
from __future__ import annotations
from typing import Dict, List, Optional

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import Customer, OrderIntake, OrderIntakeFile, Product, SalesOrder
from .. import credit as credit_service
from .. import reservation

ERROR = "error"
WARN = "warn"
INFO = "info"


def _issue(level: str, code: str, message: str, field: str = "", item_index: Optional[int] = None) -> dict:
    return {
        "level": level,
        "code": code,
        "field": field,
        "item_index": item_index,
        "message": message,
    }


def _num(value, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default


def field_value(item: dict, key: str) -> str:
    cell = (item.get("fields") or {}).get(key) or {}
    return str(cell.get("value") or "").strip()


def check_duplicates(
    db: Session,
    *,
    file_sha256: str = "",
    customer_id: Optional[int] = None,
    customer_order_no: str = "",
    exclude_intake_id: int = 0,
) -> dict:
    """重复检测：文件指纹、客户订单号、已确认正式订单三重比对。"""
    reasons: List[dict] = []
    duplicate_intake_id: Optional[int] = None
    duplicate_order_no = ""

    if file_sha256:
        rows = db.scalars(select(OrderIntake).where(OrderIntake.status.in_(("WAITING_CONFIRMATION", "CONFIRMED")))).all()
        for row in rows:
            if row.id == exclude_intake_id:
                continue
            file_row = db.get(OrderIntakeFile, row.file_id) if row.file_id else None
            if file_row is not None and file_row.file_sha256 == file_sha256:
                reasons.append(_issue(WARN, "duplicate_file", "同一份文件已经上传过（%s）" % row.intake_no))
                duplicate_intake_id = duplicate_intake_id or row.id
                break

    if customer_id and customer_order_no:
        same = db.scalars(
            select(OrderIntake)
            .where(OrderIntake.customer_id == customer_id)
            .where(OrderIntake.customer_order_no == customer_order_no)
            .where(OrderIntake.status.in_(("WAITING_CONFIRMATION", "CONFIRMED")))
            .where(OrderIntake.id != exclude_intake_id)
            .order_by(OrderIntake.id.desc())
        ).all()
        for row in same:
            if row.status == "CONFIRMED" and row.sales_order_id:
                reasons.append(
                    _issue(ERROR, "duplicate_order", "客户订单号 %s 已创建正式销售订单 %s" % (customer_order_no, row.sales_order_no))
                )
                duplicate_order_no = row.sales_order_no
            else:
                reasons.append(_issue(WARN, "duplicate_pending", "客户订单号 %s 已有一条待确认记录（%s）" % (customer_order_no, row.intake_no)))
            duplicate_intake_id = duplicate_intake_id or row.id

        exists = db.scalar(
            select(SalesOrder)
            .where(SalesOrder.customer_id == customer_id)
            .where(SalesOrder.customer_order_no == customer_order_no)
            .where(SalesOrder.status != "cancelled")
        )
        if exists is not None and exists.order_no != duplicate_order_no:
            reasons.append(
                _issue(ERROR, "duplicate_sales_order", "系统已有同客户订单号的销售订单 %s，不能重复建单" % exists.order_no)
            )
            duplicate_order_no = exists.order_no

    return {
        "duplicate": bool(reasons),
        "reasons": reasons,
        "intake_id": duplicate_intake_id,
        "sales_order_no": duplicate_order_no,
    }


def validate(
    db: Session,
    *,
    customer: Optional[Customer],
    items: List[dict],
    product_matches: List[dict],
    delivery_date: Optional[datetime] = None,
    tax_rate: float = 0.0,
    file_sha256: str = "",
    customer_order_no: str = "",
    exclude_intake_id: int = 0,
) -> dict:
    """执行全部业务校验，返回问题清单、风险等级与每项检查结论。"""
    issues: List[dict] = []
    checks: List[dict] = []
    total_amount = 0.0

    if customer is None:
        issues.append(_issue(ERROR, "customer_missing", "未匹配到客户，禁止创建正式订单", "customer_name"))
        checks.append({"name": "客户匹配", "status": ERROR, "message": "未匹配到客户档案"})
    else:
        checks.append({"name": "客户匹配", "status": "ok", "message": "已匹配客户 %s" % customer.name})
        credit_info = credit_service.summary(db, customer)
        if credit_info.get("enabled"):
            if credit_info.get("over_limit"):
                issues.append(
                    _issue(
                        WARN,
                        "credit_over",
                        "客户已超额：额度 %.2f，已占用 %.2f（%s）"
                        % (credit_info["credit_limit"], credit_info["outstanding"], credit_info["policy"]),
                        "customer_name",
                    )
                )
            else:
                checks.append(
                    {
                        "name": "信用额度",
                        "status": "ok",
                        "message": "额度 %.2f，已占用 %.2f" % (credit_info["credit_limit"], credit_info["outstanding"]),
                    }
                )
        else:
            checks.append({"name": "信用额度", "status": "ok", "message": "未设置额度管控"})

    reserved = reservation.reserved_map(db)
    match_by_index = {int(row.get("item_index", 0)): row for row in product_matches or []}
    seen_products: Dict[int, int] = {}

    for index, item in enumerate(items or []):
        match = match_by_index.get(index) or {}
        product_id = match.get("product_id")
        product = db.get(Product, int(product_id)) if product_id else None
        name = field_value(item, "product_name") or match.get("product_name") or "第 %d 行" % (index + 1)
        quantity = _num(field_value(item, "quantity"))
        unit_price = _num(field_value(item, "unit_price"))
        amount = _num(field_value(item, "amount"), -1)
        unit = field_value(item, "unit")
        total_amount += round(quantity * unit_price, 2)

        if product is None:
            issues.append(
                _issue(ERROR, "product_unmatched", "商品「%s」未匹配到 ERP 商品，请人工选择或先建商品" % name, "product_name", index)
            )
            continue
        if not product.is_active:
            issues.append(_issue(ERROR, "product_inactive", "商品「%s」已停用" % product.name, "product_name", index))
        if quantity <= 0:
            issues.append(_issue(ERROR, "quantity_invalid", "商品「%s」数量必须大于 0" % product.name, "quantity", index))
        elif abs(quantity - round(quantity)) > 0.0001:
            issues.append(
                _issue(WARN, "quantity_fraction", "商品「%s」数量 %s 不是整数，ERP 按整数出入库，请确认" % (product.name, quantity), "quantity", index)
            )
        if unit and product.unit and unit != product.unit:
            issues.append(
                _issue(WARN, "unit_mismatch", "单位不一致：客户「%s」/ 系统「%s」，确认时将按系统单位换算" % (unit, product.unit), "unit", index)
            )

        base_price = float(product.sale_price or 0)
        # 客户单位与系统单位不同时，先把客户单价折算成系统单价再比较
        factor = float(match.get("unit_factor") or 1) or 1
        compare_price = unit_price / factor
        if base_price > 0 and compare_price > 0:
            deviation = abs(compare_price - base_price) / base_price * 100
            if deviation > max(float(settings.ORDER_INTAKE_PRICE_TOLERANCE), 0) * 2:
                issues.append(
                    _issue(
                        WARN,
                        "price_deviation_high",
                        "商品「%s」单价 %.2f 与系统售价 %.2f 偏差 %.1f%%，需审批"
                        % (product.name, compare_price, base_price, deviation),
                        "unit_price",
                        index,
                    )
                )
            elif deviation > max(float(settings.ORDER_INTAKE_PRICE_TOLERANCE), 0):
                issues.append(
                    _issue(
                        WARN,
                        "price_deviation",
                        "商品「%s」单价 %.2f 与系统售价 %.2f 偏差 %.1f%%" % (product.name, compare_price, base_price, deviation),
                        "unit_price",
                        index,
                    )
                )
        if amount >= 0 and abs(amount - quantity * unit_price) > 0.02:
            issues.append(
                _issue(WARN, "amount_mismatch", "商品「%s」金额 %.2f 与数量×单价 %.2f 不一致" % (product.name, amount, quantity * unit_price), "amount", index)
            )

        available = int(product.stock_qty or 0) - int(reserved.get(product.id, 0))
        if quantity > 0:
            if available < quantity:
                issues.append(
                    _issue(
                        INFO,
                        "stock_shortage",
                        "商品「%s」可用库存 %d，需要 %d，确认后需采购/生产补齐"
                        % (product.name, max(available, 0), int(quantity)),
                        "quantity",
                        index,
                    )
                )
            seen_products[product.id] = seen_products.get(product.id, 0) + int(quantity)

    for product_id, quantity in seen_products.items():
        product = db.get(Product, product_id)
        available = int(product.stock_qty or 0) - int(reserved.get(product_id, 0))
        if quantity > available:
            checks.append(
                {
                    "name": "可用库存",
                    "status": WARN,
                    "message": "%s 需要 %d，可用 %d" % (product.name, quantity, max(available, 0)),
                }
            )
            break
    else:
        if items:
            checks.append({"name": "可用库存", "status": "ok", "message": "所需数量均可由现有库存覆盖"})

    if delivery_date is not None:
        if delivery_date < datetime.now().replace(hour=0, minute=0, second=0, microsecond=0):
            issues.append(_issue(WARN, "delivery_past", "要求交货日期 %s 已过期" % delivery_date.strftime("%Y-%m-%d"), "delivery_date"))
        else:
            checks.append({"name": "交期", "status": "ok", "message": "要求交货 %s" % delivery_date.strftime("%Y-%m-%d")})

    duplicates = check_duplicates(
        db,
        file_sha256=file_sha256,
        customer_id=customer.id if customer else None,
        customer_order_no=customer_order_no,
        exclude_intake_id=exclude_intake_id,
    )
    issues.extend(duplicates["reasons"])
    checks.append(
        {
            "name": "重复检测",
            "status": ERROR if duplicates["sales_order_no"] or any(row["level"] == ERROR for row in duplicates["reasons"]) else (WARN if duplicates["reasons"] else "ok"),
            "message": duplicates["reasons"][0]["message"] if duplicates["reasons"] else "未发现重复订单",
        }
    )

    errors = [row for row in issues if row["level"] == ERROR]
    warns = [row for row in issues if row["level"] == WARN]
    risk_level = "high" if warns or duplicates["sales_order_no"] else ("medium" if [row for row in issues if row["level"] == INFO] else "low")
    if errors:
        risk_level = "high"
    return {
        "issues": issues,
        "checks": checks,
        "risk_level": risk_level,
        "hard_blocked": bool(errors),
        "total_amount": round(total_amount, 2),
        "duplicate": duplicates,
    }
