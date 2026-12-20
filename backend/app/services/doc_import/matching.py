"""与 ERP 已有数据的匹配。

匹配只用于「发现已有记录」，不做自动合并：名称相似但唯一标识不一致时只给提示，
由用户在预览里决定跳过、更新还是新建。
"""
from __future__ import annotations

import difflib
import re
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Customer, Product, PurchaseOrder, Supplier, Warehouse


def _norm(text: str) -> str:
    return re.sub(r"[\s\-_/\\()（）]+", "", (text or "").lower())


def _result(status: str, **kwargs) -> Dict[str, object]:
    data = {"status": status, "entity_id": None, "name": "", "method": "", "confidence": 0.0, "warnings": []}
    data.update(kwargs)
    return data


def match_customer(db: Session, data: Dict[str, object]) -> dict:
    name = str(data.get("name") or "").strip()
    phone = str(data.get("phone") or "").strip()
    if not name and not phone:
        return _result("none")

    if name:
        exact = db.scalars(select(Customer).where(Customer.name == name)).all()
        if len(exact) == 1:
            return _result("matched", entity_id=exact[0].id, name=exact[0].name, method="名称完全一致", confidence=0.98)
        if len(exact) > 1:
            return _result(
                "conflict",
                name=name,
                method="名称对应多条客户",
                warnings=["系统中有 %d 个同名客户，请人工选择或改名后再导入" % len(exact)],
            )
    if phone:
        by_phone = db.scalars(select(Customer).where(Customer.phone == phone)).all()
        if len(by_phone) == 1:
            return _result(
                "matched",
                entity_id=by_phone[0].id,
                name=by_phone[0].name,
                method="电话一致",
                confidence=0.85,
            )
        if len(by_phone) > 1:
            return _result("conflict", name=name, method="电话对应多个客户", warnings=["电话重复，需人工确认"])

    if name:
        candidates = db.scalars(select(Customer).limit(200)).all()
        best, ratio = None, 0.0
        for row in candidates:
            score = difflib.SequenceMatcher(None, _norm(name), _norm(row.name)).ratio()
            if score > ratio:
                best, ratio = row, score
        if best is not None and ratio >= 0.9:
            return _result(
                "possible",
                entity_id=best.id,
                name=best.name,
                method="名称相似（不会自动合并）",
                confidence=round(ratio, 3),
                warnings=["与已有客户「%s」名称相似，请确认是否同一主体" % best.name],
            )
    return _result("none", name=name)


def match_supplier(db: Session, data: Dict[str, object]) -> dict:
    name = str(data.get("name") or "").strip()
    phone = str(data.get("phone") or "").strip()
    if not name and not phone:
        return _result("none")
    if name:
        exact = db.scalars(select(Supplier).where(Supplier.name == name)).all()
        if len(exact) == 1:
            return _result("matched", entity_id=exact[0].id, name=exact[0].name, method="名称完全一致", confidence=0.98)
        if len(exact) > 1:
            return _result("conflict", name=name, method="名称对应多条供应商", warnings=["存在同名供应商，请人工确认"])
    if phone:
        by_phone = db.scalars(select(Supplier).where(Supplier.phone == phone)).all()
        if len(by_phone) == 1:
            return _result(
                "matched", entity_id=by_phone[0].id, name=by_phone[0].name, method="电话一致", confidence=0.85
            )
    if name:
        candidates = db.scalars(select(Supplier).limit(200)).all()
        best, ratio = None, 0.0
        for row in candidates:
            score = difflib.SequenceMatcher(None, _norm(name), _norm(row.name)).ratio()
            if score > ratio:
                best, ratio = row, score
        if best is not None and ratio >= 0.9:
            return _result(
                "possible",
                entity_id=best.id,
                name=best.name,
                method="名称相似（不会自动合并）",
                confidence=round(ratio, 3),
                warnings=["与已有供应商「%s」名称相似，请确认是否同一主体" % best.name],
            )
    return _result("none", name=name)


def match_product(db: Session, data: Dict[str, object]) -> dict:
    sku = str(data.get("sku") or data.get("item.sku") or "").strip()
    barcode = str(data.get("barcode") or "").strip()
    name = str(data.get("name") or data.get("product_name") or data.get("item.product_name") or "").strip()
    spec = str(data.get("spec") or "").strip()
    unit = str(data.get("unit") or "").strip()

    if sku:
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product:
            warnings: List[str] = []
            if spec and product.spec and _norm(spec) != _norm(product.spec):
                warnings.append(
                    "商品编码 %s 已存在，但规格不一致（系统：%s，文件：%s）" % (sku, product.spec, spec)
                )
            if name and product.name and _norm(name) != _norm(product.name):
                warnings.append(
                    "商品编码 %s 对应的系统名称为「%s」，文件为「%s」" % (sku, product.name, name)
                )
            return _result(
                "matched" if not warnings else "conflict",
                entity_id=product.id,
                name=product.name,
                method="商品编码一致",
                confidence=1.0,
                warnings=warnings,
            )
    if barcode:
        product = db.scalar(select(Product).where(Product.barcode == barcode, Product.barcode != ""))
        if product:
            return _result(
                "matched", entity_id=product.id, name=product.name, method="条码一致", confidence=0.95
            )
    if name:
        statement = select(Product).where(Product.name == name)
        if spec:
            with_spec = db.scalars(statement.where(Product.spec == spec)).all()
            if len(with_spec) == 1:
                return _result(
                    "matched",
                    entity_id=with_spec[0].id,
                    name=with_spec[0].name,
                    method="名称 + 规格一致",
                    confidence=0.93,
                )
        same_name = db.scalars(statement).all()
        if len(same_name) == 1:
            return _result(
                "matched",
                entity_id=same_name[0].id,
                name=same_name[0].name,
                method="名称一致",
                confidence=0.82,
            )
        if len(same_name) > 1:
            if unit:
                narrowed = [row for row in same_name if row.unit == unit]
                if len(narrowed) == 1:
                    return _result(
                        "matched",
                        entity_id=narrowed[0].id,
                        name=narrowed[0].name,
                        method="名称 + 单位一致",
                        confidence=0.86,
                    )
            return _result(
                "conflict",
                name=name,
                method="名称对应多个商品",
                warnings=["系统中有 %d 个同名商品，请补充 SKU 或规格" % len(same_name)],
            )
    return _result("none", name=name)


def match_partner_for_order(db: Session, module: str, data: Dict[str, object]) -> dict:
    if module == "purchase_order":
        name = str(data.get("supplier_name") or "").strip()
        return match_supplier(db, {"name": name})
    name = str(data.get("customer_name") or "").strip()
    return match_customer(db, {"name": name})


def match_warehouse(db: Session, name: str) -> Optional[Warehouse]:
    text = (name or "").strip()
    if not text:
        return None
    warehouse = db.scalar(select(Warehouse).where(Warehouse.name == text))
    if warehouse:
        return warehouse
    return db.scalar(select(Warehouse).where(Warehouse.code == text))


def match_purchase_order(db: Session, order_no: str) -> dict:
    """按采购订单号精确匹配（只作为入库单的可选关联，不改变采购订单状态）。"""
    text = (order_no or "").strip()
    if not text:
        return _result("none")
    order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == text))
    if order is None:
        return _result("none", name=text)
    warnings: List[str] = []
    if order.status == "cancelled":
        warnings.append("采购订单 %s 已取消，不能用于入库" % order.order_no)
    return _result(
        "matched",
        entity_id=order.id,
        name=order.order_no,
        method="采购单号一致",
        confidence=1.0,
        warnings=warnings,
    )


def apply_match(module: str, normalized: Dict[str, object], db: Session) -> Dict[str, object]:
    """根据模块选择匹配策略，返回统一结构。"""
    if module == "customer":
        return match_customer(db, normalized)
    if module == "supplier":
        return match_supplier(db, normalized)
    if module == "product":
        return match_product(db, normalized)
    if module in ("purchase_order", "sales_order", "quotation"):
        partner = match_partner_for_order(db, module, normalized)
        product_data = {
            "sku": normalized.get("item.sku", ""),
            "item.sku": normalized.get("item.sku", ""),
            "name": normalized.get("item.product_name", ""),
        }
        product = match_product(db, product_data)
        order_no = str(normalized.get("order_no") or normalized.get("quote_no") or "").strip()
        return {
            "status": "matched" if partner.get("status") == "matched" and product.get("status") == "matched" else partner.get("status", "none"),
            "partner": partner,
            "product": product,
            "order_no": order_no,
            "warnings": list(partner.get("warnings") or []) + list(product.get("warnings") or []),
        }
    if module == "inventory":
        product = match_product(
            db,
            {
                "sku": normalized.get("sku", ""),
                "name": normalized.get("product_name", ""),
                "unit": normalized.get("unit", ""),
            },
        )
        warehouse = match_warehouse(db, str(normalized.get("warehouse_name") or ""))
        return {
            "status": product.get("status", "none"),
            "product": product,
            "warehouse": {
                "entity_id": warehouse.id if warehouse else None,
                "name": warehouse.name if warehouse else "",
            },
        }
    if module == "inbound":
        partner = match_supplier(db, {"name": normalized.get("supplier_name", "")})
        product = match_product(
            db,
            {
                "sku": normalized.get("item.sku", ""),
                "item.sku": normalized.get("item.sku", ""),
                "name": normalized.get("item.product_name", ""),
                "item.product_name": normalized.get("item.product_name", ""),
                "spec": normalized.get("item.spec", ""),
                "unit": normalized.get("item.unit", ""),
            },
        )
        warehouse = match_warehouse(db, str(normalized.get("warehouse_name") or ""))
        purchase_order = match_purchase_order(db, str(normalized.get("purchase_order_no") or ""))
        return {
            "status": "matched"
            if partner.get("status") == "matched" and product.get("status") == "matched"
            else partner.get("status", "none"),
            "partner": partner,
            "product": product,
            "warehouse": {
                "status": "matched" if warehouse else "none",
                "entity_id": warehouse.id if warehouse else None,
                "name": warehouse.name if warehouse else "",
                "code": warehouse.code if warehouse else "",
                "is_active": bool(warehouse.is_active) if warehouse else False,
            },
            "purchase_order": purchase_order,
            "warnings": list(partner.get("warnings") or []) + list(product.get("warnings") or []),
        }
    if module == "bom":
        product = match_product(
            db,
            {
                "sku": normalized.get("sku", ""),
                "name": normalized.get("product_name", ""),
                "spec": normalized.get("spec", ""),
                "unit": normalized.get("unit", ""),
            },
        )
        parent = match_product(
            db,
            {
                "sku": normalized.get("parent_sku", ""),
                "name": normalized.get("parent_name", ""),
                "spec": normalized.get("parent_spec", ""),
            },
        )
        warehouse = match_warehouse(db, str(normalized.get("warehouse_name") or ""))
        return {
            "status": product.get("status", "none"),
            "product": product,
            "parent": parent,
            "warehouse": {
                "entity_id": warehouse.id if warehouse else None,
                "name": warehouse.name if warehouse else "",
            },
            "warnings": list(parent.get("warnings") or []) + list(product.get("warnings") or []),
        }
    return _result("none")
