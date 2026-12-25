"""销售订单正式业务服务。

创建与确认是「正式业务动作」的唯一实现：HTTP 路由、客户订单确认、自动化工作流
都必须调用这里，禁止任何模块直接往 sales_orders 表写记录。

- 创建：校验客户数据范围、商品物料类型、金额，记别名，返回草稿订单；
- 确认：信用校验（含超额特批）→ 直发扣库存或出库模式占用可用量 → 置为已确认。
"""
from __future__ import annotations
from typing import List, Optional

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Customer, Product, SalesOrder, SalesOrderItem, User
from ..utils import gen_order_no
from ..versioning import claim_status
from . import credit as credit_service, credit_policy, finance_calc, matching, reservation
from .product_type import ensure_product_type
from .stock import deduct_stock


def _item_rows(items) -> List[dict]:
    """把 pydantic 明细或字典明细统一成普通字典，避免两套取值逻辑。"""
    rows: List[dict] = []
    for item in items or []:
        if isinstance(item, dict):
            rows.append(
                {
                    "product_id": int(item.get("product_id") or 0),
                    "quantity": item.get("quantity") or 0,
                    "unit_price": float(item.get("unit_price") or 0),
                    "raw_name": item.get("raw_name") or "",
                    "spec": item.get("spec") or "",
                    "unit": item.get("unit") or "",
                }
            )
        else:
            rows.append(
                {
                    "product_id": int(getattr(item, "product_id", 0) or 0),
                    "quantity": getattr(item, "quantity", 0),
                    "unit_price": float(getattr(item, "unit_price", 0) or 0),
                    "raw_name": getattr(item, "raw_name", "") or "",
                    "spec": getattr(item, "spec", "") or "",
                    "unit": getattr(item, "unit", "") or "",
                }
            )
    return rows


def learn_aliases(db: Session, rows, raw_customer_name: str, customer: Optional[Customer]) -> None:
    """把用户确认过的「识别名 → 商品/客户」记下来，下次识别直接命中。"""
    entries = []
    for row in _item_rows(rows):
        if row.get("product_id") and row.get("raw_name"):
            entries.append((row["product_id"], row["raw_name"]))
    if entries:
        names = matching.product_name_map(db, [product_id for product_id, _ in entries])
        matching.learn_item_aliases(db, entries, names, source="ocr")
    if raw_customer_name and customer:
        matching.learn_alias(
            db,
            "customer",
            customer.id,
            raw_customer_name,
            canonical=customer.name,
            source="ocr",
        )


def check_customer_scope(customer: Customer, user: User) -> None:
    """数据范围：销售员只能给本人负责的客户下单；公海客户可领取。"""
    from ..scoping import is_own_scope

    if not is_own_scope(user):
        return
    if customer.owner and customer.owner != user.username:
        raise HTTPException(status_code=403, detail="数据范围限制：该客户由其他销售负责")
    customer.owner = user.username


def build_order(
    db: Session,
    *,
    customer: Customer,
    items,
    user: User,
    order_date: Optional[datetime] = None,
    discount_amount: float = 0.0,
    tax_rate: float = 0.0,
    remark: str = "",
    photo_path: str = "",
    photo_name: str = "",
    photo_paths=None,
    ocr_status: str = "",
    ocr_raw: str = "",
    raw_customer_name: str = "",
    customer_order_no: str = "",
    source_intake_id: Optional[int] = None,
    source_file_sha256: str = "",
) -> SalesOrder:
    """构建并校验一张草稿销售订单（只 flush，不 commit，由调用方控制事务）。"""
    rows = _item_rows(items)
    if not rows:
        raise HTTPException(status_code=400, detail="订单明细不能为空")

    order = SalesOrder(
        order_no=gen_order_no(db, SalesOrder, "SO"),
        customer_id=customer.id,
        order_date=order_date or datetime.now(),
        discount_amount=max(float(discount_amount or 0), 0),
        tax_rate=max(float(tax_rate or 0), 0),
        remark=remark or "",
        photo_path=photo_path or "",
        photo_name=photo_name or "",
        photo_paths=photo_paths or "",
        ocr_status=ocr_status or "",
        ocr_raw=ocr_raw or "",
        created_by=user.username,
        status="draft",
        customer_order_no=(customer_order_no or "")[:60],
        source_intake_id=source_intake_id,
        source_file_sha256=source_file_sha256 or "",
    )

    product_ids = [row["product_id"] for row in rows]
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()}
    total = 0.0
    for row in rows:
        product = products.get(row["product_id"])
        if not product:
            raise HTTPException(status_code=400, detail=f"商品 {row['product_id']} 不存在")
        if not product.is_active:
            raise HTTPException(status_code=400, detail=f"商品「{product.name}」已停用，不能下单")
        ensure_product_type(product, "finished_good", "销售订单")
        amount = finance_calc.line_amount(row["quantity"], row["unit_price"])
        total += amount
        order.items.append(
            SalesOrderItem(
                product_id=row["product_id"],
                quantity=row["quantity"],
                unit_price=row["unit_price"],
                amount=amount,
            )
        )
    order.total_amount = finance_calc.money(
        finance_calc.to_decimal(total) - finance_calc.to_decimal(order.discount_amount)
    )
    learn_aliases(db, rows, raw_customer_name, customer)
    db.add(order)
    db.flush()
    return order


def create_order(db: Session, payload, user: User) -> SalesOrder:
    """从标准建单入参创建草稿订单（HTTP 与自动化共用）。"""
    customer = db.get(Customer, payload.customer_id)
    if not customer:
        raise HTTPException(status_code=400, detail="客户不存在")
    if not customer.name:
        raise HTTPException(status_code=400, detail="客户档案不完整，请先补全客户名称")
    check_customer_scope(customer, user)
    if not payload.items:
        raise HTTPException(status_code=400, detail="订单明细不能为空")

    photo_paths = ""
    pages = getattr(payload, "photo_paths", None)
    if pages:
        import json

        photo_paths = json.dumps(
            [page.model_dump() if hasattr(page, "model_dump") else page for page in pages],
            ensure_ascii=False,
        )
    return build_order(
        db,
        customer=customer,
        items=payload.items,
        user=user,
        order_date=getattr(payload, "order_date", None),
        discount_amount=getattr(payload, "discount_amount", 0) or 0,
        tax_rate=getattr(payload, "tax_rate", 0) or 0,
        remark=getattr(payload, "remark", "") or "",
        photo_path=getattr(payload, "photo_path", "") or "",
        photo_name=getattr(payload, "photo_name", "") or "",
        photo_paths=photo_paths,
        ocr_status=getattr(payload, "ocr_status", "") or "",
        ocr_raw=getattr(payload, "ocr_raw", "") or "",
        raw_customer_name=getattr(payload, "raw_customer_name", "") or "",
    )


def confirm_order(db: Session, order: SalesOrder, user: User) -> List[str]:
    """确认订单；出库模式下只确认单据，库存由出库单扣减。返回信用告警。"""
    for item in order.items:
        ensure_product_type(item.product, "finished_good", "销售出库")
    # 信用校验放在扣库存之前：block 策略下超额订单不允许出库
    credit = credit_service.check_order(db, order)
    if credit.get("blocked"):
        override = credit_policy.approved_override(db, order.id)
        if override is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    credit["message"]
                    + "；请先回收欠款、调整信用额度，或在订单详情里申请「超额特批」"
                ),
            )

    if settings.SALES_SHIPPING_MODE == "direct":
        # 兼容旧流程：审批通过即出库扣减库存
        shortages = [
            f"{item.product.name}（需 {item.quantity}，库存 {item.product.stock_qty}）"
            for item in order.items
            if item.product.stock_qty < item.quantity
        ]
        if shortages:
            raise HTTPException(status_code=400, detail="库存不足：" + "；".join(shortages))
        # 声明式状态转换先取得订单行写锁，并发重复确认只有一个请求能进入扣库存。
        if not claim_status(db, order, ("draft", "pending"), "confirmed"):
            raise HTTPException(status_code=400, detail="订单状态已变化，不能重复确认")
        for item in order.items:
            deduct_stock(
                db,
                item.product,
                item.quantity,
                reason=f"销售订单 {order.order_no} 出库",
                biz_type="销售出库",
                ref_no=order.order_no,
                username=user.username,
            )
    else:
        # 出库模式：确认订单只占用可用量，库存等出库单确认时才扣
        reservation.reserve_for_order(db, order, user)
    order.status = "confirmed"
    return [credit["message"]] if credit.get("warn") else []


def confirm_order_allow_shortage(db: Session, order: SalesOrder, user: User) -> List[str]:
    """欠货确认：库存不足时按可用量占用，缺口交给自动工作中心采购/生产补齐。

    只用于「客户订单收件箱确认」这一条人工决策路径：销售已看到缺货提示并确认接单。
    人工建单与人工确认仍走 `confirm_order` 的严格库存校验，行为不变。
    返回缺货说明，便于前端展示「已确认、部分欠货」。
    """
    if settings.SALES_SHIPPING_MODE != "outbound":
        raise HTTPException(status_code=400, detail="直发出库模式不支持欠货确认，请先补货再确认")
    for item in order.items:
        ensure_product_type(item.product, "finished_good", "销售出库")
    credit = credit_service.check_order(db, order)
    if credit.get("blocked"):
        override = credit_policy.approved_override(db, order.id)
        if override is None:
            raise HTTPException(
                status_code=400,
                detail=credit["message"] + "；请先回收欠款、调整信用额度，或在订单详情里申请「超额特批」",
            )

    quantities = {}
    shortages: List[str] = []
    for item in order.items:
        quantities[item.product_id] = quantities.get(item.product_id, 0) + int(item.quantity)
    available_map = reservation.available_quantities(db, quantities, lock=True)
    reserve_rows = {}
    for product_id, quantity in quantities.items():
        product = db.get(Product, product_id)
        available = max(int(available_map.get(product_id, 0)), 0)
        take = min(quantity, available)
        if take > 0:
            reserve_rows[product_id] = take
        if take < quantity:
            shortages.append("%s 缺 %d" % (product.name, quantity - take))
    if reserve_rows:
        reservation.reserve_quantities(db, order, reserve_rows, user, check_available=False)
    order.status = "confirmed"
    return shortages
