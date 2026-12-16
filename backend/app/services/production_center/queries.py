"""生产工单共享读取查询。

新旧生产入口共用同一套查询条件、分页和排序键，避免各自拼 SQL 造成列表口径漂移；
序列化仍由各自适配层负责（旧接口保留历史字段，新中心返回执行账本）。
"""
from __future__ import annotations

from typing import Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ...models import Product, ProductionMaterial, ProductionOrder


def _order_options(*, legacy: bool):
    options = [
        selectinload(ProductionOrder.product),
        selectinload(ProductionOrder.bom),
        selectinload(ProductionOrder.warehouse),
        selectinload(ProductionOrder.line),
        selectinload(ProductionOrder.materials),
        selectinload(ProductionOrder.expenses),
    ]
    if legacy:
        options.extend(
            [
                selectinload(ProductionOrder.materials).selectinload(ProductionMaterial.product),
                selectinload(ProductionOrder.processes),
            ]
        )
    return options


def list_orders_page(
    db: Session,
    *,
    keyword: str = "",
    status: str = "",
    line_id: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
    legacy: bool = False,
) -> Tuple[int, list[ProductionOrder]]:
    """返回 (total, rows)。legacy 保留旧接口按 id 倒序；新中心按优先级倒序。"""
    stmt = (
        select(ProductionOrder)
        .options(*_order_options(legacy=legacy))
        .join(Product, Product.id == ProductionOrder.product_id)
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(ProductionOrder.order_no.like(like), Product.name.like(like)))
    if status:
        stmt = stmt.where(ProductionOrder.status == status)
    if line_id is not None and not legacy:
        stmt = stmt.where(ProductionOrder.line_id == line_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order_by = [ProductionOrder.id.desc()]
    if not legacy:
        order_by = [ProductionOrder.priority.desc(), ProductionOrder.id.desc()]
    rows = db.scalars(
        stmt.order_by(*order_by)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return int(total), list(rows)


def load_order(db: Session, order_id: int, *, legacy: bool = False) -> ProductionOrder:
    """按 id 读取工单；旧接口保留原错误文案，新中心保留“生产工单”文案。"""
    order = db.scalar(
        select(ProductionOrder)
        .options(*_order_options(legacy=legacy))
        .where(ProductionOrder.id == order_id)
    )
    if not order:
        raise HTTPException(
            status_code=404,
            detail="生产订单不存在" if legacy else "生产工单不存在",
        )
    return order
