from __future__ import annotations
from typing import List, Optional, Tuple

from datetime import datetime
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, contains_eager, selectinload

from .. import list_filters
from ..audit import record
from ..config import settings
from ..database import get_db
from ..db_tx import retry_tx_endpoint
from ..deps import require_any_perm, require_perm
from ..models import Customer, Product, SalesOrder, SalesOrderItem, User
from ..permissions import user_has_permission
from ..schemas import SalesOrderCreate, SalesOrderUpdate, StatusUpdate
from ..scoping import ensure_owner, is_own_scope
from ..services import alerts, approvals
from ..services import approval_flow, credit_policy
from ..services import data_scope as data_scope_service
from ..services import finance_calc
from ..services import field_guard
from ..services import webhooks
from ..services import outbound as outbound_service
from ..services import reservation
from ..services import sales_orders as sales_service
from ..services.docx_render import build_default_document, build_docx_download, money
from ..services.product_type import ensure_product_type
from ..services.stock import apply_stock_change
from ..utils import serialize_sales_order

router = APIRouter(prefix="/api/sales-orders", tags=["销售订单"])

STATUS_TEXT = {
    "draft": "草稿",
    "pending": "待审批",
    "confirmed": "已确认",
    "completed": "已完成",
    "cancelled": "已取消",
}


def _get_order(db: Session, order_id: int, user: User, action: str = "查看") -> SalesOrder:
    order = db.get(SalesOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")
    ensure_owner(order.created_by, user, action)
    data_scope_service.ensure(
        db, user, "sales", action=action,
        owner=order.created_by, customer_id=order.customer_id,
    )
    return order


def _learn_aliases(db: Session, items, raw_customer_name: str, customer: Optional[Customer]) -> None:
    """兼容旧调用：别名学习统一由销售业务服务实现。"""
    sales_service.learn_aliases(db, items, raw_customer_name, customer)


@router.get("", summary="销售订单列表")
def list_orders(
    keyword: str = Query(""),
    status: str = Query(""),
    customer_id: Optional[int] = Query(None),
    created_by: str = Query(""),
    start_date: str = Query("", description="下单日期起（YYYY-MM-DD，含当天）"),
    end_date: str = Query("", description="下单日期止（YYYY-MM-DD，含当天）"),
    amount_min: Optional[float] = Query(None, description="订单金额下限"),
    amount_max: Optional[float] = Query(None, description="订单金额上限"),
    sort: str = Query("", description="排序：created_desc/date_desc/date_asc/amount_desc/amount_asc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_any_perm("sales:view", "outbound:view", "outbound:manage")),
):
    stmt = select(SalesOrder).join(Customer)
    stmt = data_scope_service.apply(
        db, user, "sales", stmt,
        owner_col=SalesOrder.created_by, customer_col=SalesOrder.customer_id,
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(SalesOrder.order_no.like(like), Customer.name.like(like)))
    if status:
        stmt = stmt.where(SalesOrder.status == status)
    if customer_id:
        stmt = stmt.where(SalesOrder.customer_id == customer_id)
    stmt = list_filters.apply_common_filters(
        stmt,
        SalesOrder,
        start_date=start_date,
        end_date=end_date,
        amount_min=amount_min,
        amount_max=amount_max,
        created_by=created_by,
    )
    subquery = stmt.subquery()
    total = db.scalar(select(func.count()).select_from(subquery)) or 0
    # 台账口径：当前筛选条件下的总额，而不是本页合计；必须从子查询取列，
    # 否则会和原表形成笛卡尔积，金额被重复计成 N 倍。
    amount_sum = db.scalar(
        select(func.coalesce(func.sum(subquery.c.total_amount), 0.0)).select_from(subquery)
    ) or 0.0
    rows = db.scalars(
        list_filters.apply_sort(stmt, SalesOrder, sort)
        # 列表序列化要读客户与明细/商品：一次性预加载，避免每单再发 2~3 条懒加载 SQL（N+1）
        .options(
            contains_eager(SalesOrder.customer),
            selectinload(SalesOrder.items).selectinload(SalesOrderItem.product),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "amount_sum": round(float(amount_sum), 2),
        "sort_options": list_filters.options_payload(),
        "items": [field_guard.mask_order_prices(db, user, "sales", serialize_sales_order(o)) for o in rows],
    }


@router.get("/{order_id}", summary="销售订单详情")
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_any_perm("sales:view", "outbound:view", "outbound:manage")),
):
    order = _get_order(db, order_id, user)
    data = field_guard.mask_order_prices(db, user, "sales", serialize_sales_order(order))
    data["shipment"] = outbound_service.order_progress(db, order)
    data["outbounds"] = [
        outbound_service.serialize(row, with_items=False)
        for row in sorted(order.outbounds, key=lambda item: item.id)
        if row.status != "cancelled"
    ]
    data["shipping_mode"] = settings.SALES_SHIPPING_MODE
    data["approval"] = approval_flow.describe(
        db, "sales", order.total_amount, order.approval_approved, order_id=order.id,
        ctx=approval_flow.context_for(db, "sales", order),
    )
    override = credit_policy.latest_override(db, order.id)
    data["credit_override"] = (
        {
            "id": override.id,
            "status": override.status,
            "reason": override.reason,
            "over_amount": override.over_amount,
            "requested_by": override.requested_by,
            "requested_at": override.requested_at,
            "decided_by": override.decided_by,
            "comment": override.comment,
        }
        if override is not None
        else None
    )
    return data


def _order_docx_data(order: SalesOrder) -> Tuple[dict, List[dict]]:
    """把订单拍平成 Word 占位符能直接使用的键值。"""
    customer = order.customer
    items = []
    total_quantity = 0
    for item in order.items:
        product = item.product
        total_quantity += item.quantity
        items.append(
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "category": product.category if product else "",
                "quantity": item.quantity,
                "unit_price": money(item.unit_price),
                "amount": money(item.amount),
            }
        )
    gross = round(sum(item.amount for item in order.items), 2)
    values = {
        "order_no": order.order_no,
        "order_date": order.order_date.strftime("%Y-%m-%d %H:%M") if order.order_date else "",
        "order_day": order.order_date.strftime("%Y-%m-%d") if order.order_date else "",
        "status": order.status,
        "status_text": STATUS_TEXT.get(order.status, order.status),
        "created_by": order.created_by or "",
        "created_at": order.created_at.strftime("%Y-%m-%d %H:%M") if order.created_at else "",
        "customer_name": customer.name if customer else "",
        "customer_contact": customer.contact if customer else "",
        "customer_phone": customer.phone if customer else "",
        "customer_email": customer.email if customer else "",
        "customer_address": customer.address if customer else "",
        "customer_level": customer.level if customer else "",
        "customer_credit_limit": money(customer.credit_limit) if customer else "0.00",
        "item_count": len(order.items),
        "total_quantity": total_quantity,
        "gross_amount": money(gross),
        "discount_amount": money(order.discount_amount),
        "total_amount": money(order.total_amount),
        "remark": order.remark or "",
    }
    return values, items


@router.get("/{order_id}/print.docx", summary="生成销售订单 Word 单据")
def print_order_docx(
    order_id: int,
    template_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:view")),
):
    order = _get_order(db, order_id, user, "打印")
    values, items = _order_docx_data(order)
    return build_docx_download(
        db,
        doc_type="sales_order",
        template_id=template_id,
        values=values,
        items=items,
        default_builder=build_default_document,
        default_title="销售订单",
        doc_no=order.order_no,
    )


@router.get("/{order_id}/delivery.docx", summary="生成销售送货单 Word 单据")
def print_delivery_docx(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:view")),
):
    order = _get_order(db, order_id, user, "打印")
    values, items = _order_docx_data(order)
    return build_docx_download(
        db,
        doc_type="sales_delivery",
        template_id=None,
        values=values,
        items=items,
        default_builder=build_default_document,
        default_title="送货单",
        doc_no=order.order_no,
    )


@router.post("", summary="创建销售订单（草稿）", dependencies=[Depends(require_perm("sales:manage"))])
@retry_tx_endpoint
def create_order(
    payload: SalesOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:manage")),
):
    order = sales_service.create_order(db, payload, user)
    customer = db.get(Customer, order.customer_id)
    db.commit()
    db.refresh(order)
    record(
        username=user.username,
        role=user.role,
        action="创建销售订单",
        resource=f"销售订单 {order.order_no}",
        detail=f"客户 {customer.name if customer else ''}，金额 {order.total_amount:,.2f}",
        request=request,
    )
    webhooks.emit(
        db,
        "sales_order.created",
        {
            "id": order.id,
            "order_no": order.order_no,
            "customer_name": customer.name if customer else "",
            "status": order.status,
            "total_amount": order.total_amount,
        },
        dedupe_key=f"sales_order:{order.id}:created",
    )
    return serialize_sales_order(order)


STATUS_ACTION_LABELS = {
    "submit": "提交审批",
    "approve": "审批通过",
    "reject": "审批驳回",
    "confirm": "确认订单",
    "complete": "完成订单",
    "cancel": "取消订单",
}


def _require(action: str, permission: str, user: User) -> None:
    if not user_has_permission(user, permission):
        raise HTTPException(status_code=403, detail=f"当前角色无此操作权限（{permission}）")


def _confirm_stock(db: Session, order: SalesOrder, user: User) -> List[str]:
    """确认订单：正式业务逻辑统一由销售业务服务实现，路由只负责事务与审计。"""
    return sales_service.confirm_order(db, order, user)


@router.post("/{order_id}/status", summary="变更订单状态（提交/审批/驳回/完成/取消）")
@retry_tx_endpoint
def change_status(
    order_id: int,
    payload: StatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:view")),
):
    order = _get_order(db, order_id, user, "操作")
    action = payload.action
    warnings: List[str] = []

    if action == "submit":
        _require(action, "sales:manage", user)
        approvals.ensure_status(order, ("draft",), "提交审批")
        # 按金额匹配审批规则：命中几条就走几级，没有规则时仍是一级
        order.approval_required = approval_flow.required_levels(
            db, "sales", order.total_amount, approval_flow.context_for(db, "sales", order)
        )
        order.approval_approved = 0
        order.status = "pending"
        approvals.log_action(db, "sales", order.id, "submit", user, payload.comment)

    elif action == "approve":
        approvals.ensure_status(order, ("pending",), "审批通过")
        # 级别权限由审批规则判定（默认仍是 sales:approve），支持会签/或签与委托代理
        result = approval_flow.perform_approval(db, "sales", order, user, payload.comment)
        if result["completed"]:
            warnings = _confirm_stock(db, order, user)
        else:
            # 会签未齐或还有下一级：保持待审批，返回审批链
            db.commit()
            db.refresh(order)
            data = serialize_sales_order(order)
            data["approval"] = approval_flow.describe(
                db, "sales", order.total_amount, order.approval_approved, order_id=order.id,
                ctx=approval_flow.context_for(db, "sales", order),
            )
            data["pending_next_level"] = result["level_complete"]
            record(
                username=user.username,
                role=user.role,
                action="销售订单审批通过",
                resource=f"销售订单 {order.order_no}",
                detail=(
                    f"第 {result['level']}/{result['required']} 级"
                    + ("" if result["level_complete"] else "（会签未齐）")
                ),
                request=request,
            )
            return data

    elif action == "reject":
        approvals.ensure_status(order, ("pending",), "审批驳回")
        level, _rule = approval_flow.ensure_level_permission(db, "sales", order, user)
        order.status = "draft"
        order.approval_approved = 0
        approvals.log_action(
            db, "sales", order.id, "reject", user, payload.comment or "驳回", level=level
        )

    elif action == "confirm":
        # 兼容旧接口：有审批权限的人可跳过审批直接确认
        _require(action, "sales:approve", user)
        approvals.ensure_status(order, ("draft",), "确认订单")
        warnings = _confirm_stock(db, order, user)

    elif action == "complete":
        _require(action, "sales:manage", user)
        if order.status != "confirmed":
            raise HTTPException(status_code=400, detail="只有已确认订单可以完成")
        order.status = "completed"

    elif action == "cancel":
        _require(action, "sales:manage", user)
        if order.status == "cancelled":
            raise HTTPException(status_code=400, detail="订单已取消")
        # 出库模式下库存已由出库单扣减，订单不能绕过出库单直接取消
        open_outbounds = [
            row for row in order.outbounds if row.status in ("draft", "shipped", "signed")
        ]
        if open_outbounds:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"该订单还有 {len(open_outbounds)} 张出库单（{open_outbounds[0].outbound_no} 等），"
                    "请先取消或在出库单里回库后再取消订单"
                ),
            )
        if order.status in ("confirmed", "completed") and settings.SALES_SHIPPING_MODE == "direct":
            for item in order.items:
                # 旧流程取消订单回库：退回默认仓库的第一个库位
                apply_stock_change(
                    db,
                    item.product,
                    "in",
                    item.quantity,
                    reason=f"销售订单 {order.order_no} 取消回库",
                    biz_type="销售取消回库",
                    ref_no=order.order_no,
                    username=user.username,
                )
        elif settings.SALES_SHIPPING_MODE == "outbound":
            # 出库模式下把已占用的库存释放掉
            reservation.release_for_order(db, order)
        order.status = "cancelled"

    else:
        raise HTTPException(status_code=400, detail=f"不支持的操作：{action}")

    db.commit()
    db.refresh(order)
    record(
        username=user.username,
        role=user.role,
        action="销售订单状态变更",
        resource=f"销售订单 {order.order_no}",
        detail=STATUS_ACTION_LABELS.get(action, action) + (f"：{payload.comment}" if payload.comment else ""),
        request=request,
    )
    data = serialize_sales_order(order)
    webhooks.emit(
        db,
        "sales_order.status",
        {
            "id": order.id,
            "order_no": order.order_no,
            "action": action,
            "status": order.status,
            "total_amount": order.total_amount,
        },
        dedupe_key=f"sales_order:{order.id}:{action}:{order.status}",
    )
    if settings.SALES_SHIPPING_MODE == "outbound":
        data["shipment"] = outbound_service.order_progress(db, order)
    if warnings:
        data["credit_warning"] = "；".join(warnings)
    if action in ("approve", "confirm"):
        # 销售出库后检查自动预警
        data["auto_alert"] = alerts.check_and_notify(
            db, [item.product_id for item in order.items], user.username, scene=f"销售出库 {order.order_no}"
        )
    return data


@router.get("/{order_id}/approvals", summary="销售订单审批轨迹")
def order_approvals(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:view")),
):
    order = _get_order(db, order_id, user)
    return [
        {
            "id": row.id,
            "action": row.action,
            "operator": row.operator,
            "principal": row.principal or row.operator,
            "role": row.role,
            "level": row.level,
            "comment": row.comment,
            "created_at": row.created_at,
        }
        for row in approvals.order_logs(db, "sales", order.id)
    ]


@router.put("/{order_id}", summary="编辑草稿销售订单", dependencies=[Depends(require_perm("sales:manage"))])
def update_order(
    order_id: int,
    payload: SalesOrderUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:manage")),
):
    """只允许编辑草稿单：已确认订单的库存已经扣减，改动必须走「取消 + 重开」。"""
    order = _get_order(db, order_id, user, "编辑")
    if order.status != "draft":
        raise HTTPException(status_code=400, detail="只有草稿订单可以编辑，已确认订单请先取消")

    from ..versioning import ensure_version, bump_version
    ensure_version(order, payload.expected_version)
    data = payload.model_dump(exclude_unset=True)

    customer = db.get(Customer, order.customer_id)
    if "customer_id" in data:
        customer = db.get(Customer, data["customer_id"])
        if not customer:
            raise HTTPException(status_code=400, detail="客户不存在")
        if is_own_scope(user) and customer.owner and customer.owner != user.username:
            raise HTTPException(status_code=403, detail="数据范围限制：该客户由其他销售负责")
        order.customer_id = customer.id
    if data.get("order_date"):
        order.order_date = data["order_date"]
    if "remark" in data:
        order.remark = data["remark"] or ""
    if "discount_amount" in data:
        order.discount_amount = max(data["discount_amount"] or 0, 0)
    if "tax_rate" in data:
        order.tax_rate = max(float(data["tax_rate"] or 0), 0)
    if "photo_path" in data:
        order.photo_path = data["photo_path"] or ""
    if "photo_name" in data:
        order.photo_name = data["photo_name"] or ""
    if data.get("photo_paths") is not None:
        order.photo_paths = json.dumps(data["photo_paths"], ensure_ascii=False)
    if "ocr_status" in data:
        order.ocr_status = data["ocr_status"] or ""
    if "ocr_raw" in data:
        order.ocr_raw = data["ocr_raw"] or ""

    if "items" in data:
        items = data["items"] or []
        if not items:
            raise HTTPException(status_code=400, detail="订单明细不能为空")
        order.items.clear()  # delete-orphan 会删除被移除的明细行
        product_ids = [item["product_id"] for item in items]
        products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()}
        for item in items:
            product = products.get(item["product_id"])
            if not product:
                raise HTTPException(status_code=400, detail=f"商品 {item['product_id']} 不存在")
            ensure_product_type(product, "finished_good", "销售订单")
            order.items.append(
                SalesOrderItem(
                    product_id=item["product_id"],
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    amount=finance_calc.line_amount(item["quantity"], item["unit_price"]),
                )
            )

    _learn_aliases(
        db, data.get("items") or [], data.get("raw_customer_name") or "", customer
    )
    db.flush()
    order.total_amount = finance_calc.money(
        finance_calc.to_decimal(finance_calc.sum_amounts(item.amount for item in order.items))
        - finance_calc.to_decimal(order.discount_amount)
    )
    bump_version(order)
    db.commit()
    db.refresh(order)
    record(
        username=user.username,
        role=user.role,
        action="编辑销售订单",
        resource=f"销售订单 {order.order_no}",
        detail=f"金额 {order.total_amount:,.2f}，明细 {len(order.items)} 行",
        request=request,
    )
    return serialize_sales_order(order)




@router.delete("/{order_id}", summary="删除草稿订单", dependencies=[Depends(require_perm("sales:manage"))])
def delete_order(
    order_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("sales:manage")),
):
    order = _get_order(db, order_id, user, "删除")
    if order.status != "draft":
        raise HTTPException(status_code=400, detail="仅草稿订单可删除，已确认订单请先取消")
    order_no = order.order_no
    db.delete(order)
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="删除销售订单",
        resource=f"销售订单 {order_no}",
        detail="删除草稿订单",
        request=request,
    )
    return {"ok": True}
