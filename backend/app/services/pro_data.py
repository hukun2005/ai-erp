"""3.0 专业数据展示服务：库存行级明细、采购结算、流程总览、BOM 主从与基础资料中心。

口径与来源（全部来自真实表或既有服务，展示层不做业务计算）：

- 库存行：``stock_balances``（商品 × 仓库 × 库位 × 批次）逐行展开；冻结取行上的
  ``frozen_qty``，预留是商品级（``stock_reservations`` 活跃行），按库存行数量比例
  分摊到行并在协议里标注 ``reserved_scope="allocated"``；待入库/在途同样是商品级，
  标注 ``scope="product"``，不并入实际库存，也不参与行合计。
- 采购结算：入库行 + 采购订单累计到货（与 ``purchasing.receipt_summary`` 同口径：
  只统计已确认入库）+ 进项发票（``invoices.order_no``）+ 应付（订单金额 − 已确认
  采购退货）+ 已付（``supplier_payment_allocations`` 且付款单 posted，真实核销）。
  付款核销粒度是采购订单，订单级金额在每行重复展示并标注 ``scope="order"``，
  不按行分摊，避免用行金额除以订单金额伪造按行付款。
- 流程总览：只做状态计数；异常按显式规则计算，规则文本随接口返回，前端可展示口径。
- BOM：主表/子件/成本/影响全部复用 ``routers.bom`` 的序列化与版本链，本服务只补
  默认领料仓库/库位解析、成本汇总与版本对比。
- 基础资料：分类树计数 + 主数据服务端分页 + 商品 360（库存分布/历史交易/BOM 与
  供应商关系），全部按内部稳定 ID 关联，不重复创建主数据。

禁止：不返回编造字段。模型里没有来源的字段（设备编号、序列号台账）在
``field_notes``/``unsupported_fields`` 里明确标注，界面上不出现假数据。
BOM 替代料已有 ``bom_item_substitutes`` 表，按真实主数据返回，不再标注为不支持。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..models import (
    BillOfMaterials,
    BomItem,
    BomItemSubstitute,
    Customer,
    InboundItem,
    InboundOrder,
    Invoice,
    OutboundOrder,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReturn,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
    StockLog,
    StorageLocation,
    Supplier,
    SupplierPayment,
    UnitConversion,
    UnitGroup,
    Warehouse,
)
from ..permissions import has_permission
from . import payables, reservation

MAX_PAGE_SIZE = 200


def _has_any_perm(role: str, permissions: Optional[Iterable[str]], *needed: str) -> bool:
    """敏感字段可见性统一走最终有效权限（多角色 + 用户级授权/收回）。

    未传入 permissions 时回落到角色模板（兼容服务层直接调用/历史测试）。
    """
    if permissions is not None:
        perms = set(permissions)
        return "*" in perms or any(item in perms for item in needed)
    return any(has_permission(role, item) for item in needed)


def _can_view_cost(role: str, permissions: Optional[Iterable[str]] = None) -> bool:
    return _has_any_perm(role, permissions, "finance:view", "purchase:view", "inventory:view")
MAX_EXPORT_ROWS = 10000

# 模型里没有来源的字段：如实返回原因，界面按需隐藏，不编造
INVENTORY_FIELD_NOTES = {
    "serial_no": "商品未启用序列号台账，库存行不展示序列号",
    "equipment_no": "系统没有设备主数据，库存行不展示设备编号",
    "customer_item_no": "客户料号来自商品主数据；未维护时显示「未维护」，不按 BOM 行反推",
}
BOM_UNSUPPORTED_FIELDS = {
    "organization": "BOM 没有公司/组织字段，按单组织部署处理",
}
SETTLEMENT_SCOPE_NOTE = (
    "应付＝该订单已确认入库金额（非订单金额），已付/未付为采购订单级口径，"
    "同单多行入库重复展示，不按行分摊"
)


# ---------------- 通用 ----------------
def _page_args(page: int, page_size: int) -> Tuple[int, int]:
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), MAX_PAGE_SIZE)
    return page, page_size


def _like(keyword: str) -> str:
    return f"%{(keyword or '').strip()}%"


def _offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size


def _pages(total: int, page_size: int) -> int:
    return int(math.ceil(total / page_size)) if page_size else 0


def _parse_sorts(sort_by: str, order: str) -> List[Tuple[str, str]]:
    """解析多字段排序：``actual_qty:desc,unit_cost:asc``，最多 5 个字段。"""
    items: List[Tuple[str, str]] = []
    for part in (sort_by or "").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            key, direction = part.rsplit(":", 1)
        else:
            key, direction = part, order or "asc"
        items.append((key.strip(), "desc" if str(direction).lower() == "desc" else "asc"))
    return items[:5]


def _money(value) -> float:
    return round(float(value or 0), 2)


def _num(value) -> float:
    return round(float(value or 0), 4)


# ---------------- 库存行级明细 ----------------
def _cost_expr():
    """库存单价：批次成本层优先，其次移动加权均价，再回退物料成本价。"""
    return func.coalesce(
        func.nullif(StockBalance.unit_cost, 0),
        Product.avg_cost,
        Product.cost_price,
        0.0,
    )


def _inventory_conditions(
    keyword: str,
    warehouse_id: Optional[int],
    category: str,
    batch_no: str,
    location_id: Optional[int],
    stock_status: str,
) -> List:
    conditions: List = []
    keyword = (keyword or "").strip()
    if keyword:
        like = _like(keyword)
        conditions.append(
            or_(
                Product.sku.like(like),
                Product.name.like(like),
                Product.spec.like(like),
                Product.model.like(like),
                Product.customer_item_no.like(like),
                StockBalance.batch_no.like(like),
            )
        )
    if warehouse_id:
        conditions.append(StockBalance.warehouse_id == int(warehouse_id))
    if category:
        conditions.append(Product.category == category)
    if batch_no:
        conditions.append(StockBalance.batch_no == batch_no)
    if location_id:
        conditions.append(StockBalance.location_id == int(location_id))
    status = (stock_status or "").strip()
    if status == "all":
        pass
    elif status == "frozen":
        conditions.append(StockBalance.frozen_qty > 0)
    elif status == "zero":
        conditions.append(StockBalance.quantity <= 0)
    else:
        # 默认只看有余额的库存行，避免空行淹没专业明细
        conditions.append(StockBalance.quantity > 0)
    return conditions


def _inventory_stmt(conditions: List):
    return (
        select(StockBalance, Product, Warehouse, StorageLocation)
        .join(Product, Product.id == StockBalance.product_id)
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
        .where(*conditions)
    )


INVENTORY_SORT_FIELDS = {
    "warehouse_code": lambda: Warehouse.code,
    "location_code": lambda: StorageLocation.code,
    "product_sku": lambda: Product.sku,
    "product_name": lambda: Product.name,
    "category": lambda: Product.category,
    "batch_no": lambda: StockBalance.batch_no,
    "actual_qty": lambda: StockBalance.quantity,
    "frozen_qty": lambda: StockBalance.frozen_qty,
    "unit_cost": _cost_expr,
    "amount": lambda: StockBalance.quantity * _cost_expr(),
    "updated_at": lambda: StockBalance.updated_at,
}


def _inventory_order(sort_by: str, order: str) -> List:
    default = [
        Warehouse.code.asc(),
        StorageLocation.code.asc(),
        Product.sku.asc(),
        StockBalance.batch_no.asc(),
    ]
    clauses: List = []
    for key, direction in _parse_sorts(sort_by, order):
        if key not in INVENTORY_SORT_FIELDS:
            continue
        column = INVENTORY_SORT_FIELDS[key]()
        clauses.append(column.desc() if direction == "desc" else column.asc())
    if not clauses:
        return default
    clauses.append(StockBalance.id.asc())
    return clauses


def _allocate_reserved(db: Session, product_ids: List[int]) -> Dict[int, int]:
    """把商品级预留按库存行数量比例分摊到行，余数给数量最大的行。

    分摊只为行级展示，合计与 ``reservation.reserved_map`` 完全一致；商品级可用量
    仍以汇总为准，前端不得自行相减后回写。
    """
    ids = sorted({int(pid) for pid in product_ids})
    if not ids:
        return {}
    totals = {
        int(pid): int(qty or 0)
        for pid, qty in db.execute(
            select(StockBalance.product_id, func.sum(StockBalance.quantity))
            .where(StockBalance.product_id.in_(ids))
            .group_by(StockBalance.product_id)
        ).all()
    }
    rows = db.execute(
        select(StockBalance.id, StockBalance.product_id, StockBalance.quantity)
        .where(StockBalance.product_id.in_(ids))
        .order_by(StockBalance.product_id, StockBalance.quantity.desc(), StockBalance.id)
    ).all()
    reserved = reservation.reserved_map(db, ids) if len(ids) <= 2000 else reservation.reserved_map(db)
    grouped: Dict[int, List[Tuple[int, int]]] = {}
    for balance_id, product_id, quantity in rows:
        grouped.setdefault(int(product_id), []).append((int(balance_id), int(quantity or 0)))
    result: Dict[int, int] = {}
    for product_id, balances in grouped.items():
        total = totals.get(product_id, 0)
        if total <= 0:
            continue
        budget = min(int(reserved.get(product_id, 0)), total)
        if budget <= 0:
            continue
        remaining = budget
        for balance_id, quantity in balances:
            if remaining <= 0:
                break
            share = min(budget * quantity // total, remaining, quantity)
            if share > 0:
                result[balance_id] = share
                remaining -= share
        if remaining > 0:
            largest = max(balances, key=lambda row: row[1])[0]
            result[largest] = result.get(largest, 0) + remaining
    return result


def _inventory_payload(db: Session, rows: List, can_view: bool) -> List[dict]:
    product_ids = sorted({int(row[1].id) for row in rows})
    if not product_ids:
        return []
    from . import inventory_center

    frozen_map = inventory_center.frozen_map(db, product_ids)
    pending_in = inventory_center.pending_in_map(db, product_ids)
    from . import transfer

    in_transit = transfer.in_transit_map(db)
    moves = inventory_center.last_move_map(db, product_ids)
    allocated = _allocate_reserved(db, product_ids)
    items: List[dict] = []
    for balance, product, warehouse, location in rows:
        actual = int(balance.quantity or 0)
        frozen = int(balance.frozen_qty or 0)
        reserved_qty = int(allocated.get(balance.id, 0))
        unit_cost = float(_row_cost(balance, product))
        items.append(
            {
                "balance_id": balance.id,
                "product_id": product.id,
                "warehouse_id": warehouse.id,
                "warehouse_code": warehouse.code,
                "warehouse_name": warehouse.name,
                "location_id": location.id,
                "location_code": location.code,
                "location_name": location.name,
                "category": product.category,
                "product_sku": product.sku,
                "product_name": product.name,
                "spec": product.spec,
                "model": product.model or "",
                "unit": product.unit,
                "customer_item_no": product.customer_item_no or "",
                "customer_item_no_maintained": bool(product.customer_item_no),
                "batch_no": balance.batch_no or "",
                "expiry_date": balance.expiry_date,
                "serial_managed": bool(product.serial_managed),
                "actual_qty": actual,
                "frozen_qty": frozen,
                "reserved_qty": reserved_qty,
                "reserved_scope": "allocated",
                "available_qty": actual - frozen - reserved_qty,
                "pending_in_qty": int(pending_in.get(product.id, 0)),
                "in_transit_qty": int(in_transit.get(product.id, 0)),
                "product_scope": "product",
                "unit_cost": round(unit_cost, 4) if can_view else None,
                "amount": _money(actual * unit_cost) if can_view else None,
                "cost_masked": not can_view,
                "last_in_at": moves.get(product.id, {}).get("last_in_at"),
                "last_out_at": moves.get(product.id, {}).get("last_out_at"),
                "stock_status": "缺货" if actual <= 0 else ("冻结" if frozen > 0 else "正常"),
                "safety_stock": int(product.safety_stock or 0),
            }
        )
    return items


def _row_cost(balance: StockBalance, product: Product) -> float:
    if float(balance.unit_cost or 0) > 0:
        return float(balance.unit_cost)
    if float(product.avg_cost or 0) > 0:
        return float(product.avg_cost)
    return float(product.cost_price or 0)


def inventory_lines(
    db: Session,
    *,
    keyword: str = "",
    warehouse_id: Optional[int] = None,
    category: str = "",
    batch_no: str = "",
    location_id: Optional[int] = None,
    stock_status: str = "",
    sort_by: str = "",
    order: str = "asc",
    page: int = 1,
    page_size: int = 20,
    role: str = "admin",
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """库存行级明细：服务端分页/排序/筛选 + 合计，成本按字段权限脱敏。"""
    page, page_size = _page_args(page, page_size)
    conditions = _inventory_conditions(
        keyword, warehouse_id, category, batch_no, location_id, stock_status
    )
    cost = _cost_expr()
    total = int(
        db.scalar(
            select(func.count(StockBalance.id))
            .select_from(StockBalance)
            .join(Product, Product.id == StockBalance.product_id)
            .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
            .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
            .where(*conditions)
        )
        or 0
    )
    agg = db.execute(
        select(
            func.coalesce(func.sum(StockBalance.quantity), 0),
            func.coalesce(func.sum(StockBalance.frozen_qty), 0),
            func.coalesce(func.sum(StockBalance.quantity * cost), 0),
        )
        .select_from(StockBalance)
        .join(Product, Product.id == StockBalance.product_id)
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
        .where(*conditions)
    ).one()
    product_ids = [
        int(pid)
        for (pid,) in db.execute(
            select(StockBalance.product_id)
            .select_from(StockBalance)
            .join(Product, Product.id == StockBalance.product_id)
            .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
            .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
            .where(*conditions)
            .distinct()
        ).all()
    ]
    reserved_total = 0
    if product_ids:
        reserved_map = (
            reservation.reserved_map(db, product_ids)
            if len(product_ids) <= 2000
            else reservation.reserved_map(db)
        )
        reserved_total = sum(int(value or 0) for value in reserved_map.values())
    rows = db.execute(
        _inventory_stmt(conditions)
        .order_by(*_inventory_order(sort_by, order))
        .offset(_offset(page, page_size))
        .limit(page_size)
    ).all()
    can_view = _can_view_cost(role, permissions)
    actual_total = int(agg[0] or 0)
    frozen_total = int(agg[1] or 0)
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": _pages(total, page_size),
        "items": _inventory_payload(db, rows, can_view),
        "summary": {
            "row_count": total,
            "product_count": len(product_ids),
            "actual_qty": actual_total,
            "reserved_qty": reserved_total,
            "frozen_qty": frozen_total,
            "available_qty": actual_total - reserved_total - frozen_total,
            "amount": _money(agg[2]) if can_view else None,
            "amount_masked": not can_view,
            "formula": "可用 = 实际 − 预留 − 冻结；待入库/在途为商品级，不并入实际库存",
        },
        "field_notes": dict(INVENTORY_FIELD_NOTES),
    }


def inventory_export_rows(
    db: Session,
    *,
    keyword: str = "",
    warehouse_id: Optional[int] = None,
    category: str = "",
    batch_no: str = "",
    location_id: Optional[int] = None,
    stock_status: str = "",
    sort_by: str = "",
    order: str = "asc",
    role: str = "admin",
    permissions: Optional[Iterable[str]] = None,
    limit: int = MAX_EXPORT_ROWS,
) -> List[dict]:
    """导出用：与列表同一套筛选与排序，超过上限截断并保留真实顺序。"""
    conditions = _inventory_conditions(
        keyword, warehouse_id, category, batch_no, location_id, stock_status
    )
    rows = db.execute(
        _inventory_stmt(conditions)
        .order_by(*_inventory_order(sort_by, order))
        .limit(min(int(limit or MAX_EXPORT_ROWS), MAX_EXPORT_ROWS))
    ).all()
    return _inventory_payload(db, rows, _can_view_cost(role, permissions))


# ---------------- 采购入库及结算明细 ----------------
def _order_maps(db: Session, order_ids: List[int]) -> dict:
    """批量取订单级口径：订购量、累计到货、入库金额、发票、退货、付款核销。"""
    if not order_ids:
        return {
            "ordered": {},
            "received": {},
            "received_amount": {},
            "invoiced": {},
            "returned": {},
            "paid": {},
            "orders": {},
        }
    ordered: Dict[Tuple[int, int], dict] = {}
    for order_id, product_id, quantity, unit_price in db.execute(
        select(
            PurchaseOrderItem.order_id,
            PurchaseOrderItem.product_id,
            func.sum(PurchaseOrderItem.quantity),
            func.max(PurchaseOrderItem.unit_price),
        )
        .where(PurchaseOrderItem.order_id.in_(order_ids))
        .group_by(PurchaseOrderItem.order_id, PurchaseOrderItem.product_id)
    ).all():
        ordered[(int(order_id), int(product_id))] = {
            "quantity": int(quantity or 0),
            "unit_price": _num(unit_price),
        }
    received: Dict[Tuple[int, int], int] = {}
    for order_id, product_id, quantity in db.execute(
        select(
            InboundOrder.purchase_order_id,
            InboundItem.product_id,
            func.sum(InboundItem.quantity),
        )
        .join(InboundItem, InboundItem.inbound_id == InboundOrder.id)
        .where(InboundOrder.purchase_order_id.in_(order_ids))
        .where(InboundOrder.status == "confirmed")
        .group_by(InboundOrder.purchase_order_id, InboundItem.product_id)
    ).all():
        received[(int(order_id), int(product_id))] = int(quantity or 0)
    orders = {
        int(row.id): row
        for row in db.scalars(select(PurchaseOrder).where(PurchaseOrder.id.in_(order_ids))).all()
    }
    order_nos = [row.order_no for row in orders.values() if row.order_no]
    invoiced: Dict[str, float] = {}
    if order_nos:
        for order_no, amount in db.execute(
            select(Invoice.order_no, func.sum(Invoice.total_amount))
            .where(Invoice.direction == "purchase")
            .where(Invoice.status != "voided")
            .where(Invoice.order_no.in_(order_nos))
            .group_by(Invoice.order_no)
        ).all():
            invoiced[str(order_no)] = _money(amount)
    returned: Dict[int, float] = {}
    for order_id, amount in db.execute(
        select(PurchaseReturn.order_id, func.sum(PurchaseReturn.total_amount))
        .where(PurchaseReturn.status == "confirmed")
        .where(PurchaseReturn.order_id.in_(order_ids))
        .group_by(PurchaseReturn.order_id)
    ).all():
        returned[int(order_id)] = _money(amount)
    basis = {
        oid: item
        for oid, item in payables.payable_basis(db).items()
        if oid in set(order_ids)
    }
    return {
        "ordered": ordered,
        "received": received,
        # 应付入账基数：已确认入库金额（旧库无入库单的历史订单回退订单金额）
        "received_amount": {oid: item["amount"] for oid, item in basis.items()},
        "received_date": {oid: item["date"] for oid, item in basis.items()},
        "invoiced": invoiced,
        "returned": returned,
        "paid": payables.allocated_by_order(db),
        "orders": orders,
    }


def _settlement_status(payable: float, paid: float) -> str:
    if payable <= 0.005:
        return "无需结算"
    if paid >= payable - 0.005:
        return "已结清"
    if paid > 0.005:
        return "部分付款"
    return "未付款"


def _invoice_status(invoiced: float, payable: float) -> str:
    if payable <= 0.005:
        return "无需开票"
    if invoiced >= payable - 0.005:
        return "已开票"
    if invoiced > 0.005:
        return "部分开票"
    return "未开票"


PURCHASE_STATUS_LABELS = {
    "draft": "草稿",
    "pending": "待审核",
    "ordered": "已下单",
    "received": "已入库",
    "cancelled": "已取消",
}
INBOUND_STATUS_LABELS = {"draft": "待入库", "confirmed": "已入库", "cancelled": "已取消"}


def _settlement_conditions(
    keyword: str,
    supplier_id: Optional[int],
    inbound_status: str,
    start_date: Optional[str],
    end_date: Optional[str],
    settlement_status: str,
) -> List:
    conditions: List = []
    keyword = (keyword or "").strip()
    if keyword:
        like = _like(keyword)
        conditions.append(
            or_(
                Supplier.name.like(like),
                InboundOrder.inbound_no.like(like),
                PurchaseOrder.order_no.like(like),
                Product.sku.like(like),
                Product.name.like(like),
            )
        )
    if supplier_id:
        conditions.append(InboundOrder.supplier_id == int(supplier_id))
    status = (inbound_status or "").strip()
    if status:
        conditions.append(InboundOrder.status == status)
    if start_date:
        conditions.append(InboundOrder.receipt_date >= datetime.fromisoformat(start_date))
    if end_date:
        conditions.append(
            InboundOrder.receipt_date < datetime.fromisoformat(end_date) + timedelta(days=1)
        )
    return conditions


def purchase_settlement(
    db: Session,
    *,
    keyword: str = "",
    supplier_id: Optional[int] = None,
    inbound_status: str = "",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    settlement_status: str = "",
    sort_by: str = "",
    order: str = "desc",
    page: int = 1,
    page_size: int = 20,
    role: str = "admin",
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """采购入库行 + 订单级发票/应付/已付/未付，金额全部来自真实单据与核销。"""
    page, page_size = _page_args(page, page_size)
    conditions = _settlement_conditions(
        keyword, supplier_id, inbound_status, start_date, end_date, settlement_status
    )
    stmt = (
        select(InboundItem, InboundOrder, Product, Supplier, PurchaseOrder)
        .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
        .join(Product, Product.id == InboundItem.product_id)
        .join(Supplier, Supplier.id == InboundOrder.supplier_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
        .where(*conditions)
    )
    total = int(
        db.scalar(
            select(func.count(InboundItem.id))
            .select_from(InboundItem)
            .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
            .join(Product, Product.id == InboundItem.product_id)
            .join(Supplier, Supplier.id == InboundOrder.supplier_id)
            .outerjoin(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
            .where(*conditions)
        )
        or 0
    )
    sort_map = {
        "inbound_no": InboundOrder.inbound_no,
        "receipt_date": InboundOrder.receipt_date,
        "supplier_name": Supplier.name,
        "product_sku": Product.sku,
        "this_qty": InboundItem.quantity,
        "amount": InboundItem.amount,
    }
    order_clauses: List = []
    for key, direction in _parse_sorts(sort_by, order):
        if key in sort_map:
            column = sort_map[key]
            order_clauses.append(column.desc() if direction == "desc" else column.asc())
    if not order_clauses:
        order_clauses = [InboundOrder.receipt_date.desc()]
    order_clauses.append(InboundItem.id.asc())
    if settlement_status:
        # 结算状态由订单级应付/已付派生，SQL 无法直接过滤：先取全量（上限 1 万行），
        # 过滤后再分页，total 用过滤后的真实行数。
        rows = db.execute(stmt.order_by(*order_clauses).limit(MAX_EXPORT_ROWS)).all()
    else:
        rows = db.execute(
            stmt.order_by(*order_clauses).offset(_offset(page, page_size)).limit(page_size)
        ).all()
    order_ids = sorted({int(row[4].id) for row in rows if row[4] is not None})
    maps = _order_maps(db, order_ids)
    can_view_amount = _has_any_perm(role, permissions, "inventory:view", "purchase:view", "finance:view")
    can_view_payment = _has_any_perm(role, permissions, "payable:view", "finance:view")
    can_view_invoice = _has_any_perm(role, permissions, "invoice:view", "finance:view")

    def payment_or_none(value: float):
        return _money(value) if can_view_payment else None

    items: List[dict] = []
    for item, inbound, product, supplier, order in rows:
        order_id = int(order.id) if order is not None else None
        ordered = maps["ordered"].get((order_id, item.product_id), {}) if order_id else {}
        purchase_qty = ordered.get("quantity")
        cumulative = maps["received"].get((order_id, item.product_id), 0) if order_id else 0
        remaining = max(int(purchase_qty or 0) - cumulative, 0) if purchase_qty is not None else None
        payable = 0.0
        paid = 0.0
        invoiced = 0.0
        if order is not None:
            payable = max(
                _money(maps["received_amount"].get(order_id, 0.0))
                - _money(maps["returned"].get(order_id)),
                0.0,
            )
            paid = _money(maps["paid"].get(order_id, 0))
            invoiced = _money(maps["invoiced"].get(order.order_no, 0))
        items.append(
            {
                "inbound_item_id": item.id,
                "inbound_id": inbound.id,
                "inbound_no": inbound.inbound_no,
                "inbound_status": inbound.status,
                "inbound_status_label": INBOUND_STATUS_LABELS.get(inbound.status, inbound.status),
                "receipt_date": inbound.receipt_date,
                "supplier_id": supplier.id,
                "supplier_name": supplier.name,
                "purchase_order_id": order_id,
                "purchase_order_no": order.order_no if order is not None else "",
                "purchase_status": order.status if order is not None else "",
                "purchase_status_label": PURCHASE_STATUS_LABELS.get(order.status, "") if order is not None else "",
                "product_id": product.id,
                "product_sku": product.sku,
                "product_name": product.name,
                "spec": product.spec,
                "base_unit": product.unit,
                "purchase_unit": item.unit or product.purchase_unit or product.unit,
                "unit_factor": _num(item.unit_factor),
                "transaction_qty": _num(item.transaction_qty),
                "purchase_qty": purchase_qty,
                "received_qty": cumulative,
                "this_qty": int(item.quantity or 0),
                "remaining_qty": remaining,
                "qty_diff": (cumulative - int(purchase_qty)) if purchase_qty is not None else None,
                "unit_price": _num(item.unit_price),
                "po_unit_price": ordered.get("unit_price"),
                "price_diff": (
                    round(_num(item.unit_price) - float(ordered.get("unit_price") or 0), 4)
                    if ordered.get("unit_price") is not None
                    else None
                ),
                "tax_rate": _num(order.tax_rate) if order is not None else 0.0,
                "doc_amount": _money(item.amount),
                "batch_no": item.batch_no or "",
                "invoiced_amount": _money(invoiced) if can_view_invoice else None,
                "payable_amount": payment_or_none(payable),
                "paid_amount": payment_or_none(paid),
                "unpaid_amount": payment_or_none(max(payable - paid, 0.0)),
                "payable_date": (
                    maps["received_date"].get(order_id) if order is not None else None
                ),
                "settlement_status": _settlement_status(payable, paid),
                "invoice_status": _invoice_status(invoiced, payable) if can_view_invoice else "",
                "cost_masked": not can_view_amount,
                "payment_masked": not can_view_payment,
                "amount_scope": "row:doc_amount / order:payable,paid,unpaid",
            }
        )
    filtered = (settlement_status or "").strip()
    summary_order_ids: Optional[List[int]] = None
    summary_amount = None
    summary_qty = None
    if filtered:
        items = [row for row in items if row["settlement_status"] == filtered]
        if settlement_status:
            total = len(items)
            summary_order_ids = sorted(
                {row["purchase_order_id"] for row in items if row["purchase_order_id"]}
            )
            summary_amount = _money(sum(row["doc_amount"] for row in items))
            summary_qty = int(sum(int(row["this_qty"] or 0) for row in items))
            start = _offset(page, page_size)
            items = items[start:start + page_size]

    # 合计：行级金额直接相加；订单级金额按订单去重，避免同单多行重复累计
    filtered_order_ids = (
        summary_order_ids
        if summary_order_ids is not None
        else [
            int(oid)
            for (oid,) in db.execute(
                select(InboundOrder.purchase_order_id)
                .select_from(InboundItem)
                .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
                .join(Product, Product.id == InboundItem.product_id)
                .join(Supplier, Supplier.id == InboundOrder.supplier_id)
                .outerjoin(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
                .where(*conditions)
                .where(InboundOrder.purchase_order_id.is_not(None))
                .distinct()
            ).all()
        ]
    )
    summary_maps = _order_maps(db, sorted(set(filtered_order_ids)))
    payable_total = 0.0
    paid_total = 0.0
    invoiced_total = 0.0
    for order_id in set(filtered_order_ids):
        order = summary_maps["orders"].get(order_id)
        if order is None:
            continue
        payable_total += max(
            _money(summary_maps["received_amount"].get(order_id, 0.0))
            - _money(summary_maps["returned"].get(order_id)),
            0.0,
        )
        paid_total += _money(summary_maps["paid"].get(order_id, 0))
        invoiced_total += _money(summary_maps["invoiced"].get(order.order_no, 0))
    row_sum = db.execute(
        select(
            func.coalesce(func.sum(InboundItem.amount), 0),
            func.coalesce(func.sum(InboundItem.quantity), 0),
        )
        .select_from(InboundItem)
        .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
        .join(Product, Product.id == InboundItem.product_id)
        .join(Supplier, Supplier.id == InboundOrder.supplier_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
        .where(*conditions)
    ).one()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": _pages(total, page_size),
        "items": items,
        "summary": {
            "row_count": total,
            "this_qty": int(row_sum[1] or 0) if summary_qty is None else summary_qty,
            "this_amount": _money(row_sum[0]) if summary_amount is None else summary_amount,
            "order_count": len(set(filtered_order_ids)),
            "payable_total": payment_or_none(payable_total),
            "paid_total": payment_or_none(paid_total),
            "unpaid_total": payment_or_none(max(payable_total - paid_total, 0.0)),
            "invoiced_total": _money(invoiced_total) if can_view_invoice else None,
            "amount_masked": not can_view_payment,
            "scope_note": SETTLEMENT_SCOPE_NOTE,
        },
        "field_notes": {
            "payable_date": "应付日期取该订单首张已确认入库单的入库日期",
            "paid_amount": "来自 posted 付款单的采购订单核销记录，不用订单金额倒推",
            "price_diff": "本次入库单价 − 采购订单单价",
        },
    }


def purchase_settlement_export_rows(
    db: Session,
    *,
    role: str = "admin",
    permissions: Optional[Iterable[str]] = None,
    limit: int = MAX_EXPORT_ROWS,
    **filters
) -> List[dict]:
    payload = purchase_settlement(
        db,
        role=role,
        permissions=permissions,
        page=1,
        page_size=MAX_PAGE_SIZE,
        **{key: value for key, value in filters.items() if key in {
            "keyword", "supplier_id", "inbound_status", "start_date", "end_date",
            "settlement_status", "sort_by", "order",
        }}
    )
    rows = list(payload["items"])
    page = 1
    while len(rows) < min(int(limit or MAX_EXPORT_ROWS), MAX_EXPORT_ROWS) and page * MAX_PAGE_SIZE < payload["total"]:
        page += 1
        payload = purchase_settlement(
            db,
            role=role,
            permissions=permissions,
            page=page,
            page_size=MAX_PAGE_SIZE,
            **{key: value for key, value in filters.items() if key in {
                "keyword", "supplier_id", "inbound_status", "start_date", "end_date",
                "settlement_status", "sort_by", "order",
            }}
        )
        if not payload["items"]:
            break
        rows.extend(payload["items"])
    return rows[: min(int(limit or MAX_EXPORT_ROWS), MAX_EXPORT_ROWS)]


# ---------------- 业务流程总览 ----------------
def _count(db: Session, model, *conditions) -> int:
    stmt = select(func.count()).select_from(model)
    for condition in conditions:
        stmt = stmt.where(condition)
    return int(db.scalar(stmt) or 0)


def _node(
    key: str,
    title: str,
    path: str,
    metrics: Dict[str, int],
    recent: List[dict],
    rule: str,
    filters: Optional[dict] = None,
) -> dict:
    return {
        "key": key,
        "title": title,
        "path": path,
        "filters": filters or {},
        "metrics": metrics,
        "recent": recent,
        "exception_rule": rule,
    }


def workflow_overview(db: Session) -> dict:
    """八个业务节点的待处理/待审核/执行中/已完成/异常 + 最近记录，全部真实计数。"""
    now = datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = today.replace(day=1)
    stale_sales = now - timedelta(days=15)
    stale_purchase = now - timedelta(days=7)
    stale_inbound = now - timedelta(days=3)

    sales_recent = db.scalars(
        select(SalesOrder).order_by(SalesOrder.id.desc()).limit(5)
    ).all()
    purchase_recent = db.scalars(
        select(PurchaseOrder).order_by(PurchaseOrder.id.desc()).limit(5)
    ).all()
    inbound_recent = db.scalars(
        select(InboundOrder).order_by(InboundOrder.id.desc()).limit(5)
    ).all()
    outbound_recent = db.scalars(
        select(OutboundOrder).order_by(OutboundOrder.id.desc()).limit(5)
    ).all()
    production_recent = db.scalars(
        select(ProductionOrder).order_by(ProductionOrder.id.desc()).limit(5)
    ).all()
    bom_recent = db.scalars(
        select(BillOfMaterials).order_by(BillOfMaterials.id.desc()).limit(5)
    ).all()
    log_recent = db.scalars(select(StockLog).order_by(StockLog.id.desc()).limit(5)).all()
    payment_recent = db.scalars(
        select(SupplierPayment).order_by(SupplierPayment.id.desc()).limit(5)
    ).all()

    low_stock = _count(
        db,
        Product,
        Product.is_active == True,  # noqa: E712
        Product.safety_stock > 0,
        Product.stock_qty <= Product.safety_stock,
        Product.stock_qty > 0,
    )
    out_of_stock = _count(db, Product, Product.is_active == True, Product.stock_qty <= 0)  # noqa: E712
    frozen_rows = _count(db, StockBalance, StockBalance.frozen_qty > 0)
    from . import transfer

    try:
        in_transit_count = len([value for value in transfer.in_transit_map(db).values() if value])
    except Exception:  # 调拨服务异常不应影响总览
        in_transit_count = 0
    expiring = _count(
        db,
        StockBalance,
        StockBalance.quantity > 0,
        StockBalance.expiry_date.is_not(None),
        StockBalance.expiry_date <= now + timedelta(days=30),
    )

    finished_products = _count(
        db, Product, Product.product_type == "finished_good", Product.is_active == True  # noqa: E712
    )
    with_bom = int(
        db.scalar(
            select(func.count(func.distinct(BillOfMaterials.product_id))).where(
                BillOfMaterials.status == "active"
            )
        )
        or 0
    )

    payable_items = payables.supplier_payables(db)
    overdue_payables = len([row for row in payable_items if int(row.get("age_days") or 0) > 30])

    nodes = [
        _node(
            "sales",
            "销售订单",
            "/sales-orders",
            {
                "draft": _count(db, SalesOrder, SalesOrder.status == "draft"),
                "pending": _count(db, SalesOrder, SalesOrder.status == "pending"),
                "running": _count(db, SalesOrder, SalesOrder.status == "confirmed"),
                "completed": _count(db, SalesOrder, SalesOrder.status == "completed"),
                "exception": _count(
                    db,
                    SalesOrder,
                    SalesOrder.status == "confirmed",
                    SalesOrder.order_date < stale_sales,
                ),
            },
            [
                {
                    "no": row.order_no,
                    "title": row.customer.name if row.customer else "",
                    "status": row.status,
                    "amount": _money(row.total_amount),
                    "date": row.order_date,
                    "path": "/sales-orders",
                }
                for row in sales_recent
            ],
            "异常口径：已确认订单超过 15 天仍未完成出库",
            {"status": "confirmed"},
        ),
        _node(
            "purchase",
            "采购订单",
            "/purchase-orders",
            {
                "draft": _count(db, PurchaseOrder, PurchaseOrder.status == "draft"),
                "pending": _count(db, PurchaseOrder, PurchaseOrder.status == "pending"),
                "running": _count(db, PurchaseOrder, PurchaseOrder.status == "ordered"),
                "completed": _count(db, PurchaseOrder, PurchaseOrder.status == "received"),
                "exception": _count(
                    db,
                    PurchaseOrder,
                    PurchaseOrder.status == "ordered",
                    PurchaseOrder.order_date < stale_purchase,
                ),
            },
            [
                {
                    "no": row.order_no,
                    "title": row.supplier.name if row.supplier else "",
                    "status": row.status,
                    "amount": _money(row.total_amount),
                    "date": row.order_date,
                    "path": "/purchase-orders",
                }
                for row in purchase_recent
            ],
            "异常口径：已下单超过 7 天仍未收货",
            {"status": "ordered"},
        ),
        _node(
            "inbound",
            "采购入库",
            "/inbounds",
            {
                "draft": _count(db, InboundOrder, InboundOrder.status == "draft"),
                "pending": 0,
                "running": 0,
                "completed": _count(db, InboundOrder, InboundOrder.status == "confirmed"),
                "exception": _count(
                    db,
                    InboundOrder,
                    InboundOrder.status == "draft",
                    InboundOrder.created_at < stale_inbound,
                ),
            },
            [
                {
                    "no": row.inbound_no,
                    "title": row.supplier.name if row.supplier else "",
                    "status": row.status,
                    "amount": _money(row.total_amount),
                    "date": row.receipt_date,
                    "path": "/inbounds",
                }
                for row in inbound_recent
            ],
            "异常口径：入库单草稿超过 3 天未确认",
            {"status": "draft"},
        ),
        _node(
            "outbound",
            "销售出库",
            "/outbounds",
            {
                "draft": _count(db, OutboundOrder, OutboundOrder.status == "draft"),
                "pending": _count(
                    db,
                    OutboundOrder,
                    OutboundOrder.status == "draft",
                    OutboundOrder.approval_required > 0,
                    OutboundOrder.approval_approved < OutboundOrder.approval_required,
                ),
                "running": _count(db, OutboundOrder, OutboundOrder.status == "shipped"),
                "completed": _count(db, OutboundOrder, OutboundOrder.status == "signed"),
                "exception": _count(
                    db, OutboundOrder, OutboundOrder.status == "draft",
                    OutboundOrder.created_at < stale_inbound,
                ),
            },
            [
                {
                    "no": row.outbound_no,
                    "title": row.customer.name if row.customer else "",
                    "status": row.status,
                    "amount": _money(row.total_amount),
                    "date": row.ship_date or row.created_at,
                    "path": "/outbounds",
                }
                for row in outbound_recent
            ],
            "异常口径：待发货出库单超过 3 天未发货",
            {"status": "draft"},
        ),
        _node(
            "production",
            "生产执行",
            "/production",
            {
                "draft": _count(db, ProductionOrder, ProductionOrder.status == "draft"),
                "pending": _count(db, ProductionOrder, ProductionOrder.status == "released"),
                "running": _count(db, ProductionOrder, ProductionOrder.status == "in_progress"),
                "completed": _count(db, ProductionOrder, ProductionOrder.status == "completed"),
                "exception": _count(
                    db,
                    ProductionOrder,
                    ProductionOrder.status.in_(("released", "in_progress")),
                    ProductionOrder.plan_start.is_not(None),
                    ProductionOrder.plan_start < today,
                ),
            },
            [
                {
                    "no": row.order_no,
                    "title": row.product.name if row.product else "",
                    "status": row.status,
                    "amount": _money(row.total_cost),
                    "date": row.plan_start or row.created_at,
                    "path": "/production",
                }
                for row in production_recent
            ],
            "异常口径：已下达/生产中且计划开工日期已过",
            {"status": "in_progress"},
        ),
        _node(
            "inventory",
            "库存",
            "/inventory",
            {
                "draft": low_stock,
                "pending": frozen_rows,
                "running": in_transit_count,
                "completed": _count(
                    db, Product, Product.is_active == True, Product.stock_qty > Product.safety_stock  # noqa: E712
                ),
                "exception": out_of_stock + expiring,
            },
            [
                {
                    "no": row.ref_no or f"#{row.id}",
                    "title": f"{row.change_type} {row.change_qty}",
                    "status": row.biz_type,
                    "amount": None,
                    "date": row.created_at,
                    "path": "/inventory",
                }
                for row in log_recent
            ],
            "异常口径：缺货商品数 + 30 天内到期批次行数",
            {"low_stock": True},
        ),
        _node(
            "bom",
            "BOM 管理",
            "/boms",
            {
                "draft": _count(db, BillOfMaterials, BillOfMaterials.audit_status == "draft"),
                "pending": _count(db, BillOfMaterials, BillOfMaterials.audit_status == "pending"),
                "running": _count(
                    db,
                    BillOfMaterials,
                    BillOfMaterials.status == "active",
                    BillOfMaterials.audit_status == "approved",
                ),
                "completed": _count(db, BillOfMaterials, BillOfMaterials.status == "inactive"),
                "exception": max(finished_products - with_bom, 0),
            },
            [
                {
                    "no": row.bom_no,
                    "title": row.product.name if row.product else "",
                    "status": row.audit_status,
                    "amount": _money(row.material_cost),
                    "date": row.created_at,
                    "path": "/boms",
                }
                for row in bom_recent
            ],
            "异常口径：启用中的成品没有生效 BOM",
            {"audit_status": "pending"},
        ),
        _node(
            "finance",
            "财务结算",
            "/payables",
            {
                "draft": _count(db, Invoice, Invoice.status == "pending"),
                "pending": _count(db, SupplierPayment, SupplierPayment.status == "pending"),
                "running": len(payable_items),
                "completed": _count(
                    db,
                    SupplierPayment,
                    SupplierPayment.status == "posted",
                    SupplierPayment.pay_date >= month_start,
                ),
                "exception": overdue_payables,
            },
            [
                {
                    "no": row.payment_no,
                    "title": row.supplier.name if row.supplier else "",
                    "status": row.status,
                    "amount": _money(row.amount),
                    "date": row.pay_date,
                    "path": "/payables",
                }
                for row in payment_recent
            ],
            "已完成=本月已付款笔数；异常口径：应付账龄超过 30 天的供应商数",
            {},
        ),
    ]
    return {
        "generated_at": now,
        "nodes": nodes,
        "summary": {
            "node_count": len(nodes),
            "pending_total": sum(node["metrics"]["pending"] + node["metrics"]["draft"] for node in nodes),
            "exception_total": sum(node["metrics"]["exception"] for node in nodes),
        },
    }


# ---------------- BOM 主从 ----------------
def _mask_bom_cost(payload: dict) -> dict:
    """无成本权限时把金额字段置空并标注，前端按列权限隐藏而不是显示 0。"""
    for key in ("material_cost", "labor_cost", "energy_cost", "manufacturing_cost", "total_cost"):
        payload[key] = None
    payload["cost_masked"] = True
    for item in payload.get("items") or []:
        item["unit_price"] = None
        item["amount"] = None
        item["tax_price"] = None
        item["tax_amount"] = None
        item["cost_price"] = None
    return payload


BOM_SORT_FIELDS = {
    "bom_no": lambda: BillOfMaterials.bom_no,
    "version": lambda: BillOfMaterials.version,
    "created_at": lambda: BillOfMaterials.created_at,
    "material_cost": lambda: BillOfMaterials.material_cost,
    "audit_status": lambda: BillOfMaterials.audit_status,
}


def bom_master_list(
    db: Session,
    *,
    keyword: str = "",
    bom_type: str = "",
    audit_status: str = "",
    status: str = "",
    sort_by: str = "",
    order: str = "desc",
    page: int = 1,
    page_size: int = 20,
    role: str = "admin",
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """BOM 主表列表：成品、型号、类型、版本、生效区间、审核状态与材料成本。"""
    from ..routers.bom import serialize_bom

    page, page_size = _page_args(page, page_size)
    conditions: List = []
    keyword = (keyword or "").strip()
    if keyword:
        like = _like(keyword)
        conditions.append(
            or_(
                BillOfMaterials.bom_no.like(like),
                BillOfMaterials.name.like(like),
                Product.sku.like(like),
                Product.name.like(like),
                Product.model.like(like),
            )
        )
    if bom_type:
        conditions.append(BillOfMaterials.bom_type == bom_type)
    if audit_status:
        conditions.append(BillOfMaterials.audit_status == audit_status)
    if status:
        conditions.append(BillOfMaterials.status == status)
    total = int(
        db.scalar(
            select(func.count(BillOfMaterials.id))
            .select_from(BillOfMaterials)
            .join(Product, Product.id == BillOfMaterials.product_id)
            .where(*conditions)
        )
        or 0
    )
    root_total = int(
        db.scalar(
            select(func.count(BillOfMaterials.id))
            .select_from(BillOfMaterials)
            .join(Product, Product.id == BillOfMaterials.product_id)
            .where(*conditions)
            .where(BillOfMaterials.previous_bom_id.is_(None))
        )
        or 0
    )
    order_clauses: List = []
    for key, direction in _parse_sorts(sort_by, order):
        if key in BOM_SORT_FIELDS:
            column = BOM_SORT_FIELDS[key]()
            order_clauses.append(column.desc() if direction == "desc" else column.asc())
    if not order_clauses:
        order_clauses = [BillOfMaterials.id.desc()]
    order_clauses.append(BillOfMaterials.id.desc())
    rows = db.scalars(
        select(BillOfMaterials)
        .options(selectinload(BillOfMaterials.items).selectinload(BomItem.product))
        .join(Product, Product.id == BillOfMaterials.product_id)
        .where(*conditions)
        .order_by(*order_clauses)
        .offset(_offset(page, page_size))
        .limit(page_size)
    ).all()
    stock_map = _stock_map(db, [item.product_id for row in rows for item in row.items])
    can_view = _can_view_cost(role, permissions)
    items: List[dict] = []
    for bom in rows:
        payload = serialize_bom(bom, stock_map)
        payload["product_model"] = bom.product.model if bom.product else ""
        payload["is_root"] = bom.previous_bom_id is None
        payload["root_bom_no"] = ""
        if not can_view:
            payload = _mask_bom_cost(payload)
        items.append(payload)
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": _pages(total, page_size),
        "items": items,
        "summary": {
            "bom_count": total,
            "root_bom_count": root_total,
            "cost_masked": not can_view,
        },
        "unsupported_fields": dict(BOM_UNSUPPORTED_FIELDS),
    }


def _stock_map(db: Session, product_ids: List[int]) -> Dict[int, int]:
    ids = sorted({int(pid) for pid in product_ids if pid})
    if not ids:
        return {}
    return {
        int(pid): int(qty or 0)
        for pid, qty in db.execute(
            select(StockBalance.product_id, func.sum(StockBalance.quantity))
            .where(StockBalance.product_id.in_(ids))
            .group_by(StockBalance.product_id)
        ).all()
    }


def bom_master_detail(
    db: Session,
    bom_id: int,
    role: str = "admin",
    *,
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """BOM 主从详情：子件（含默认仓库/库位、库存、成本）、成本汇总、工艺与引用影响。"""
    from ..routers.bom import serialize_bom

    bom = db.scalar(
        select(BillOfMaterials)
        .options(
            selectinload(BillOfMaterials.items).selectinload(BomItem.product),
            selectinload(BillOfMaterials.items)
            .selectinload(BomItem.substitutes)
            .selectinload(BomItemSubstitute.product),
        )
        .where(BillOfMaterials.id == bom_id)
    )
    if bom is None:
        raise LookupError("BOM 不存在")
    stock_map = _stock_map(db, [item.product_id for item in bom.items])
    payload = serialize_bom(bom, stock_map)
    payload["product_model"] = bom.product.model if bom.product else ""

    warehouse_ids = {item.default_warehouse_id for item in bom.items if item.default_warehouse_id}
    location_ids = {item.default_location_id for item in bom.items if item.default_location_id}
    warehouses = {
        row.id: row
        for row in db.scalars(select(Warehouse).where(Warehouse.id.in_(warehouse_ids))).all()
    } if warehouse_ids else {}
    locations = {
        row.id: row
        for row in db.scalars(
            select(StorageLocation).where(StorageLocation.id.in_(location_ids))
        ).all()
    } if location_ids else {}
    for item, row in zip(bom.items, payload["items"]):
        warehouse = warehouses.get(item.default_warehouse_id)
        location = locations.get(item.default_location_id)
        row["default_warehouse_code"] = warehouse.code if warehouse else ""
        row["default_warehouse_name"] = warehouse.name if warehouse else ""
        row["default_location_code"] = location.code if location else ""
        row["actual_required_qty"] = round(
            float(item.quantity or 0) * (1 + float(item.loss_rate or 0)) * float(item.usage_ratio or 1),
            4,
        )

    # 多级展开入口：子件本身是成品且有生效 BOM 时给出下一层 BOM
    finished_ids = [
        row["product_id"] for row in payload["items"] if row.get("product_type") == "finished_good"
    ]
    child_boms: Dict[int, dict] = {}
    if finished_ids:
        for child in db.scalars(
            select(BillOfMaterials)
            .where(BillOfMaterials.product_id.in_(finished_ids))
            .where(BillOfMaterials.status == "active")
            .order_by(BillOfMaterials.id.desc())
        ).all():
            child_boms.setdefault(
                child.product_id,
                {
                    "bom_id": child.id,
                    "bom_no": child.bom_no,
                    "version": child.version,
                    "audit_status": child.audit_status,
                },
            )
    for row in payload["items"]:
        row["child_bom"] = child_boms.get(row["product_id"])

    production_usage = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.bom_id == bom.id)
        .order_by(ProductionOrder.id.desc())
        .limit(20)
    ).all()
    item_rows = payload["items"]
    material_cost = _money(sum(float(row.get("amount") or 0) for row in item_rows))
    payload["cost_summary"] = {
        "material_cost": _money(bom.material_cost) if bom.material_cost else material_cost,
        "labor_cost": _money(bom.labor_cost),
        "energy_cost": _money(bom.energy_cost),
        "manufacturing_cost": _money(bom.manufacturing_cost),
        "total_cost": _money(bom.total_cost),
        "item_material_cost": material_cost,
        "missing_price_count": len([row for row in item_rows if not (row.get("unit_price") or 0)]),
        "cost_source": bom.cost_source,
        "cost_calculated_at": bom.cost_calculated_at,
    }
    payload["processes"] = sorted(
        {row["process_name"] for row in item_rows if row.get("process_name")}
    )
    payload["usage"] = {
        "production_orders": [
            {
                "id": row.id,
                "order_no": row.order_no,
                "status": row.status,
                "quantity": row.quantity,
                "created_at": row.created_at,
                "bom_version": row.bom_version,
            }
            for row in production_usage
        ],
        "production_count": len(production_usage),
    }
    payload["unsupported_fields"] = dict(BOM_UNSUPPORTED_FIELDS)
    if not _can_view_cost(role, permissions):
        payload = _mask_bom_cost(payload)
        payload["cost_summary"] = {key: None for key in payload["cost_summary"]}
        payload["cost_summary"]["cost_masked"] = True
    return payload


def bom_master_compare(
    db: Session,
    left_id: int,
    right_id: int,
    role: str = "admin",
    *,
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """两个 BOM 版本的差异：子件新增/删除/变更与表头关键字段。"""
    left = db.scalar(
        select(BillOfMaterials)
        .options(selectinload(BillOfMaterials.items).selectinload(BomItem.product))
        .where(BillOfMaterials.id == left_id)
    )
    right = db.scalar(
        select(BillOfMaterials)
        .options(selectinload(BillOfMaterials.items).selectinload(BomItem.product))
        .where(BillOfMaterials.id == right_id)
    )
    if left is None or right is None:
        raise LookupError("对比的 BOM 不存在")
    can_view = _can_view_cost(role, permissions)

    def item_map(bom: BillOfMaterials) -> Dict[int, dict]:
        result: Dict[int, dict] = {}
        for item in bom.items:
            price = float(item.unit_price or 0) or float(
                (item.product.avg_cost or item.product.cost_price) if item.product else 0
            )
            result[item.product_id] = {
                "product_id": item.product_id,
                "product_sku": item.product.sku if item.product else "",
                "product_name": item.product.name if item.product else "",
                "spec": item.product.spec if item.product else "",
                "unit": item.unit or (item.product.unit if item.product else ""),
                "quantity": float(item.quantity or 0),
                "loss_rate": float(item.loss_rate or 0),
                "unit_price": round(price, 4),
                "amount": round(float(item.quantity or 0) * (1 + float(item.loss_rate or 0)) * price, 2),
                "process_name": item.process_name,
            }
        return result

    before, after = item_map(left), item_map(right)
    added = [after[key] for key in sorted(set(after) - set(before))]
    removed = [before[key] for key in sorted(set(before) - set(after))]
    changed = []
    for key in sorted(set(before) & set(after)):
        old, new = before[key], after[key]
        diffs = {}
        for field in ("quantity", "loss_rate", "unit_price", "amount", "process_name", "unit"):
            if old.get(field) != new.get(field):
                diffs[field] = {"before": old.get(field), "after": new.get(field)}
        if diffs:
            changed.append({**new, "changes": diffs})
    header = {}
    for field in (
        "version", "base_qty", "status", "audit_status", "bom_type", "yield_rate",
        "effective_date", "expiry_date", "material_cost", "total_cost", "change_reason",
    ):
        left_value, right_value = getattr(left, field, None), getattr(right, field, None)
        if left_value != right_value:
            header[field] = {"before": left_value, "after": right_value}
    cost_before = _money(sum(row["amount"] for row in before.values()))
    cost_after = _money(sum(row["amount"] for row in after.values()))
    result = {
        "left": {"id": left.id, "bom_no": left.bom_no, "version": left.version},
        "right": {"id": right.id, "bom_no": right.bom_no, "version": right.version},
        "header_diff": header,
        "added": added,
        "removed": removed,
        "changed": changed,
        "cost_diff": {
            "before": cost_before,
            "after": cost_after,
            "delta": round(cost_after - cost_before, 2),
        },
    }
    if not can_view:
        for row in added + removed + changed:
            row["unit_price"] = None
            row["amount"] = None
        result["cost_diff"] = {"before": None, "after": None, "delta": None}
        result["cost_masked"] = True
    return result


# ---------------- 企业基础资料中心 ----------------
def master_data_tree(db: Session) -> dict:
    """左侧分类树：全部分类按真实主数据计数，设备分类因无模型标记不支持。"""
    groups: List[dict] = []

    def grouped(column, model, supported_name: str, label: str, kind: str) -> dict:
        nodes = [
            {
                "value": value or "未分类",
                "label": value or "未分类",
                "count": int(count or 0),
            }
            for value, count in db.execute(
                select(column, func.count()).select_from(model).group_by(column)
            ).all()
        ]
        nodes.sort(key=lambda row: (-row["count"], str(row["label"])))
        return {
            "key": supported_name,
            "label": label,
            "kind": kind,
            "supported": True,
            "nodes": nodes,
        }

    groups.append(grouped(Product.category, Product, "product_category", "物料分类", "product"))
    type_counts = {
        str(value): int(count or 0)
        for value, count in db.execute(
            select(Product.product_type, func.count()).group_by(Product.product_type)
        ).all()
    }
    groups.append(
        {
            "key": "product_type",
            "label": "产品分类",
            "kind": "product",
            "supported": True,
            "nodes": [
                {
                    "value": "finished_good",
                    "label": "成品",
                    "count": type_counts.get("finished_good", 0),
                },
                {
                    "value": "raw_material",
                    "label": "原材料",
                    "count": type_counts.get("raw_material", 0),
                },
            ],
        }
    )
    groups.append(grouped(Customer.level, Customer, "customer_level", "客户分类", "customer"))
    groups.append(
        grouped(Supplier.supply_category, Supplier, "supplier_category", "供应商分类", "supplier")
    )
    warehouse_nodes = []
    for warehouse, location_count in db.execute(
        select(Warehouse, func.count(StorageLocation.id))
        .outerjoin(StorageLocation, StorageLocation.warehouse_id == Warehouse.id)
        .group_by(Warehouse.id)
        .order_by(Warehouse.code)
    ).all():
        warehouse_nodes.append(
            {
                "value": warehouse.code,
                "label": f"{warehouse.code} {warehouse.name}",
                "count": int(location_count or 0),
                "id": warehouse.id,
            }
        )
    groups.append(
        {
            "key": "warehouse",
            "label": "仓库分类",
            "kind": "warehouse",
            "supported": True,
            "nodes": warehouse_nodes,
        }
    )
    location_nodes = []
    for warehouse in db.scalars(select(Warehouse).order_by(Warehouse.code)).all():
        count = _count(db, StorageLocation, StorageLocation.warehouse_id == warehouse.id)
        location_nodes.append(
            {
                "value": warehouse.code,
                "label": warehouse.name,
                "count": count,
                "id": warehouse.id,
            }
        )
    groups.append(
        {
            "key": "location",
            "label": "库位分类",
            "kind": "location",
            "supported": True,
            "nodes": location_nodes,
        }
    )
    unit_nodes = []
    grouped_units = {
        str(unit)
        for (unit,) in db.execute(
            select(UnitConversion.unit_name).join(UnitGroup, UnitGroup.id == UnitConversion.group_id)
        ).all()
    }
    grouped_units |= {
        str(row.base_unit) for row in db.scalars(select(UnitGroup)).all()
    }
    for group in db.scalars(select(UnitGroup).order_by(UnitGroup.code)).all():
        unit_nodes.append(
            {
                "value": group.code,
                "label": f"{group.name}（{group.base_unit}）",
                "count": _count(db, UnitConversion, UnitConversion.group_id == group.id),
                "id": group.id,
            }
        )
    ungrouped = [
        unit
        for (unit,) in db.execute(select(Product.unit).distinct()).all()
        if unit and str(unit) not in grouped_units
    ]
    if ungrouped:
        unit_nodes.append(
            {
                "value": "ungrouped",
                "label": "未归组单位",
                "count": len(ungrouped),
            }
        )
    groups.append(
        {"key": "unit", "label": "单位分类", "kind": "unit", "supported": True, "nodes": unit_nodes}
    )
    groups.append(
        {
            "key": "equipment",
            "label": "设备分类",
            "kind": "equipment",
            "supported": False,
            "reason": "系统没有设备主数据模型，本阶段不展示设备分类",
            "nodes": [],
        }
    )
    return {
        "groups": groups,
        "summary": {
            "product_count": _count(db, Product),
            "customer_count": _count(db, Customer),
            "supplier_count": _count(db, Supplier),
            "warehouse_count": _count(db, Warehouse),
            "location_count": _count(db, StorageLocation),
            "unit_group_count": _count(db, UnitGroup),
        },
    }


MASTER_KINDS = ("product", "customer", "supplier", "warehouse", "location", "unit")


def master_data_items(
    db: Session,
    *,
    kind: str,
    keyword: str = "",
    category: str = "",
    page: int = 1,
    page_size: int = 20,
    role: str = "admin",
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """右侧主数据列表：按分类过滤 + 服务端分页，编码用内部 ID 关联业务数据。"""
    if kind not in MASTER_KINDS:
        raise ValueError("主数据分类不合法")
    page, page_size = _page_args(page, page_size)
    keyword = (keyword or "").strip()
    like = _like(keyword)
    can_view = _can_view_cost(role, permissions)
    items: List[dict] = []
    total = 0
    if kind == "product":
        conditions: List = []
        if keyword:
            conditions.append(
                or_(
                    Product.sku.like(like),
                    Product.name.like(like),
                    Product.spec.like(like),
                    Product.model.like(like),
                    Product.customer_item_no.like(like),
                )
            )
        if category:
            if category in ("finished_good", "raw_material"):
                conditions.append(Product.product_type == category)
            else:
                conditions.append(Product.category == category)
        total = _count(db, Product, *conditions)
        for product in db.scalars(
            select(Product).where(*conditions).order_by(Product.sku)
            .offset(_offset(page, page_size)).limit(page_size)
        ).all():
            items.append(
                {
                    "id": product.id,
                    "kind": "product",
                    "code": product.sku,
                    "name": product.name,
                    "spec": product.spec,
                    "model": product.model or "",
                    "customer_item_no": product.customer_item_no or "",
                    "category": product.category,
                    "product_type": product.product_type,
                    "unit": product.unit,
                    "stock_qty": int(product.stock_qty or 0),
                    "safety_stock": int(product.safety_stock or 0),
                    "batch_managed": bool(product.batch_managed),
                    "serial_managed": bool(product.serial_managed),
                    "is_active": bool(product.is_active),
                    "cost_price": _num(product.cost_price) if can_view else None,
                    "avg_cost": _num(product.avg_cost) if can_view else None,
                    "sale_price": _num(product.sale_price) if can_view else None,
                    "cost_masked": not can_view,
                }
            )
    elif kind == "customer":
        conditions = []
        if keyword:
            conditions.append(
                or_(Customer.name.like(like), Customer.contact.like(like), Customer.phone.like(like))
            )
        if category:
            conditions.append(Customer.level == category)
        total = _count(db, Customer, *conditions)
        for customer in db.scalars(
            select(Customer).where(*conditions).order_by(Customer.name)
            .offset(_offset(page, page_size)).limit(page_size)
        ).all():
            items.append(
                {
                    "id": customer.id,
                    "kind": "customer",
                    "code": f"C{customer.id:04d}",
                    "name": customer.name,
                    "contact": customer.contact,
                    "phone": customer.phone,
                    "email": customer.email,
                    "address": customer.address,
                    "level": customer.level,
                    "credit_limit": _num(customer.credit_limit),
                    "owner": customer.owner,
                }
            )
    elif kind == "supplier":
        conditions = []
        if keyword:
            conditions.append(
                or_(Supplier.name.like(like), Supplier.contact.like(like), Supplier.phone.like(like))
            )
        if category:
            conditions.append(Supplier.supply_category == category)
        total = _count(db, Supplier, *conditions)
        for supplier in db.scalars(
            select(Supplier).where(*conditions).order_by(Supplier.name)
            .offset(_offset(page, page_size)).limit(page_size)
        ).all():
            items.append(
                {
                    "id": supplier.id,
                    "kind": "supplier",
                    "code": f"S{supplier.id:04d}",
                    "name": supplier.name,
                    "contact": supplier.contact,
                    "phone": supplier.phone,
                    "email": supplier.email,
                    "address": supplier.address,
                    "supply_category": supplier.supply_category,
                }
            )
    elif kind == "warehouse":
        conditions = []
        if keyword:
            conditions.append(or_(Warehouse.code.like(like), Warehouse.name.like(like)))
        if category:
            conditions.append(Warehouse.code == category)
        total = _count(db, Warehouse, *conditions)
        for warehouse in db.scalars(
            select(Warehouse).where(*conditions).order_by(Warehouse.code)
            .offset(_offset(page, page_size)).limit(page_size)
        ).all():
            items.append(
                {
                    "id": warehouse.id,
                    "kind": "warehouse",
                    "code": warehouse.code,
                    "name": warehouse.name,
                    "manager": warehouse.manager,
                    "address": warehouse.address,
                    "is_default": bool(warehouse.is_default),
                    "is_active": bool(warehouse.is_active),
                    "location_count": _count(
                        db, StorageLocation, StorageLocation.warehouse_id == warehouse.id
                    ),
                }
            )
    elif kind == "location":
        conditions = []
        if keyword:
            conditions.append(
                or_(StorageLocation.code.like(like), StorageLocation.name.like(like))
            )
        if category:
            conditions.append(Warehouse.code == category)
        total = int(
            db.scalar(
                select(func.count(StorageLocation.id))
                .select_from(StorageLocation)
                .join(Warehouse, Warehouse.id == StorageLocation.warehouse_id)
                .where(*conditions)
            )
            or 0
        )
        rows = db.execute(
            select(StorageLocation, Warehouse)
            .join(Warehouse, Warehouse.id == StorageLocation.warehouse_id)
            .where(*conditions)
            .order_by(Warehouse.code, StorageLocation.code)
            .offset(_offset(page, page_size))
            .limit(page_size)
        ).all()
        for location, warehouse in rows:
            items.append(
                {
                    "id": location.id,
                    "kind": "location",
                    "code": location.code,
                    "name": location.name or location.code,
                    "warehouse_id": warehouse.id,
                    "warehouse_code": warehouse.code,
                    "warehouse_name": warehouse.name,
                    "is_active": bool(location.is_active),
                }
            )
    else:  # unit
        conditions = []
        if keyword:
            conditions.append(or_(UnitGroup.code.like(like), UnitGroup.name.like(like)))
        total = _count(db, UnitGroup, *conditions)
        for group in db.scalars(
            select(UnitGroup).where(*conditions).order_by(UnitGroup.code)
            .offset(_offset(page, page_size)).limit(page_size)
        ).all():
            conversions = db.scalars(
                select(UnitConversion)
                .where(UnitConversion.group_id == group.id)
                .order_by(UnitConversion.factor)
            ).all()
            items.append(
                {
                    "id": group.id,
                    "kind": "unit",
                    "code": group.code,
                    "name": group.name,
                    "base_unit": group.base_unit,
                    "is_active": bool(group.is_active),
                    "conversions": [
                        {
                            "unit_name": row.unit_name,
                            "factor": _num(row.factor),
                            "remark": row.remark,
                        }
                        for row in conversions
                    ],
                }
            )
    return {
        "kind": kind,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": _pages(total, page_size),
        "items": items,
    }


def product_360(
    db: Session,
    product_id: int,
    role: str = "admin",
    *,
    permissions: Optional[Iterable[str]] = None,
) -> dict:
    """商品 360：基础资料 + 采购/销售/库存/生产属性 + BOM、供应商、客户料号、历史交易。"""
    from . import inventory_center, transfer

    product = db.get(Product, product_id)
    if product is None:
        raise LookupError("商品不存在")
    can_view = _can_view_cost(role, permissions)
    balances = db.execute(
        select(StockBalance, Warehouse, StorageLocation)
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
        .where(StockBalance.product_id == product_id)
        .order_by(Warehouse.code, StorageLocation.code, StockBalance.batch_no)
    ).all()
    actual = sum(int(row[0].quantity or 0) for row in balances)
    frozen = sum(int(row[0].frozen_qty or 0) for row in balances)
    reserved = int(reservation.reserved_map(db, [product_id]).get(product_id, 0))
    pending_in = int(inventory_center.pending_in_map(db, [product_id]).get(product_id, 0))
    in_transit = int(transfer.in_transit_map(db).get(product_id, 0))
    moves = inventory_center.last_move_map(db, [product_id]).get(product_id, {})

    parent_boms = db.execute(
        select(BillOfMaterials).where(BillOfMaterials.product_id == product_id)
        .order_by(BillOfMaterials.id.desc()).limit(20)
    ).scalars().all()
    child_rows = db.execute(
        select(BomItem, BillOfMaterials)
        .join(BillOfMaterials, BillOfMaterials.id == BomItem.bom_id)
        .where(BomItem.product_id == product_id)
        .order_by(BillOfMaterials.id.desc())
        .limit(20)
    ).all()

    supplier_rows = db.execute(
        select(
            Supplier.id,
            Supplier.name,
            func.count(PurchaseOrder.id),
            func.sum(PurchaseOrderItem.quantity),
            func.max(PurchaseOrder.order_date),
        )
        .join(PurchaseOrder, PurchaseOrder.supplier_id == Supplier.id)
        .join(PurchaseOrderItem, PurchaseOrderItem.order_id == PurchaseOrder.id)
        .where(PurchaseOrderItem.product_id == product_id)
        .group_by(Supplier.id, Supplier.name)
        .order_by(func.max(PurchaseOrder.order_date).desc())
    ).all()
    last_purchase = db.execute(
        select(PurchaseOrder.order_date, PurchaseOrderItem.unit_price, Supplier.name)
        .join(PurchaseOrderItem, PurchaseOrderItem.order_id == PurchaseOrder.id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrderItem.product_id == product_id)
        .order_by(PurchaseOrder.order_date.desc())
        .limit(1)
    ).first()
    last_sale = db.execute(
        select(SalesOrder.order_date, SalesOrderItem.unit_price, Customer.name)
        .join(SalesOrderItem, SalesOrderItem.order_id == SalesOrder.id)
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .where(SalesOrderItem.product_id == product_id)
        .order_by(SalesOrder.order_date.desc())
        .limit(1)
    ).first()

    logs = db.scalars(
        select(StockLog).where(StockLog.product_id == product_id)
        .order_by(StockLog.id.desc()).limit(20)
    ).all()
    customer_codes = [
        {
            "bom_no": bom.bom_no,
            "customer_product_code": item.customer_product_code,
            "customer_product_name": item.customer_product_name,
            "customer_product_spec": item.customer_product_spec,
        }
        for item, bom in child_rows
        if item.customer_product_code
    ]
    if product.customer_item_no:
        customer_codes.insert(
            0,
            {
                "bom_no": "",
                "customer_product_code": product.customer_item_no,
                "customer_product_name": product.name,
                "customer_product_spec": product.spec,
                "source": "商品主数据",
            },
        )
    default_supplier = None
    if product.default_supplier_id:
        supplier_name = db.scalar(
            select(Supplier.name).where(Supplier.id == product.default_supplier_id)
        )
        if supplier_name:
            default_supplier = {"id": product.default_supplier_id, "name": supplier_name}
    return {
        "basic": {
            "id": product.id,
            "sku": product.sku,
            "name": product.name,
            "spec": product.spec,
            "model": product.model or "",
            "customer_item_no": product.customer_item_no or "",
            "barcode": product.barcode,
            "category": product.category,
            "product_type": product.product_type,
            "unit": product.unit,
            "is_active": bool(product.is_active),
            "created_at": product.created_at,
        },
        "purchase_attrs": {
            "purchase_unit": product.purchase_unit,
            "min_purchase_qty": _num(product.min_purchase_qty),
            "lead_time_days": int(product.lead_time_days or 0),
            "default_supplier": default_supplier,
            "last_purchase": (
                {
                    "date": last_purchase[0],
                    "unit_price": _num(last_purchase[1]),
                    "supplier_name": last_purchase[2],
                }
                if last_purchase
                else None
            ),
        },
        "sale_attrs": {
            "sale_unit": product.sale_unit,
            "sale_price": _num(product.sale_price) if can_view else None,
            "last_sale": (
                {
                    "date": last_sale[0],
                    "unit_price": _num(last_sale[1]),
                    "customer_name": last_sale[2],
                }
                if last_sale and can_view
                else None
            ),
        },
        "stock_attrs": {
            "actual_qty": actual,
            "reserved_qty": reserved,
            "frozen_qty": frozen,
            "available_qty": actual - reserved - frozen,
            "pending_in_qty": pending_in,
            "in_transit_qty": in_transit,
            "safety_stock": int(product.safety_stock or 0),
            "batch_managed": bool(product.batch_managed),
            "serial_managed": bool(product.serial_managed),
            "last_in_at": moves.get("last_in_at"),
            "last_out_at": moves.get("last_out_at"),
            "formula": "可用 = 实际 − 预留 − 冻结",
        },
        "production_attrs": {
            "production_unit": product.production_unit,
            "used_in_bom_count": len(child_rows),
            "own_bom_count": len(parent_boms),
        },
        "bom_relations": {
            "as_product": [
                {
                    "bom_id": bom.id,
                    "bom_no": bom.bom_no,
                    "version": bom.version,
                    "status": bom.status,
                    "audit_status": bom.audit_status,
                    "item_count": _count(db, BomItem, BomItem.bom_id == bom.id),
                }
                for bom in parent_boms
            ],
            "as_component": [
                {
                    "bom_id": bom.id,
                    "bom_no": bom.bom_no,
                    "parent_product_id": bom.product_id,
                    "version": bom.version,
                    "quantity": _num(item.quantity),
                    "loss_rate": _num(item.loss_rate),
                    "unit": item.unit,
                }
                for item, bom in child_rows
            ],
        },
        "supplier_relations": [
            {
                "supplier_id": int(supplier_id),
                "supplier_name": name,
                "order_count": int(order_count or 0),
                "quantity": int(quantity or 0),
                "last_order_date": last_date,
            }
            for supplier_id, name, order_count, quantity, last_date in supplier_rows
        ],
        "customer_item_codes": customer_codes,
        "stock_distribution": [
            {
                "balance_id": balance.id,
                "warehouse_id": warehouse.id,
                "warehouse_code": warehouse.code,
                "warehouse_name": warehouse.name,
                "location_id": location.id,
                "location_code": location.code,
                "batch_no": balance.batch_no or "",
                "expiry_date": balance.expiry_date,
                "actual_qty": int(balance.quantity or 0),
                "frozen_qty": int(balance.frozen_qty or 0),
                "unit_cost": _num(balance.unit_cost) if can_view else None,
                "amount": (
                    _money(int(balance.quantity or 0) * _row_cost(balance, product))
                    if can_view
                    else None
                ),
            }
            for balance, warehouse, location in balances
        ],
        "history": {
            "stock_logs": [
                {
                    "id": log.id,
                    "change_type": log.change_type,
                    "biz_type": log.biz_type,
                    "ref_no": log.ref_no,
                    "change_qty": log.change_qty,
                    "stock_before": log.stock_before,
                    "stock_after": log.stock_after,
                    "batch_no": log.batch_no,
                    "created_by": log.created_by,
                    "created_at": log.created_at,
                }
                for log in logs
            ],
        },
        "cost_info": {
            "cost_price": _num(product.cost_price) if can_view else None,
            "avg_cost": _num(product.avg_cost) if can_view else None,
            "last_purchase_price": (
                _num(last_purchase[1]) if last_purchase and can_view else None
            ),
            "stock_amount": (
                _money(sum(int(row[0].quantity or 0) * _row_cost(row[0], product) for row in balances))
                if can_view
                else None
            ),
            "cost_masked": not can_view,
        },
        "batch_policy": {
            "batch_managed": bool(product.batch_managed),
            "serial_managed": bool(product.serial_managed),
            "note": "序列号台账尚未实现，仅展示是否启用序列号管理",
        },
    }
