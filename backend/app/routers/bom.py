"""BOM 单据主从管理：主表 + 子件明细 + 版本链 + 审核 + 成本 + 影响分析。

设计原则（2.2）：
- 不新建第二套 BOM 表。版本通过「同一张 boms 表追加新行 + previous_bom_id 指回旧版本」实现，
  历史版本与已下达生产订单引用的旧行永不删除、永不原地修改。
- 多级展开与物料需求继续复用 services/production_center/mrp.py；本文件只做单据级校验与展示。
- 成本只按真实价格来源计算：物料成本价 / 移动加权均价 / 最近采购价 / 手工指定；
  取不到价格时明确标记 missing，不按 0 元伪造成本。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import (
    BillOfMaterials,
    BomItem,
    BomItemSubstitute,
    BusinessFieldDefinition,
    BusinessFieldPermission,
    Customer,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    StockBalance,
    StorageLocation,
    User,
)
from ..schemas import BomAuditIn, BomCostIn, BomIn
from ..services import bom_stock as bom_stock_service
from ..services import data_scope as data_scope_service
from ..permissions import sensitive_baseline_ok_for_user
from ..services.field_registry import service as field_service
from ..services.field_registry import catalog as field_catalog
from ..services.production_center import mrp as mrp_service
from ..services.production_center.common import round_qty
from ..services.product_type import ensure_product_type
from ..utils import gen_order_no

router = APIRouter(prefix="/api/boms", tags=["BOM 清单"])

MAX_TREE_DEPTH = 6
BOM_TYPE_LABELS = {"standard": "标准 BOM", "assembly": "组装 BOM", "customer": "客户专用 BOM"}
AUDIT_STATUS_LABELS = {
    "draft": "草稿",
    "pending": "待审核",
    "approved": "已审核",
    "rejected": "已驳回",
    "obsolete": "已停用",
}
COST_SOURCE_LABELS = {
    "cost_price": "物料成本价",
    "moving_average": "移动加权均价",
    "purchase": "最近采购价",
    "manual": "手工指定",
    "none": "未计算",
}
BLOCKING_ORDER_STATUS = ("released", "in_progress")

# ---- 字段权限裁剪：BOM 树/影响/库存/需求等扩展结构复用 field_service 的有效字段权限 ----
# 字段未授权时直接不返回，而不是返回 0 或占位；金额类字段只有拥有对应查看权限才出现。
_MATERIAL_FIELD_MAP = {
    "product_sku": "item.product_sku",
    "product_name": "item.product_name",
    "product_spec": "item.product_spec",
    "spec": "item.product_spec",
    "unit": "item.unit",
    "seq": "item.seq",
    "quantity": "item.quantity",
    "unit_qty": "item.quantity",
    "cumulative_qty": "item.quantity",
    "required_qty": "item.quantity",
    "loss_rate": "item.loss_rate",
    "theoretical_qty": "item.stock_qty",
    "stock": "item.stock_qty",
    "actual_qty": "item.stock_qty",
    "available_qty": "item.stock_qty",
    "reserved_qty": "item.stock_qty",
    "frozen_qty": "item.stock_qty",
    "pending_in_qty": "item.stock_qty",
    "in_transit_qty": "item.stock_qty",
    "shortage_qty": "item.stock_qty",
    "open_purchase_qty": "item.stock_qty",
    "estimated_shortage_qty": "item.stock_qty",
    "projected_gap_after_purchase_qty": "item.stock_qty",
    "suggested_purchase_qty": "item.stock_qty",
    "substitute_covered_qty": "item.stock_qty",
    "substitute_coverage": "item.stock_qty",
    "substitute_remaining_shortage_qty": "item.stock_qty",
    "substitutes": "item.substitutes",
    "stock_status": "item.stock_qty",
    "warehouses": "item.stock_qty",
    "batches": "item.stock_qty",
    "default_warehouse_id": "item.stock_qty",
    "default_warehouse_name": "item.stock_qty",
    "stock_qty": "item.stock_qty",
    "explain": "item.stock_qty",
}
_MATERIAL_ALWAYS = {
    "id",
    "product_id",
    "seq",
    "product_type",
    "bom_no",
    "level",
    "parent_product_id",
    "has_bom",
}
_TREE_NODE_ALWAYS = {
    "node_id",
    "parent_node_id",
    "parent_product_id",
    "product_id",
    "level",
    "path",
    "path_ids",
    "path_text",
    "has_bom",
    "bom_id",
    "bom_no",
    "bom_version",
    "bom_audit_status",
    "bom_status",
    "bom_is_active",
    "sequence",
    "children",
    "children_truncated",
    "is_cycle",
    "cycle_path",
    "cycle_path_text",
    "bom_flags",
    "children_status",
    "children_status_label",
    "has_children",
    "child_count",
    "material_status",
    "material_status_label",
}
_BOM_TOP_FIELDS = {
    "bom_no",
    "name",
    "version",
    "status",
    "product_sku",
    "product_name",
    "product_spec",
    "product_type",
    "unit",
    "base_qty",
    "item_count",
    "bom_type",
    "bom_group",
    "customer_name",
    "order_no",
    "yield_rate",
    "level_count",
    "effective_date",
    "expiry_date",
    "audit_status",
    "auditor",
    "audited_at",
    "material_cost",
    "labor_cost",
    "energy_cost",
    "manufacturing_cost",
    "total_cost",
    "cost_source",
    "cost_calculated_at",
    "previous_bom_id",
    "change_reason",
    "remark",
    "created_by",
    "created_at",
    "updated_by",
    "updated_at",
}


def _field_view(allowed: Dict[str, dict], key: str) -> bool:
    """读取字段查看权限；未注册的字段按无权处理（失败关闭）。"""
    field = allowed.get(key)
    return bool(field and (field.get("permissions") or {}).get("view"))


def _bom_field_map(db: Session, user: User) -> Dict[str, dict]:
    """有效字段权限；字段注册表尚未初始化且无权限行时直接用代码目录默认值，避免首个大请求触发数百次初始化写入。"""
    has_def = db.scalar(select(BusinessFieldDefinition.id).limit(1))
    has_perm = db.scalar(select(BusinessFieldPermission.id).limit(1))
    if has_def is None and has_perm is None:
        result: Dict[str, dict] = {}
        for field in field_catalog.fields_of("bom"):
            if field.get("status") != "available":
                continue
            view = bool(field.get("listable") or field.get("detailable") or field.get("printable"))
            if field.get("sensitive") and not sensitive_baseline_ok_for_user(
                user, field.get("sensitive_group", "")
            ):
                view = False
            result[field["field_key"]] = {
                "field_key": field["field_key"],
                "permissions": {"view": view},
            }
        return result
    return field_service.user_field_map(db, user, "bom")


def _filter_fields(record: dict, allowed: Dict[str, dict], field_map: Dict[str, str], always: Set[str]) -> dict:
    """按字段权限保留结构键、产品/业务字段；未授权字段直接省略。"""
    result: dict = {}
    for key, value in record.items():
        if key in ("id", "product_id") or key in always:
            result[key] = value
        elif key in field_map:
            if _field_view(allowed, field_map[key]):
                result[key] = value
        elif key in _BOM_TOP_FIELDS:
            if _field_view(allowed, key):
                result[key] = value
    return result


def _narrow_bom_record(record: dict, allowed: Dict[str, dict], item_field: str = "items") -> dict:
    """等价于 field_service.narrow_record，但复用同一次请求已加载的 allowed 映射。"""
    result: dict = {}
    for key, value in record.items():
        if key in ("id", "product_id"):
            result[key] = value
        elif key in _BOM_TOP_FIELDS and _field_view(allowed, key):
            result[key] = value
    if item_field in record and isinstance(record.get(item_field), list):
        result[item_field] = [
            _filter_fields(line, allowed, {key: "item." + key for key in line}, set())
            for line in record[item_field]
        ]
    return result


def _narrow_tree_payload(payload: dict, allowed: Dict[str, dict]) -> dict:
    stock_ok = _field_view(allowed, "item.stock_qty")
    top_map = {
        "product_name": "product_name",
        "product_sku": "product_sku",
        "version": "version",
        "base_qty": "base_qty",
        "yield_rate": "yield_rate",
    }
    top_always = {
        "warehouse_id",
        "warehouse_name",
        "scope_limited",
        "tree",
        "rows",
        "warnings",
        "cycles",
        "summary",
        "node_count",
        "truncated",
        "generated_at",
        "quantity",
        "planned_qty",
        "max_levels",
    }
    result = _filter_fields(payload, allowed, top_map, top_always)
    result["id"] = payload.get("bom_id")
    result["product_id"] = payload.get("product_id")
    if "summary" in payload:
        summary = dict(payload["summary"])
        if not stock_ok:
            for key in ("shortage_count", "total_shortage_qty"):
                summary.pop(key, None)
        result["summary"] = summary

    def narrow_node(source: dict) -> dict:
        node = _filter_fields(source, allowed, _MATERIAL_FIELD_MAP, _TREE_NODE_ALWAYS)
        if not stock_ok:
            for key in list(node):
                if _MATERIAL_FIELD_MAP.get(key) == "item.stock_qty":
                    node.pop(key, None)
        return node

    if isinstance(payload.get("rows"), list):
        result["rows"] = [narrow_node(row) for row in payload["rows"]]
    if isinstance(payload.get("tree"), dict):
        root_copy = narrow_node(payload["tree"])
        result["tree"] = root_copy
        stack = [(payload["tree"], root_copy)]
        while stack:
            source, target = stack.pop()
            children = []
            for child in source.get("children") or []:
                child_copy = narrow_node(child)
                children.append(child_copy)
                stack.append((child, child_copy))
            target["children"] = children
    return result


def _narrow_stock_payload(payload: dict, allowed: Dict[str, dict]) -> dict:
    stock_ok = _field_view(allowed, "item.stock_qty")
    result: dict = {}
    for key, value in payload.items():
        if key == "items":
            result["items"] = [
                _filter_fields(item, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
                for item in value
            ]
        elif key == "product":
            product = {
                "product_id": value.get("product_id"),
                "product_sku": value.get("product_sku") if _field_view(allowed, "product_sku") else None,
                "product_name": value.get("product_name") if _field_view(allowed, "product_name") else None,
                "product_spec": value.get("product_spec") if _field_view(allowed, "product_spec") else None,
                "unit": value.get("unit") if _field_view(allowed, "unit") else None,
            }
            product = {k: v for k, v in product.items() if v is not None}
            if stock_ok and "stock" in value:
                product["stock"] = value["stock"]
            result["product"] = product
        elif key == "summary":
            summary = {
                "item_count": value.get("item_count"),
            }
            if stock_ok:
                summary.update({k: v for k, v in value.items() if k != "item_count"})
            result["summary"] = summary
        else:
            result[key] = value
    return result


def _narrow_requirements_payload(payload: dict, allowed: Dict[str, dict]) -> dict:
    result = dict(payload)
    stock_ok = _field_view(allowed, "item.stock_qty")
    if isinstance(payload.get("items"), list):
        result["items"] = [
            _filter_fields(item, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
            for item in payload["items"]
        ]
    if isinstance(payload.get("shortage_list"), list):
        result["shortage_list"] = [
            _filter_fields(item, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
            for item in payload["shortage_list"]
        ]
    if isinstance(payload.get("summary"), dict):
        summary = dict(payload["summary"])
        if not stock_ok:
            for key in (
                "shortage_count",
                "total_required_qty",
                "total_shortage_qty",
                "total_substitute_covered_qty",
                "total_remaining_shortage_qty",
                "total_suggested_purchase_qty",
            ):
                summary.pop(key, None)
        result["summary"] = summary
    return result


def _narrow_impact_payload(payload: dict, allowed: Dict[str, dict]) -> dict:
    stock_ok = _field_view(allowed, "item.stock_qty")
    cost_ok = _field_view(allowed, "material_cost") or _field_view(allowed, "total_cost")
    result = dict(payload)
    bom_block = payload.get("bom") or {}
    result["bom"] = _filter_fields(
        bom_block,
        allowed,
        {"base_qty": "base_qty", "version": "version", "product_name": "product_name",
         "product_sku": "product_sku", "product_spec": "product_spec", "unit": "unit"},
        {"is_current_active", "bom_type", "status", "previous_bom_id", "created_at",
         "change_reason", "effective_date", "expiry_date", "id", "product_id"},
    )
    if isinstance(payload.get("focus"), dict):
        focus = payload["focus"]
        result["focus"] = _filter_fields(
            focus,
            allowed,
            {
                "product_sku": "product_sku",
                "product_name": "product_name",
                "product_spec": "product_spec",
                "unit": "unit",
                "bom_no": "bom_no",
                "bom_version": "version",
                "audit_status": "audit_status",
                "base_qty": "base_qty",
                "item_count": "item_count",
                "level_count": "level_count",
            },
            {"type", "bom_id", "product_id"},
        )
    for section in ("parents", "upstream", "focus_path"):
        rows = payload.get(section)
        if isinstance(rows, list):
            narrowed_rows = []
            for row in rows:
                if isinstance(row, dict):
                    mapped = {
                        **{key: "item." + key for key in ("quantity", "loss_rate", "unit", "unit_qty")},
                        "item_unit": "item.unit",
                        "product_sku": "product_sku",
                        "product_name": "product_name",
                        "product_spec": "product_spec",
                        "bom_status": "status",
                        "audit_status": "audit_status",
                    }
                    always = {
                        "bom_id", "product_id", "level",
                        "is_active", "is_current_active", "path_text", "path_ids",
                        "parent_bom_id", "parent_product_id", "usage_qty", "active", "via_product_id",
                        "bom_flags",
                    }
                    narrow = _filter_fields(row, allowed, mapped, always)
                    narrowed_rows.append(narrow)
                else:
                    narrowed_rows.append(row)
            result[section] = narrowed_rows
    if isinstance(payload.get("materials"), list):
        result["materials"] = [
            _filter_fields(item, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
            for item in payload["materials"]
        ]
    if isinstance(payload.get("leaf_materials"), list):
        result["leaf_materials"] = [
            _filter_fields(item, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
            for item in payload["leaf_materials"]
        ]
    if isinstance(payload.get("purchase_suggestions"), list):
        result["purchase_suggestions"] = [
            _filter_fields(item, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
            for item in payload["purchase_suggestions"]
        ] if stock_ok else []
    if isinstance(payload.get("stock_summary"), dict):
        if stock_ok:
            result["stock_summary"] = payload["stock_summary"]
        else:
            result.pop("stock_summary", None)
    cost = payload.get("cost")
    if isinstance(cost, dict):
        if not cost_ok:
            result["cost"] = {
                "available": False,
                "restricted": True,
                "reason": "无成本字段查看权限",
            }
        else:
            filtered_cost = {}
            for key, value in cost.items():
                if key in ("material_cost",):
                    if _field_view(allowed, "material_cost"):
                        filtered_cost[key] = value
                elif key in ("unit_material_cost", "total_cost"):
                    if _field_view(allowed, "total_cost") or _field_view(allowed, "material_cost"):
                        filtered_cost[key] = value
                elif key in ("cost_source", "source", "source_label"):
                    if _field_view(allowed, "cost_source"):
                        filtered_cost[key] = value
                elif key in ("calculated_at",):
                    if _field_view(allowed, "cost_calculated_at"):
                        filtered_cost[key] = value
                else:
                    filtered_cost[key] = value
            result["cost"] = filtered_cost
    return result


# ---------------- 序列化与基础查询 ----------------
def _item_stock_map(db: Session, product_ids: List[int]) -> Dict[int, int]:
    """批量取子件现存量，避免多级展开时逐行查询（N+1）。"""
    if not product_ids:
        return {}
    rows = db.execute(
        select(StockBalance.product_id, func.sum(StockBalance.quantity))
        .where(StockBalance.product_id.in_(set(product_ids)))
        .group_by(StockBalance.product_id)
    ).all()
    return {int(pid): int(qty or 0) for pid, qty in rows}


def _active_bom(db: Session, product_id: int) -> Optional[BillOfMaterials]:
    return db.scalar(
        select(BillOfMaterials)
        .where(BillOfMaterials.product_id == product_id)
        .where(BillOfMaterials.status == "active")
        .order_by(BillOfMaterials.id.desc())
    )


def serialize_item(item: BomItem, stock_qty: Optional[int] = None) -> dict:
    product = item.product
    unit_price = float(item.unit_price or 0)
    if unit_price <= 0 and product:
        unit_price = float(product.avg_cost or product.cost_price or 0)
    qty = float(item.quantity or 0) * (1 + float(item.loss_rate or 0))
    amount = round(qty * unit_price, 2) if unit_price > 0 else 0.0
    tax_price = round(unit_price * (1 + float(item.tax_rate or 0) / 100), 4) if unit_price else 0.0
    return {
        "id": item.id,
        "seq": item.seq or 0,
        "product_id": item.product_id,
        "product_name": product.name if product else "",
        "product_sku": product.sku if product else "",
        "product_type": product.product_type if product else "",
        "product_spec": product.spec if product else "",
        "unit": item.unit or (product.unit if product else ""),
        "quantity": item.quantity,
        "loss_rate": item.loss_rate,
        "usage_ratio": item.usage_ratio,
        "is_customer_supplied": bool(item.is_customer_supplied),
        "customer_product_code": item.customer_product_code,
        "customer_product_name": item.customer_product_name,
        "customer_product_spec": item.customer_product_spec,
        "process_name": item.process_name,
        "unit_price": round(unit_price, 4),
        "price_source": "bom" if float(item.unit_price or 0) > 0 else "product",
        "amount": amount,
        "tax_rate": item.tax_rate,
        "tax_price": tax_price,
        "tax_amount": round(amount * (1 + float(item.tax_rate or 0) / 100), 2) if amount else 0.0,
        "work_amount": item.work_amount,
        "cost_price": float(product.cost_price or 0) if product else 0.0,
        "stock_qty": stock_qty if stock_qty is not None else 0,
        "default_warehouse_id": item.default_warehouse_id,
        "default_location_id": item.default_location_id,
        "substitutes": [
            {
                "id": substitute.id,
                "product_id": substitute.product_id,
                "product_sku": substitute.product.sku if substitute.product else "",
                "product_name": substitute.product.name if substitute.product else "",
                "unit": substitute.product.unit if substitute.product else "",
                "usage_ratio": substitute.usage_ratio,
                "priority": substitute.priority,
                "is_active": bool(substitute.is_active),
                "remark": substitute.remark,
            }
            for substitute in item.substitutes or []
        ],
        "remark": item.remark,
    }


def serialize_bom(bom: BillOfMaterials, stock_map: Optional[Dict[int, int]] = None) -> dict:
    stock_map = stock_map or {}
    items = [serialize_item(item, stock_map.get(item.product_id)) for item in bom.items]
    cost_complete = all(row["unit_price"] > 0 for row in items)
    return {
        "id": bom.id,
        "bom_no": bom.bom_no,
        "product_id": bom.product_id,
        "product_name": bom.product.name if bom.product else "",
        "product_sku": bom.product.sku if bom.product else "",
        "product_type": bom.product.product_type if bom.product else "",
        "product_spec": bom.product.spec if bom.product else "",
        "unit": bom.product.unit if bom.product else "",
        "name": bom.name,
        "version": bom.version,
        "base_qty": bom.base_qty,
        "status": bom.status,
        "remark": bom.remark,
        "created_by": bom.created_by,
        "created_at": bom.created_at,
        "updated_by": bom.updated_by or "",
        "updated_at": bom.updated_at,
        "bom_type": bom.bom_type,
        "bom_type_label": BOM_TYPE_LABELS.get(bom.bom_type, bom.bom_type),
        "bom_group": bom.bom_group,
        "customer_id": bom.customer_id,
        "customer_name": bom.customer.name if getattr(bom, "customer", None) else "",
        "order_no": bom.order_no,
        "effective_date": bom.effective_date,
        "expiry_date": bom.expiry_date,
        "yield_rate": bom.yield_rate,
        "level_count": bom.level_count,
        "material_cost": bom.material_cost,
        "labor_cost": bom.labor_cost,
        "energy_cost": bom.energy_cost,
        "manufacturing_cost": bom.manufacturing_cost,
        "total_cost": bom.total_cost,
        "cost_source": bom.cost_source,
        "cost_source_label": COST_SOURCE_LABELS.get(bom.cost_source, bom.cost_source),
        "cost_calculated_at": bom.cost_calculated_at,
        "cost_complete": cost_complete,
        "audit_status": bom.audit_status,
        "audit_status_label": AUDIT_STATUS_LABELS.get(bom.audit_status, bom.audit_status),
        "auditor": bom.auditor,
        "audited_at": bom.audited_at,
        "previous_bom_id": bom.previous_bom_id,
        "change_reason": bom.change_reason,
        "item_count": len(items),
        "items": items,
    }


def _get(
    db: Session,
    bom_id: int,
    user: Optional[User] = None,
    action: str = "查看",
) -> BillOfMaterials:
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
    if not bom:
        raise HTTPException(status_code=404, detail="BOM 不存在")
    if user is not None:
        data_scope_service.ensure(db, user, "bom", action=action, owner=bom.created_by)
    return bom


# ---------------- 校验 ----------------
def _validate_items(db: Session, items, product_id: int) -> None:
    seen: Set[int] = set()
    for item in items:
        if item.product_id == product_id:
            raise HTTPException(status_code=400, detail="BOM 用料不能包含成品本身")
        if item.product_id in seen:
            raise HTTPException(status_code=400, detail="同一物料在 BOM 中重复出现")
        seen.add(item.product_id)
        material = db.get(Product, item.product_id)
        if not material:
            raise HTTPException(status_code=400, detail=f"物料 {item.product_id} 不存在")
        if material.product_type not in ("raw_material", "finished_good"):
            raise HTTPException(
                status_code=400,
                detail=f"物料「{material.sku} {material.name}」类型不支持作为 BOM 子件",
            )
        if not material.is_active:
            raise HTTPException(
                status_code=400, detail=f"物料「{material.sku} {material.name}」已停用，不能加入 BOM"
            )
        # 子件默认库位必须属于所选仓库，避免领料时推荐到不存在的库位
        if item.default_location_id:
            location = db.get(StorageLocation, item.default_location_id)
            if not location:
                raise HTTPException(status_code=400, detail="子件默认库位不存在")
            if item.default_warehouse_id and location.warehouse_id != item.default_warehouse_id:
                raise HTTPException(status_code=400, detail="子件默认库位不属于所选仓库")
        _validate_substitutes(db, item, product_id)


def _validate_substitutes(db: Session, item, product_id: int) -> None:
    """替代料校验：不能顶替自己、不能是成品本身、类型必须可领料且不重复。"""
    seen: Set[int] = set()
    for substitute in getattr(item, "substitutes", []) or []:
        if substitute.product_id == item.product_id:
            raise HTTPException(status_code=400, detail="替代料不能与主料相同")
        if substitute.product_id == product_id:
            raise HTTPException(status_code=400, detail="替代料不能是 BOM 成品本身")
        if substitute.product_id in seen:
            raise HTTPException(status_code=400, detail="同一子件的替代料重复")
        seen.add(substitute.product_id)
        product = db.get(Product, substitute.product_id)
        if not product:
            raise HTTPException(status_code=400, detail="替代料不存在")
        if not product.is_active:
            raise HTTPException(
                status_code=400,
                detail=f"替代料「{product.sku} {product.name}」已停用，不能加入 BOM",
            )
        if product.product_type not in ("raw_material", "finished_good"):
            raise HTTPException(
                status_code=400,
                detail=f"替代料「{product.sku} {product.name}」类型不支持生产领料",
            )


def _cycle_warning(db: Session, product_id: int, child_ids: List[int]) -> Optional[str]:
    """保存/审核前检查从该成品可达的任意环路（不只回到根），返回带 SKU/名称的环路。"""
    from types import SimpleNamespace

    synthetic = SimpleNamespace(
        product_id=product_id,
        items=[SimpleNamespace(product_id=child_id) for child_id in child_ids],
    )
    cycle = mrp_service.find_bom_cycle(db, product_id, bom=synthetic)
    if cycle:
        return (
            f"BOM 存在循环引用：{mrp_service.format_bom_cycle(db, cycle)}；"
            "已阻止保存/审核，请在 BOM 管理中修复引用关系"
        )
    return None


def _level_count(db: Session, bom: BillOfMaterials) -> int:
    """按启用 BOM 计算多级层数；子件没有再下一级时记为 1 层。"""

    def depth(product_id: int, path: List[int]) -> int:
        if len(path) > MAX_TREE_DEPTH or product_id in path:
            return len(path)
        child = _active_bom(db, product_id)
        if not child or not child.items:
            return 0
        return 1 + max(depth(item.product_id, path + [product_id]) for item in child.items)

    return max(depth(item.product_id, [bom.product_id]) for item in bom.items) if bom.items else 1


# ---------------- 成本 ----------------
def _purchase_price_map(db: Session) -> Dict[int, float]:
    """每个物料最近一次真实采购单价（取最新采购单明细）。"""
    rows = db.execute(
        select(PurchaseOrderItem.product_id, PurchaseOrderItem.unit_price)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrder.status.in_(("ordered", "received", "pending")))
        .order_by(PurchaseOrder.id.desc())
    ).all()
    result: Dict[int, float] = {}
    for product_id, price in rows:
        result.setdefault(int(product_id), float(price or 0))
    return result


def _unit_price(product: Optional[Product], source: str, purchase_map: Dict[int, float]) -> float:
    if not product:
        return 0.0
    if source == "cost_price":
        return float(product.cost_price or 0)
    if source == "moving_average":
        return float(product.avg_cost or product.cost_price or 0)
    if source == "purchase":
        return float(purchase_map.get(product.id, 0) or 0)
    return 0.0


def _cost_rows(
    db: Session,
    bom: BillOfMaterials,
    source: str,
    *,
    quantity_factor: float = 1.0,
    level: int = 1,
    path: Optional[List[int]] = None,
    purchase_map: Optional[Dict[int, float]] = None,
    rows: Optional[List[dict]] = None,
    warnings: Optional[List[str]] = None,
) -> List[dict]:
    """按层级展开成本：半成品继续向下展开，叶级物料计入材料成本。"""
    path = path or []
    rows = rows if rows is not None else []
    warnings = warnings if warnings is not None else []
    purchase_map = purchase_map if purchase_map is not None else _purchase_price_map(db)
    base = float(bom.base_qty or 1) or 1.0

    for item in bom.items:
        need = float(item.quantity or 0) / base * (1 + float(item.loss_rate or 0)) * quantity_factor
        child = db.get(Product, item.product_id)
        child_bom = _active_bom(db, item.product_id)
        if (
            child_bom
            and child_bom.items
            and item.product_id not in path
            and level < MAX_TREE_DEPTH
        ):
            _cost_rows(
                db,
                child_bom,
                source,
                quantity_factor=need * float(child_bom.base_qty or 1),
                level=level + 1,
                path=path + [bom.product_id],
                purchase_map=purchase_map,
                rows=rows,
                warnings=warnings,
            )
            continue
        price = float(item.unit_price or 0) or _unit_price(child, source, purchase_map)
        row = {
            "level": level,
            "seq": item.seq or len(rows) + 1,
            "product_id": item.product_id,
            "product_name": child.name if child else "",
            "product_sku": child.sku if child else "",
            "unit": item.unit or (child.unit if child else ""),
            "quantity": round(need, 4),
            "loss_rate": float(item.loss_rate or 0),
            "unit_price": round(price, 4),
            "amount": round(need * price, 2) if price > 0 else 0.0,
            "cost_status": "ok" if price > 0 else "missing",
            "sub_bom_no": child_bom.bom_no if child_bom else "",
        }
        if price <= 0:
            warnings.append(f"{child.name if child else item.product_id} 没有可用价格，成本未计算")
        rows.append(row)
    return rows


def _persist_cost(db: Session, bom: BillOfMaterials, payload: BomCostIn, rows: List[dict]) -> None:
    material_cost = round(sum(float(row["amount"] or 0) for row in rows), 2)
    bom.material_cost = material_cost
    if payload.labor_cost is not None:
        bom.labor_cost = float(payload.labor_cost)
    if payload.energy_cost is not None:
        bom.energy_cost = float(payload.energy_cost)
    if payload.manufacturing_cost is not None:
        bom.manufacturing_cost = float(payload.manufacturing_cost)
    bom.total_cost = round(
        bom.material_cost + bom.labor_cost + bom.energy_cost + bom.manufacturing_cost, 2
    )
    bom.cost_source = payload.source
    bom.cost_calculated_at = datetime.now()
    # 子件单价与金额回写单据行，便于打印与后续比价（0 价不回写，避免把缺失当 0 元）
    by_product = {row["product_id"]: row for row in rows if row["level"] == 1}
    for item in bom.items:
        row = by_product.get(item.product_id)
        if not row:
            continue
        if float(item.unit_price or 0) <= 0 and row["unit_price"] > 0:
            item.unit_price = row["unit_price"]
        item.amount = float(row["amount"] or 0)


# ---------------- 版本 ----------------
def _next_version(version: str) -> str:
    text = str(version or "V1.0").strip()
    prefix = text[0] if text[:1].isalpha() else "V"
    body = text[1:] if text[:1].isalpha() else text
    parts = body.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return prefix + "1.1"
    return f"{prefix}{major}.{minor + 1}"


def _new_bom_from(
    db: Session,
    bom: BillOfMaterials,
    user: User,
    *,
    version: str = "",
    reason: str = "",
    link_previous: bool = True,
) -> BillOfMaterials:
    clone = BillOfMaterials(
        bom_no=gen_order_no(db, BillOfMaterials, "BOM", field="bom_no"),
        product_id=bom.product_id,
        name=bom.name,
        version=version or _next_version(bom.version),
        base_qty=bom.base_qty,
        status="inactive",
        remark=bom.remark,
        created_by=user.username,
        updated_by=user.username,
        bom_type=bom.bom_type,
        bom_group=bom.bom_group,
        customer_id=bom.customer_id,
        order_no=bom.order_no,
        effective_date=None,
        expiry_date=bom.expiry_date,
        yield_rate=bom.yield_rate,
        level_count=bom.level_count,
        material_cost=0.0,
        labor_cost=bom.labor_cost,
        energy_cost=bom.energy_cost,
        manufacturing_cost=bom.manufacturing_cost,
        total_cost=0.0,
        cost_source="none",
        audit_status="draft",
        previous_bom_id=bom.id if link_previous else None,
        change_reason=(reason or "")[:300],
    )
    for item in bom.items:
        line = BomItem(
            product_id=item.product_id,
            quantity=item.quantity,
            remark=item.remark,
            seq=item.seq,
            unit=item.unit,
            loss_rate=item.loss_rate,
            usage_ratio=item.usage_ratio,
            is_customer_supplied=item.is_customer_supplied,
            customer_product_code=item.customer_product_code,
            customer_product_name=item.customer_product_name,
            customer_product_spec=item.customer_product_spec,
            process_name=item.process_name,
            unit_price=item.unit_price,
            amount=item.amount,
            tax_rate=item.tax_rate,
            tax_price=item.tax_price,
            tax_amount=item.tax_amount,
            work_amount=item.work_amount,
            default_warehouse_id=item.default_warehouse_id,
            default_location_id=item.default_location_id,
        )
        for substitute in item.substitutes or []:
            line.substitutes.append(
                BomItemSubstitute(
                    product_id=substitute.product_id,
                    usage_ratio=substitute.usage_ratio,
                    priority=substitute.priority,
                    is_active=substitute.is_active,
                    remark=substitute.remark,
                )
            )
        clone.items.append(line)
    db.add(clone)
    db.flush()
    return clone


def _apply_payload(db: Session, bom: BillOfMaterials, payload: BomIn) -> Product:
    product = db.get(Product, payload.product_id)
    if not product:
        raise HTTPException(status_code=400, detail="成品不存在")
    ensure_product_type(product, "finished_good", "BOM 成品")
    _validate_items(db, payload.items, payload.product_id)
    warning = _cycle_warning(db, payload.product_id, [item.product_id for item in payload.items])
    if warning:
        raise HTTPException(status_code=400, detail=warning)
    if payload.customer_id and not db.get(Customer, payload.customer_id):
        raise HTTPException(status_code=400, detail="客户不存在")
    if payload.effective_date and payload.expiry_date and payload.effective_date > payload.expiry_date:
        raise HTTPException(status_code=400, detail="生效日期不能晚于失效日期")

    bom.product_id = payload.product_id
    bom.name = payload.name or f"{product.name} BOM"
    bom.version = payload.version
    bom.base_qty = payload.base_qty
    bom.status = payload.status
    bom.remark = payload.remark
    bom.bom_type = payload.bom_type
    bom.bom_group = payload.bom_group
    bom.customer_id = payload.customer_id
    bom.order_no = payload.order_no
    bom.effective_date = payload.effective_date
    bom.expiry_date = payload.expiry_date
    bom.yield_rate = payload.yield_rate
    bom.labor_cost = payload.labor_cost
    bom.energy_cost = payload.energy_cost
    bom.manufacturing_cost = payload.manufacturing_cost
    if payload.change_reason:
        bom.change_reason = payload.change_reason[:300]
    bom.items.clear()
    for index, item in enumerate(payload.items, start=1):
        material = db.get(Product, item.product_id)
        line = BomItem(
            product_id=item.product_id,
            quantity=item.quantity,
            remark=item.remark,
            seq=item.seq or index,
            unit=item.unit or (material.unit if material else ""),
            loss_rate=item.loss_rate,
            usage_ratio=item.usage_ratio,
            is_customer_supplied=item.is_customer_supplied,
            customer_product_code=item.customer_product_code,
            customer_product_name=item.customer_product_name,
            customer_product_spec=item.customer_product_spec,
            process_name=item.process_name,
            unit_price=item.unit_price,
            tax_rate=item.tax_rate,
            work_amount=item.work_amount,
            default_warehouse_id=item.default_warehouse_id,
            default_location_id=item.default_location_id,
        )
        for substitute in item.substitutes:
            line.substitutes.append(
                BomItemSubstitute(
                    product_id=substitute.product_id,
                    usage_ratio=substitute.usage_ratio,
                    priority=substitute.priority,
                    is_active=substitute.is_active,
                    remark=substitute.remark,
                )
            )
        bom.items.append(line)
    db.flush()
    bom.level_count = _level_count(db, bom)
    return product


# ---------------- 列表与详情 ----------------
@router.get("", summary="BOM 列表")
def list_boms(
    keyword: str = Query(""),
    status: str = Query(""),
    audit_status: str = Query(""),
    bom_group: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    stmt = (
        select(BillOfMaterials)
        .options(
            selectinload(BillOfMaterials.items).selectinload(BomItem.product),
            selectinload(BillOfMaterials.items)
            .selectinload(BomItem.substitutes)
            .selectinload(BomItemSubstitute.product),
        )
        .join(Product, Product.id == BillOfMaterials.product_id)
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
    if status:
        stmt = stmt.where(BillOfMaterials.status == status)
    if audit_status:
        stmt = stmt.where(BillOfMaterials.audit_status == audit_status)
    if bom_group:
        stmt = stmt.where(BillOfMaterials.bom_group == bom_group)
    stmt = data_scope_service.apply(
        db, user, "bom", stmt, owner_col=BillOfMaterials.created_by
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(BillOfMaterials.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    product_ids = [item.product_id for row in rows for item in row.items]
    stock_map = _item_stock_map(db, product_ids)
    return {
        "total": total,
        "items": [
            field_service.narrow_record(db, user, "bom", serialize_bom(row, stock_map))
            for row in rows
        ],
    }


@router.get("/active/{product_id}", summary="成品当前启用的 BOM")
def active_bom_for(
    product_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    bom = _active_bom(db, product_id)
    if not bom:
        return None
    bom = _get(db, bom.id, user)
    stock_map = _item_stock_map(db, [item.product_id for item in bom.items])
    return field_service.narrow_record(db, user, "bom", serialize_bom(bom, stock_map))


@router.get("/{bom_id}", summary="BOM 详情")
def get_bom(
    bom_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    bom = _get(db, bom_id, user)
    stock_map = _item_stock_map(db, [item.product_id for item in bom.items])
    return field_service.narrow_record(db, user, "bom", serialize_bom(bom, stock_map))


@router.get("/{bom_id}/tree", summary="多级 BOM 树形展开")
def bom_tree(
    bom_id: int,
    quantity: float = Query(1.0, gt=0),
    max_levels: int = Query(0, ge=0, le=MAX_TREE_DEPTH),
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    root = _get(db, bom_id, user)
    allowed_warehouses = data_scope_service.warehouse_scope(db, user)
    if warehouse_id is not None:
        warehouse_id = data_scope_service.ensure_warehouse_access(db, user, warehouse_id)
    payload = bom_stock_service.bom_tree_payload(
        db,
        root,
        quantity=quantity,
        warehouse_id=warehouse_id,
        warehouse_ids=allowed_warehouses if warehouse_id is None else None,
        max_levels=max_levels or None,
    )
    allowed = _bom_field_map(db, user)
    return _narrow_tree_payload(payload, allowed)


@router.get("/{bom_id}/versions", summary="BOM 版本链与同产品历史版本")
def bom_versions(
    bom_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    bom = _get(db, bom_id, user)
    rows = db.scalars(
        select(BillOfMaterials)
        .options(selectinload(BillOfMaterials.items).selectinload(BomItem.product))
        .where(BillOfMaterials.product_id == bom.product_id)
        .order_by(BillOfMaterials.id.desc())
    ).all()
    chain: List[dict] = []
    cursor: Optional[BillOfMaterials] = bom
    visited: Set[int] = set()
    while cursor and cursor.id not in visited:
        visited.add(cursor.id)
        chain.append(
            {
                "id": cursor.id,
                "bom_no": cursor.bom_no,
                "version": cursor.version,
                "audit_status": cursor.audit_status,
                "status": cursor.status,
                "created_by": cursor.created_by,
                "created_at": cursor.created_at,
                "auditor": cursor.auditor,
                "audited_at": cursor.audited_at,
                "updated_by": cursor.updated_by or "",
                "updated_at": cursor.updated_at,
                "change_reason": cursor.change_reason,
            }
        )
        cursor = db.get(BillOfMaterials, cursor.previous_bom_id) if cursor.previous_bom_id else None
    allowed = _bom_field_map(db, user)
    allowed_keys = {
        key for key, field in allowed.items()
        if (field.get("permissions") or {}).get("view")
    }
    return {
        "product_id": bom.product_id,
        # 版本链与历史版本逐条复用与 detail 相同的字段裁剪。
        "chain": [
            {key: value for key, value in row.items() if key in ("id", "product_id") or key in allowed_keys}
            for row in chain
        ],
        "history": [_narrow_bom_record(serialize_bom(row), allowed) for row in rows],
    }


ORDER_STAGE_LABELS = {
    "not_started": "未开始",
    "scheduled": "已排产",
    "waiting_issue": "待领料",
    "in_progress": "生产中",
    "completed": "已完成",
    "cancelled": "已取消",
}
ORDER_STAGE_ORDER = ("not_started", "scheduled", "waiting_issue", "in_progress", "completed", "cancelled")
PRODUCTION_STATUS_LABELS = {
    "draft": "草稿",
    "planned": "已排产",
    "released": "已下达",
    "in_progress": "生产中",
    "completed": "已完工",
    "cancelled": "已取消",
    "paused": "已暂停",
}
EXPOSURE_LABELS = {
    "executed": "已执行/已开工：按工单用料与快照保留，不受改版影响",
    "snapshot": "已固化 BOM 快照，不受改版影响",
    "release_pinned": "已下达：用料已按工单生成，不自动跟随新版本",
    "pending": "未执行：尚未固化，改版后需人工确认是否切换",
    "other_version": "工单引用其他 BOM 版本，不受本 BOM 变更影响",
    "upstream_pending": "上层产品未执行工单：可评估受上游 BOM 变更影响",
    "upstream_executed": "上层产品已开工/已执行：按原快照保留，不受改版影响",
    "not_linked": "未直接关联本 BOM",
}


def _order_stage(order: ProductionOrder, issued_total: float) -> tuple:
    status = str(order.status or "draft")
    started = bool(order.started_at) or float(order.reported_qty or 0) > 0
    if status == "completed":
        key = "completed"
    elif status == "cancelled":
        key = "cancelled"
    elif status == "in_progress" or (status == "released" and (issued_total > 0 or started)):
        key = "in_progress"
    elif status == "released":
        key = "waiting_issue"
    elif status == "planned":
        key = "scheduled"
    elif status == "draft":
        key = "not_started"
    elif issued_total > 0 or started:
        key = "in_progress"
    else:
        key = "waiting_issue" if status else "not_started"
    group = "history" if key in ("completed", "cancelled") else (
        "executing" if key == "in_progress" else "pending"
    )
    return key, ORDER_STAGE_LABELS.get(key, key), group


def _parent_bom_rows(db: Session, product_id: int) -> List[dict]:
    rows = db.execute(
        select(BomItem, BillOfMaterials, Product)
        .join(BillOfMaterials, BillOfMaterials.id == BomItem.bom_id)
        .join(Product, Product.id == BillOfMaterials.product_id)
        .where(BomItem.product_id == product_id)
        .order_by(BillOfMaterials.id.desc())
    ).all()
    result = []
    for item, parent, parent_product in rows:
        result.append(
            {
                "bom_id": parent.id,
                "bom_no": parent.bom_no,
                "version": parent.version,
                "product_id": parent.product_id,
                "product_name": parent_product.name if parent_product else "",
                "product_sku": parent_product.sku if parent_product else "",
                "product_spec": parent_product.spec if parent_product else "",
                "unit": parent_product.unit if parent_product else "",
                "quantity": float(item.quantity or 0),
                "loss_rate": float(item.loss_rate or 0),
                "item_unit": item.unit or (parent_product.unit if parent_product else ""),
                "audit_status": parent.audit_status,
                "bom_status": parent.status,
                "bom_type": parent.bom_type,
                "is_active": bool(parent.status == "active" and parent.audit_status == "approved"),
                "via_product_id": product_id,
            }
        )
    return result


def _collect_upstream(db: Session, focus_product_id: int) -> tuple:
    """向上追溯受影响 BOM/成品（含多层），返回 (直接 parents, 全部 upstream)。"""
    focus_product = db.get(Product, focus_product_id)
    path_by_product: Dict[int, List[int]] = {focus_product_id: [focus_product_id]}
    labels: Dict[int, str] = {}

    def label(pid: int) -> str:
        if pid not in labels:
            product = db.get(Product, pid)
            labels[pid] = (
                f"{product.sku} {product.name}".strip() if product else f"商品#{pid}"
            )
        return labels[pid]

    if focus_product:
        labels[focus_product_id] = f"{focus_product.sku} {focus_product.name}".strip()
    parents: List[dict] = []
    upstream: List[dict] = []
    visited_products = {focus_product_id}
    seen_boms: Set[int] = set()
    frontier = [focus_product_id]
    level = 1
    while frontier and level <= MAX_TREE_DEPTH and len(upstream) < 200:
        next_frontier: List[int] = []
        for pid in frontier:
            for row in _parent_bom_rows(db, pid):
                if row["bom_id"] in seen_boms:
                    continue
                seen_boms.add(row["bom_id"])
                path_ids = path_by_product.get(pid, [pid]) + [row["product_id"]]
                row["level"] = level
                row["path_ids"] = path_ids
                row["path_text"] = " → ".join(label(item_id) for item_id in path_ids)
                upstream.append(row)
                if level == 1:
                    parents.append(row)
                parent_pid = row["product_id"]
                if parent_pid not in visited_products and len(visited_products) < 200:
                    visited_products.add(parent_pid)
                    path_by_product[parent_pid] = path_ids
                    next_frontier.append(parent_pid)
        frontier = next_frontier
        level += 1
    return parents, upstream


@router.get("/{bom_id}/impact", summary="BOM 变更影响分析")
def bom_impact(
    bom_id: int,
    material_id: Optional[int] = Query(None),
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    """BOM 变更/物料下钻影响：A 基础、B 上层 BOM/成品、C 工单、D 库存采购、E 真实成本。

    `material_id`（必须是本 BOM 的子件）用于「物料 → 受影响 BOM → 成品 → 工单」下钻；
    不传时以本 BOM 成品为焦点。所有金额只在 BOM 已按真实价格完整计算时给出。
    """
    bom = _get(db, bom_id, user)
    allowed_warehouses = data_scope_service.warehouse_scope(db, user)
    if warehouse_id is not None:
        warehouse_id = data_scope_service.ensure_warehouse_access(db, user, warehouse_id)
    scoped_warehouse_ids = allowed_warehouses if warehouse_id is None else None
    material_ids = [item.product_id for item in bom.items]
    focus_item = None
    if material_id is not None:
        focus_item = next((item for item in bom.items if item.product_id == material_id), None)
        focus_product = db.get(Product, material_id)
        if not focus_product:
            raise HTTPException(status_code=400, detail="物料不存在")
    else:
        focus_product = bom.product
    focus_pid = focus_product.id if focus_product else bom.product_id
    focus_is_material = focus_item is not None

    parents, upstream = _collect_upstream(db, focus_pid)

    # ---- C 生产工单：本 BOM、同产品其他版本、受影响上层产品的工单 ----
    upstream_products = {row["product_id"] for row in upstream}
    filter_product_ids = {bom.product_id, focus_pid} | upstream_products
    orders = db.scalars(
        select(ProductionOrder)
        .options(
            selectinload(ProductionOrder.materials),
            selectinload(ProductionOrder.bom),
            selectinload(ProductionOrder.product),
        )
        .where(
            or_(
                ProductionOrder.bom_id == bom.id,
                ProductionOrder.product_id.in_(filter_product_ids),
            )
        )
        .order_by(ProductionOrder.id.desc())
        .limit(500)
    ).all()
    orders_truncated = len(orders) >= 500
    upstream_level: Dict[int, int] = {}
    for row in upstream:
        pid = row["product_id"]
        upstream_level[pid] = min(upstream_level.get(pid, 99), int(row["level"]))

    order_rows: List[dict] = []
    for order in orders:
        issued_total = sum(
            float(row.issued_qty or 0) + float(getattr(row, "overissue_issued_qty", 0) or 0)
            for row in order.materials
        )
        stage_key, stage_label, stage_group = _order_stage(order, issued_total)
        started = bool(order.started_at) or float(order.reported_qty or 0) > 0
        executed = issued_total > 0 or started or order.status in ("in_progress", "completed")
        has_snapshot = bool((order.bom_snapshot or "").strip())
        released = bool(order.released_at) or order.status in (
            "released", "in_progress", "completed", "cancelled"
        )
        if order.bom_id == bom.id:
            relation = "this_bom"
            bom_match = "same"
            level = 0
        elif order.product_id == bom.product_id:
            relation = "same_product"
            bom_match = "other_version" if order.bom_id else "unpinned"
            level = 0
        else:
            relation = "upstream"
            bom_match = "upstream"
            level = upstream_level.get(order.product_id)
        if relation == "same_product" and bom_match == "other_version":
            exposure_key = "other_version"
        elif relation == "upstream":
            exposure_key = "upstream_executed" if executed or has_snapshot else "upstream_pending"
        elif executed:
            exposure_key = "executed"
        elif has_snapshot:
            exposure_key = "snapshot"
        elif released:
            exposure_key = "release_pinned"
        elif relation in ("this_bom", "same_product"):
            exposure_key = "pending"
        else:
            exposure_key = "not_linked"
        protected_by = []
        if has_snapshot:
            protected_by.append("bom_snapshot")
        if issued_total > 0:
            protected_by.append("issued")
        if started:
            protected_by.append("started")
        if released:
            protected_by.append("released_materials")
        if order.status == "completed":
            protected_by.append("completed")
        order_rows.append(
            {
                "id": order.id,
                "order_no": order.order_no,
                "status": order.status,
                "status_label": PRODUCTION_STATUS_LABELS.get(order.status, order.status),
                "stage": stage_key,
                "stage_label": stage_label,
                "stage_group": stage_group,
                "quantity": order.quantity,
                "reported_qty": float(order.reported_qty or 0),
                "good_qty": float(order.good_qty or 0),
                "product_id": order.product_id,
                "product_sku": order.product.sku if order.product else "",
                "product_name": order.product.name if order.product else "",
                "bom_id": order.bom_id,
                "bom_no": order.bom.bom_no if order.bom else "",
                "bom_version": order.bom_version or (order.bom.version if order.bom else ""),
                "issued_qty": round_qty(issued_total),
                "issued": issued_total > 0,
                "has_snapshot": has_snapshot,
                "started": started,
                "plan_start": order.plan_start,
                "plan_end": order.plan_end,
                "created_at": order.created_at,
                "released_at": order.released_at,
                "started_at": order.started_at,
                "completed_at": order.completed_at,
                "relation": relation,
                "bom_match": bom_match,
                "upstream_level": level,
                "protected_by": protected_by,
                "exposure_key": exposure_key,
                "exposure_label": EXPOSURE_LABELS.get(exposure_key, ""),
            }
        )
    order_rows.sort(key=lambda row: (0 if row["relation"] != "upstream" else 1, -int(row["id"])))
    stage_counts = {key: 0 for key in ORDER_STAGE_ORDER}
    for row in order_rows:
        stage_counts[row["stage"]] = stage_counts.get(row["stage"], 0) + 1
    stage_summary = [
        {
            "key": key,
            "label": ORDER_STAGE_LABELS[key],
            "group": "history" if key in ("completed", "cancelled") else (
                "executing" if key == "in_progress" else "pending"
            ),
            "count": stage_counts.get(key, 0),
        }
        for key in ORDER_STAGE_ORDER
    ]

    # ---- D 库存与采购影响：库存/可用/预留/冻结/待采购/预计缺料（真实库存口径） ----
    cycle = mrp_service.find_bom_cycle(db, bom.product_id, bom=bom)
    leaf_items: List[dict] = []
    explode_warnings: List[str] = []
    if not cycle:
        try:
            exploded = mrp_service.explode(
                db, bom.product_id, float(planned_qty), override_bom=bom
            )
            leaf_items = exploded.get("items", [])
            explode_warnings = exploded.get("warnings", [])
        except HTTPException as exc:
            explode_warnings.append(str(exc.detail))
    leaf_ids = [int(item["product_id"]) for item in leaf_items]
    all_ids = sorted(set(material_ids) | set(leaf_ids))
    snapshot = bom_stock_service.stock_snapshot(
        db,
        all_ids,
        warehouse_id,
        warehouse_ids=scoped_warehouse_ids,
    )
    open_purchase: Dict[int, int] = {}
    if all_ids:
        for product_id, qty in db.execute(
            select(PurchaseOrderItem.product_id, func.sum(PurchaseOrderItem.quantity))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
            .where(PurchaseOrder.status.in_(("draft", "pending", "ordered")))
            .where(PurchaseOrderItem.product_id.in_(set(all_ids)))
            .group_by(PurchaseOrderItem.product_id)
        ).all():
            open_purchase[int(product_id)] = int(qty or 0)

    base = float(bom.base_qty or 1) or 1.0
    product_cache: Dict[int, Optional[Product]] = {}

    def product_of(pid: int) -> Optional[Product]:
        if pid not in product_cache:
            product_cache[pid] = db.get(Product, pid)
        return product_cache[pid]

    def material_row(
        product_id: int,
        required: float,
        quantity: float,
        loss_rate: float,
        unit: str,
        level: int = 1,
    ) -> dict:
        stock = snapshot.get(product_id, bom_stock_service._empty_snapshot())
        product = product_of(product_id)
        available = int(stock.get("available_qty") or 0)
        estimated_shortage = round_qty(max(required - max(available, 0), 0))
        open_qty = open_purchase.get(product_id, 0)
        projected_gap = round_qty(
            max(
                estimated_shortage
                - open_qty
                - int(stock.get("pending_in_qty") or 0)
                - int(stock.get("in_transit_qty") or 0),
                0,
            )
        )
        return {
            "product_id": product_id,
            "product_sku": product.sku if product else "",
            "product_name": product.name if product else "",
            "product_spec": product.spec if product else "",
            "unit": unit or (product.unit if product else ""),
            "level": level,
            "quantity": quantity,
            "loss_rate": loss_rate,
            "required_qty": required,
            "stock_qty": int(stock.get("actual_qty") or 0),
            "actual_qty": int(stock.get("actual_qty") or 0),
            "available_qty": available,
            "reserved_qty": int(stock.get("reserved_qty") or 0),
            "frozen_qty": int(stock.get("frozen_qty") or 0),
            "pending_in_qty": int(stock.get("pending_in_qty") or 0),
            "in_transit_qty": int(stock.get("in_transit_qty") or 0),
            "open_purchase_qty": open_qty,
            "estimated_shortage_qty": estimated_shortage,
            "projected_gap_after_purchase_qty": projected_gap,
            "purchase_suggestion_qty": projected_gap,
            "warehouses": stock.get("warehouses") or [],
            "stock_status": "shortage" if estimated_shortage > 0 else (
                "ok" if int(stock.get("actual_qty") or 0) > 0 else "no_stock"
            ),
        }

    materials: List[dict] = []
    for item in bom.items:
        required = round_qty(
            float(planned_qty) * float(item.quantity or 0) / base * (1 + float(item.loss_rate or 0))
        )
        materials.append(
            material_row(
                item.product_id,
                required,
                float(item.quantity or 0),
                float(item.loss_rate or 0),
                item.unit or (item.product.unit if item.product else ""),
                1,
            )
        )

    leaf_materials: List[dict] = []
    for item in leaf_items:
        pid = int(item["product_id"])
        product = product_of(pid)
        leaf_materials.append(
            material_row(
                pid,
                round_qty(float(item.get("required_qty") or 0)),
                round_qty(float(item.get("required_qty") or 0)),
                0.0,
                item.get("unit") or (product.unit if product else ""),
                int(item.get("level") or 1),
            )
        )
    purchase_suggestions = [
        {
            "product_id": row["product_id"],
            "product_sku": row["product_sku"],
            "product_name": row["product_name"],
            "unit": row["unit"],
            "estimated_shortage_qty": row["estimated_shortage_qty"],
            "open_purchase_qty": row["open_purchase_qty"],
            "pending_in_qty": row["pending_in_qty"],
            "in_transit_qty": row["in_transit_qty"],
            "suggested_purchase_qty": row["projected_gap_after_purchase_qty"],
        }
        for row in leaf_materials
        if row["projected_gap_after_purchase_qty"] > 0
    ]
    summary_rows = leaf_materials if leaf_materials else materials
    stock_summary = {
        "planned_qty": round_qty(planned_qty),
        "base_qty": base,
        "material_count": len(summary_rows),
        "direct_material_count": len(materials),
        "shortage_count": sum(1 for row in summary_rows if row["estimated_shortage_qty"] > 0),
        "reserved_material_count": sum(1 for row in summary_rows if row["reserved_qty"] > 0),
        "frozen_material_count": sum(1 for row in summary_rows if row["frozen_qty"] > 0),
        "total_required_qty": round_qty(sum(row["required_qty"] for row in summary_rows)),
        "total_estimated_shortage_qty": round_qty(
            sum(row["estimated_shortage_qty"] for row in summary_rows)
        ),
        "total_open_purchase_qty": sum(row["open_purchase_qty"] for row in summary_rows),
        "total_projected_gap_qty": round_qty(
            sum(row["projected_gap_after_purchase_qty"] for row in summary_rows)
        ),
    }

    # ---- E 成本影响：仅在 BOM 已按真实价格完整计算并保存时返回金额 ----
    cost_source = bom.cost_source or "none"
    calculated_at = bom.cost_calculated_at
    missing_price_items: List[str] = []
    if cost_source in ("cost_price", "moving_average", "purchase"):
        # 多级 BOM 的缺价要按成本展开的叶级物料判断，与 /cost 的 cost_complete 同口径。
        cost_rows = _cost_rows(db, bom, cost_source)
        missing_price_items = sorted(
            {str(row["product_name"] or row["product_id"]) for row in cost_rows if row["cost_status"] == "missing"}
        )
    else:
        for item in bom.items:
            price = float(item.unit_price or 0)
            if price <= 0 and item.product:
                price = float(item.product.avg_cost or item.product.cost_price or 0)
            if price <= 0:
                missing_price_items.append(
                    item.product.name if item.product else f"物料#{item.product_id}"
                )
    cost_complete = not missing_price_items
    cost_available = bool(
        cost_source not in ("", "none") and calculated_at is not None and cost_complete
    )
    exposed_order_qty = sum(
        float(row["quantity"] or 0)
        for row in order_rows
        if row["exposure_key"] == "pending"
        and row["relation"] in ("this_bom", "same_product")
    )
    if cost_available:
        material_cost = round(float(bom.material_cost or 0), 2)
        unit_material_cost = round(material_cost / base, 4)
        cost_payload = {
            "available": True,
            "complete": True,
            "reason": "",
            "source": cost_source,
            "source_label": COST_SOURCE_LABELS.get(cost_source, cost_source),
            "calculated_at": calculated_at,
            "material_cost": material_cost,
            "unit_material_cost": unit_material_cost,
            "total_cost": round(float(bom.total_cost or 0), 2),
            "missing_price_items": [],
            "exposed_order_qty": round_qty(exposed_order_qty),
            "exposed_material_cost": round(unit_material_cost * exposed_order_qty, 2),
            "basis": "BOM 已保存的单位材料成本 × 未执行工单数量；仅材料成本口径",
        }
    else:
        if cost_source in ("", "none") or calculated_at is None:
            reason = "BOM 尚未按真实价格计算并保存成本，金额影响不可用"
        elif missing_price_items:
            reason = (
                f"存在 {len(missing_price_items)} 项缺价子件，成本未完整计算，金额影响不可用"
            )
        else:
            reason = "缺少真实成本数据，金额影响不可用"
        cost_payload = {
            "available": False,
            "complete": False,
            "reason": reason,
            "source": cost_source if cost_source not in ("", "none") else "none",
            "source_label": COST_SOURCE_LABELS.get(cost_source, cost_source),
            "calculated_at": calculated_at,
            "material_cost": None,
            "unit_material_cost": None,
            "total_cost": None,
            "missing_price_items": missing_price_items,
            "exposed_order_qty": round_qty(exposed_order_qty),
            "exposed_material_cost": None,
            "basis": "未完整计算/无真实价格时不给出金额",
        }

    active_bom = _active_bom(db, bom.product_id)
    warnings: List[str] = []
    if any(row["issued"] for row in order_rows):
        warnings.append("该 BOM 已被生产订单引用且已领料，修改需另起新版本，历史用料不会改变")
    if cycle:
        warnings.append(
            f"BOM 存在循环引用：{mrp_service.format_bom_cycle(db, cycle)}；"
            "已阻止参与生产计算，请在 BOM 管理中修复"
        )
    if not (bom.status == "active" and bom.audit_status == "approved"):
        warnings.append("该 BOM 当前不是启用版本，影响分析仅供未执行生产业务评估")
    if orders_truncated:
        warnings.append("关联生产工单超过 500 张，仅展示最近 500 张")

    if focus_is_material:
        focus = {
            "type": "material",
            "product_id": focus_pid,
            "product_sku": focus_product.sku if focus_product else "",
            "product_name": focus_product.name if focus_product else "",
            "product_spec": focus_product.spec if focus_product else "",
            "unit": (focus_item.unit if focus_item else "") or (focus_product.unit if focus_product else ""),
            "bom_id": bom.id,
            "bom_no": bom.bom_no,
            "bom_version": bom.version,
            "audit_status": bom.audit_status,
            "base_qty": base,
            "item_count": len(bom.items),
            "level_count": bom.level_count,
        }
    else:
        focus = {
            "type": "bom",
            "product_id": bom.product_id,
            "product_sku": bom.product.sku if bom.product else "",
            "product_name": bom.product.name if bom.product else "",
            "product_spec": bom.product.spec if bom.product else "",
            "unit": bom.product.unit if bom.product else "",
            "bom_id": bom.id,
            "bom_no": bom.bom_no,
            "bom_version": bom.version,
            "audit_status": bom.audit_status,
            "base_qty": base,
            "item_count": len(bom.items),
            "level_count": bom.level_count,
        }

    payload = {
        "bom": {
            "id": bom.id,
            "bom_no": bom.bom_no,
            "version": bom.version,
            "audit_status": bom.audit_status,
            "status": bom.status,
            "product_id": bom.product_id,
            "product_name": bom.product.name if bom.product else "",
            "product_sku": bom.product.sku if bom.product else "",
            "product_spec": bom.product.spec if bom.product else "",
            "unit": bom.product.unit if bom.product else "",
            "base_qty": base,
            "bom_type": bom.bom_type,
            "bom_type_label": BOM_TYPE_LABELS.get(bom.bom_type, bom.bom_type),
            "effective_date": bom.effective_date,
            "expiry_date": bom.expiry_date,
            "change_reason": bom.change_reason,
            "created_at": bom.created_at,
            "previous_bom_id": bom.previous_bom_id,
            "is_current_active": bool(active_bom and active_bom.id == bom.id),
            "cost_source": bom.cost_source,
            "cost_calculated_at": bom.cost_calculated_at,
        },
        "focus": focus,
        "planned_qty": round_qty(planned_qty),
        "base_qty": base,
        "warehouse_id": warehouse_id,
        "scope_limited": scoped_warehouse_ids is not None,
        "parents": parents,
        "parent_count": len(parents),
        "active_parent_count": sum(1 for row in parents if row["is_active"]),
        "upstream": upstream,
        "upstream_count": len(upstream),
        "production_orders": order_rows,
        "order_count": len(order_rows),
        "order_stage_summary": stage_summary,
        "orders_in_progress": sum(
            1 for row in order_rows if row["status"] in BLOCKING_ORDER_STATUS
        ),
        "orders_issued": sum(1 for row in order_rows if row["issued"]),
        "orders_not_issued": sum(1 for row in order_rows if not row["issued"]),
        "orders_truncated": orders_truncated,
        "materials": materials,
        "leaf_materials": leaf_materials,
        "explode_warnings": explode_warnings,
        "stock_summary": stock_summary,
        "purchase_suggestions": purchase_suggestions,
        "cost": cost_payload,
        "cycle": {
            "has_cycle": bool(cycle),
            "product_ids": cycle or [],
            "path_text": mrp_service.format_bom_cycle(db, cycle) if cycle else "",
        },
        "warnings": warnings,
        "generated_at": datetime.now(),
    }
    allowed = _bom_field_map(db, user)
    return _narrow_impact_payload(payload, allowed)


@router.get("/{bom_id}/stock", summary="BOM 成品与子件实时库存（可筛选仓库）")
def bom_stock_view(
    bom_id: int,
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    include_batches: bool = Query(True),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    """批量聚合库存，禁止逐子件查询；查看 BOM 不会修改任何库存。"""
    bom = _get(db, bom_id, user)
    warehouse_id = data_scope_service.ensure_warehouse_access(db, user, warehouse_id)
    payload = bom_stock_service.bom_stock_payload(
        db,
        bom,
        planned_qty=planned_qty,
        warehouse_id=warehouse_id,
        include_batches=include_batches,
    )
    allowed = _bom_field_map(db, user)
    return _narrow_stock_payload(payload, allowed)


@router.get("/{bom_id}/stock-tree", summary="多级 BOM 逐层库存展开")
def bom_stock_tree(
    bom_id: int,
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    """每一层单独计算需求、可用与缺料，禁止把不同层级的需求合并。"""
    bom = _get(db, bom_id, user)
    warehouse_id = data_scope_service.ensure_warehouse_access(db, user, warehouse_id)
    payload = bom_stock_service.bom_stock_tree_payload(
        db, bom, planned_qty=planned_qty, warehouse_id=warehouse_id
    )
    allowed = _bom_field_map(db, user)
    rows = [
        _filter_fields(row, allowed, _MATERIAL_FIELD_MAP, _MATERIAL_ALWAYS)
        for row in payload.get("rows", [])
    ]
    stock_ok = _field_view(allowed, "item.stock_qty")
    result = dict(payload)
    result["rows"] = rows
    if not stock_ok:
        result.pop("level_summary", None)
    return result


@router.get("/{bom_id}/requirements", summary="BOM 生产需求与缺料清单")
def bom_requirements(
    bom_id: int,
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    """复用 MRP 展开引擎计算叶级物料需求，不另写一套物料需求算法。"""
    bom = _get(db, bom_id, user)
    warehouse_id = data_scope_service.ensure_warehouse_access(db, user, warehouse_id)
    payload = bom_stock_service.bom_requirement_payload(
        db, bom, planned_qty=planned_qty, warehouse_id=warehouse_id
    )
    allowed = _bom_field_map(db, user)
    return _narrow_requirements_payload(payload, allowed)


# ---------------- 写操作 ----------------
@router.post("", summary="新建 BOM（草稿）", dependencies=[Depends(require_perm("bom:manage"))])
def create_bom(
    payload: BomIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = BillOfMaterials(
        bom_no=gen_order_no(db, BillOfMaterials, "BOM", field="bom_no"),
        product_id=payload.product_id,
        version=payload.version,
        base_qty=payload.base_qty,
        status="inactive",
        created_by=user.username,
        updated_by=user.username,
        audit_status="draft",
    )
    db.add(bom)
    db.flush()
    product = _apply_payload(db, bom, payload)
    # 新建单一律为草稿且不生效：必须走「提交审核 → 审核通过」才成为生产可用 BOM
    bom.audit_status = "draft"
    bom.status = "inactive"
    db.commit()
    db.refresh(bom)
    record(
        username=user.username,
        role=user.role,
        action="新建 BOM",
        resource=f"BOM {bom.bom_no}",
        detail=f"成品 {product.name}，用料 {len(bom.items)} 行，版本 {bom.version}（草稿待审核）",
        request=request,
    )
    return serialize_bom(_get(db, bom.id))


@router.put("/{bom_id}", summary="编辑 BOM（已审核自动生成新版本）", dependencies=[Depends(require_perm("bom:manage"))])
def update_bom(
    bom_id: int,
    payload: BomIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = _get(db, bom_id, user, "编辑")
    if bom.audit_status == "pending":
        raise HTTPException(status_code=400, detail="BOM 正在审核中，请先驳回或撤回后再修改")
    versioned = False
    order_refs = db.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.bom_id == bom.id)
    ) or 0
    history_refs = db.scalar(
        select(func.count()).select_from(BillOfMaterials).where(BillOfMaterials.previous_bom_id == bom.id)
    ) or 0
    if bom.audit_status in ("approved", "obsolete") or order_refs or history_refs:
        # 已审核/已停用/被生产工单或版本链引用的 BOM 不允许原地覆盖：
        # 追加新版本行，旧版本内容、版本链与生产快照保持不变。
        target = _new_bom_from(
            db,
            bom,
            user,
            version=payload.version if payload.version != bom.version else "",
            reason=payload.change_reason or "修改已审核 BOM 自动生成新版本",
        )
        versioned = True
        version_payload = payload.model_copy(update={"version": target.version})
        product = _apply_payload(db, target, version_payload)
        result_bom = target
    else:
        product = _apply_payload(db, bom, payload)
        result_bom = bom
    result_bom.updated_by = user.username
    db.commit()
    db.refresh(result_bom)
    record(
        username=user.username,
        role=user.role,
        action="编辑 BOM（新版本）" if versioned else "编辑 BOM",
        resource=f"BOM {result_bom.bom_no}",
        detail=(
            f"成品 {product.name}，版本 {result_bom.version}，用料 {len(result_bom.items)} 行"
            + (f"；原版本 {bom.bom_no} 保留" if versioned else "")
        ),
        request=request,
    )
    data = serialize_bom(_get(db, result_bom.id))
    data["versioned"] = versioned
    data["previous_bom_id"] = result_bom.previous_bom_id
    return data


@router.post("/{bom_id}/copy", summary="复制 BOM 为新草稿", dependencies=[Depends(require_perm("bom:manage"))])
def copy_bom(
    bom_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = _get(db, bom_id, user, "编辑")
    clone = _new_bom_from(db, bom, user, reason=f"复制自 {bom.bom_no}", link_previous=False)
    clone.name = f"{bom.name}（副本）"
    db.commit()
    db.refresh(clone)
    record(
        username=user.username,
        role=user.role,
        action="复制 BOM",
        resource=f"BOM {clone.bom_no}",
        detail=f"复制自 {bom.bom_no}，版本 {clone.version}",
        request=request,
    )
    return serialize_bom(_get(db, clone.id))


@router.post("/{bom_id}/new-version", summary="按当前内容生成新版本草稿", dependencies=[Depends(require_perm("bom:manage"))])
def new_version(
    bom_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = _get(db, bom_id, user, "编辑")
    clone = _new_bom_from(db, bom, user, reason=f"由 {bom.bom_no} 生成新版本")
    db.commit()
    db.refresh(clone)
    record(
        username=user.username,
        role=user.role,
        action="新建 BOM 版本",
        resource=f"BOM {clone.bom_no}",
        detail=f"来源 {bom.bom_no}，新版本 {clone.version}",
        request=request,
    )
    return serialize_bom(_get(db, clone.id))


@router.post("/{bom_id}/audit", summary="BOM 审核流转", dependencies=[Depends(require_perm("bom:manage"))])
def audit_bom(
    bom_id: int,
    payload: BomAuditIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = _get(db, bom_id, user, "审核")
    action = payload.action
    if action == "submit":
        if bom.audit_status != "draft":
            raise HTTPException(status_code=400, detail="只有草稿 BOM 可以提交审核")
        bom.audit_status = "pending"
    elif action == "approve":
        if bom.audit_status != "pending":
            raise HTTPException(status_code=400, detail="只有待审核 BOM 可以审核通过")
        warning = _cycle_warning(db, bom.product_id, [item.product_id for item in bom.items])
        if warning:
            raise HTTPException(status_code=400, detail=warning)
        for other in db.scalars(
            select(BillOfMaterials)
            .where(BillOfMaterials.product_id == bom.product_id)
            .where(BillOfMaterials.audit_status == "approved")
            .where(BillOfMaterials.id != bom.id)
        ).all():
            other.audit_status = "obsolete"
            other.status = "inactive"
        bom.audit_status = "approved"
        bom.status = "active"
        bom.auditor = user.username
        bom.audited_at = datetime.now()
        if not bom.effective_date:
            bom.effective_date = datetime.now()
        bom.level_count = _level_count(db, bom)
    elif action == "reject":
        if bom.audit_status != "pending":
            raise HTTPException(status_code=400, detail="只有待审核 BOM 可以驳回")
        bom.audit_status = "rejected"
        if payload.reason:
            bom.change_reason = payload.reason[:300]
    elif action == "obsolete":
        if bom.audit_status != "approved":
            raise HTTPException(status_code=400, detail="只有已审核 BOM 可以停用")
        blocking = db.scalar(
            select(func.count())
            .select_from(ProductionOrder)
            .where(ProductionOrder.bom_id == bom.id)
            .where(ProductionOrder.status.in_(BLOCKING_ORDER_STATUS))
        ) or 0
        if blocking:
            raise HTTPException(
                status_code=400,
                detail=f"该 BOM 仍有 {blocking} 张未完成生产订单在用，不能停用",
            )
        bom.audit_status = "obsolete"
        bom.status = "inactive"
    elif action == "reopen":
        if bom.audit_status not in ("approved", "obsolete"):
            raise HTTPException(status_code=400, detail="只有已审核/已停用 BOM 可以反审核")
        blocking = db.scalar(
            select(func.count())
            .select_from(ProductionOrder)
            .where(ProductionOrder.bom_id == bom.id)
            .where(ProductionOrder.status.in_(BLOCKING_ORDER_STATUS))
        ) or 0
        if blocking:
            raise HTTPException(
                status_code=400,
                detail=f"该 BOM 仍有 {blocking} 张未完成生产订单，反审核会影响生产，请先处理工单",
            )
        bom.audit_status = "draft"
        bom.status = "inactive"
        bom.auditor = ""
        bom.audited_at = None
    else:
        raise HTTPException(status_code=400, detail="不支持的审核操作")
    if payload.comment:
        bom.remark = (bom.remark + f"；审核意见：{payload.comment}")[:2000]
    bom.updated_by = user.username
    db.commit()
    db.refresh(bom)
    record(
        username=user.username,
        role=user.role,
        action=f"BOM {action}",
        resource=f"BOM {bom.bom_no}",
        detail=f"版本 {bom.version}，状态 {bom.audit_status}",
        request=request,
    )
    return serialize_bom(_get(db, bom.id))


@router.post("/{bom_id}/cost", summary="BOM 成本计算（按真实价格来源）", dependencies=[Depends(require_perm("bom:manage"))])
def calculate_cost(
    bom_id: int,
    payload: BomCostIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = _get(db, bom_id, user, "编辑")
    rows = _cost_rows(db, bom, payload.source)
    warnings = sorted({row["product_name"] for row in rows if row["cost_status"] == "missing"})
    material_cost = round(sum(float(row["amount"] or 0) for row in rows), 2)
    labor = bom.labor_cost if payload.labor_cost is None else float(payload.labor_cost)
    energy = bom.energy_cost if payload.energy_cost is None else float(payload.energy_cost)
    manufacturing = (
        bom.manufacturing_cost
        if payload.manufacturing_cost is None
        else float(payload.manufacturing_cost)
    )
    total = round(material_cost + labor + energy + manufacturing, 2)
    if payload.persist:
        _persist_cost(db, bom, payload, rows)
        db.commit()
        db.refresh(bom)
        record(
            username=user.username,
            role=user.role,
            action="BOM 成本计算",
            resource=f"BOM {bom.bom_no}",
            detail=f"来源 {payload.source}，材料 {material_cost}，合计 {total}",
            request=request,
        )
    return {
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
        "version": bom.version,
        "base_qty": bom.base_qty,
        "cost_source": payload.source,
        "cost_source_label": COST_SOURCE_LABELS.get(payload.source, payload.source),
        "cost_complete": not warnings,
        "material_cost": material_cost,
        "labor_cost": round(labor, 2),
        "energy_cost": round(energy, 2),
        "manufacturing_cost": round(manufacturing, 2),
        "total_cost": total,
        "unit_cost": round(total / float(bom.base_qty or 1), 4),
        "items": rows,
        "missing_price_items": warnings,
        "calculated_at": bom.cost_calculated_at,
    }


@router.delete("/{bom_id}", summary="删除 BOM（仅未被引用的草稿/已停用）", dependencies=[Depends(require_perm("bom:manage"))])
def delete_bom(
    bom_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    bom = _get(db, bom_id, user, "删除")
    if bom.audit_status == "approved":
        raise HTTPException(status_code=400, detail="已审核 BOM 不能删除，请先停用或另起新版本")
    used = db.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.bom_id == bom_id)
    )
    if used:
        raise HTTPException(status_code=400, detail="该 BOM 已被生产订单引用，不能删除，可改为停用")
    linked_versions = db.scalar(
        select(func.count()).select_from(BillOfMaterials).where(BillOfMaterials.previous_bom_id == bom_id)
    )
    if linked_versions:
        raise HTTPException(
            status_code=400,
            detail="该 BOM 是其他版本的历史前序版本，删除会破坏版本链，不能删除",
        )
    bom_no = bom.bom_no
    db.delete(bom)
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="删除 BOM",
        resource=f"BOM {bom_no}",
        request=request,
    )
    return {"ok": True}
