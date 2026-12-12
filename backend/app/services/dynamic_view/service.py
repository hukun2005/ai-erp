"""动态业务视图取数：按生效视图裁剪字段 + 字段权限过滤 + 分页/排序。

数据一律通过正式业务模型读取（与列表接口同一套序列化逻辑），打印/导出不能只
依赖前端已经拿到的数据；没有视图配置时回落到注册表顺序，页面行为与改造前一致。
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
    Product,
    ProductionExpense,
    ProductionMaterial,
    ProductionOrder,
    ProductionProcess,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
    User,
    Warehouse,
)
from ...utils import serialize_purchase_order, serialize_sales_order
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
    "completed": "已完成",
    "cancelled": "已取消",
    "active": "启用",
    "inactive": "停用",
    "released": "已下达",
    "in_progress": "生产中",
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
            or_(SalesOrder.order_no.like(like), Customer.name.like(like), SalesOrder.customer_order_no.like(like))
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
        stmt = stmt.where(or_(Product.sku.like(like), Product.name.like(like), Product.barcode.like(like)))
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
}

PROVIDERS = {
    "bom": _bom_rows,
    "sales_order": _sales_rows,
    "purchase_order": _purchase_rows,
    "inventory": _inventory_rows,
    "production_order": _production_rows,
}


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
            for line in item.get("items") or []:
                line["item.product_sku"] = line.get("product_sku")
                line["item.product_name"] = line.get("product_name")
                line["item.unit"] = line.get("unit")
                line["item.quantity"] = line.get("quantity")
                line["item.cost_price"] = line.get("cost_price")
                line["item.amount"] = round(
                    float(line.get("quantity") or 0) * float(line.get("cost_price") or 0), 2
                )
                line["item.remark"] = line.get("remark")
            data.append(item)
        return data

    if module_key == "sales_order":
        data = [serialize_sales_order(row) for row in rows]
        approvals = _approval_map(db, "sales", [row.id for row in rows])
        for row in data:
            info = approvals.get(row["id"]) or {}
            row["approver"] = info.get("approver", "")
            row["approved_at"] = info.get("approved_at")
        return data

    if module_key == "purchase_order":
        data = [serialize_purchase_order(row) for row in rows]
        approvals = _approval_map(db, "purchase", [row.id for row in rows])
        for row in data:
            info = approvals.get(row["id"]) or {}
            row["approver"] = info.get("approver", "")
            row["approved_at"] = info.get("approved_at")
        return data

    if module_key == "inventory":
        from ..reservation import reserved_map
        from ..transfer import in_transit_map

        ids = [row.id for row in rows]
        reserved = reserved_map(db, ids)
        in_transit = in_transit_map(db)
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
                    "unit": product.unit,
                    "stock_qty": product.stock_qty,
                    "reserved_qty": reserved.get(product.id, 0),
                    "available_qty": available,
                    "in_transit_qty": in_transit.get(product.id, 0),
                    "safety_stock": product.safety_stock,
                    "cost_price": product.cost_price,
                    "stock_value": round(float(product.stock_qty or 0) * float(product.cost_price or 0), 2),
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
            for line in item.get("materials") or []:
                line["item.product_sku"] = line.get("product_sku")
                line["item.product_name"] = line.get("product_name")
                line["item.quantity"] = line.get("issued_qty")
                line["item.unit"] = line.get("unit")
            data.append(item)
        return data

    return []


def fetch_rows(
    db: Session,
    user: User,
    module_key: str,
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
    view_id: Optional[int] = None,
) -> dict:
    if module_key not in PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if not field_service.module_access(user, module_key):
        raise PermissionError("当前角色无此业务模块权限")

    view = view_service.effective_view(db, user, module_key, view_id)
    filters = dict(view.get("filters") or {})
    stmt, model, _ = PROVIDERS[module_key](db, keyword, filters)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0

    sorts = [item for item in (view.get("sorts") or []) if item.get("field") in SORT_COLUMNS.get(module_key, {})]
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
    }


def export_xlsx(
    db: Session, user: User, module_key: str, keyword: str = "", limit: int = 2000
) -> tuple:
    """导出与页面/打印同一套权限：只导出有导出权限的字段。"""
    from io import BytesIO

    from openpyxl import Workbook

    if module_key not in PROVIDERS:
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
    if module_key not in PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    stmt, model, _ = PROVIDERS[module_key](db, "", {})
    rows = db.scalars(stmt.where(model.id == biz_id)).all()
    if not rows:
        raise LookupError("业务单据不存在")
    return _serialize_rows(db, module_key, rows)[0]


def fetch_detail(
    db: Session, user: User, module_key: str, biz_id: int, view_id: Optional[int] = None
) -> dict:
    if module_key not in PROVIDERS:
        raise KeyError("该模块暂未接入动态视图")
    if not field_service.module_access(user, module_key):
        raise PermissionError("当前角色无此业务模块权限")
    view = view_service.effective_view(db, user, module_key, view_id)
    stmt, model, _ = PROVIDERS[module_key](db, "", {})
    entity = db.get(model, biz_id) if module_key != "inventory" else db.get(Product, biz_id)
    if not entity:
        raise LookupError("业务单据不存在")

    # 单条详情：按主键重新取数，保证关联数据完整（列表页可能只加载了部分关联）
    rows = db.scalars(stmt.where(model.id == biz_id)).all()
    if not rows:
        raise LookupError("业务单据不存在")
    record = _serialize_rows(db, module_key, rows)[0]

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
    }


def _detail_title(module_key: str, record: dict) -> str:
    for key in ("bom_no", "order_no", "sku", "name"):
        if record.get(key):
            if module_key == "bom":
                return f"{record['bom_no']} · {record.get('product_name', '')}".strip(" ·")
            return str(record[key])
    return f"#{record.get('id')}"
