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
from ..services.field_registry import service as field_service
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


def _get(db: Session, bom_id: int) -> BillOfMaterials:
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
    """保存/审核前检查循环引用：沿子件继续向下找，回到成品本身即为环。"""
    stack = [(child_id, [product_id, child_id]) for child_id in child_ids]
    seen: Set[int] = set()
    while stack:
        current, path = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        if len(path) > MAX_TREE_DEPTH + 1:
            return "BOM 层级超过 {} 层：{}".format(MAX_TREE_DEPTH, " → ".join(map(str, path)))
        bom = _active_bom(db, current)
        if not bom:
            continue
        for item in bom.items:
            if item.product_id == product_id:
                return "BOM 存在循环引用：{}".format(" → ".join(map(str, path + [item.product_id])))
            stack.append((item.product_id, path + [item.product_id]))
    return None


def _level_count(db: Session, bom: BillOfMaterials) -> int:
    """按启用 BOM 计算多级层数；子件没有再下一级时记为 1 层。"""

    def depth(product_id: int, path: List[int]) -> int:
        if len(path) > MAX_TREE_DEPTH:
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
    bom = _get(db, bom.id)
    stock_map = _item_stock_map(db, [item.product_id for item in bom.items])
    return field_service.narrow_record(db, user, "bom", serialize_bom(bom, stock_map))


@router.get("/{bom_id}", summary="BOM 详情")
def get_bom(
    bom_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    bom = _get(db, bom_id)
    stock_map = _item_stock_map(db, [item.product_id for item in bom.items])
    return field_service.narrow_record(db, user, "bom", serialize_bom(bom, stock_map))


@router.get("/{bom_id}/tree", summary="多级 BOM 树形展开")
def bom_tree(
    bom_id: int,
    quantity: float = Query(1.0, gt=0),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("bom:view")),
):
    root = _get(db, bom_id)
    warnings: List[str] = []

    def node(product_id: int, need: float, level: int, path: List[int]) -> dict:
        product = db.get(Product, product_id)
        row = {
            "product_id": product_id,
            "product_name": product.name if product else "",
            "product_sku": product.sku if product else "",
            "unit": product.unit if product else "",
            "level": level,
            "quantity": round(need, 4),
            "bom_no": "",
            "bom_version": "",
            "children": [],
        }
        if product_id in path:
            warnings.append(f"BOM 存在循环引用（商品 {product_id}），已停止展开")
            return row
        if level > MAX_TREE_DEPTH:
            warnings.append(f"BOM 层级超过 {MAX_TREE_DEPTH} 层，已停止展开")
            return row
        current = _active_bom(db, product_id)
        if not current or not current.items:
            return row
        row["bom_no"] = current.bom_no
        row["bom_version"] = current.version
        base = float(current.base_qty or 1) or 1.0
        for item in current.items:
            child_need = need * float(item.quantity or 0) / base
            row["children"].append(
                node(item.product_id, child_need, level + 1, path + [product_id])
            )
        return row

    return {
        "bom_no": root.bom_no,
        "version": root.version,
        "yield_rate": root.yield_rate,
        "tree": node(root.product_id, quantity, 1, []),
        "warnings": warnings,
    }


@router.get("/{bom_id}/versions", summary="BOM 版本链与同产品历史版本")
def bom_versions(
    bom_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("bom:view")),
):
    bom = _get(db, bom_id)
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
                "created_at": cursor.created_at,
                "change_reason": cursor.change_reason,
            }
        )
        cursor = db.get(BillOfMaterials, cursor.previous_bom_id) if cursor.previous_bom_id else None
    return {
        "product_id": bom.product_id,
        "chain": chain,
        "history": [serialize_bom(row) for row in rows],
    }


@router.get("/{bom_id}/impact", summary="BOM 变更影响分析")
def bom_impact(
    bom_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("bom:view")),
):
    bom = _get(db, bom_id)
    material_ids = [item.product_id for item in bom.items]

    # 1) 哪些 BOM 把这个成品当作子件（上层结构）
    parent_rows = db.execute(
        select(BomItem, BillOfMaterials)
        .join(BillOfMaterials, BillOfMaterials.id == BomItem.bom_id)
        .where(BomItem.product_id == bom.product_id)
        .order_by(BillOfMaterials.id.desc())
    ).all()
    parents = [
        {
            "bom_id": parent.id,
            "bom_no": parent.bom_no,
            "version": parent.version,
            "product_id": parent.product_id,
            "product_name": parent.product.name if parent.product else "",
            "quantity": item.quantity,
            "audit_status": parent.audit_status,
        }
        for item, parent in parent_rows
    ]

    # 2) 使用本 BOM 的生产订单：区分已领料 / 未领料
    orders = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.materials))
        .where(ProductionOrder.bom_id == bom.id)
        .order_by(ProductionOrder.id.desc())
    ).all()
    order_rows = []
    for order in orders:
        issued = sum(float(row.issued_qty or 0) for row in order.materials)
        order_rows.append(
            {
                "id": order.id,
                "order_no": order.order_no,
                "status": order.status,
                "quantity": order.quantity,
                "bom_version": order.bom_version,
                "issued_qty": issued,
                "issued": issued > 0,
                "plan_start": order.plan_start,
                "created_at": order.created_at,
            }
        )

    # 3) 子件库存与未完成采购量：评估改 BOM 对备料/采购的影响
    stock_map = _item_stock_map(db, material_ids)
    open_purchase: Dict[int, int] = {}
    if material_ids:
        for product_id, qty in db.execute(
            select(PurchaseOrderItem.product_id, func.sum(PurchaseOrderItem.quantity))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
            .where(PurchaseOrder.status.in_(("draft", "pending", "ordered")))
            .where(PurchaseOrderItem.product_id.in_(set(material_ids)))
            .group_by(PurchaseOrderItem.product_id)
        ).all():
            open_purchase[int(product_id)] = int(qty or 0)

    materials = [
        {
            "product_id": item.product_id,
            "product_name": item.product.name if item.product else "",
            "quantity": item.quantity,
            "stock_qty": stock_map.get(item.product_id, 0),
            "open_purchase_qty": open_purchase.get(item.product_id, 0),
        }
        for item in bom.items
    ]

    return {
        "bom": {
            "id": bom.id,
            "bom_no": bom.bom_no,
            "version": bom.version,
            "audit_status": bom.audit_status,
            "product_name": bom.product.name if bom.product else "",
        },
        "parents": parents,
        "parent_count": len(parents),
        "production_orders": order_rows,
        "order_count": len(order_rows),
        "orders_in_progress": sum(
            1 for row in order_rows if row["status"] in BLOCKING_ORDER_STATUS
        ),
        "orders_issued": sum(1 for row in order_rows if row["issued"]),
        "orders_not_issued": sum(1 for row in order_rows if not row["issued"]),
        "materials": materials,
        "warnings": (
            ["该 BOM 已被生产订单引用且已领料，修改需另起新版本，历史用料不会改变"]
            if any(row["issued"] for row in order_rows)
            else []
        ),
    }


@router.get("/{bom_id}/stock", summary="BOM 成品与子件实时库存（可筛选仓库）")
def bom_stock_view(
    bom_id: int,
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    include_batches: bool = Query(True),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("bom:view")),
):
    """批量聚合库存，禁止逐子件查询；查看 BOM 不会修改任何库存。"""
    bom = _get(db, bom_id)
    return bom_stock_service.bom_stock_payload(
        db,
        bom,
        planned_qty=planned_qty,
        warehouse_id=warehouse_id,
        include_batches=include_batches,
    )


@router.get("/{bom_id}/stock-tree", summary="多级 BOM 逐层库存展开")
def bom_stock_tree(
    bom_id: int,
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("bom:view")),
):
    """每一层单独计算需求、可用与缺料，禁止把不同层级的需求合并。"""
    bom = _get(db, bom_id)
    return bom_stock_service.bom_stock_tree_payload(
        db, bom, planned_qty=planned_qty, warehouse_id=warehouse_id
    )


@router.get("/{bom_id}/requirements", summary="BOM 生产需求与缺料清单")
def bom_requirements(
    bom_id: int,
    planned_qty: float = Query(1.0, gt=0),
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("bom:view")),
):
    """复用 MRP 展开引擎计算叶级物料需求，不另写一套物料需求算法。"""
    bom = _get(db, bom_id)
    return bom_stock_service.bom_requirement_payload(
        db, bom, planned_qty=planned_qty, warehouse_id=warehouse_id
    )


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
    bom = _get(db, bom_id)
    if bom.audit_status == "pending":
        raise HTTPException(status_code=400, detail="BOM 正在审核中，请先驳回或撤回后再修改")
    versioned = False
    if bom.audit_status == "approved":
        # 已审核 BOM 不允许原地覆盖：追加新版本行，旧版本与生产快照保持不变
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
    bom = _get(db, bom_id)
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
    bom = _get(db, bom_id)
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
    bom = _get(db, bom_id)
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
    bom = _get(db, bom_id)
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
    bom = _get(db, bom_id)
    if bom.audit_status == "approved":
        raise HTTPException(status_code=400, detail="已审核 BOM 不能删除，请先停用或另起新版本")
    used = db.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.bom_id == bom_id)
    )
    if used:
        raise HTTPException(status_code=400, detail="该 BOM 已被生产订单引用，不能删除，可改为停用")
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
