"""导入校验规则。

只做「能否安全导入」的判断：必填、类型、主数据是否存在、金额与数量是否勾稽、
单据号是否重复、低置信度是否经人工确认。所有问题都带字段与原因，前端可定位到行。
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Product, PurchaseOrder, Quotation, SalesOrder
from . import registry


def _issue(level: str, message: str, field: str = "") -> dict:
    return {"level": level, "field": field, "message": message}


def _empty(value) -> bool:
    return value is None or str(value).strip() == ""


def validate_row(
    db: Session,
    module: str,
    normalized: Dict[str, object],
    match: Dict[str, object],
    mapping_confidence: float,
    allow_low_confidence: bool = False,
    duplicate_keys: Optional[Dict[str, int]] = None,
    row_no: int = 0,
) -> Dict[str, object]:
    """返回 {issues, status, confidence}；error 行不允许提交，warning 行可提交但需展示。"""
    issues: List[dict] = []
    if not module:
        issues.append(_issue("error", "尚未识别业务类型，请先选择目标模块", ""))
        return {"issues": issues, "status": "error", "confidence": 0.0}

    meta = registry.module_meta(module)
    if not meta:
        issues.append(_issue("error", "不支持的业务类型", ""))
        return {"issues": issues, "status": "error", "confidence": 0.0}
    if not meta.get("supported"):
        issues.append(
            _issue("error", "该模块暂不支持直接导入：%s" % meta.get("reason", ""), "")
        )
        return {"issues": issues, "status": "error", "confidence": 0.0}

    for field in registry.required_fields(module):
        if _empty(normalized.get(field)):
            issues.append(
                _issue("error", "缺少必填字段：%s" % registry.field_label(module, field), field)
            )

    if mapping_confidence and mapping_confidence < 0.6 and not allow_low_confidence:
        issues.append(
            _issue(
                "error",
                "字段映射置信度较低（%.0f%%），请人工确认映射后再提交" % (mapping_confidence * 100),
                "",
            )
        )
    elif mapping_confidence and mapping_confidence < 0.6:
        issues.append(
            _issue("warning", "字段映射置信度较低（%.0f%%），已按人工确认提交" % (mapping_confidence * 100), "")
        )

    if module in ("customer", "supplier", "product"):
        _validate_master(module, normalized, match, issues)
    elif module == "inventory":
        _validate_inventory(normalized, match, issues)
    elif module in ("purchase_order", "sales_order", "quotation"):
        _validate_order(db, module, normalized, match, issues)
    elif module == "bom":
        _validate_bom(normalized, match, issues)

    if duplicate_keys and row_no:
        key = duplicate_key(module, normalized)
        if key and key in duplicate_keys and duplicate_keys[key] != row_no:
            issues.append(
                _issue("error", "与第 %d 行重复，已阻止重复导入" % duplicate_keys[key], "")
            )

    has_error = any(item["level"] == "error" for item in issues)
    has_warning = any(item["level"] == "warning" for item in issues)
    status = "error" if has_error else ("warning" if has_warning else "ready")
    return {
        "issues": issues,
        "status": status,
        "confidence": round(float(mapping_confidence or 0.0), 3),
    }


def _validate_master(module: str, normalized: Dict[str, object], match: dict, issues: List[dict]) -> None:
    status = match.get("status")
    if status == "conflict":
        issues.append(_issue("warning", "已有记录存在冲突，请在提交时选择跳过或作为新记录导入", ""))
    for warning in match.get("warnings") or []:
        issues.append(_issue("warning", str(warning), ""))

    if module == "customer":
        phone = str(normalized.get("phone") or "")
        if phone and not re.fullmatch(r"[+\d\-() ]{6,30}", phone):
            issues.append(_issue("warning", "联系电话格式可能不正确：%s" % phone, "phone"))
        if float(normalized.get("credit_limit") or 0) < 0:
            issues.append(_issue("error", "信用额度不能为负数", "credit_limit"))
    elif module == "supplier":
        phone = str(normalized.get("phone") or "")
        if phone and not re.fullmatch(r"[+\d\-() ]{6,30}", phone):
            issues.append(_issue("warning", "联系电话格式可能不正确：%s" % phone, "phone"))
    elif module == "product":
        sku = str(normalized.get("sku") or "")
        if sku and len(sku) > 50:
            issues.append(_issue("error", "商品编码过长（最多 50 字符）", "sku"))
        for field in ("cost_price", "sale_price", "safety_stock", "opening_stock"):
            value = normalized.get(field)
            if value not in (None, "") and float(value) < 0:
                issues.append(_issue("error", "%s不能为负数" % registry.field_label(module, field), field))
        product_type = normalized.get("product_type")
        if product_type and product_type not in ("raw_material", "finished_good"):
            issues.append(_issue("error", "物料类型只能是原料或成品", "product_type"))


def _validate_inventory(normalized: Dict[str, object], match: dict, issues: List[dict]) -> None:
    product = match.get("product") or {}
    if product.get("status") != "matched":
        issues.append(_issue("error", "商品在系统中不存在，请先导入商品资料后再导入库存", "product_name"))
    if product.get("status") == "conflict":
        issues.append(_issue("error", "商品匹配存在冲突，请补充商品编码", "sku"))
    quantity = normalized.get("quantity")
    if quantity in (None, ""):
        issues.append(_issue("error", "缺少库存数量", "quantity"))
    elif int(quantity) < 0:
        issues.append(_issue("error", "库存数量不能为负数", "quantity"))


def _validate_order(
    db: Session, module: str, normalized: Dict[str, object], match: dict, issues: List[dict]
) -> None:
    partner = match.get("partner") or {}
    if partner.get("status") == "conflict":
        issues.append(_issue("error", "客户/供应商匹配存在冲突，请先处理主数据", "supplier_name"))
    elif partner.get("status") != "matched":
        label = "供应商" if module == "purchase_order" else "客户"
        issues.append(
            _issue("error", "%s在系统中不存在，请先导入%s资料或等待关联" % (label, label), "supplier_name")
        )
    product = match.get("product") or {}
    if product.get("status") == "conflict":
        issues.append(_issue("error", "商品匹配存在冲突，请补充商品编码或规格", "item.product_name"))
    elif product.get("status") != "matched":
        issues.append(
            _issue("error", "商品在系统中不存在，请先导入商品资料", "item.product_name")
        )
    for warning in match.get("warnings") or []:
        issues.append(_issue("warning", str(warning), ""))

    quantity = normalized.get("item.quantity")
    if quantity in (None, ""):
        issues.append(_issue("error", "缺少数量", "item.quantity"))
    elif int(quantity) <= 0:
        issues.append(_issue("error", "数量必须大于 0", "item.quantity"))

    unit_price = normalized.get("item.unit_price")
    if unit_price in (None, ""):
        issues.append(_issue("error", "缺少单价", "item.unit_price"))
    elif float(unit_price) < 0:
        issues.append(_issue("error", "单价不能为负数", "item.unit_price"))

    amount = normalized.get("item.amount")
    if amount not in (None, "") and quantity not in (None, "") and unit_price not in (None, ""):
        expected = round(float(quantity) * float(unit_price), 2)
        if abs(float(amount) - expected) > 0.02:
            issues.append(
                _issue(
                    "warning",
                    "金额与「数量 × 单价」不一致（文件 %s，计算 %.2f），已保留原值未自动修改"
                    % (amount, expected),
                    "item.amount",
                )
            )

    order_no = str(normalized.get("order_no") or normalized.get("quote_no") or "").strip()
    if order_no:
        model = {"purchase_order": PurchaseOrder, "sales_order": SalesOrder, "quotation": Quotation}.get(module)
        column = {
            "purchase_order": PurchaseOrder.order_no,
            "sales_order": SalesOrder.order_no,
            "quotation": Quotation.quote_no,
        }.get(module)
        if model is not None and column is not None and db.scalar(select(model.id).where(column == order_no)):
            issues.append(_issue("error", "单据号 %s 已存在，不能重复导入" % order_no, "order_no"))

    product_type = product.get("product_type")
    if module == "purchase_order" and product.get("entity_id"):
        record = db.get(Product, product["entity_id"])
        if record and record.product_type == "finished_good":
            issues.append(_issue("error", "采购订单只能使用原料商品：%s 是成品" % record.name, "item.product_name"))
    if module in ("sales_order", "quotation") and product.get("entity_id"):
        record = db.get(Product, product["entity_id"])
        if record and record.product_type == "raw_material":
            issues.append(_issue("error", "销售单据只能使用成品商品：%s 是原料" % record.name, "item.product_name"))


def _validate_bom(normalized: Dict[str, object], match: dict, issues: List[dict]) -> None:
    """BOM 导入：成品必须有编码/名称，子件允许在导入时自动创建为原料。"""
    for warning in match.get("warnings") or []:
        issues.append(_issue("warning", str(warning), ""))
    if _empty(normalized.get("parent_sku")) and _empty(normalized.get("parent_name")):
        issues.append(
            _issue("error", "缺少成品物料（表头区未解析到「物料代码」）", "parent_sku")
        )
    product = match.get("product") or {}
    if product.get("status") == "conflict":
        issues.append(_issue("error", "子件匹配存在冲突，请补充子件物料编码", "sku"))
    elif product.get("status") != "matched":
        issues.append(
            _issue("warning", "子件在系统中不存在，导入时将自动创建为原料商品", "product_name")
        )
    if _empty(normalized.get("sku")):
        issues.append(_issue("warning", "缺少子件物料编码，将按名称匹配或创建", "sku"))
    quantity = normalized.get("quantity")
    if quantity in (None, ""):
        issues.append(_issue("error", "缺少用量", "quantity"))
    elif float(quantity) <= 0:
        issues.append(_issue("error", "用量必须大于 0", "quantity"))
    warehouse_name = str(normalized.get("warehouse_name") or "").strip()
    warehouse = match.get("warehouse") or {}
    if warehouse_name and not warehouse.get("entity_id"):
        issues.append(
            _issue(
                "warning",
                "发料仓库「%s」在系统中不存在，已留空，可在 BOM 页面补充" % warehouse_name,
                "warehouse_name",
            )
        )


def duplicate_key(module: str, normalized: Dict[str, object]) -> str:
    if module == "customer":
        return str(normalized.get("name") or "").strip()
    if module == "supplier":
        return str(normalized.get("name") or "").strip()
    if module == "product":
        return str(normalized.get("sku") or normalized.get("name") or "").strip()
    if module == "inventory":
        return "|".join(
            str(normalized.get(key) or "")
            for key in ("sku", "product_name", "warehouse_name", "batch_no")
        )
    if module == "bom":
        parent = str(normalized.get("parent_sku") or normalized.get("parent_name") or "").strip()
        child = str(normalized.get("sku") or normalized.get("product_name") or "").strip()
        return "%s|%s" % (parent, child) if parent and child else ""
    order_no = str(normalized.get("order_no") or normalized.get("quote_no") or "").strip()
    sku = str(normalized.get("item.sku") or normalized.get("item.product_name") or "").strip()
    return "%s|%s" % (order_no, sku) if order_no else ""


def summarize(rows: Iterable[dict]) -> Dict[str, int]:
    counts = {"total": 0, "ready": 0, "warning": 0, "error": 0, "excluded": 0, "imported": 0, "skipped": 0, "failed": 0}
    for row in rows:
        counts["total"] += 1
        status = row.get("status") or "pending"
        if status in counts:
            counts[status] += 1
    return counts
