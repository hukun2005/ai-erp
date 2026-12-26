"""ERP 多模块导入调度。

所有写入都走现有模型与业务服务：库存走 services.stock 写台账，单据只生成草稿，
财务类模块明确不支持直接入账。主数据支持「跳过 / 更新 / 作为新记录」三种策略，
每行独立事务边界，一行失败不会回滚其他已经成功的行。
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    BomItem,
    Customer,
    DocumentImportTask,
    InboundItem,
    InboundOrder,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    Quotation,
    QuotationItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
    Warehouse,
)
from ...scoping import own_scope
from ...utils import gen_order_no
from .. import access_control
from . import dedup, mapping, matching, normalize, registry, validation
from .. import units as unit_service
from ..stock import apply_stock_change, default_location, default_warehouse


class DispatchError(ValueError):
    """导入前置条件不满足；message 可直接展示给用户。"""


class PermissionDenied(DispatchError):
    """当前角色缺少目标模块的写入权限。"""


def _loads(text: str, default):
    try:
        value = json.loads(text or "")
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def _value(values: Dict[str, object], key: str, default=None):
    value = values.get(key)
    if value is None or str(value).strip() == "":
        return default
    return value


def _master_fields(module: str, values: Dict[str, object]) -> Dict[str, object]:
    fields = registry.allowed_fields(module)
    data = {}
    for field in fields:
        if field in ("opening_stock",):
            continue
        if field not in values:
            continue
        value = values[field]
        if value is None or str(value).strip() == "":
            continue
        data[field] = value
    return data


def _ensure_permission(db: Session, user, module: str) -> None:
    """按账号最终有效权限（角色模板 + 多角色 + 用户级 allow/deny）校验目标模块。"""
    meta = registry.module_meta(module)
    if not meta.get("supported"):
        raise DispatchError(meta.get("reason") or "该模块暂不支持导入")
    permission = meta.get("permission")
    if permission and not access_control.has_permission(db, user, permission):
        raise PermissionDenied(
            "当前角色无「%s」导入权限（%s）" % (meta.get("label"), permission)
        )


def _ensure_stock_ready(db: Session) -> Tuple[int, int]:
    try:
        warehouse = default_warehouse(db)
        location = default_location(db, warehouse)
    except Exception as exc:  # noqa: BLE001 HTTPException 统一转成可读原因
        raise DispatchError(
            "导入期初库存前，请先在「仓库与库位」中新建可用的仓库和库位"
        ) from exc
    return warehouse.id, location.id


def _next_sku(db: Session) -> str:
    head = "P%s" % dt.datetime.now().strftime("%Y%m%d")
    values = db.scalars(select(Product.sku).where(Product.sku.like("%s%%" % head))).all()
    maximum = 0
    for value in values:
        suffix = str(value)[len(head):]
        if suffix.isdigit():
            maximum = max(maximum, int(suffix))
    return "%s%03d" % (head, maximum + 1)


def _extract_entity_id(match: dict, key: str) -> Optional[int]:
    part = match.get(key) or {}
    value = part.get("entity_id")
    return int(value) if value else None


def _commit_customer(db: Session, task, row, values: Dict[str, object], match: dict, options: dict) -> Tuple[str, dict]:
    existing_id = match.get("entity_id") if match.get("status") in ("matched", "possible") else None
    mode = options.get("on_existing", "skip")
    data = _master_fields("customer", values)
    if not data.get("name"):
        raise DispatchError("客户名称不能为空")

    if existing_id:
        customer = db.get(Customer, int(existing_id))
        if customer and mode == "skip":
            return "skipped", {"entity_type": "Customer", "entity_id": customer.id, "entity_no": customer.name}
        if customer and mode == "update":
            for field, value in data.items():
                if field == "name" and value != customer.name:
                    continue  # 名称变更需人工处理，避免误合并
                setattr(customer, field, value)
            db.add(customer)
            return "imported", {
                "entity_type": "Customer",
                "entity_id": customer.id,
                "entity_no": customer.name,
                "action": "update",
            }
        # mode=new：同名也按新记录导入，不擅自改名或合并主体
    customer = Customer(**data)
    customer.owner = task.username if own_scope(task.role) else ""
    db.add(customer)
    db.flush()
    return "imported", {"entity_type": "Customer", "entity_id": customer.id, "entity_no": customer.name, "action": "create"}


def _commit_supplier(db: Session, task, row, values: Dict[str, object], match: dict, options: dict) -> Tuple[str, dict]:
    existing_id = match.get("entity_id") if match.get("status") in ("matched", "possible") else None
    mode = options.get("on_existing", "skip")
    data = _master_fields("supplier", values)
    if not data.get("name"):
        raise DispatchError("供应商名称不能为空")
    if existing_id:
        supplier = db.get(Supplier, int(existing_id))
        if supplier and mode == "skip":
            return "skipped", {"entity_type": "Supplier", "entity_id": supplier.id, "entity_no": supplier.name}
        if supplier and mode == "update":
            for field, value in data.items():
                if field == "name" and value != supplier.name:
                    continue
                setattr(supplier, field, value)
            db.add(supplier)
            return "imported", {
                "entity_type": "Supplier",
                "entity_id": supplier.id,
                "entity_no": supplier.name,
                "action": "update",
            }
        # mode=new：同名也按新记录导入，不擅自改名或合并主体
    supplier = Supplier(**data)
    db.add(supplier)
    db.flush()
    return "imported", {
        "entity_type": "Supplier",
        "entity_id": supplier.id,
        "entity_no": supplier.name,
        "action": "create",
    }


def _commit_product(
    db: Session, task, row, values: Dict[str, object], match: dict, options: dict, stock_ready: Optional[Tuple[int, int]]
) -> Tuple[str, dict]:
    existing_id = match.get("entity_id") if match.get("status") in ("matched", "possible") else None
    mode = options.get("on_existing", "skip")
    data = _master_fields("product", values)
    if not data.get("name"):
        raise DispatchError("商品名称不能为空")
    data.setdefault("category", "默认分类")
    data.setdefault("unit", "件")
    data.setdefault("product_type", "finished_good")
    opening = values.get("opening_stock") or 0
    if opening and float(opening) > 0 and stock_ready is None:
        raise DispatchError("商品设置了期初库存，但没有可用仓库/库位，请先配置仓库与库位")

    if existing_id:
        product = db.get(Product, int(existing_id))
        if product and mode == "skip":
            return "skipped", {"entity_type": "Product", "entity_id": product.id, "entity_no": product.sku}
        if product and mode == "update":
            for field, value in data.items():
                if field in ("sku",) and value != product.sku:
                    continue  # 改编码会影响历史单据，需人工处理
                setattr(product, field, value)
            db.add(product)
            return "imported", {
                "entity_type": "Product",
                "entity_id": product.id,
                "entity_no": product.sku,
                "action": "update",
            }
        if product and mode == "new":
            # 作为新记录：不沿用原 SKU（唯一约束），名称保持不变
            data.pop("sku", None)

    data.setdefault("sku", _next_sku(db))
    product = Product(**data)
    db.add(product)
    db.flush()
    if opening and float(opening) > 0 and stock_ready is not None:
        warehouse_id, location_id = stock_ready
        apply_stock_change(
            db,
            product,
            "in",
            int(opening),
            warehouse_id=warehouse_id,
            location_id=location_id,
            reason="智能文档导入期初库存",
            biz_type="期初导入",
            username=task.username,
        )
    return "imported", {
        "entity_type": "Product",
        "entity_id": product.id,
        "entity_no": product.sku,
        "action": "create",
    }


ORDER_MODELS = {
    "purchase_order": (PurchaseOrder, PurchaseOrderItem, "order_no", "PO", "supplier_id"),
    "sales_order": (SalesOrder, SalesOrderItem, "order_no", "SO", "customer_id"),
    "quotation": (Quotation, QuotationItem, "quote_no", "QT", "customer_id"),
}


def _group_order_rows(db: Session, task: DocumentImportTask) -> List[Tuple[str, List]]:
    groups: Dict[str, List] = {}
    for row in task.rows:
        if row.excluded or row.status in ("imported", "skipped"):
            continue
        values = _loads(row.normalized_json, {})
        order_no = str(values.get("order_no") or values.get("quote_no") or "").strip()
        key = order_no or "__TASK__"
        groups.setdefault(key, []).append(row)
    return list(groups.items())


def _commit_order_group(
    db: Session, task, group_key: str, rows: List, options: dict
) -> Tuple[str, dict]:
    module = task.module
    model, item_model, no_field, prefix, partner_field = ORDER_MODELS[module]
    first = _loads(rows[0].normalized_json, {})
    first_match = _loads(rows[0].match_json, {})

    partner_label = "supplier" if module == "purchase_order" else "customer"
    partner_id = _extract_entity_id(first_match, "partner")
    if not partner_id:
        raise DispatchError(
            "%s在系统中不存在，请先导入主数据或等待关联" % ("供应商" if module == "purchase_order" else "客户")
        )

    order_date_text = str(first.get("order_date") or "").strip()
    try:
        order_date = (
            dt.datetime.strptime(order_date_text, "%Y-%m-%d") if order_date_text else dt.datetime.now()
        )
    except ValueError as exc:
        raise DispatchError("订单日期格式不合法：%s" % order_date_text) from exc

    order_no = group_key if group_key != "__TASK__" else ""
    if not order_no:
        order_no = gen_order_no(db, model, prefix, field=no_field)
    elif db.scalar(select(model.id).where(getattr(model, no_field) == order_no)):
        raise DispatchError("单据号 %s 已存在，不能重复导入" % order_no)

    if module == "purchase_order":
        order = model(
            order_no=order_no,
            supplier_id=partner_id,
            order_date=order_date,
            tax_rate=float(first.get("tax_rate") or 0),
            remark=str(first.get("remark") or ""),
            created_by=task.username,
            status="draft",
        )
    elif module == "sales_order":
        order = model(
            order_no=order_no,
            customer_id=partner_id,
            order_date=order_date,
            discount_amount=float(first.get("discount_amount") or 0),
            tax_rate=float(first.get("tax_rate") or 0),
            remark=str(first.get("remark") or ""),
            created_by=task.username,
            status="draft",
        )
    else:
        valid_until = str(first.get("valid_until") or "").strip()
        order = model(
            quote_no=order_no,
            customer_id=partner_id,
            valid_until=dt.datetime.strptime(valid_until, "%Y-%m-%d") if valid_until else None,
            discount_amount=float(first.get("discount_amount") or 0),
            remark=str(first.get("remark") or ""),
            created_by=task.username,
            status="draft",
        )

    total = 0.0
    for row in rows:
        values = _loads(row.normalized_json, {})
        row_match = _loads(row.match_json, {})
        product_id = _extract_entity_id(row_match, "product")
        if not product_id:
            raise DispatchError("第 %d 行商品在系统中不存在" % row.row_no)
        product = db.get(Product, int(product_id))
        if product is None:
            raise DispatchError("第 %d 行商品不存在" % row.row_no)
        if module == "purchase_order" and product.product_type == "finished_good":
            raise DispatchError("第 %d 行商品「%s」是成品，不能用于采购" % (row.row_no, product.name))
        if module in ("sales_order", "quotation") and product.product_type == "raw_material":
            raise DispatchError("第 %d 行商品「%s」是原料，不能用于销售" % (row.row_no, product.name))
        quantity = int(values.get("item.quantity") or 0)
        unit_price = float(values.get("item.unit_price") or 0)
        if quantity <= 0:
            raise DispatchError("第 %d 行数量必须大于 0" % row.row_no)
        amount = round(quantity * unit_price, 2)
        total += amount
        order.items.append(
            item_model(product_id=product.id, quantity=quantity, unit_price=unit_price, amount=amount)
        )

    if module == "purchase_order":
        order.total_amount = round(total, 2)
    else:
        order.total_amount = max(round(total - float(first.get("discount_amount") or 0), 2), 0.0)
    if hasattr(order, "ocr_raw"):
        external = _external_metadata_text(task)
        if external:
            order.ocr_raw = external[:2000]
    db.add(order)
    db.flush()
    return "imported", {
        "entity_type": model.__name__,
        "entity_id": order.id,
        "entity_no": getattr(order, no_field),
        "action": "create_draft",
    }


def _find_product(db: Session, sku: str, name: str) -> Optional[Product]:
    product = None
    if sku:
        product = db.scalar(select(Product).where(Product.sku == sku))
    if product is None and name:
        product = db.scalars(select(Product).where(Product.name == name).limit(1)).first()
    return product


def _group_bom_rows(task: DocumentImportTask) -> List[Tuple[Tuple[str, str], List]]:
    """按「成品 + BOM 编号」分组：同一张 BOM 的明细行共用一个 savepoint。"""
    groups: Dict[Tuple[str, str], List] = {}
    for row in task.rows:
        if row.excluded or row.status not in ("ready", "warning"):
            continue
        values = _loads(row.normalized_json, {})
        parent = str(values.get("parent_sku") or values.get("parent_name") or "").strip()
        bom_no = str(values.get("bom_no") or "").strip()
        groups.setdefault((parent, bom_no), []).append(row)
    return list(groups.items())


def _document_metadata_values(task: DocumentImportTask) -> Dict[str, str]:
    """读取任务映射快照里的单据级历史元数据（只取已成功规范化的值）。"""
    mapping_snapshot = _loads(task.mapping_json, {})
    if not isinstance(mapping_snapshot, dict):
        mapping_snapshot = {}
    document_metadata = mapping_snapshot.get("document_metadata") or {}
    values: Dict[str, str] = {}
    for item in document_metadata.get("fields") or []:
        key = str(item.get("key") or "").strip()
        value = str(item.get("value") or "").strip()
        if key and value:
            values[key] = value
    return values


def _external_metadata_text(task: DocumentImportTask) -> str:
    """历史人员/日期仅作为外部单据来源信息写入备注字段，不参与当前审核流程。"""
    metadata = _document_metadata_values(task)
    labels = {
        "created_by": "原单据建立人员",
        "created_at": "原单据建立日期",
        "auditor": "原单据审核人员",
        "audited_at": "原单据审核日期",
        "updated_by": "原单据最后更新人员",
        "updated_at": "原单据最后更新日期",
    }
    lines = [
        "%s：%s" % (labels.get(key, key), value)
        for key, value in metadata.items()
        if key in labels and value
    ]
    if not lines:
        return ""
    return "历史单据元数据（外部来源）：" + "；".join(lines)


def _metadata_datetime(value, label: str) -> Optional[dt.datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise DispatchError("%s格式不合法：%s" % (label, text))


def _commit_bom_group(
    db: Session, task: DocumentImportTask, group_key: Tuple[str, str], rows: List
) -> Tuple[str, dict]:
    """建立一张 BOM 草稿：成品缺失时自动建成品，子件缺失时自动建原料。"""
    _parent_key, bom_no = group_key
    first = _loads(rows[0].normalized_json, {})
    metadata = _document_metadata_values(task)
    parent_sku = str(first.get("parent_sku") or "").strip()
    parent_name = str(first.get("parent_name") or "").strip()
    if not parent_sku and not parent_name:
        raise DispatchError("表头缺少成品物料编码与名称，无法建立 BOM")

    parent = _find_product(db, parent_sku, parent_name)
    if parent is None:
        parent = Product(
            sku=(parent_sku or _next_sku(db))[:50],
            name=(parent_name or parent_sku)[:100],
            spec=str(first.get("parent_spec") or "")[:100],
            unit=(str(first.get("parent_unit") or "") or "件")[:20],
            product_type="finished_good",
        )
        db.add(parent)
        db.flush()
    elif parent.product_type != "finished_good":
        raise DispatchError("成品「%s」在系统中不是成品类型，不能建立 BOM" % parent.name)

    if bom_no and db.scalar(select(BillOfMaterials.id).where(BillOfMaterials.bom_no == bom_no)):
        raise DispatchError("BOM 编号 %s 已存在，不能重复导入" % bom_no)

    created_by = str(metadata.get("created_by") or task.username)[:50]
    auditor = str(metadata.get("auditor") or "")[:50]
    updated_by = str(metadata.get("updated_by") or "")[:50]
    created_at = _metadata_datetime(metadata.get("created_at"), "建立日期")
    audited_at = _metadata_datetime(metadata.get("audited_at"), "审核日期")
    updated_at = _metadata_datetime(metadata.get("updated_at"), "最后更新日期")
    bom = BillOfMaterials(
        bom_no=(bom_no or gen_order_no(db, BillOfMaterials, "BOM", field="bom_no"))[:40],
        product_id=parent.id,
        name=(parent_name or "%s BOM" % parent.name)[:100],
        version=str(first.get("version") or "V1.0")[:20],
        base_qty=float(first.get("base_qty") or 1.0) or 1.0,
        status="inactive",  # 与页面新建一致：草稿不生效，需走提交审核
        audit_status="draft",
        bom_group=str(first.get("bom_group") or "")[:50],
        remark=str(first.get("bom_remark") or "")[:500],
        # 文件里的历史建立/审核/更新信息只作为单据元数据保存，不触发真实审核流程；
        # 实际执行导入的当前用户与时间仍由审计日志记录。
        created_by=created_by,
        auditor=auditor,
        updated_by=updated_by,
    )
    if created_at is not None:
        bom.created_at = created_at
    if audited_at is not None:
        bom.audited_at = audited_at
    if updated_at is not None:
        bom.updated_at = updated_at
    db.add(bom)
    db.flush()

    seen: Dict[int, int] = {}
    for row in rows:
        values = _loads(row.normalized_json, {})
        sku = str(values.get("sku") or "").strip()
        name = str(values.get("product_name") or "").strip()
        quantity = float(values.get("quantity") or 0)
        if quantity <= 0:
            raise DispatchError("第 %d 行用量必须大于 0" % row.row_no)
        child = _find_product(db, sku, name)
        if child is None:
            if not name:
                raise DispatchError("第 %d 行缺少子件名称，无法创建" % row.row_no)
            child = Product(
                sku=(sku or _next_sku(db))[:50],
                name=name[:100],
                spec=str(values.get("spec") or "")[:100],
                unit=(str(values.get("unit") or "") or "件")[:20],
                product_type="raw_material",
            )
            db.add(child)
            db.flush()
        if child.id == parent.id:
            raise DispatchError("第 %d 行子件与成品相同，不能建立 BOM" % row.row_no)
        if child.id in seen:
            raise DispatchError("第 %d 行子件与第 %d 行重复" % (row.row_no, seen[child.id]))
        seen[child.id] = row.row_no
        warehouse_name = str(values.get("warehouse_name") or "").strip()
        warehouse = matching.match_warehouse(db, warehouse_name) if warehouse_name else None
        bom.items.append(
            BomItem(
                product_id=child.id,
                quantity=quantity,
                seq=int(values.get("seq") or len(bom.items) + 1),
                unit=(str(values.get("unit") or "") or child.unit or "")[:20],
                # 文件里的损耗率是百分数，模型统一存小数（0.02 = 2%）
                loss_rate=round(float(values.get("loss_rate") or 0) / 100.0, 6),
                remark=str(values.get("remark") or "")[:200],
                default_warehouse_id=warehouse.id if warehouse else None,
            )
        )
    db.add(bom)
    db.flush()
    return "imported", {
        "entity_type": "BillOfMaterials",
        "entity_id": bom.id,
        "entity_no": bom.bom_no,
        "action": "create_bom",
    }


def _parse_import_datetime(value, label: str):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise DispatchError("%s格式不合法：%s" % (label, text)) from exc


def _group_inbound_rows(task: DocumentImportTask) -> List[Tuple[str, List]]:
    """按入库单号分组成草稿；没有单号时整个任务作为一张入库单。"""
    groups: Dict[str, List] = {}
    for row in task.rows:
        if row.excluded or row.status not in ("ready", "warning", "failed"):
            continue
        values = _loads(row.normalized_json, {})
        inbound_no = str(values.get("inbound_no") or "").strip()
        groups.setdefault(inbound_no or "__TASK__", []).append(row)
    return list(groups.items())


def _commit_inbound_group(
    db: Session, task: DocumentImportTask, group_key: str, rows: List
) -> Tuple[str, dict]:
    """把一组入库明细创建为一张入库单草稿。

    只写 inbound_orders / inbound_items，状态固定 draft；不调用 apply_stock_change、
    不确认入库、不更新采购订单状态。与入库单新建接口相同的供应商/仓库/采购订单关联约束。
    """
    first = _loads(rows[0].normalized_json, {})
    first_match = _loads(rows[0].match_json, {})
    supplier_id = _extract_entity_id(first_match, "partner")
    warehouse_id = _extract_entity_id(first_match, "warehouse")
    purchase_order_id = _extract_entity_id(first_match, "purchase_order")
    if not supplier_id:
        raise DispatchError("供应商在系统中不存在，请先导入供应商资料")
    if not warehouse_id:
        raise DispatchError("入库仓库在系统中不存在，请先在仓库与库位中新建")
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise DispatchError("供应商不存在")
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise DispatchError("入库仓库不存在")
    if not warehouse.is_active:
        raise DispatchError("入库仓库「%s」已停用，不能用于入库" % warehouse.name)

    for row in rows[1:]:
        row_match = _loads(row.match_json, {})
        if (
            _extract_entity_id(row_match, "partner") != supplier_id
            or _extract_entity_id(row_match, "warehouse") != warehouse_id
            or _extract_entity_id(row_match, "purchase_order") != purchase_order_id
        ):
            raise DispatchError(
                "第 %d 行的供应商/入库仓库/关联采购订单与同一入库单的其他行不一致，请拆分为不同入库单号"
                % row.row_no
            )

    order = None
    ordered_ids = set()
    if purchase_order_id:
        order = db.get(PurchaseOrder, purchase_order_id)
        if order is None:
            raise DispatchError("关联的采购订单不存在")
        if order.status == "cancelled":
            raise DispatchError("采购订单 %s 已取消，不能再入库" % order.order_no)
        if order.supplier_id != supplier_id:
            raise DispatchError("入库供应商与采购订单 %s 的供应商不一致" % order.order_no)
        ordered_ids = {item.product_id for item in order.items}

    inbound_no = group_key if group_key != "__TASK__" else ""
    if inbound_no:
        if len(inbound_no) > 40:
            raise DispatchError("入库单号最多 40 个字符")
        if db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == inbound_no)):
            raise DispatchError("入库单号 %s 已存在，不能重复导入" % inbound_no)
    else:
        inbound_no = gen_order_no(db, InboundOrder, "RK", field="inbound_no")

    receipt_date = _parse_import_datetime(first.get("receipt_date"), "入库日期") or dt.datetime.now()
    meta_lines = ["来源：智能文档导入（任务 %s，文件 %s）" % (task.task_no, task.filename)]
    inbound_type = str(first.get("inbound_type") or "").strip()
    handler = str(first.get("handler") or "").strip()
    if inbound_type:
        meta_lines.append("入库类型：%s" % inbound_type)
    if handler:
        meta_lines.append("经办人：%s" % handler)
    external_metadata = _external_metadata_text(task)
    if external_metadata:
        meta_lines.append(external_metadata)

    inbound = InboundOrder(
        inbound_no=inbound_no,
        purchase_order_id=purchase_order_id,
        supplier_id=supplier_id,
        warehouse_id=warehouse_id,
        location_id=None,
        receipt_date=receipt_date,
        remark=str(first.get("remark") or ""),
        ocr_status="manual",
        ocr_raw="\n".join(meta_lines)[:2000],
        total_amount=0.0,
        created_by=task.username,
        status="draft",
    )

    total = 0.0
    for row in rows:
        values = _loads(row.normalized_json, {})
        row_match = _loads(row.match_json, {})
        product_id = _extract_entity_id(row_match, "product")
        if not product_id:
            raise DispatchError("第 %d 行商品在系统中不存在，请先导入商品资料" % row.row_no)
        product = db.get(Product, int(product_id))
        if product is None:
            raise DispatchError("第 %d 行商品不存在" % row.row_no)
        if product.product_type != "raw_material":
            raise DispatchError(
                "第 %d 行商品「%s」不是原料，入库单只能使用原料商品" % (row.row_no, product.name)
            )
        if purchase_order_id and product.id not in ordered_ids:
            raise DispatchError(
                "第 %d 行商品不在采购订单 %s 的明细中，请拆单入库" % (row.row_no, order.order_no)
            )
        try:
            quantity = float(values.get("item.quantity") or 0)
            unit_price = float(values.get("item.unit_price") or 0)
            tax_rate = float(values.get("item.tax_rate") or 0)
        except (TypeError, ValueError) as exc:
            raise DispatchError("第 %d 行数量/单价/税率格式不合法" % row.row_no) from exc
        if quantity <= 0:
            raise DispatchError("第 %d 行数量必须大于 0" % row.row_no)
        if unit_price < 0:
            raise DispatchError("第 %d 行单价不能为负数" % row.row_no)
        if tax_rate < 0 or tax_rate > 100:
            raise DispatchError("第 %d 行税率必须在 0 到 100 之间" % row.row_no)
        unit = str(values.get("item.unit") or "").strip()
        try:
            base_qty, factor, transaction_qty, base_unit = unit_service.to_base(
                db, product, quantity, unit
            )
        except HTTPException as exc:
            raise DispatchError("第 %d 行%s" % (row.row_no, getattr(exc, "detail", str(exc)))) from exc
        batch_no = str(values.get("item.batch_no") or "").strip()[:60]
        if product.batch_managed and not batch_no:
            raise DispatchError(
                "第 %d 行商品「%s」已启用批次管理，入库必须填写批次号" % (row.row_no, product.name)
            )
        production_date = _parse_import_datetime(
            values.get("item.production_date"), "第 %d 行生产日期" % row.row_no
        )
        expiry_date = _parse_import_datetime(
            values.get("item.expiry_date"), "第 %d 行有效期" % row.row_no
        )
        amount = round(transaction_qty * unit_price, 2)
        total += amount
        inbound.items.append(
            InboundItem(
                product_id=product.id,
                quantity=base_qty,
                transaction_qty=transaction_qty,
                unit=(unit or base_unit)[:20],
                unit_factor=factor,
                unit_price=unit_price,
                amount=amount,
                tax_rate=tax_rate,
                batch_no=batch_no,
                production_date=production_date,
                expiry_date=expiry_date,
                remark=str(values.get("item.remark") or "")[:200],
            )
        )
    if not inbound.items:
        raise DispatchError("入库单没有可导入的明细行")
    inbound.total_amount = round(total, 2)
    db.add(inbound)
    db.flush()
    return "imported", {
        "entity_type": "InboundOrder",
        "entity_id": inbound.id,
        "entity_no": inbound.inbound_no,
        "action": "create_draft",
    }


def _commit_inventory(
    db: Session, task, row, values: Dict[str, object], match: dict, options: dict
) -> Tuple[str, dict]:
    product_match = match.get("product") or {}
    product_id = product_match.get("entity_id")
    if not product_id:
        raise DispatchError("商品在系统中不存在，请先导入商品资料")
    product = db.get(Product, int(product_id))
    if product is None:
        raise DispatchError("商品不存在")
    quantity = int(values.get("quantity") or 0)
    if quantity < 0:
        raise DispatchError("库存数量不能为负数")
    if quantity == 0:
        raise DispatchError("库存数量为 0，请使用库存调整功能处理零库存")
    warehouse = match.get("warehouse") or {}
    mode = options.get("inventory_mode", "opening")
    change_type = "check" if mode == "stocktake" else "in"
    batch_no = str(values.get("batch_no") or "")
    expiry_date = None
    expiry_text = str(values.get("expiry_date") or "").strip()
    if expiry_text:
        try:
            expiry_date = dt.datetime.strptime(expiry_text, "%Y-%m-%d")
        except ValueError as exc:
            raise DispatchError("有效期格式不合法：%s" % expiry_text) from exc

    result = apply_stock_change(
        db,
        product,
        change_type,
        quantity,
        warehouse_id=warehouse.get("entity_id"),
        batch_no=batch_no,
        expiry_date=expiry_date,
        reason="智能文档导入%s" % ("库存盘点" if mode == "stocktake" else "期初库存"),
        biz_type="期初导入" if mode == "opening" else "盘点调整",
        username=task.username,
    )
    return "imported", {
        "entity_type": "StockLog",
        "entity_id": product.id,
        "entity_no": "%s %+d" % (product.sku, int(result.get("change_qty") or quantity)),
        "action": mode,
    }


def _learn_aliases_from_imported_rows(db: Session, task: DocumentImportTask, alias_service) -> None:
    """导入成功后才沉淀外部叫法/供应商编码，冲突时只保留原规则不覆盖。"""
    for row in task.rows:
        if row.status != "imported":
            continue
        values = _loads(row.normalized_json, {})
        match = _loads(row.match_json, {})
        supplier_name = str(values.get("supplier_name") or "").strip()
        product_id = _extract_entity_id(match, "product")
        if product_id:
            product = db.get(Product, int(product_id))
            raw_name = str(
                values.get("item.product_name") or values.get("product_name") or values.get("name") or ""
            ).strip()
            if product is not None and raw_name:
                alias_service.confirm_alias(
                    db,
                    product.id,
                    raw_name,
                    "name",
                    supplier_name=supplier_name,
                    username=task.username,
                    source="import",
                    overwrite=False,
                )
            supplier_code = str(values.get("item.supplier_code") or "").strip()
            if product is not None and supplier_code and supplier_code != product.sku:
                alias_service.confirm_alias(
                    db,
                    product.id,
                    supplier_code,
                    "supplier_code",
                    supplier_name=supplier_name,
                    username=task.username,
                    source="import",
                    overwrite=False,
                )
        partner = match.get("partner") if isinstance(match.get("partner"), dict) else match
        if isinstance(partner, dict) and partner.get("status") == "matched" and partner.get("entity_id"):
            raw_partner = str(
                values.get("supplier_name") or values.get("customer_name") or values.get("name") or ""
            ).strip()
            kind = (
                "supplier"
                if task.module in ("supplier", "purchase_order", "inbound")
                else "customer"
            )
            if raw_partner:
                try:
                    alias_service.confirm_partner_alias(
                        db, kind, int(partner["entity_id"]), raw_partner, task.username
                    )
                except Exception:  # noqa: BLE001 别名沉淀失败不影响导入结果
                    pass


def commit_task(db: Session, task: DocumentImportTask, user, options: Optional[dict] = None) -> dict:
    """执行导入；返回统计结果。调用方负责提交事务与写审计日志。"""
    module = task.module
    _ensure_permission(db, user, module)
    if task.status in ("IMPORTING",):
        raise DispatchError("任务正在导入中，请勿重复提交")
    if task.status not in ("PREVIEW_READY", "COMPLETED", "PARTIALLY_COMPLETED", "FAILED"):
        raise DispatchError("当前任务状态不允许导入：%s" % task.status)

    options = dict(options or {})
    if task.status in ("COMPLETED", "PARTIALLY_COMPLETED"):
        raise DispatchError("该任务已经导入完成；如需重试失败行，请使用失败重试")

    # 原子抢占任务状态：并发的第二次提交（同一任务）会因状态条件不满足被拒绝，
    # 避免在两次请求都读到 PREVIEW_READY 时创建出重复草稿。
    claimed = db.execute(
        update(DocumentImportTask)
        .where(DocumentImportTask.id == task.id)
        .where(DocumentImportTask.status.in_(("PREVIEW_READY", "FAILED")))
        .values(status="IMPORTING")
    )
    if claimed.rowcount != 1:
        raise DispatchError("任务正在导入中或已经导入完成，请勿重复提交")
    db.expire(task, ["status"])
    task.status = "IMPORTING"
    db.add(task)
    db.flush()

    # ---- 统一重复判定引擎：确定重复始终阻止；疑似重复必须人工确认；数据库唯一锁保证幂等 ----
    guard = dedup.check_commit_duplicate(db, task, user, options)
    if guard.get("blocked"):
        return _block_task_by_duplicate(db, task, guard.get("decision") or {}, options)
    if guard.get("requires_confirmation"):
        decision = guard.get("decision") or {}
        task.status = "PREVIEW_READY"
        task.finished_at = None
        task.error_message = ""
        db.add(task)
        db.flush()
        return {
            "status": task.status,
            "imported": 0,
            "skipped": 0,
            "failed": 0,
            "failures": [],
            "results": [],
            "requires_confirmation": True,
            "duplicate_check": decision,
        }
    conflict = dedup.acquire_commit_key(db, task)
    if conflict is not None:
        decision = {
            "level": dedup.LEVEL_DUPLICATE,
            "label": dedup.LEVEL_LABELS[dedup.LEVEL_DUPLICATE],
            "match_type": "commit_key",
            "match_label": dedup.MATCH_TYPE_LABELS["commit_key"],
            "message": "确定重复：相同业务指纹的任务 %s 已存在或正在导入，不能重复创建"
            % (conflict.get("conflict_task_no") or ""),
            "reasons": ["数据库提交幂等锁命中：同一业务指纹已有任务正在或已经导入"],
            "matched_fingerprint_type": "commit_key",
            "algorithm_version": {"content": dedup.CONTENT_FP_VERSION, "business": dedup.BUSINESS_FP_VERSION},
            "confidence": 1.0,
            "extract_confidence": float(task.extract_confidence or 0.0),
            "ocr_confidence": None,
            "matched_fields": ["business_fingerprint"],
            "diff_fields": [],
            "comparison": [],
            "historical": None,
            "restricted": False,
            "evidence": {
                "commit_key": dedup.commit_lock_key(task),
                "conflict_task_id": conflict.get("conflict_task_id"),
                "conflict_task_no": conflict.get("conflict_task_no"),
                "conflict_status": conflict.get("status"),
            },
            "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        }
        task.dedup_state = dedup.LEVEL_DUPLICATE
        task.dedup_decision_json = json.dumps(decision, ensure_ascii=False, default=str)
        return _block_task_by_duplicate(db, task, decision, options)

    stock_ready = None
    if module == "product" and any(
        _loads(row.normalized_json, {}).get("opening_stock") for row in task.rows if not row.excluded
    ):
        stock_ready = _ensure_stock_ready(db)

    rows = [row for row in task.rows if not row.excluded and row.status not in ("imported", "excluded")]
    if not rows:
        raise DispatchError("没有可导入的数据行")

    imported = skipped = failed = 0
    failures: List[dict] = []
    results: List[dict] = []

    if module in ("purchase_order", "sales_order", "quotation"):
        groups = _group_order_rows(db, task)
        handled: Dict[int, Tuple[str, dict]] = {}
        for group_key, group_rows in groups:
            savepoint = db.begin_nested()
            try:
                status, info = _commit_order_group(db, task, group_key, group_rows, options)
                savepoint.commit()
                for row in group_rows:
                    handled[row.id] = (status, info)
            except Exception as exc:  # noqa: BLE001 一组失败只影响该单据
                savepoint.rollback()
                reason = str(exc)
                for row in group_rows:
                    handled[row.id] = ("failed", {"entity_type": "", "entity_id": None, "entity_no": "", "error": reason})
        for row in rows:
            status, info = handled.get(row.id, ("failed", {"error": "未执行"}))
            _apply_row_result(row, status, info)
            if status == "imported":
                imported += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                failures.append({"row": row.row_no, "reason": info.get("error", "")})
            results.append({"row_no": row.row_no, **info, "status": status})
    elif module == "bom":
        groups = _group_bom_rows(task)
        handled: Dict[int, Tuple[str, dict]] = {}
        for group_key, group_rows in groups:
            savepoint = db.begin_nested()
            try:
                status, info = _commit_bom_group(db, task, group_key, group_rows)
                savepoint.commit()
                for row in group_rows:
                    handled[row.id] = (status, info)
            except Exception as exc:  # noqa: BLE001 一张 BOM 失败只影响该 BOM
                savepoint.rollback()
                reason = str(exc)
                for row in group_rows:
                    handled[row.id] = (
                        "failed",
                        {"entity_type": "", "entity_id": None, "entity_no": "", "error": reason},
                    )
        for row in rows:
            if row.id not in handled:
                continue  # 校验错误行原样保留，由下方统一计入失败
            status, info = handled[row.id]
            _apply_row_result(row, status, info)
            if status == "imported":
                imported += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                failures.append({"row": row.row_no, "reason": info.get("error", "")})
            results.append({"row_no": row.row_no, **info, "status": status})
    elif module == "inbound":
        groups = _group_inbound_rows(task)
        handled: Dict[int, Tuple[str, dict]] = {}
        for group_key, group_rows in groups:
            savepoint = db.begin_nested()
            try:
                status, info = _commit_inbound_group(db, task, group_key, group_rows)
                savepoint.commit()
                for row in group_rows:
                    handled[row.id] = (status, info)
            except Exception as exc:  # noqa: BLE001 一张入库单失败只影响该入库单
                savepoint.rollback()
                reason = str(exc)
                for row in group_rows:
                    handled[row.id] = (
                        "failed",
                        {"entity_type": "", "entity_id": None, "entity_no": "", "error": reason},
                    )
        for row in rows:
            if row.id not in handled:
                continue  # 校验错误行原样保留，由下方统一计入失败
            status, info = handled[row.id]
            _apply_row_result(row, status, info)
            if status == "imported":
                imported += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                failures.append({"row": row.row_no, "reason": info.get("error", "")})
            results.append({"row_no": row.row_no, **info, "status": status})
    else:
        for row in rows:
            values = _loads(row.normalized_json, {})
            match = _loads(row.match_json, {})
            savepoint = db.begin_nested()
            try:
                if module == "customer":
                    status, info = _commit_customer(db, task, row, values, match, options)
                elif module == "supplier":
                    status, info = _commit_supplier(db, task, row, values, match, options)
                elif module == "product":
                    status, info = _commit_product(db, task, row, values, match, options, stock_ready)
                elif module == "inventory":
                    status, info = _commit_inventory(db, task, row, values, match, options)
                else:
                    raise DispatchError("该模块暂不支持导入")
                savepoint.commit()
            except Exception as exc:  # noqa: BLE001 单行失败不影响其他行
                savepoint.rollback()
                status, info = "failed", {"error": str(exc), "entity_type": "", "entity_id": None, "entity_no": ""}
            _apply_row_result(row, status, info)
            if status == "imported":
                imported += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                failures.append({"row": row.row_no, "reason": info.get("error", "")})
            results.append({"row_no": row.row_no, **info, "status": status})

    # 未处理的 error 行也计入失败，保证统计口径与预览一致
    error_rows = [row for row in task.rows if not row.excluded and row.status == "error"]
    failed += len(error_rows)
    for row in error_rows:
        failures.append(
            {
                "row": row.row_no,
                "reason": "；".join(
                    item.get("message", "")
                    for item in _loads(row.issues_json, [])
                    if item.get("level") == "error"
                )
                or "校验未通过",
            }
        )

    if imported and not failed:
        task.status = "COMPLETED"
    elif imported:
        task.status = "PARTIALLY_COMPLETED"
    else:
        task.status = "FAILED"

    task.success_count = imported
    task.skipped_count = skipped
    task.failed_count = failed
    task.finished_at = dt.datetime.now()
    task.result_json = json.dumps(
        {
            "results": results,
            "failures": failures[:200],
            "options": options,
            "finished_at": task.finished_at.isoformat(timespec="seconds"),
        },
        ensure_ascii=False,
    )
    task.error_message = "" if failed == 0 else "%d 行导入失败，可在预览中查看原因" % failed
    if not imported:
        # 本次没有写入任何正式记录：释放提交幂等锁，修正数据后仍可安全重试
        task.commit_key = None
    db.add(task)

    # 真实成功的映射才沉淀为学习规则与模板版本
    if imported and task.mapping_json:
        snapshot = _loads(task.mapping_json, {})
        for source_map in (snapshot.get("segments") or {}).values():
            columns = (source_map or {}).get("columns") or []
            mapping.learn_mapping(db, module, source_map.get("template_signature", ""), columns, user.username)
        from . import aliases as alias_service, templates as template_service

        template_service.learn_from_task(db, task, user.username, source="import")
        _learn_aliases_from_imported_rows(db, task, alias_service)

    db.flush()
    return {
        "status": task.status,
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
        "failures": failures[:50],
        "results": results[:200],
    }


def _apply_row_result(row, status: str, info: dict) -> None:
    row.status = status
    row.entity_type = info.get("entity_type") or ""
    row.entity_id = info.get("entity_id")
    row.entity_no = str(info.get("entity_no") or "")
    row.error = str(info.get("error") or "")


def _block_task_by_duplicate(
    db: Session, task: DocumentImportTask, decision: dict, options: dict
) -> dict:
    """确定重复：不写入任何正式业务记录，逐行标记失败原因并返回可读统计。"""
    reason = str(decision.get("message") or "确定重复，不能重复创建正式业务记录")
    rows = [
        row
        for row in task.rows
        if not row.excluded and row.status not in ("imported", "excluded")
    ]
    failures: List[dict] = []
    results: List[dict] = []
    for row in rows:
        row.status = "failed"
        row.error = reason
        row.entity_type = ""
        row.entity_id = None
        row.entity_no = ""
        db.add(row)
        failures.append({"row": row.row_no, "reason": reason})
        results.append({"row_no": row.row_no, "status": "failed", "error": reason})
    task.status = "FAILED"
    task.success_count = 0
    task.skipped_count = 0
    task.failed_count = len(rows)
    task.finished_at = dt.datetime.now()
    task.error_message = reason[:500]
    task.commit_key = None
    task.result_json = json.dumps(
        {
            "results": results[:200],
            "failures": failures[:200],
            "options": options,
            "duplicate_check": decision,
            "finished_at": task.finished_at.isoformat(timespec="seconds"),
        },
        ensure_ascii=False,
        default=str,
    )
    db.add(task)
    db.flush()
    return {
        "status": task.status,
        "imported": 0,
        "skipped": 0,
        "failed": len(rows),
        "failures": failures[:50],
        "results": results[:200],
        "blocked_by_duplicate": True,
        "duplicate_check": decision,
    }


def retry_failed(db: Session, task: DocumentImportTask, user, options: Optional[dict] = None) -> dict:
    """失败重试：只把失败行恢复为待导入，已成功的行保持不动。"""
    if task.status not in ("FAILED", "PARTIALLY_COMPLETED", "COMPLETED"):
        raise DispatchError("只有已完成或失败的任务可以重试")
    changed = 0
    for row in task.rows:
        if row.status in ("failed", "error"):
            if row.status == "error":
                continue  # 校验错误必须先修正数据或映射
            row.status = "ready"
            row.error = ""
            row.entity_type = ""
            row.entity_id = None
            row.entity_no = ""
            changed += 1
    if not changed:
        raise DispatchError("没有可重试的失败行；校验错误行请先修改数据或字段映射")
    task.status = "PREVIEW_READY"
    task.finished_at = None
    db.add(task)
    db.flush()
    from . import tasks as task_service

    task_service.validate_again(db, task, options)
    return commit_task(db, task, user, options)


UNDO_BLOCKED_REFERENCE = "已被业务单据引用，不能删除"


def undo_task(db: Session, task: DocumentImportTask, user) -> dict:
    """撤销导入：只撤销本任务新建的主数据、草稿单据与库存变动。

    更新类操作、已确认单据、财务与库存正式影响不做自动回滚，明确回报需要人工处理。
    """
    if task.status not in ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED"):
        raise DispatchError("当前任务状态不可撤销")
    _ensure_permission(db, user, task.module)
    undone = 0
    blocked: List[dict] = []
    details: List[dict] = []
    undone_drafts: set = set()

    for row in task.rows:
        if row.status != "imported":
            continue
        action = ""
        result = _loads(task.result_json, {})
        for item in result.get("results") or []:
            if item.get("row_no") == row.row_no:
                action = item.get("action", "")
                break
        entity_type = row.entity_type
        try:
            if entity_type in ("Customer", "Supplier", "Product") and action == "create":
                model = {"Customer": Customer, "Supplier": Supplier, "Product": Product}[entity_type]
                record = db.get(model, row.entity_id)
                if record is None:
                    continue
                if entity_type == "Product":
                    used = db.scalar(
                        select(func.count()).select_from(SalesOrderItem).where(SalesOrderItem.product_id == record.id)
                    ) or db.scalar(
                        select(func.count()).select_from(PurchaseOrderItem).where(PurchaseOrderItem.product_id == record.id)
                    )
                    if used:
                        blocked.append({"row": row.row_no, "reason": "商品已被单据引用，不能删除"})
                        continue
                elif entity_type == "Customer":
                    used = db.scalar(
                        select(func.count()).select_from(SalesOrder).where(SalesOrder.customer_id == record.id)
                    )
                    if used:
                        blocked.append({"row": row.row_no, "reason": "客户已有销售订单，不能删除"})
                        continue
                elif entity_type == "Supplier":
                    used = db.scalar(
                        select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.supplier_id == record.id)
                    )
                    if used:
                        blocked.append({"row": row.row_no, "reason": "供应商已有采购订单，不能删除"})
                        continue
                db.delete(record)
                row.status = "skipped"
                row.error = "已撤销导入"
                undone += 1
                details.append({"row": row.row_no, "action": "delete", "entity": entity_type})
            elif entity_type in ("PurchaseOrder", "SalesOrder", "Quotation", "InboundOrder") and action == "create_draft":
                model = {
                    "PurchaseOrder": PurchaseOrder,
                    "SalesOrder": SalesOrder,
                    "Quotation": Quotation,
                    "InboundOrder": InboundOrder,
                }[entity_type]
                draft_key = (entity_type, row.entity_id)
                if draft_key in undone_drafts:
                    # 多行明细共用同一张草稿单据：首行已删除，其余行同步标记为已撤销
                    row.status = "skipped"
                    row.error = "已撤销草稿单据"
                    undone += 1
                    details.append({"row": row.row_no, "action": "delete_draft", "entity": entity_type})
                    continue
                record = db.get(model, row.entity_id)
                if record is None:
                    continue
                if getattr(record, "status", "") != "draft":
                    blocked.append({"row": row.row_no, "reason": "单据已不是草稿，不能自动删除"})
                    continue
                db.delete(record)
                undone_drafts.add(draft_key)
                row.status = "skipped"
                row.error = "已撤销草稿单据"
                undone += 1
                details.append({"row": row.row_no, "action": "delete_draft", "entity": entity_type})
            elif entity_type == "BillOfMaterials" and action == "create_bom":
                record = db.get(BillOfMaterials, row.entity_id)
                if record is None:
                    row.status = "skipped"
                    row.error = "已撤销（BOM 已删除）"
                    undone += 1
                    continue
                used = db.scalar(
                    select(func.count())
                    .select_from(ProductionOrder)
                    .where(ProductionOrder.bom_id == record.id)
                )
                if used:
                    blocked.append({"row": row.row_no, "reason": "BOM 已被生产订单引用，不能删除"})
                    continue
                db.delete(record)
                db.flush()
                row.status = "skipped"
                row.error = "已撤销导入的 BOM"
                undone += 1
                details.append({"row": row.row_no, "action": "delete_bom", "entity": "BillOfMaterials"})
            elif entity_type == "StockLog":
                product = db.get(Product, row.entity_id)
                if product is None:
                    continue
                values = _loads(row.normalized_json, {})
                quantity = int(values.get("quantity") or 0)
                if quantity <= 0:
                    blocked.append({"row": row.row_no, "reason": "库存数量为 0，无法自动冲销"})
                    continue
                mode = _loads(task.options_json, {}).get("inventory_mode", "opening")
                if mode != "opening":
                    blocked.append(
                        {
                            "row": row.row_no,
                            "reason": "盘点调整已产生库存影响，请通过库存调整或盘点单人工冲销",
                        }
                    )
                    continue
                apply_stock_change(
                    db,
                    product,
                    "out",
                    quantity,
                    reason="智能文档导入撤销",
                    biz_type="导入撤销",
                    username=user.username,
                )
                row.status = "skipped"
                row.error = "已撤销库存变动"
                undone += 1
                details.append({"row": row.row_no, "action": "reverse_stock", "entity": "Product"})
            elif action == "update":
                blocked.append({"row": row.row_no, "reason": "更新已有记录不可自动撤销，请人工核对"})
            else:
                blocked.append({"row": row.row_no, "reason": "该记录没有可自动撤销的动作"})
        except Exception as exc:  # noqa: BLE001 单行撤销失败不能中断其他行
            blocked.append({"row": row.row_no, "reason": str(exc)})

    db.add(task)
    if undone and not blocked:
        task.status = "CANCELLED"
        task.commit_key = None  # 撤销后释放业务提交幂等锁，允许合法重新导入
    result = _loads(task.result_json, {})
    result["undo"] = {"undone": undone, "blocked": blocked, "details": details}
    task.result_json = json.dumps(result, ensure_ascii=False)
    task.error_message = "已撤销 %d 行，%d 行需人工处理" % (undone, len(blocked)) if blocked else ""
    db.flush()
    return {"undone": undone, "blocked": blocked}
