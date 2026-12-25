"""导入校验规则。

只做「能否安全导入」的判断：必填、类型、主数据是否存在、金额与数量是否勾稽、
单据号是否重复、低置信度是否经人工确认。所有问题都带字段与原因，前端可定位到行。
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import InboundOrder, Product, PurchaseOrder, Quotation, SalesOrder, Warehouse
from .. import units as unit_service
from . import registry


def _issue(level: str, message: str, field: str = "", suggestion: str = "") -> dict:
    data = {"level": level, "field": field, "message": message}
    if suggestion:
        data["suggestion"] = suggestion
    return data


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
                _issue(
                    "error",
                    "缺少必填字段：%s" % registry.field_label(module, field),
                    field,
                    "请在预览中编辑该行补充，或在「字段映射」中把对应列映射到该字段",
                )
            )

    if mapping_confidence and mapping_confidence < 0.6 and not allow_low_confidence:
        issues.append(
            _issue(
                "error",
                "字段映射置信度较低（%.0f%%），请人工确认映射后再提交" % (mapping_confidence * 100),
                "",
                "请在「字段映射」中确认或修正列映射后重新校验",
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
    elif module == "inbound":
        _validate_inbound(db, normalized, match, issues)

    if duplicate_keys and row_no:
        key = duplicate_key(module, normalized)
        if key and key in duplicate_keys and duplicate_keys[key] != row_no:
            issues.append(
                _issue(
                    "error",
                    "与第 %d 行重复，已阻止重复导入" % duplicate_keys[key],
                    "",
                    "请核对原始文件是否重复，排除重复行或合并数量后再提交",
                )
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
    partner_field = "supplier_name" if module == "purchase_order" else "customer_name"
    if partner.get("status") == "conflict":
        issues.append(
            _issue(
                "error",
                "客户/供应商匹配存在冲突，请先处理主数据",
                partner_field,
                "请在预览行点击「人工匹配」选择正确的往来单位，或补充唯一编码/名称后重新校验",
            )
        )
    elif partner.get("status") != "matched":
        label = "供应商" if module == "purchase_order" else "客户"
        issues.append(
            _issue(
                "error",
                "%s在系统中不存在，请先导入%s资料或等待关联" % (label, label),
                partner_field,
                "请在预览行点击「人工匹配」选择已有档案，或快速新建后自动回填当前单据",
            )
        )
    product = match.get("product") or {}
    if product.get("status") == "conflict":
        issues.append(
            _issue(
                "error",
                "商品匹配存在冲突，请补充商品编码或规格",
                "item.product_name",
                "请补充商品编码/规格，或在预览行点击「人工匹配」确认对应商品并记住别名",
            )
        )
    elif product.get("status") != "matched":
        issues.append(
            _issue(
                "error",
                "商品在系统中不存在，请先导入商品资料",
                "item.product_name",
                "请在预览行点击「人工匹配」选择已有商品或快速新建，确认后会自动记住该叫法",
            )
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
                    "请核对数量与单价，必要时编辑该行金额；提交时按数量×单价重新计算",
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


def _validate_inbound(db: Session, normalized: Dict[str, object], match: dict, issues: List[dict]) -> None:
    """入库单导入校验：只创建草稿，所以主数据必须已存在且精确匹配，不做自动创建。

    与入库单创建接口保持同一套约束：供应商/仓库必填、商品必须是原料、启用批次管理的商品
    必须填批次号、关联采购订单时供应商与商品必须属于该订单、单位换算后基本单位数量必须为整数。
    """
    partner = match.get("partner") or {}
    if partner.get("status") == "conflict":
        issues.append(_issue("error", "供应商匹配存在冲突，请先处理主数据", "supplier_name"))
    elif partner.get("status") != "matched":
        issues.append(
            _issue(
                "error",
                "供应商在系统中不存在或未精确匹配，请先导入供应商资料或核对名称（不会自动创建）",
                "supplier_name",
            )
        )

    product = match.get("product") or {}
    if product.get("status") == "conflict":
        issues.append(_issue("error", "商品匹配存在冲突，请补充商品编码或规格", "item.sku"))
    elif product.get("status") != "matched":
        issues.append(
            _issue(
                "error",
                "商品在系统中不存在或未精确匹配，请先导入商品资料或核对编码/名称（不会自动创建）",
                "item.sku",
            )
        )
    for warning in match.get("warnings") or []:
        issues.append(_issue("warning", str(warning), ""))

    product_record = None
    if product.get("entity_id"):
        product_record = db.get(Product, int(product["entity_id"]))
        if product_record is not None:
            if product_record.product_type != "raw_material":
                issues.append(
                    _issue(
                        "error",
                        "入库单只能使用原料商品：「%s」不是原料" % product_record.name,
                        "item.sku",
                    )
                )
            if product_record.batch_managed and _empty(normalized.get("item.batch_no")):
                issues.append(
                    _issue(
                        "error",
                        "商品「%s」已启用批次管理，入库必须填写批次号" % product_record.name,
                        "item.batch_no",
                    )
                )

    warehouse_name = str(normalized.get("warehouse_name") or "").strip()
    warehouse_match = match.get("warehouse") or {}
    if not warehouse_match.get("entity_id"):
        if not warehouse_name:
            issues.append(_issue("error", "缺少入库仓库，请补充「入库仓库」", "warehouse_name"))
        else:
            issues.append(
                _issue(
                    "error",
                    "入库仓库「%s」在系统中不存在，请先在仓库与库位中新建（不会自动创建）" % warehouse_name,
                    "warehouse_name",
                )
            )
    else:
        warehouse = db.get(Warehouse, int(warehouse_match["entity_id"]))
        if warehouse is None:
            issues.append(_issue("error", "入库仓库不存在", "warehouse_name"))
        elif not warehouse.is_active:
            issues.append(
                _issue("error", "入库仓库「%s」已停用，不能用于入库" % warehouse.name, "warehouse_name")
            )

    quantity = normalized.get("item.quantity")
    if not _empty(quantity):
        qty = None
        try:
            qty = float(quantity)
        except (TypeError, ValueError):
            issues.append(_issue("error", "数量格式不合法：%s" % quantity, "item.quantity"))
        if qty is not None:
            if qty <= 0:
                issues.append(_issue("error", "数量必须大于 0", "item.quantity"))
            elif product_record is not None:
                unit = str(normalized.get("item.unit") or "").strip()
                try:
                    unit_service.to_base(db, product_record, qty, unit)
                except HTTPException as exc:
                    issues.append(
                        _issue(
                            "error",
                            str(getattr(exc, "detail", "") or "单位换算失败"),
                            "item.unit",
                        )
                    )

    unit_price = normalized.get("item.unit_price")
    if not _empty(unit_price):
        try:
            if float(unit_price) < 0:
                issues.append(_issue("error", "单价不能为负数", "item.unit_price"))
        except (TypeError, ValueError):
            issues.append(_issue("error", "单价格式不合法：%s" % unit_price, "item.unit_price"))

    tax_rate = normalized.get("item.tax_rate")
    if not _empty(tax_rate):
        try:
            rate = float(tax_rate)
            if rate < 0 or rate > 100:
                issues.append(_issue("error", "税率必须在 0 到 100 之间", "item.tax_rate"))
        except (TypeError, ValueError):
            issues.append(_issue("error", "税率格式不合法：%s" % tax_rate, "item.tax_rate"))

    production = str(normalized.get("item.production_date") or "").strip()
    expiry = str(normalized.get("item.expiry_date") or "").strip()
    receipt = str(normalized.get("receipt_date") or "").strip()
    if production and expiry and production > expiry:
        issues.append(_issue("warning", "有效期早于生产日期，请核对", "item.expiry_date"))
    if receipt and expiry and expiry < receipt:
        issues.append(_issue("warning", "有效期早于入库日期，请核对", "item.expiry_date"))

    po_no = str(normalized.get("purchase_order_no") or "").strip()
    po_match = match.get("purchase_order") or {}
    if po_no:
        order = db.get(PurchaseOrder, int(po_match["entity_id"])) if po_match.get("entity_id") else None
        if order is None:
            issues.append(
                _issue(
                    "error",
                    "关联采购订单「%s」不存在，不能关联" % po_no,
                    "purchase_order_no",
                )
            )
        else:
            if order.status == "cancelled":
                issues.append(
                    _issue(
                        "error",
                        "采购订单 %s 已取消，不能再入库" % order.order_no,
                        "purchase_order_no",
                    )
                )
            if partner.get("entity_id") is not None and order.supplier_id != int(partner["entity_id"]):
                issues.append(
                    _issue(
                        "error",
                        "入库供应商与采购订单 %s 的供应商不一致" % order.order_no,
                        "supplier_name",
                    )
                )
            if product.get("entity_id") is not None:
                ordered_ids = {item.product_id for item in order.items}
                if int(product["entity_id"]) not in ordered_ids:
                    issues.append(
                        _issue(
                            "error",
                            "商品不在采购订单 %s 的明细中，请拆单入库" % order.order_no,
                            "item.sku",
                        )
                    )

    inbound_no = str(normalized.get("inbound_no") or "").strip()
    if inbound_no:
        if len(inbound_no) > 40:
            issues.append(_issue("error", "入库单号最多 40 个字符", "inbound_no"))
        elif db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == inbound_no)):
            issues.append(
                _issue("error", "入库单号 %s 已存在，不能重复导入" % inbound_no, "inbound_no")
            )

    if str(normalized.get("inbound_type") or "").strip() or str(normalized.get("handler") or "").strip():
        issues.append(
            _issue(
                "warning",
                "入库单没有独立的「入库类型」「经办人」字段：这两项按原文留存在识别信息中，"
                "不改变入库单状态、创建人或库存",
                "",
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
    if module == "inbound":
        inbound_no = str(normalized.get("inbound_no") or "").strip()
        item_key = str(normalized.get("item.sku") or normalized.get("item.product_name") or "").strip()
        batch_no = str(normalized.get("item.batch_no") or "").strip()
        return "%s|%s|%s" % (inbound_no, item_key, batch_no) if item_key else ""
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
