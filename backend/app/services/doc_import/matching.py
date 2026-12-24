"""与 ERP 已有数据的匹配。

匹配只用于「发现已有记录」，不做自动合并：名称相似但唯一标识不一致时只给提示，
由用户在预览里决定跳过、更新还是新建。商品匹配顺序：
商品编码 → 条码 → 已确认别名（供应商独立优先）→ 供应商商品编码 → 商品名称 → 规格 → 单位/属性；
往来单位支持名称、统一社会信用代码、联系方式、已确认别名与历史业务关系。
"""
from __future__ import annotations

import difflib
import re
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Customer, Product, PurchaseOrder, Supplier, Warehouse
from .. import matching as legacy_matching
from . import aliases as alias_service


def _norm(text: str) -> str:
    return re.sub(r"[\s\-_/\\()（）]+", "", (text or "").lower())


def _result(status: str, **kwargs) -> Dict[str, object]:
    data = {"status": status, "entity_id": None, "name": "", "method": "", "confidence": 0.0, "warnings": []}
    data.update(kwargs)
    return data


def _spec_conflict(product: Product, spec: str, sku: str = "") -> List[str]:
    if spec and product.spec and _norm(spec) != _norm(product.spec):
        label = "商品编码 %s" % sku if sku else "商品「%s」" % product.name
        return ["%s 已存在，但规格不一致（系统：%s，文件：%s）" % (label, product.spec, spec)]
    return []


def _match_partner(db: Session, model, kind: str, data: Dict[str, object]) -> dict:
    name = str(data.get("name") or "").strip()
    credit_code = str(data.get("credit_code") or "").strip()
    phone = str(data.get("phone") or "").strip()
    email = str(data.get("email") or "").strip()
    contact = str(data.get("contact") or "").strip()
    address = str(data.get("address") or "").strip()
    label = "客户" if kind == "customer" else "供应商"
    if not any((name, credit_code, phone, email)):
        return _result("none")

    # 1. 名称精确
    if name:
        exact = db.scalars(select(model).where(model.name == name)).all()
        if len(exact) == 1:
            return _result("matched", entity_id=exact[0].id, name=exact[0].name, method="名称完全一致", confidence=0.98)
        if len(exact) > 1:
            return _result(
                "conflict",
                name=name,
                method="名称对应多条%s" % label,
                warnings=["系统中有 %d 个同名%s，请人工选择或改名后再导入" % (len(exact), label)],
            )
    # 2. 统一社会信用代码
    if credit_code:
        by_code = db.scalars(select(model).where(model.credit_code == credit_code, model.credit_code != "")).all()
        if len(by_code) == 1:
            return _result(
                "matched",
                entity_id=by_code[0].id,
                name=by_code[0].name,
                method="统一社会信用代码一致",
                confidence=0.99,
            )
        if len(by_code) > 1:
            return _result(
                "conflict",
                name=name,
                method="统一社会信用代码对应多条%s" % label,
                warnings=["统一社会信用代码重复，需人工确认"],
            )
    # 3. 电话 / 邮箱
    if phone:
        by_phone = db.scalars(select(model).where(model.phone == phone)).all()
        if len(by_phone) == 1:
            return _result(
                "matched", entity_id=by_phone[0].id, name=by_phone[0].name, method="电话一致", confidence=0.85
            )
        if len(by_phone) > 1:
            return _result("conflict", name=name, method="电话对应多条%s" % label, warnings=["电话重复，需人工确认"])
    if email:
        by_email = db.scalars(select(model).where(model.email == email)).all()
        if len(by_email) == 1:
            return _result(
                "matched", entity_id=by_email[0].id, name=by_email[0].name, method="邮箱一致", confidence=0.82
            )
        if len(by_email) > 1:
            return _result("conflict", name=name, method="邮箱对应多条%s" % label, warnings=["邮箱重复，需人工确认"])
    # 4. 已确认别名（复用识别别名表）
    if name:
        alias_key = legacy_matching.partner_key(name)
        alias_id = legacy_matching.alias_index(db, kind).get(alias_key)
        if alias_id:
            row = db.get(model, int(alias_id))
            if row is not None:
                return _result(
                    "matched",
                    entity_id=row.id,
                    name=row.name,
                    method="已确认别名",
                    confidence=0.93,
                )
    # 5. 联系人 + 地址组合（仅在名称未精确命中时作为辅助信号）
    if name and (contact or address):
        candidates = db.scalars(select(model).limit(200)).all()
        combo = [
            row
            for row in candidates
            if (contact and row.contact == contact) or (address and row.address == address)
        ]
        if len(combo) == 1:
            return _result(
                "possible",
                entity_id=combo[0].id,
                name=combo[0].name,
                method="联系人/地址一致（不会自动合并）",
                confidence=0.8,
                warnings=["与已有%s「%s」联系人/地址一致，请确认是否同一主体" % (label, combo[0].name)],
            )
    # 6. 名称相似只提示，不自动合并
    if name:
        candidates = db.scalars(select(model).limit(200)).all()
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
                warnings=["与已有%s「%s」名称相似，请确认是否同一主体" % (label, best.name)],
            )
    return _result("none", name=name)


def match_customer(db: Session, data: Dict[str, object]) -> dict:
    return _match_partner(db, Customer, "customer", data)


def match_supplier(db: Session, data: Dict[str, object]) -> dict:
    result = _match_partner(db, Supplier, "supplier", data)
    if result.get("status") == "none" and data.get("product_id"):
        # 供应商商品关系：商品默认供应商作为候选，不自动合并
        product = db.get(Product, int(data["product_id"]))
        if product is not None and product.default_supplier_id:
            supplier = db.get(Supplier, int(product.default_supplier_id))
            if supplier is not None:
                return _result(
                    "possible",
                    entity_id=supplier.id,
                    name=supplier.name,
                    method="商品默认供应商（不会自动合并）",
                    confidence=0.75,
                    warnings=["按商品「%s」的默认供应商推荐，请确认" % product.name],
                )
    return result


def match_product(db: Session, data: Dict[str, object]) -> dict:
    sku = str(data.get("sku") or data.get("item.sku") or "").strip()
    barcode = str(data.get("barcode") or "").strip()
    name = str(data.get("name") or data.get("product_name") or data.get("item.product_name") or "").strip()
    spec = str(data.get("spec") or data.get("item.spec") or "").strip()
    unit = str(data.get("unit") or data.get("item.unit") or "").strip()
    supplier_name = str(data.get("supplier_name") or "").strip()
    supplier_code = str(data.get("supplier_code") or data.get("item.supplier_code") or "").strip()

    # 1. 商品编码
    if sku:
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product:
            warnings: List[str] = []
            warnings.extend(_spec_conflict(product, spec, sku))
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
    # 2. 条码
    if barcode:
        matches = db.scalars(select(Product).where(Product.barcode == barcode, Product.barcode != "")).all()
        if len(matches) == 1:
            return _result(
                "matched", entity_id=matches[0].id, name=matches[0].name, method="条码一致", confidence=0.95
            )
        if len(matches) > 1:
            return _result(
                "conflict",
                name=name,
                method="条码对应多个商品",
                warnings=["条码 %s 对应多个商品，请补充商品编码" % barcode],
            )
    # 3. 已确认别名（供应商独立优先，其次全局）
    if name:
        hit = alias_service.lookup_product_alias(db, name, "name", supplier_name)
        if hit.get("status") == "conflict":
            return _result(
                "conflict",
                name=name,
                method=hit.get("method", "已确认别名冲突"),
                warnings=list(hit.get("warnings") or []),
            )
        if hit.get("status") == "matched":
            product = db.get(Product, int(hit["product_id"]))
            if product is not None:
                warnings = _spec_conflict(product, spec)
                return _result(
                    "matched" if not warnings else "conflict",
                    entity_id=product.id,
                    name=product.name,
                    method=hit.get("method", "已确认别名"),
                    confidence=0.96,
                    warnings=warnings,
                )
    # 4. 供应商商品编码
    if supplier_code:
        hit = alias_service.lookup_product_alias(db, supplier_code, "supplier_code", supplier_name)
        if hit.get("status") == "matched":
            product = db.get(Product, int(hit["product_id"]))
            if product is not None:
                warnings = _spec_conflict(product, spec)
                return _result(
                    "matched" if not warnings else "conflict",
                    entity_id=product.id,
                    name=product.name,
                    method="供应商商品编码一致",
                    confidence=0.94,
                    warnings=warnings,
                )
        elif hit.get("status") == "conflict":
            return _result(
                "conflict",
                name=name,
                method="供应商商品编码冲突",
                warnings=list(hit.get("warnings") or []),
            )
    # 4.5 历史识别别名（NameAlias 表）
    if name:
        alias_key = legacy_matching.product_key(name)
        alias_id = legacy_matching.alias_index(db, "product").get(alias_key)
        if alias_id:
            product = db.get(Product, int(alias_id))
            if product is not None:
                warnings = _spec_conflict(product, spec)
                return _result(
                    "matched" if not warnings else "conflict",
                    entity_id=product.id,
                    name=product.name,
                    method="已确认别名（识别记录）",
                    confidence=0.92,
                    warnings=warnings,
                )
    # 5. 商品名称 → 规格 → 单位/属性
    if name:
        statement = select(Product).where(Product.name == name)
        same_name = db.scalars(statement).all()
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
            if len(same_name) > 1 and len(with_spec) == 0:
                # 同名不同规格：不能凭名称自动合并
                return _result(
                    "conflict",
                    name=name,
                    method="同名不同规格",
                    warnings=[
                        "系统中存在 %d 个同名商品，但规格均与文件（%s）不一致，请补充商品编码"
                        % (len(same_name), spec)
                    ],
                )
        if len(same_name) == 1:
            product = same_name[0]
            warnings = _spec_conflict(product, spec)
            if warnings:
                return _result(
                    "conflict",
                    entity_id=product.id,
                    name=product.name,
                    method="名称一致但规格不一致",
                    confidence=0.82,
                    warnings=warnings,
                )
            return _result(
                "matched",
                entity_id=product.id,
                name=product.name,
                method="名称一致",
                confidence=0.82,
            )
        if len(same_name) > 1:
            narrowed = [row for row in same_name if spec and row.spec == spec]
            if len(narrowed) == 1:
                return _result(
                    "matched",
                    entity_id=narrowed[0].id,
                    name=narrowed[0].name,
                    method="名称 + 规格一致",
                    confidence=0.93,
                )
            if unit:
                by_unit = [row for row in (narrowed or same_name) if row.unit == unit]
                if len(by_unit) == 1:
                    return _result(
                        "matched",
                        entity_id=by_unit[0].id,
                        name=by_unit[0].name,
                        method="名称 + 单位一致",
                        confidence=0.86,
                    )
            return _result(
                "conflict",
                name=name,
                method="名称对应多个商品",
                warnings=["系统中有 %d 个同名商品，请补充 SKU 或规格" % len(same_name)],
            )
        # 名称相似只给候选提示，不自动匹配
        candidates = db.scalars(select(Product).limit(300)).all()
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
                warnings=["与已有商品「%s」名称相似，请确认或先确认别名" % best.name],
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
            "item.product_name": normalized.get("item.product_name", ""),
            "spec": normalized.get("item.spec", ""),
            "item.spec": normalized.get("item.spec", ""),
            "unit": normalized.get("item.unit", ""),
            "item.unit": normalized.get("item.unit", ""),
            "supplier_code": normalized.get("item.supplier_code", ""),
            "item.supplier_code": normalized.get("item.supplier_code", ""),
            "supplier_name": normalized.get("supplier_name", ""),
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
                "item.spec": normalized.get("item.spec", ""),
                "unit": normalized.get("item.unit", ""),
                "item.unit": normalized.get("item.unit", ""),
                "supplier_code": normalized.get("item.supplier_code", ""),
                "item.supplier_code": normalized.get("item.supplier_code", ""),
                "supplier_name": normalized.get("supplier_name", ""),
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
