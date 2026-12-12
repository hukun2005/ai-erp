"""动态业务视图取数：按生效视图裁剪字段 + 字段权限过滤 + 分页/排序 + 标签。

数据一律通过正式业务模型读取（与列表接口同一套序列化逻辑），打印/导出不能只
依赖前端已经拿到的数据；没有视图配置时回落到注册表默认顺序，页面行为与改造前一致。

销售订单的「产品名称 / 数量 / 产品编码 / 产品规格 / 销售单价 / 已收 / 未收 / 实际出货」
都是可追溯的汇总或关联计算：明细合并、收款核销、出库时间，不是凭空编造的字段。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ...models import (
    ApprovalLog,
    BillOfMaterials,
    BomItem,
    Customer,
    InboundItem,
    InboundOrder,
    OutboundItem,
    OutboundOrder,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReturn,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
    StockBalance,
    StocktakeOrder,
    Supplier,
    TransferOrder,
    User,
    Warehouse,
)
from ...utils import serialize_purchase_order, serialize_sales_order
from .. import tags as tag_service
from ..field_registry import catalog, service as field_service
from ..view_config import service as view_service

STATUS_TEXT = {
    "draft": "草稿",
    "pending": "待审批",
    "confirmed": "已确认",
    "approved": "已通过",
    "ordered": "已下单",
    "received": "已入库",
    "shipped": "已出库",
    "signed": "已签收",
    "completed": "已完成",
    "cancelled": "已取消",
    "active": "启用",
    "inactive": "停用",
    "released": "已下达",
    "in_progress": "生产中",
    "in_transit": "在途",
    "finished_good": "成品",
    "raw_material": "原料",
    "A": "A 类",
    "B": "B 类",
    "C": "C 类",
}


def format_value(field: dict, value):
    """把原始值转成展示文本；缺失数据明确显示为空而不是编造。"""
    if value is None or value == "":
        return ""
    fmt = field.get("format") or "text"
    try:
        if fmt == "money":
            return f"¥{float(value):,.2f}"
        if fmt == "number":
            number = float(value)
            return f"{number:,.2f}".rstrip("0").rstrip(".") if number % 1 else f"{int(number):,}"
        if fmt == "percent":
            return f"{float(value):.2f}%"
        if fmt == "boolean":
            return "是" if value else "否"
        if fmt == "date":
            return value.strftime("%Y-%m-%d")
        if fmt == "datetime":
            return value.strftime("%Y-%m-%d %H:%M")
        if fmt == "enum":
            return STATUS_TEXT.get(str(value), str(value))
    except (TypeError, ValueError):
        return str(value)
    return str(value)


def _money(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _join_unique(values) -> str:
    seen: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.append(text)
    return "、".join(seen)


# ---------------- 各模块取数 ----------------
def _bom_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(BillOfMaterials)
        .join(Product, Product.id == BillOfMaterials.product_id)
        .options(
            joinedload(BillOfMaterials.product),
            selectinload(BillOfMaterials.items).joinedload(BomItem.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                BillOfMaterials.bom_no.like(like),
                BillOfMaterials.name.like(like),
                Product.name.like(like),
                Product.sku.like(like),
            )
        )
    if filters.get("status"):
        stmt = stmt.where(BillOfMaterials.status == filters["status"])
    return stmt, BillOfMaterials, Product


def _sales_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(SalesOrder)
        .join(Customer, Customer.id == SalesOrder.customer_id, isouter=True)
        .options(
            joinedload(SalesOrder.customer),
            selectinload(SalesOrder.items).joinedload(SalesOrderItem.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                SalesOrder.order_no.like(like),
                Customer.name.like(like),
                SalesOrder.customer_order_no.like(like),
            )
        )
    if filters.get("status"):
        stmt = stmt.where(SalesOrder.status == filters["status"])
    return stmt, SalesOrder, Customer


def _purchase_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(PurchaseOrder)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id, isouter=True)
        .options(
            joinedload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.items).joinedload(PurchaseOrderItem.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(PurchaseOrder.order_no.like(like), Supplier.name.like(like)))
    if filters.get("status"):
        stmt = stmt.where(PurchaseOrder.status == filters["status"])
    return stmt, PurchaseOrder, Supplier


def _inventory_rows(db: Session, keyword: str, filters: dict):
    stmt = select(Product)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(Product.sku.like(like), Product.name.like(like), Product.barcode.like(like))
        )
    if filters.get("product_type"):
        stmt = stmt.where(Product.product_type == filters["product_type"])
    if filters.get("category"):
        stmt = stmt.where(Product.category == filters["category"])
    return stmt, Product, None


def _production_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(ProductionOrder)
        .join(Product, Product.id == ProductionOrder.product_id, isouter=True)
        .options(
            joinedload(ProductionOrder.product),
            joinedload(ProductionOrder.warehouse),
            joinedload(ProductionOrder.bom),
            selectinload(ProductionOrder.materials).joinedload(ProductionMaterial.product),
            selectinload(ProductionOrder.expenses),
            selectinload(ProductionOrder.processes),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(ProductionOrder.order_no.like(like), Product.name.like(like)))
    if filters.get("status"):
        stmt = stmt.where(ProductionOrder.status == filters["status"])
    return stmt, ProductionOrder, Product


def _customer_rows(db: Session, keyword: str, filters: dict):
    stmt = select(Customer)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(Customer.name.like(like), Customer.contact.like(like), Customer.phone.like(like)))
    if filters.get("level"):
        stmt = stmt.where(Customer.level == filters["level"])
    return stmt, Customer, None


def _supplier_rows(db: Session, keyword: str, filters: dict):
    stmt = select(Supplier)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(Supplier.name.like(like), Supplier.contact.like(like), Supplier.supply_category.like(like))
        )
    return stmt, Supplier, None


def _product_rows(db: Session, keyword: str, filters: dict):
    stmt = select(Product)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(Product.sku.like(like), Product.name.like(like), Product.barcode.like(like))
        )
    if filters.get("product_type"):
        stmt = stmt.where(Product.product_type == filters["product_type"])
    return stmt, Product, None


def _outbound_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(OutboundOrder)
        .options(
            joinedload(OutboundOrder.customer),
            joinedload(OutboundOrder.warehouse),
            selectinload(OutboundOrder.items).joinedload(OutboundItem.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(OutboundOrder.outbound_no.like(like), OutboundOrder.logistics_no.like(like))
        )
    if filters.get("status"):
        stmt = stmt.where(OutboundOrder.status == filters["status"])
    return stmt, OutboundOrder, None


def _inbound_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(InboundOrder)
        .options(
            joinedload(InboundOrder.supplier),
            joinedload(InboundOrder.warehouse),
            selectinload(InboundOrder.items).joinedload(InboundItem.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(InboundOrder.inbound_no.like(like))
    if filters.get("status"):
        stmt = stmt.where(InboundOrder.status == filters["status"])
    return stmt, InboundOrder, None


def _sales_return_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(SalesReturn)
        .options(
            joinedload(SalesReturn.customer),
            joinedload(SalesReturn.warehouse),
            joinedload(SalesReturn.order),
            selectinload(SalesReturn.items),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(SalesReturn.return_no.like(like))
    if filters.get("status"):
        stmt = stmt.where(SalesReturn.status == filters["status"])
    return stmt, SalesReturn, None


def _purchase_return_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(PurchaseReturn)
        .options(
            joinedload(PurchaseReturn.supplier),
            joinedload(PurchaseReturn.order),
            selectinload(PurchaseReturn.items),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(PurchaseReturn.return_no.like(like))
    if filters.get("status"):
        stmt = stmt.where(PurchaseReturn.status == filters["status"])
    return stmt, PurchaseReturn, None


def _transfer_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(TransferOrder)
        .options(
            joinedload(TransferOrder.from_warehouse),
            joinedload(TransferOrder.to_warehouse),
            selectinload(TransferOrder.items).joinedload(lambda item: item.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(TransferOrder.transfer_no.like(like))
    if filters.get("status"):
        stmt = stmt.where(TransferOrder.status == filters["status"])
    return stmt, TransferOrder, None


def _stocktake_rows(db: Session, keyword: str, filters: dict):
    stmt = (
        select(StocktakeOrder)
        .options(
            joinedload(StocktakeOrder.warehouse),
            selectinload(StocktakeOrder.items).joinedload(lambda item: item.product),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(StocktakeOrder.stocktake_no.like(like))
    if filters.get("status"):
        stmt = stmt.where(StocktakeOrder.status == filters["status"])
    return stmt, StocktakeOrder, None


SORT_COLUMNS = {
    "bom": {
        "bom_no": BillOfMaterials.bom_no,
        "name": BillOfMaterials.name,
        "version": BillOfMaterials.version,
        "status": BillOfMaterials.status,
        "base_qty": BillOfMaterials.base_qty,
        "created_at": BillOfMaterials.created_at,
        "updated_at": BillOfMaterials.updated_at,
        "product_sku": Product.sku,
        "product_name": Product.name,
    },
    "sales_order": {
        "order_no": SalesOrder.order_no,
        "order_date": SalesOrder.order_date,
        "status": SalesOrder.status,
        "created_at": SalesOrder.created_at,
        "customer_name": Customer.name,
        "total_amount": SalesOrder.total_amount,
    },
    "purchase_order": {
        "order_no": PurchaseOrder.order_no,
        "order_date": PurchaseOrder.order_date,
        "status": PurchaseOrder.status,
        "created_at": PurchaseOrder.created_at,
        "supplier_name": Supplier.name,
        "total_amount": PurchaseOrder.total_amount,
    },
    "inventory": {
        "sku": Product.sku,
        "name": Product.name,
        "category": Product.category,
        "stock_qty": Product.stock_qty,
        "safety_stock": Product.safety_stock,
        "cost_price": Product.cost_price,
    },
    "production_order": {
        "order_no": ProductionOrder.order_no,
        "status": ProductionOrder.status,
        "plan_start": ProductionOrder.plan_start,
        "plan_end": ProductionOrder.plan_end,
        "quantity": ProductionOrder.quantity,
        "created_at": ProductionOrder.created_at,
    },
    "customer": {"name": Customer.name, "level": Customer.level, "created_at": Customer.created_at},
    "supplier": {"name": Supplier.name, "created_at": Supplier.created_at},
    "product": {"sku": Product.sku, "name": Product.name, "stock_qty": Product.stock_qty},
    "sales_outbound": {
        "outbound_no": OutboundOrder.outbound_no,
        "status": OutboundOrder.status,
        "ship_date": OutboundOrder.ship_date,
        "shipped_at": OutboundOrder.shipped_at,
        "created_at": OutboundOrder.created_at,
    },
    "purchase_inbound": {
        "inbound_no": InboundOrder.inbound_no,
        "status": InboundOrder.status,
        "receipt_date": InboundOrder.receipt_date,
    },
    "sales_return": {
        "return_no": SalesReturn.return_no,
        "status": SalesReturn.status,
        "created_at": SalesReturn.created_at,
    },
    "purchase_return": {
        "return_no": PurchaseReturn.return_no,
        "status": PurchaseReturn.status,
        "created_at": PurchaseReturn.created_at,
    },
    "transfer": {
        "transfer_no": TransferOrder.transfer_no,
        "status": TransferOrder.status,
        "sent_at": TransferOrder.sent_at,
        "created_at": TransferOrder.created_at,
    },
    "stocktake": {
        "stocktake_no": StocktakeOrder.stocktake_no,
        "status": StocktakeOrder.status,
        "created_at": StocktakeOrder.created_at,
    },
}

PROVIDERS = {
    "bom": _bom_rows,
    "sales_order": _sales_rows,
    "purchase_order": _purchase_rows,
    "inventory": _inventory_rows,
    "production_order": _production_rows,
    "customer": _customer_rows,
    "supplier": _supplier_rows,
    "product": _product_rows,
    "sales_outbound": _outbound_rows,
    "purchase_inbound": _inbound_rows,
    "sales_return": _sales_return_rows,
    "purchase_return": _purchase_return_rows,
    "transfer": _transfer_rows,
    "stocktake": _stocktake_rows,
}

# 聚合类模块（应收/应付）没有单一业务主键，用服务口径算出来再分页
AGG_PROVIDERS = ("receivable", "payable")


def _approval_map(db: Session, order_type: str, ids: List[int]) -> Dict[int, dict]:
    """批量取审批人与审批时间，避免每条单据单独查审批日志。"""
    if not ids:
        return {}
    rows = db.scalars(
        select(ApprovalLog)
        .where(ApprovalLog.order_type == order_type)
        .where(ApprovalLog.order_id.in_(ids))
        .where(ApprovalLog.action == "approve")
        .order_by(ApprovalLog.id)
    ).all()
    result: Dict[int, dict] = {}
    for row in rows:
        # 多级审批取最后一级的通过记录，保证审批人是最新签批的人
        result[row.order_id] = {"approver": row.operator, "approved_at": row.created_at}
    return result


def _flatten_items(lines, mapping: Dict[str, str]) -> None:
    """给明细行补 `item.*` 键，详情/打印/导出共用同一份字段键。"""
    for line in lines or []:
        for target, source in mapping.items():
            line[target] = line.get(source)


def _sales_aggregates(db: Session, order_ids: List[int]) -> Dict[int, dict]:
    """销售订单的已收/未收/已出货/实际出货日期，全部来自真实单据。"""
    if not order_ids:
        return {}
    from .. import receivables
    from ..returns import sales_returned_amount_by_order

    paid = receivables.allocated_by_order(db)
    returned = sales_returned_amount_by_order(db)
    shipped_rows = db.execute(
        select(
            OutboundOrder.sales_order_id,
            func.sum(OutboundItem.quantity),
            func.max(OutboundOrder.shipped_at),
        )
        .join(OutboundItem, OutboundItem.outbound_id == OutboundOrder.id)
        .where(OutboundOrder.sales_order_id.in_(order_ids))
        .where(OutboundOrder.status.in_(("shipped", "signed")))
        .group_by(OutboundOrder.sales_order_id)
    ).all()
    shipped_map = {
        int(owner_id): {"quantity": int(qty or 0), "shipped_at": shipped_at}
        for owner_id, qty, shipped_at in shipped_rows
    }
    result = {}
    for order_id in order_ids:
        result[int(order_id)] = {
            "paid": _money(paid.get(int(order_id), 0.0)),
            "returned": _money(returned.get(int(order_id), 0.0)),
            "shipped_qty": (shipped_map.get(int(order_id)) or {}).get("quantity", 0),
            "shipped_at": (shipped_map.get(int(order_id)) or {}).get("shipped_at"),
        }
    return result


def _purchase_aggregates(db: Session, order_ids: List[int]) -> Dict[int, dict]:
    if not order_ids:
        return {}
    from .. import payables
    from ..returns import purchase_returned_amount_by_order

    paid = payables.allocated_by_order(db)
    returned = purchase_returned_amount_by_order(db)
    inbound_rows = db.execute(
        select(InboundOrder.purchase_order_id, func.max(InboundOrder.receipt_date))
        .where(InboundOrder.purchase_order_id.in_(order_ids))
        .where(InboundOrder.status == "confirmed")
        .group_by(InboundOrder.purchase_order_id)
    ).all()
    warehouse_rows = db.execute(
        select(InboundOrder.purchase_order_id, Warehouse.name)
        .join(Warehouse, Warehouse.id == InboundOrder.warehouse_id)
        .where(InboundOrder.purchase_order_id.in_(order_ids))
        .order_by(InboundOrder.id)
    ).all()
    arrival = {int(pid): when for pid, when in inbound_rows if pid is not None}
    warehouses: Dict[int, str] = {}
    for pid, name in warehouse_rows:
        if pid is not None and int(pid) not in warehouses:
            warehouses[int(pid)] = name or ""
    result = {}
    for order_id in order_ids:
        result[int(order_id)] = {
            "paid": _money(paid.get(int(order_id), 0.0)),
            "returned": _money(returned.get(int(order_id), 0.0)),
            "actual_arrival": arrival.get(int(order_id)),
            "warehouse_name": warehouses.get(int(order_id), ""),
        }
    return result


def _serialize_rows(db: Session, module_key: str, rows) -> List[dict]:
    if module_key == "bom":
        from ...routers.bom import serialize_bom

        data = []
        for row in rows:
            item = serialize_bom(row)
            cost_total = sum(
                float(line.get("quantity") or 0) * float(line.get("cost_price") or 0)
                for line in item.get("items") or []
            )
            base_qty = float(item.get("base_qty") or 0) or 1
            item["material_cost_total"] = round(cost_total, 2)
            item["unit_material_cost"] = round(cost_total / base_qty, 2)
            _flatten_items(
                item.get("items"),
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.product_spec": "product_spec",
                    "item.unit": "unit",
                    "item.quantity": "quantity",
                    "item.cost_price": "cost_price",
                    "item.remark": "remark",
                },
            )
            for line in item.get("items") or []:
                line["item.amount"] = round(
                    float(line.get("quantity") or 0) * float(line.get("cost_price") or 0), 2
                )
            data.append(item)
        return data

    if module_key == "sales_order":
        data = [serialize_sales_order(row) for row in rows]
        ids = [row["id"] for row in data]
        approvals = _approval_map(db, "sales", ids)
        aggregates = _sales_aggregates(db, ids)
        owners = {
            int(cid): owner
            for cid, owner in db.execute(
                select(Customer.id, Customer.owner).where(
                    Customer.id.in_([row["customer_id"] for row in data])
                )
            ).all()
        }
        for row in data:
            info = approvals.get(row["id"]) or {}
            agg = aggregates.get(row["id"]) or {}
            items = row.get("items") or []
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.product_spec": "product_spec",
                    "item.unit": "product_unit",
                    "item.quantity": "quantity",
                    "item.unit_price": "unit_price",
                    "item.amount": "amount",
                },
            )
            qty = sum(float(line.get("quantity") or 0) for line in items)
            amount = sum(float(line.get("amount") or 0) for line in items)
            row["approver"] = info.get("approver", "")
            row["approved_at"] = info.get("approved_at")
            row["product_name"] = _join_unique(line.get("product_name") for line in items)
            row["product_sku"] = _join_unique(line.get("product_sku") for line in items)
            row["product_spec"] = _join_unique(line.get("product_spec") for line in items)
            row["quantity"] = round(qty, 2)
            row["avg_unit_price"] = round(amount / qty, 2) if qty else 0.0
            row["received_amount"] = agg.get("paid", 0.0)
            row["unreceived_amount"] = round(
                float(row.get("total_amount") or 0) - agg.get("returned", 0.0) - agg.get("paid", 0.0),
                2,
            )
            row["shipped_qty"] = agg.get("shipped_qty", 0)
            row["unshipped_qty"] = round(qty - float(agg.get("shipped_qty", 0)), 2)
            row["shipped_at"] = agg.get("shipped_at")
            row["sales_owner"] = owners.get(int(row.get("customer_id") or 0), "")
        return data

    if module_key == "purchase_order":
        data = [serialize_purchase_order(row) for row in rows]
        ids = [row["id"] for row in data]
        approvals = _approval_map(db, "purchase", ids)
        aggregates = _purchase_aggregates(db, ids)
        for row, order in zip(data, rows):
            info = approvals.get(row["id"]) or {}
            agg = aggregates.get(row["id"]) or {}
            items = row.get("items") or []
            for line, source in zip(items, order.items):
                line["product_sku"] = source.product.sku if source.product else ""
                line["product_spec"] = source.product.spec if source.product else ""
                line["unit"] = source.product.unit if source.product else ""
                line["received_qty"] = int(getattr(source, "received_qty", 0) or 0)
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.quantity": "quantity",
                    "item.received_qty": "received_qty",
                    "item.unit_price": "unit_price",
                    "item.amount": "amount",
                },
            )
            qty = sum(float(line.get("quantity") or 0) for line in items)
            received = sum(float(line.get("received_qty") or 0) for line in items)
            amount = sum(float(line.get("amount") or 0) for line in items)
            row["product_name"] = _join_unique(line.get("product_name") for line in items)
            row["product_sku"] = _join_unique(line.get("product_sku") for line in items)
            row["quantity"] = round(qty, 2)
            row["received_qty"] = round(received, 2)
            row["unreceived_qty"] = round(qty - received, 2)
            row["avg_unit_price"] = round(amount / qty, 2) if qty else 0.0
            row["paid_amount"] = agg.get("paid", 0.0)
            row["unpaid_amount"] = round(
                float(row.get("total_amount") or 0) - agg.get("returned", 0.0) - agg.get("paid", 0.0),
                2,
            )
            row["actual_arrival"] = agg.get("actual_arrival")
            row["warehouse_name"] = agg.get("warehouse_name", "")
            row["approver"] = info.get("approver", "")
            row["approved_at"] = info.get("approved_at")
        return data

    if module_key == "inventory":
        from ..reservation import reserved_map
        from ..transfer import in_transit_map

        ids = [row.id for row in rows]
        reserved = reserved_map(db, ids)
        in_transit = in_transit_map(db)
        warehouse_names: Dict[int, List[str]] = {}
        if ids:
            for pid, name in db.execute(
                select(StockBalance.product_id, Warehouse.name)
                .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
                .where(StockBalance.product_id.in_(ids))
                .order_by(StockBalance.id)
            ).all():
                bucket = warehouse_names.setdefault(int(pid), [])
                if name and name not in bucket:
                    bucket.append(name)
        data = []
        for product in rows:
            available = int(product.stock_qty or 0) - reserved.get(product.id, 0)
            data.append(
                {
                    "id": product.id,
                    "sku": product.sku,
                    "name": product.name,
                    "category": product.category,
                    "product_type": product.product_type,
                    "spec": product.spec,
                    "unit": product.unit,
                    "stock_qty": product.stock_qty,
                    "reserved_qty": reserved.get(product.id, 0),
                    "available_qty": available,
                    "in_transit_qty": in_transit.get(product.id, 0),
                    "safety_stock": product.safety_stock,
                    "cost_price": product.cost_price,
                    "avg_cost": product.avg_cost,
                    "stock_value": round(float(product.stock_qty or 0) * float(product.cost_price or 0), 2),
                    "warehouse_name": "、".join(warehouse_names.get(product.id, [])),
                    "status": (
                        "缺货" if (product.stock_qty or 0) <= 0
                        else ("预警" if (product.stock_qty or 0) <= (product.safety_stock or 0) else "正常")
                    ),
                }
            )
        return data

    if module_key == "production_order":
        from ...routers.production import serialize_order

        data = []
        for order in rows:
            item = serialize_order(order)
            _flatten_items(
                item.get("materials"),
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.quantity": "required_qty",
                    "item.issued_qty": "issued_qty",
                    "item.unit": "unit",
                },
            )
            materials = item.get("materials") or []
            item["issued_qty"] = round(
                sum(float(line.get("issued_qty") or 0) for line in materials), 2
            )
            item["remaining_qty"] = max(
                0.0, round(float(item.get("quantity") or 0) - float(item.get("reported_qty") or 0), 2)
            )
            item["line_name"] = getattr(getattr(order, "line", None), "name", "") or ""
            item["product_spec"] = order.product.spec if order.product else ""
            item["batch_no"] = ""
            item["sales_order_no"] = (
                getattr(order, "sales_order_no", "") or ""
            )
            data.append(item)
        return data

    if module_key == "customer":
        return [
            {
                "id": row.id,
                "name": row.name,
                "contact": row.contact,
                "phone": row.phone,
                "email": row.email,
                "address": row.address,
                "level": row.level,
                "credit_limit": row.credit_limit,
                "owner": row.owner,
                "remark": row.remark,
                "created_at": row.created_at,
            }
            for row in rows
        ]

    if module_key == "supplier":
        return [
            {
                "id": row.id,
                "name": row.name,
                "contact": row.contact,
                "phone": row.phone,
                "email": row.email,
                "address": row.address,
                "supply_category": row.supply_category,
                "remark": row.remark,
                "created_at": row.created_at,
            }
            for row in rows
        ]

    if module_key == "product":
        return [
            {
                "id": row.id,
                "sku": row.sku,
                "barcode": row.barcode,
                "name": row.name,
                "category": row.category,
                "spec": row.spec,
                "unit": row.unit,
                "product_type": row.product_type,
                "cost_price": row.cost_price,
                "avg_cost": row.avg_cost,
                "sale_price": row.sale_price,
                "stock_qty": row.stock_qty,
                "safety_stock": row.safety_stock,
                "batch_managed": row.batch_managed,
                "is_active": row.is_active,
                "created_at": row.created_at,
            }
            for row in rows
        ]

    if module_key == "sales_outbound":
        data = []
        for row in rows:
            items = [
                {
                    "id": line.id,
                    "product_name": line.product.name if line.product else "",
                    "product_sku": line.product.sku if line.product else "",
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "amount": line.amount,
                    "cost_amount": line.cost_amount,
                }
                for line in row.items
            ]
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.quantity": "quantity",
                    "item.unit_price": "unit_price",
                    "item.amount": "amount",
                    "item.cost_amount": "cost_amount",
                },
            )
            data.append(
                {
                    "id": row.id,
                    "outbound_no": row.outbound_no,
                    "sales_order_no": row.sales_order.order_no if row.sales_order else "",
                    "customer_name": row.customer.name if row.customer else "",
                    "warehouse_name": row.warehouse.name if row.warehouse else "",
                    "status": row.status,
                    "ship_date": row.ship_date,
                    "shipped_at": row.shipped_at,
                    "signed_at": row.signed_at,
                    "logistics_company": row.logistics_company,
                    "logistics_no": row.logistics_no,
                    "total_quantity": row.total_quantity,
                    "total_amount": row.total_amount,
                    "created_by": row.created_by,
                    "created_at": row.created_at,
                    "remark": row.remark,
                    "items": items,
                }
            )
        return data

    if module_key == "purchase_inbound":
        data = []
        for row in rows:
            items = [
                {
                    "id": line.id,
                    "product_name": line.product.name if line.product else "",
                    "product_sku": line.product.sku if line.product else "",
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "amount": line.amount,
                }
                for line in row.items
            ]
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.quantity": "quantity",
                    "item.unit_price": "unit_price",
                    "item.amount": "amount",
                },
            )
            data.append(
                {
                    "id": row.id,
                    "inbound_no": row.inbound_no,
                    "purchase_order_no": row.purchase_order.order_no if row.purchase_order else "",
                    "supplier_name": row.supplier.name if row.supplier else "",
                    "warehouse_name": row.warehouse.name if row.warehouse else "",
                    "status": row.status,
                    "receipt_date": row.receipt_date,
                    "total_amount": row.total_amount,
                    "created_by": row.created_by,
                    "created_at": row.created_at,
                    "remark": row.remark,
                    "items": items,
                }
            )
        return data

    if module_key in ("sales_return", "purchase_return"):
        data = []
        for row in rows:
            items = [
                {
                    "id": line.id,
                    "product_name": line.product.name if line.product else "",
                    "product_sku": line.product.sku if line.product else "",
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "amount": line.amount,
                }
                for line in row.items
            ]
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.quantity": "quantity",
                    "item.unit_price": "unit_price",
                    "item.amount": "amount",
                },
            )
            payload = {
                "id": row.id,
                "return_no": row.return_no,
                "status": row.status,
                "total_amount": row.total_amount,
                "reason": row.reason,
                "confirmed_at": row.confirmed_at,
                "created_by": row.created_by,
                "created_at": row.created_at,
                "items": items,
            }
            if module_key == "sales_return":
                payload["sales_order_no"] = row.order.order_no if row.order else ""
                payload["customer_name"] = row.customer.name if row.customer else ""
                payload["warehouse_name"] = row.warehouse.name if row.warehouse else ""
            else:
                payload["purchase_order_no"] = row.order.order_no if row.order else ""
                payload["supplier_name"] = row.supplier.name if row.supplier else ""
            data.append(payload)
        return data

    if module_key == "transfer":
        data = []
        for row in rows:
            items = [
                {
                    "id": line.id,
                    "product_name": line.product.name if line.product else "",
                    "product_sku": line.product.sku if line.product else "",
                    "quantity": line.quantity,
                }
                for line in row.items
            ]
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.quantity": "quantity",
                },
            )
            data.append(
                {
                    "id": row.id,
                    "transfer_no": row.transfer_no,
                    "from_warehouse_name": row.from_warehouse.name if row.from_warehouse else "",
                    "to_warehouse_name": row.to_warehouse.name if row.to_warehouse else "",
                    "status": row.status,
                    "sent_at": row.sent_at,
                    "completed_at": row.completed_at,
                    "created_by": row.created_by,
                    "created_at": row.created_at,
                    "remark": row.remark,
                    "items": items,
                }
            )
        return data

    if module_key == "stocktake":
        data = []
        for row in rows:
            items = [
                {
                    "id": line.id,
                    "product_name": line.product.name if line.product else "",
                    "product_sku": line.product.sku if line.product else "",
                    "book_qty": line.book_qty,
                    "actual_qty": line.actual_qty,
                    "diff_qty": line.diff_qty,
                }
                for line in row.items
            ]
            _flatten_items(
                items,
                {
                    "item.product_sku": "product_sku",
                    "item.product_name": "product_name",
                    "item.book_qty": "book_qty",
                    "item.actual_qty": "actual_qty",
                    "item.diff_qty": "diff_qty",
                },
            )
            data.append(
                {
                    "id": row.id,
                    "stocktake_no": row.stocktake_no,
                    "warehouse_name": row.warehouse.name if row.warehouse else "",
                    "status": row.status,
                    "submitted_by": row.submitted_by,
                    "approved_by": row.approved_by,
                    "completed_at": row.completed_at,
                    "created_by": row.created_by,
                    "created_at": row.created_at,
                    "remark": row.remark,
                    "items": items,
                }
            )
        return data

    if module_key == "receivable":
        from .. import receivables

        return [
            {
                "id": int(item["customer_id"]),
                "customer_name": item["customer"],
                "customer_level": item.get("level", ""),
                "order_total": item.get("total", 0.0),
                "returned_amount": item.get("returned", 0.0),
                "paid_amount": item.get("paid", 0.0),
                "balance_amount": item.get("balance", 0.0),
                "opening_amount": item.get("opening", 0.0),
                "order_count": item.get("orders", 0),
                "age_days": item.get("age_days", 0),
                "age_bucket": item.get("bucket", ""),
                "status": _receivable_status(item),
            }
            for item in receivables.customer_receivables(db)
        ]

    if module_key == "payable":
        from .. import payables

        return [
            {
                "id": int(item["supplier_id"]),
                "supplier_name": item["supplier"],
                "supply_category": item.get("category", ""),
                "order_total": item.get("total", 0.0),
                "returned_amount": item.get("returned", 0.0),
                "paid_amount": item.get("paid", 0.0),
                "balance_amount": item.get("balance", 0.0),
                "opening_amount": item.get("opening", 0.0),
                "order_count": item.get("orders", 0),
                "age_days": item.get("age_days", 0),
                "age_bucket": item.get("bucket", ""),
                "status": _payable_status(item),
            }
            for item in payables.supplier_payables(db)
        ]

    return []


def _receivable_status(item: dict) -> str:
    if float(item.get("balance") or 0) <= 0.005:
        return "已收款"
    if float(item.get("paid") or 0) > 0.005:
        return "部分收款"
    if int(item.get("age_days") or 0) > 30:
        return "逾期应收"
    return "待收款"


def _payable_status(item: dict) -> str:
    if float(item.get("balance") or 0) <= 0.005:
        return "已付款"
    if float(item.get("paid") or 0) > 0.005:
        return "部分付款"
    if int(item.get("age_days") or 0) > 30:
        return "逾期应付"
    return "待付款"


def _all_records(db: Session, user: User, module_key: str, keyword: str, view: dict) -> List[dict]:
    """一次性取全量序列化记录：仅用于系统标签筛选等需要内存过滤的场景。"""
    filters = dict(view.get("filters") or {})
    stmt, _, _ = PROVIDERS[module_key](db, keyword, filters)
    rows = db.scalars(stmt.limit(3000)).all()
    return _serialize_rows(db, module_key, rows)


def preview_values(
    db: Session, user: User, module_key: str, biz_id: Optional[int] = None
) -> dict:
    """字段配置器的示例数据：取一条真实记录，按当前用户权限给出全部字段值。"""
    if module_key not in PROVIDERS and module_key not in AGG_PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if not field_service.module_access(user, module_key):
        raise PermissionError("当前角色无此业务模块权限")
    if biz_id is None:
        if module_key in AGG_PROVIDERS:
            records = _serialize_rows(db, module_key, [])
            if not records:
                return {"module_key": module_key, "record_id": None, "cells": {}, "values": {}}
            biz_id = int(records[0]["id"])
        else:
            stmt, model, _ = PROVIDERS[module_key](db, "", {})
            first = db.scalar(stmt.order_by(model.id.desc()).limit(1))
            if first is None:
                return {"module_key": module_key, "record_id": None, "cells": {}, "values": {}}
            biz_id = int(first.id)
    record = load_record(db, module_key, biz_id)
    cells = {}
    values = {}
    for field in field_service.user_fields(db, user, module_key):
        if field["scope"] != "header":
            continue
        value = record.get(field["field_key"])
        values[field["field_key"]] = value if not isinstance(value, datetime) else value.strftime("%Y-%m-%d %H:%M")
        cells[field["field_key"]] = format_value(field, value)
    return {
        "module_key": module_key,
        "record_id": biz_id,
        "title": _detail_title(module_key, record),
        "cells": cells,
        "values": values,
        "tags": tag_service.record_tags(db, user, module_key, record),
    }


def fetch_rows(
    db: Session,
    user: User,
    module_key: str,
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
    view_id: Optional[int] = None,
    tag: str = "",
) -> dict:
    if module_key not in PROVIDERS and module_key not in AGG_PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if not field_service.module_access(user, module_key):
        raise PermissionError("当前角色无此业务模块权限")

    view = view_service.effective_view(db, user, module_key, view_id)
    filters = dict(view.get("filters") or {})
    custom_tag_ids: Optional[List[int]] = None
    system_tag = ""
    if tag:
        resolution = tag_service.resolve_tag_filter(db, user, module_key, tag)
        if resolution is not None:
            custom_tag_ids = resolution
        elif tag in tag_service.system_tag_keys(module_key):
            system_tag = tag
        else:
            raise ValueError("标签不存在或不可用")

    if module_key in AGG_PROVIDERS:
        records = _serialize_rows(db, module_key, [])
        if keyword:
            lowered = keyword.lower()
            key = "customer_name" if module_key == "receivable" else "supplier_name"
            records = [
                row for row in records if lowered in str(row.get(key) or "").lower()
            ]
        records.sort(key=lambda row: float(row.get("balance_amount") or 0), reverse=True)
        if system_tag:
            records = [
                row
                for row in records
                if system_tag in {item["tag_key"] for item in tag_service.tags_for_records(db, user, module_key, [row]).get(row["id"], [])}
            ]
        total = len(records)
        records = records[(page - 1) * page_size: page * page_size]
    else:
        stmt, model, _ = PROVIDERS[module_key](db, keyword, filters)
        if custom_tag_ids is not None:
            stmt = stmt.where(model.id.in_(custom_tag_ids or [-1]))
        if system_tag:
            records = _all_records(db, user, module_key, keyword, view)
            tag_map = tag_service.tags_for_records(db, user, module_key, records)
            records = [
                row
                for row in records
                if system_tag in {item["tag_key"] for item in tag_map.get(row["id"], [])}
            ]
            total = len(records)
            records = records[(page - 1) * page_size: page * page_size]
        else:
            total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            sorts = [
                item
                for item in (view.get("sorts") or [])
                if item.get("field") in SORT_COLUMNS.get(module_key, {})
            ]
            order_by = []
            for item in sorts:
                column = SORT_COLUMNS[module_key][item["field"]]
                order_by.append(column.asc() if item.get("order") == "asc" else column.desc())
            if not order_by:
                order_by = [model.id.desc()]
            rows = db.scalars(
                stmt.order_by(*order_by).offset((page - 1) * page_size).limit(page_size)
            ).all()
            records = _serialize_rows(db, module_key, rows)

    field_map = field_service.user_field_map(db, user, module_key)
    columns = view["columns"]
    tag_map = tag_service.tags_for_records(db, user, module_key, records)
    result_rows = []
    for record in records:
        result_rows.append(
            {
                "id": record.get("id"),
                "_values": {column["field_key"]: record.get(column["field_key"]) for column in columns},
                "cells": {
                    column["field_key"]: format_value(field_map[column["field_key"]], record.get(column["field_key"]))
                    for column in columns
                    if column["field_key"] in field_map
                },
                "tags": tag_map.get(record.get("id"), []),
            }
        )
    return {
        "module_key": module_key,
        "view": view,
        "total": total,
        "page": page,
        "page_size": page_size,
        "rows": result_rows,
        "field_count": len(field_map),
        "tag_options": tag_service.list_tags(db, user, module_key),
        "pending_fields": field_service.pending_fields(
            db, module_key, field_service.tenant_of(user)
        ),
    }


def export_xlsx(
    db: Session, user: User, module_key: str, keyword: str = "", limit: int = 2000
) -> tuple:
    """导出与页面/打印同一套权限：只导出有导出权限的字段。"""
    from io import BytesIO

    from openpyxl import Workbook

    if module_key not in PROVIDERS and module_key not in AGG_PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if not field_service.module_access(user, module_key):
        raise PermissionError("当前角色无此业务模块权限")
    view = view_service.effective_view(db, user, module_key)
    field_map = field_service.user_field_map(db, user, module_key)
    columns = [
        column
        for column in view["columns"]
        if field_map.get(column["field_key"], {}).get("permissions", {}).get("export")
    ]
    if not columns:
        raise PermissionError("当前用户没有可导出的字段")

    if module_key in AGG_PROVIDERS:
        records = _serialize_rows(db, module_key, [])[:limit]
    else:
        stmt, model, _ = PROVIDERS[module_key](db, keyword, dict(view.get("filters") or {}))
        rows = db.scalars(stmt.order_by(model.id.desc()).limit(limit)).all()
        records = _serialize_rows(db, module_key, rows)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = view["module_name"][:20]
    sheet.append([column["label"] for column in columns])
    for record in records:
        sheet.append(
            [
                format_value(field_map[column["field_key"]], record.get(column["field_key"]))
                for column in columns
            ]
        )
    for index, column in enumerate(columns, start=1):
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = max(
            12, min(int((column.get("width") or 120) / 8), 40)
        )
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), f"{view['module_name']}_{datetime.now():%Y%m%d%H%M}.xlsx"


def load_record(db: Session, module_key: str, biz_id: int) -> dict:
    """按业务主键取一条完整记录（不做字段裁剪）。

    只给内部服务使用：打印/导出必须先按字段权限过滤后才能输出，页面接口不得调用。
    """
    if module_key not in PROVIDERS and module_key not in AGG_PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if module_key in AGG_PROVIDERS:
        records = _serialize_rows(db, module_key, [])
        for record in records:
            if int(record.get("id") or 0) == int(biz_id):
                return record
        raise LookupError("业务单据不存在")
    stmt, model, _ = PROVIDERS[module_key](db, "", {})
    rows = db.scalars(stmt.where(model.id == biz_id)).all()
    if not rows:
        raise LookupError("业务单据不存在")
    return _serialize_rows(db, module_key, rows)[0]


def fetch_detail(
    db: Session, user: User, module_key: str, biz_id: int, view_id: Optional[int] = None
) -> dict:
    if module_key not in PROVIDERS and module_key not in AGG_PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if not field_service.module_access(user, module_key):
        raise PermissionError("当前角色无此业务模块权限")
    view = view_service.effective_view(db, user, module_key, view_id)
    record = load_record(db, module_key, biz_id)

    field_map = field_service.user_field_map(db, user, module_key)
    groups = []
    for group in view["detail_groups"]:
        fields = []
        for key in group["fields"]:
            field = field_map.get(key)
            if not field:
                continue
            value = record.get(key)
            fields.append(
                {
                    "field_key": key,
                    "label": field["label"],
                    "default_label": field.get("default_label", field["label"]),
                    "field_type": field["field_type"],
                    "format": field["format"],
                    "sensitive": field["sensitive"],
                    "group_label": field["group_label"],
                    "value": value,
                    "display": format_value(field, value),
                }
            )
        if fields:
            groups.append({**group, "fields": fields})

    item_columns = view["item_columns"]
    items = []
    for line in record.get("items") or record.get("materials") or []:
        items.append(
            {
                field["field_key"]: format_value(field, line.get(field["field_key"]))
                for field in item_columns
            }
        )
    return {
        "module_key": module_key,
        "id": record.get("id"),
        "title": _detail_title(module_key, record),
        "view": view,
        "groups": groups,
        "item_columns": item_columns,
        "items": items,
        "item_label": catalog.module_of(module_key).get("item_label", "明细"),
        "tags": tag_service.record_tags(db, user, module_key, record),
    }


def _detail_title(module_key: str, record: dict) -> str:
    for key in ("bom_no", "order_no", "outbound_no", "inbound_no", "return_no",
                "transfer_no", "stocktake_no", "customer_name", "supplier_name", "sku", "name"):
        if record.get(key):
            if module_key == "bom":
                return f"{record['bom_no']} · {record.get('product_name', '')}".strip(" ·")
            return str(record[key])
    return f"#{record.get('id')}"
