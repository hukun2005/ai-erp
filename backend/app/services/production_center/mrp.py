"""BOM 展开与动态 MRP：多级展开、净需求、缺料与采购建议。

库存口径统一来自 `services/inventory_center.py`（实际/预留/冻结/可用/待入/在途），
本模块不再自行汇总 StockBalance 或采购在途，避免两套口径互相矛盾。

原则：可用库存 = 实际 − 销售预留 − 冻结；待入库与调拨在途只作为未来供应参考，
不直接当作当前可用库存；每条建议都带完整数据来源，禁止只给一个无法解释的数量。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    BillOfMaterials,
    BomItem,
    BomItemSubstitute,
    InboundOrder,
    OutboundItem,
    OutboundOrder,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
    Supplier,
)
from ..inventory_center import actual_map, frozen_map, pending_in_map
from .common import money, round_qty

MAX_BOM_DEPTH = 6


def active_bom(db: Session, product_id: int) -> Optional[BillOfMaterials]:
    return db.scalar(
        select(BillOfMaterials)
        .options(
            selectinload(BillOfMaterials.items).selectinload(BomItem.product),
            selectinload(BillOfMaterials.items)
            .selectinload(BomItem.substitutes)
            .selectinload(BomItemSubstitute.product),
        )
        .where(BillOfMaterials.product_id == product_id)
        .where(BillOfMaterials.status == "active")
        .order_by(BillOfMaterials.id.desc())
    )


def find_bom_cycle(
    db: Session,
    product_id: int,
    *,
    bom: Optional[BillOfMaterials] = None,
    bom_cache: Optional[Dict[int, Optional[BillOfMaterials]]] = None,
) -> Optional[List[int]]:
    """沿启用 BOM 做迭代 DFS，返回第一条环路的成品 ID 序列（首尾重复）。

    使用显式栈而不是递归，环路或深层结构不会触发 RecursionError；不修改任何数据。
    `bom` 可为根成品显式指定版本（例如尚未生效的草稿或工单固化的旧版本）。
    """
    cache = bom_cache if bom_cache is not None else {}
    if bom is not None:
        cache[product_id] = bom

    def get_bom(pid: int) -> Optional[BillOfMaterials]:
        if pid not in cache:
            cache[pid] = active_bom(db, pid)
        return cache[pid]

    def children(pid: int) -> List[int]:
        row = get_bom(pid)
        if not row or not row.items:
            return []
        return [int(item.product_id) for item in row.items]

    frames: List[tuple] = [(product_id, children(product_id), 0)]
    on_path = {product_id}
    visiting: List[int] = [product_id]
    finished: set = set()
    while frames:
        pid, kids, index = frames[-1]
        if index >= len(kids):
            frames.pop()
            on_path.discard(pid)
            finished.add(pid)
            visiting.pop()
            continue
        child = kids[index]
        frames[-1] = (pid, kids, index + 1)
        if child in on_path:
            start = visiting.index(child)
            return visiting[start:] + [child]
        if child in finished:
            continue
        on_path.add(child)
        visiting.append(child)
        frames.append((child, children(child), 0))
    return None


def format_bom_cycle(db: Session, path: List[int]) -> str:
    """把产品 ID 环路格式化为「SKU 名称 → SKU 名称」提示文本。"""
    labels: List[str] = []
    for pid in path:
        product = db.get(Product, pid)
        if product:
            labels.append(f"{product.sku} {product.name}".strip())
        else:
            labels.append(f"商品#{pid}")
    return " → ".join(labels)


def assert_bom_acyclic(
    db: Session,
    product_id: int,
    *,
    bom: Optional[BillOfMaterials] = None,
    context: str = "生产计算",
) -> None:
    """环路存在时以 400 拒绝业务计算，错误消息带完整环路，管理员仍可查看/修复 BOM。"""
    cycle = find_bom_cycle(db, product_id, bom=bom)
    if cycle:
        raise HTTPException(
            status_code=400,
            detail=(
                f"BOM 存在循环引用：{format_bom_cycle(db, cycle)}；已阻止{context}。"
                "请在 BOM 管理中修复引用关系后重试"
            ),
        )


def stock_on_hand(db: Session, product_id: int, warehouse_id: Optional[int] = None) -> float:
    """实际库存（已完成正式入库、尚未出库），仅作展示口径。"""
    stmt = select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
        StockBalance.product_id == product_id
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    return round_qty(db.scalar(stmt) or 0)


def stock_context(db: Session, product_ids: List[int]) -> Dict[int, dict]:
    """批量取统一库存口径：实际/预留/冻结/可用/待入/在途。

    唯一来源是 `inventory_center`（实际、冻结、待入）与预留、调拨服务，
    MRP、齐套、采购建议都必须走这里，禁止各自再写一套。
    """
    from .. import reservation, transfer

    ids = sorted({int(pid) for pid in product_ids if pid})
    if not ids:
        return {}
    actual = actual_map(db, ids)
    frozen = frozen_map(db, ids)
    reserved = reservation.reserved_map(db, ids)
    pending_in = pending_in_map(db, ids)
    transit = transfer.in_transit_map(db)
    context: Dict[int, dict] = {}
    for pid in ids:
        real = int(actual.get(pid, 0))
        hold = int(reserved.get(pid, 0))
        freeze = int(frozen.get(pid, 0))
        context[pid] = {
            "actual_qty": real,
            "reserved_qty": hold,
            "frozen_qty": freeze,
            "available_qty": real - hold - freeze,
            "pending_in_qty": int(pending_in.get(pid, 0)),
            "in_transit_qty": int(transit.get(pid, 0)),
        }
    return context


def available_stock(db: Session, product_id: int, warehouse_id: Optional[int] = None) -> float:
    """可用库存：实际 − 预留 − 冻结；指定仓库时按仓库扣实际与冻结。"""
    if not warehouse_id:
        row = stock_context(db, [product_id]).get(product_id, {})
        return round_qty(row.get("available_qty", 0))
    actual = db.scalar(
        select(func.coalesce(func.sum(StockBalance.quantity), 0))
        .where(StockBalance.product_id == product_id)
        .where(StockBalance.warehouse_id == warehouse_id)
    )
    frozen = db.scalar(
        select(func.coalesce(func.sum(StockBalance.frozen_qty), 0))
        .where(StockBalance.product_id == product_id)
        .where(StockBalance.warehouse_id == warehouse_id)
    )
    # 预留不区分仓库，按商品整体保守扣减，避免跨仓重复占用
    reserved = stock_context(db, [product_id]).get(product_id, {}).get("reserved_qty", 0)
    return round_qty(float(actual or 0) - float(frozen or 0) - float(reserved or 0))


def in_transit(db: Session, product_id: int) -> float:
    """已下单未入库数量（待入库），已扣除与这些订单关联的确认入库。"""
    return round_qty(pending_in_map(db, [product_id]).get(product_id, 0))


def explode(
    db: Session,
    product_id: int,
    quantity: float,
    *,
    level: int = 1,
    path: Optional[List[int]] = None,
    result: Optional[Dict[int, dict]] = None,
    warnings: Optional[List[str]] = None,
    override_bom: Optional[BillOfMaterials] = None,
) -> dict:
    """按有效 BOM 递归展开，返回叶级原料需求与缺 BOM 提示。

    半成品（本身有启用 BOM 的成品）继续向下展开，原材料作为叶节点汇总。
    成环时直接以 400 拒绝本次计算并给出完整环路，绝不返回部分结果参与生产；
    超过层级上限时停止并给出警告。`override_bom` 用于工单固化的 BOM 版本，
    保证下达/展开使用工单自己的 BOM 行而不是当前最新启用版本。
    """
    path = path or []
    result = result if result is not None else {}
    warnings = warnings if warnings is not None else []
    if product_id in path:
        start = path.index(product_id)
        cycle = path[start:] + [product_id]
        raise HTTPException(
            status_code=400,
            detail=(
                f"BOM 存在循环引用：{format_bom_cycle(db, cycle)}；已阻止生产用料计算。"
                "请在 BOM 管理中修复引用关系后重试"
            ),
        )
    if level > MAX_BOM_DEPTH:
        warnings.append(f"BOM 层级超过 {MAX_BOM_DEPTH} 层，已停止继续展开")
        return {"items": list(result.values()), "warnings": warnings}

    bom = override_bom if (level == 1 and override_bom is not None) else active_bom(db, product_id)
    product = db.get(Product, product_id)
    if not bom or not bom.items:
        warnings.append(
            f"{product.name if product else product_id} 没有启用的 BOM，无法计算其下属用料"
        )
        return {"items": list(result.values()), "warnings": warnings}

    base = float(bom.base_qty or 1) or 1.0
    for item in bom.items:
        child = db.get(Product, item.product_id)
        # BOM 用量按其行单位录入，统一换算成子件基本单位后再累计
        unit_factor = 1.0
        if child is not None and (item.unit or "").strip():
            from .. import units as unit_service

            unit_factor, _ = unit_service.factor_to_base(db, child, item.unit)
        # 理论需求 = 计划数量 × 单位用量 ÷ 标准产出 × 单位换算 × (1 + 损耗率)
        need = round_qty(
            quantity
            * float(item.quantity or 0)
            * unit_factor
            / base
            * (1 + float(item.loss_rate or 0))
        )
        if need <= 0:
            continue
        child_bom = active_bom(db, item.product_id)
        if child_bom and child_bom.items and level < MAX_BOM_DEPTH:
            explode(
                db,
                item.product_id,
                need,
                level=level + 1,
                path=path + [product_id],
                result=result,
                warnings=warnings,
            )
            continue
        row = result.setdefault(
            item.product_id,
            {
                "product_id": item.product_id,
                "product_name": child.name if child else "",
                "product_sku": child.sku if child else "",
                "unit": child.unit if child else "",
                "required_qty": 0.0,
                "level": level,
                "bom_no": bom.bom_no,
                "bom_version": bom.version,
                "substitutes": [],
            },
        )
        row["required_qty"] = round_qty(row["required_qty"] + need)
        row["level"] = min(row["level"], level)
        for substitute in _item_substitutes(item):
            if substitute["product_id"] not in {s["product_id"] for s in row["substitutes"]}:
                row["substitutes"].append(substitute)
    return {"items": list(result.values()), "warnings": warnings}


def _item_substitutes(item: BomItem) -> List[dict]:
    """取子件启用的替代料行，按优先级排序；只为测算提供口径，不改主料用量。"""
    rows = []
    for substitute in item.substitutes or []:
        if not substitute.is_active:
            continue
        product = substitute.product
        if product is not None and not product.is_active:
            continue
        rows.append(
            {
                "product_id": substitute.product_id,
                "product_sku": product.sku if product else "",
                "product_name": product.name if product else "",
                "unit": product.unit if product else "",
                "usage_ratio": float(substitute.usage_ratio or 1.0) or 1.0,
                "priority": int(substitute.priority or 100),
                "is_active": True,
            }
        )
    rows.sort(key=lambda row: (row["priority"], row["product_id"]))
    return rows


def substitute_coverage(
    db: Session,
    rows: List[dict],
    *,
    shortage_key: str = "shortage_qty",
    context: Optional[Dict[int, dict]] = None,
) -> List[dict]:
    """用替代料可用库存覆盖缺口：只做测算，不写库存、不改主料需求。

    按 priority 依次占用替代料可用量，同一替代料在本次测算内不重复占用；
    每条明细返回覆盖量、覆盖明细与剩余缺口，供页面展示「缺口由谁顶替」。
    """
    substitute_ids: List[int] = []
    for row in rows:
        for substitute in row.get("substitutes") or []:
            substitute_ids.append(int(substitute["product_id"]))
    if not substitute_ids:
        for row in rows:
            row.setdefault("substitute_covered_qty", 0.0)
            row.setdefault("substitute_coverage", [])
            row.setdefault("substitute_remaining_shortage_qty", round_qty(row.get(shortage_key, 0)))
        return rows

    ctx = context or stock_context(db, substitute_ids)
    claimed: Dict[int, float] = {}
    for row in rows:
        shortage = round_qty(row.get(shortage_key, 0))
        covered = 0.0
        details: List[dict] = []
        substitutes = sorted(
            row.get("substitutes") or [],
            key=lambda s: (int(s.get("priority") or 100), int(s["product_id"])),
        )
        for substitute in substitutes:
            remaining_need = round_qty(shortage - covered)
            if remaining_need <= 0:
                break
            pid = int(substitute["product_id"])
            ratio = float(substitute.get("usage_ratio") or 1.0) or 1.0
            available = round_qty(ctx.get(pid, {}).get("available_qty", 0) - claimed.get(pid, 0.0))
            if available <= 0:
                continue
            used = round_qty(min(available, remaining_need * ratio))
            if used <= 0:
                continue
            claimed[pid] = claimed.get(pid, 0.0) + used
            covered = round_qty(covered + used / ratio)
            details.append(
                {
                    "product_id": pid,
                    "product_sku": substitute.get("product_sku", ""),
                    "product_name": substitute.get("product_name", ""),
                    "usage_ratio": ratio,
                    "priority": int(substitute.get("priority") or 100),
                    "available_qty": round_qty(ctx.get(pid, {}).get("available_qty", 0)),
                    "used_qty": used,
                    "covered_qty": round_qty(used / ratio),
                }
            )
        row["substitute_covered_qty"] = covered
        row["substitute_coverage"] = details
        row["substitute_remaining_shortage_qty"] = round_qty(max(shortage - covered, 0))
    return rows


def _allocated_for_others(db: Session, product_id: int, production_id: int) -> float:
    from ...models import ProductionMaterialAllocation

    total = db.scalar(
        select(func.coalesce(func.sum(ProductionMaterialAllocation.quantity), 0))
        .where(ProductionMaterialAllocation.product_id == product_id)
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
        .where(ProductionMaterialAllocation.production_id != production_id)
    )
    return round_qty(total or 0)


def requirements(db: Session, order: ProductionOrder) -> List[dict]:
    """某工单的物料需求与缺料：库存口径统一走 inventory_center，并给出完整来源。"""
    rows: List[dict] = []
    context = stock_context(db, [material.product_id for material in order.materials])
    for material in order.materials:
        product = material.product
        required = round_qty(material.required_qty)
        issued = round_qty(material.issued_qty)
        overissued = round_qty(material.overissue_issued_qty)
        allocated = round_qty(material.allocated_qty)
        ctx = context.get(product.id, {})
        on_hand = round_qty(ctx.get("actual_qty", 0))
        reserved = round_qty(ctx.get("reserved_qty", 0))
        frozen = round_qty(ctx.get("frozen_qty", 0))
        available = round_qty(ctx.get("available_qty", 0))
        pending_in = round_qty(ctx.get("pending_in_qty", 0))
        transit = round_qty(ctx.get("in_transit_qty", 0))
        others = _allocated_for_others(db, product.id, order.id)
        safety = round_qty(product.safety_stock if product else 0)
        free = max(round_qty(available - others - safety), 0.0)
        remaining = round_qty(required - issued - overissued)
        net = max(round_qty(remaining + safety - free), 0.0)
        shortage = max(round_qty(remaining - free - allocated), 0.0)
        rows.append(
            {
                "material_id": material.id,
                "product_id": product.id,
                "product_name": product.name,
                "product_sku": product.sku,
                "unit": product.unit,
                "required_qty": required,
                "issued_qty": issued,
                "overissue_issued_qty": overissued,
                "allocated_qty": allocated,
                "remaining_qty": remaining,
                "stock_on_hand": on_hand,
                "actual_qty": on_hand,
                "reserved_qty": reserved,
                "frozen_qty": frozen,
                "available_qty": available,
                "other_allocated": others,
                "safety_stock": safety,
                "free_stock": free,
                "pending_in_qty": pending_in,
                "in_transit": transit,
                "in_transit_qty": transit,
                "net_required": net,
                "shortage": shortage,
                "demand_source": f"生产工单 {order.order_no}",
                "explain": (
                    f"需求 {required} − 已领 {issued} − 超领 {overissued} = {remaining}；"
                    f"实际库存 {on_hand} − 销售预留 {reserved} − 冻结 {frozen} = 可用 {available}；"
                    f"再扣他单物料占用 {others} 与安全库存 {safety}，净需求 {net}，缺口 {shortage}"
                ),
                "status": "shortage" if shortage > 0 else ("allocated" if allocated > 0 else "ok"),
            }
        )
    return rows


def order_readiness(db: Session, order: ProductionOrder) -> dict:
    rows = requirements(db, order)
    shortages = [row for row in rows if row["shortage"] > 0]
    total_required = sum(row["required_qty"] for row in rows)
    total_ready = sum(min(row["required_qty"], row["issued_qty"] + row["overissue_issued_qty"] + row["free_stock"]) for row in rows)
    return {
        "production_id": order.id,
        "order_no": order.order_no,
        "ready": not shortages,
        "readiness_rate": round(total_ready / total_required * 100, 1) if total_required else 100.0,
        "items": rows,
        "shortages": [
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "shortage": row["shortage"],
                "required_qty": row["required_qty"],
                "stock_on_hand": row["stock_on_hand"],
                "available_qty": row["available_qty"],
                "reserved_qty": row["reserved_qty"],
                "frozen_qty": row["frozen_qty"],
                "pending_in_qty": row["pending_in_qty"],
            }
            for row in shortages
        ],
    }


def active_orders(db: Session) -> List[ProductionOrder]:
    return list(
        db.scalars(
            select(ProductionOrder)
            .options(
                selectinload(ProductionOrder.materials).selectinload(ProductionMaterial.product),
                selectinload(ProductionOrder.product),
            )
            .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
            .order_by(ProductionOrder.priority.desc(), ProductionOrder.id)
        ).all()
    )


def shortages(db: Session) -> List[dict]:
    """全局缺料分析：按工单优先级汇总，影响面包含客户订单号。"""
    result: List[dict] = []
    for order in active_orders(db):
        ready = order_readiness(db, order)
        if ready["ready"]:
            continue
        result.append(
            {
                "production_id": order.id,
                "order_no": order.order_no,
                "product_id": order.product_id,
                "product_name": order.product.name if order.product else "",
                "quantity": order.quantity,
                "priority": int(order.priority or 5),
                "plan_start": order.plan_start,
                "plan_end": order.plan_end,
                "source_type": order.source_type,
                "source_no": order.source_no,
                "line_name": order.line.name if order.line else "",
                "shortages": ready["shortages"],
                "readiness_rate": ready["readiness_rate"],
            }
        )
    return result


def _last_purchase(db: Session, product_id: int) -> Optional[PurchaseOrderItem]:
    return db.scalar(
        select(PurchaseOrderItem)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrderItem.product_id == product_id)
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrderItem.id.desc())
        .limit(1)
    )


def _historical_lead_days(db: Session, product_id: int, limit: int = 10) -> Optional[float]:
    """历史实际采购提前期：下单日 → 首次确认入库日，只统计真实已到货记录。"""
    rows = db.execute(
        select(PurchaseOrder.order_date, func.min(InboundOrder.confirmed_at))
        .join(PurchaseOrderItem, PurchaseOrderItem.order_id == PurchaseOrder.id)
        .join(InboundOrder, InboundOrder.purchase_order_id == PurchaseOrder.id)
        .where(PurchaseOrderItem.product_id == product_id)
        .where(InboundOrder.status == "confirmed")
        .where(InboundOrder.confirmed_at.is_not(None))
        .group_by(PurchaseOrder.id, PurchaseOrder.order_date)
        .order_by(PurchaseOrder.order_date.desc())
        .limit(limit)
    ).all()
    spans = [
        (confirmed - ordered).total_seconds() / 86400
        for ordered, confirmed in rows
        if ordered and confirmed and confirmed >= ordered
    ]
    if not spans:
        return None
    return round(sum(spans) / len(spans), 1)


def _suggest_order_date(needed_by: Optional[datetime], lead_days: Optional[float]) -> Optional[datetime]:
    """建议下单日 = 需求日 − 实际提前期；天数向上取整，避免晚下单。"""
    if not needed_by:
        return None
    days = 0 if lead_days is None else int(lead_days) + (1 if float(lead_days) % 1 else 0)
    return needed_by - timedelta(days=days)


def purchase_suggestions(db: Session) -> List[dict]:
    """缺料 → 采购建议：数量、来源、建议到货与下单日期全部可解释。"""
    raw = shortages(db)
    aggregated: Dict[int, dict] = {}
    for row in raw:
        for item in row["shortages"]:
            entry = aggregated.setdefault(
                item["product_id"],
                {
                    "product_id": item["product_id"],
                    "product_name": item["product_name"],
                    "shortage": 0.0,
                    "affect_orders": [],
                    "needed_by": None,
                    "reserved_qty": item.get("reserved_qty", 0),
                    "frozen_qty": item.get("frozen_qty", 0),
                    "available_qty": item.get("available_qty", 0),
                    "pending_in_qty": item.get("pending_in_qty", 0),
                },
            )
            entry["shortage"] = round_qty(entry["shortage"] + item["shortage"])
            entry["affect_orders"].append(row["order_no"])
            if row["plan_start"] and (
                entry["needed_by"] is None or row["plan_start"] < entry["needed_by"]
            ):
                entry["needed_by"] = row["plan_start"]

    context = stock_context(db, list(aggregated))
    suggestions: List[dict] = []
    for entry in aggregated.values():
        product = db.get(Product, entry["product_id"])
        last = _last_purchase(db, entry["product_id"])
        supplier = db.get(Supplier, last.order.supplier_id) if last and last.order else None
        unit_price = float(last.unit_price or 0) if last else float(
            product.cost_price if product else 0
        )
        ctx = context.get(entry["product_id"], {})
        lead_days = _historical_lead_days(db, entry["product_id"])
        suggest_date = _suggest_order_date(entry["needed_by"], lead_days)
        suggestions.append(
            {
                **entry,
                "unit": product.unit if product else "",
                "actual_qty": ctx.get("actual_qty", 0),
                "reserved_qty": ctx.get("reserved_qty", 0),
                "frozen_qty": ctx.get("frozen_qty", 0),
                "available_qty": ctx.get("available_qty", 0),
                "pending_in_qty": ctx.get("pending_in_qty", 0),
                "in_transit_qty": ctx.get("in_transit_qty", 0),
                "supplier_id": supplier.id if supplier else None,
                "supplier_name": supplier.name if supplier else "",
                "last_price": money(unit_price),
                "estimated_cost": money(unit_price * entry["shortage"]),
                "lead_days": lead_days,
                "lead_time": (
                    f"历史实际平均 {lead_days} 天"
                    if lead_days is not None
                    else "数据不足（无已确认到货记录，未虚构提前期）"
                ),
                "suggested_order_date": suggest_date,
                "on_time_rate": None,
                "quality_rate": None,
                "basis": (
                    "历史最近一次采购价与供应商；提前期取自真实下单到入库记录"
                    if last
                    else "无采购历史，采用商品参考成本，提前期为空"
                ),
                "explain": (
                    f"缺料 {entry['shortage']}（{', '.join(entry['affect_orders'])}）；"
                    f"可用 {ctx.get('available_qty', 0)} = 实际 {ctx.get('actual_qty', 0)}"
                    f" − 预留 {ctx.get('reserved_qty', 0)} − 冻结 {ctx.get('frozen_qty', 0)}；"
                    f"待入库 {ctx.get('pending_in_qty', 0)} 仅作未来供应参考，未抵扣净需求"
                ),
                "note": "采购建议仅为需求计算，正式采购订单需人工确认并走审批",
            }
        )
    suggestions.sort(key=lambda row: (-row["shortage"], row["product_name"]))
    return suggestions


def supplier_performance(db: Session) -> List[dict]:
    """供应商表现：只统计系统真实记录，没有到货日期就不虚构准时率。"""
    suppliers = db.scalars(select(Supplier).order_by(Supplier.id)).all()
    result: List[dict] = []
    for supplier in suppliers:
        orders = db.scalars(
            select(PurchaseOrder).where(PurchaseOrder.supplier_id == supplier.id)
        ).all()
        if not orders:
            continue
        total_amount = sum(float(order.total_amount or 0) for order in orders)
        ordered = [order for order in orders if order.status in ("ordered", "received")]
        received = [order for order in orders if order.status == "received"]
        delayed_known = 0
        on_time_known = 0
        result.append(
            {
                "supplier_id": supplier.id,
                "supplier_name": supplier.name,
                "order_count": len(orders),
                "ordered_count": len(ordered),
                "received_count": len(received),
                "total_amount": money(total_amount),
                "on_time_rate": round(on_time_known / (on_time_known + delayed_known) * 100, 1)
                if (on_time_known + delayed_known)
                else None,
                "quality_rate": None,
                "delay_days": None,
                "data_note": "系统未记录承诺到货日期与质检结果，准时率/合格率暂无真实数据"
                if not (on_time_known + delayed_known)
                else "",
            }
        )
    result.sort(key=lambda row: (-row["order_count"], row["supplier_name"]))
    return result


def build_materials_from_bom(
    db: Session, order: ProductionOrder, bom: BillOfMaterials
) -> List[ProductionMaterial]:
    """按 BOM 生成工单用料（多级 BOM 展开到叶级原料），返回待落库的用料行。"""
    if not bom.items:
        raise HTTPException(status_code=400, detail="BOM 没有用料明细，无法生成工单用料")
    assert_bom_acyclic(db, bom.product_id, bom=bom, context="生成生产工单用料")
    # 使用工单引用的 BOM 行作为根节点，避免草稿/旧版本工单在最新版本生效后被错误重算。
    exploded = explode(db, bom.product_id, float(order.quantity), override_bom=bom)
    if not exploded["items"]:
        raise HTTPException(
            status_code=400,
            detail="；".join(exploded["warnings"]) or "BOM 展开后没有任何可用原料",
        )
    return [
        ProductionMaterial(
            product_id=item["product_id"],
            required_qty=round_qty(item["required_qty"]),
            issued_qty=0,
        )
        for item in exploded["items"]
    ]


PLAN_SALES_STATUSES = ("confirmed", "pending")


def _sales_demand(db: Session, sales_order_ids: Optional[List[int]] = None) -> Dict[int, dict]:
    """已确认销售订单的未交付需求：订单数量 − 已出库（shipped/signed）。"""
    stmt = (
        select(SalesOrderItem, SalesOrder)
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .where(SalesOrder.status.in_(PLAN_SALES_STATUSES))
        .options(selectinload(SalesOrderItem.product))
    )
    if sales_order_ids:
        stmt = stmt.where(SalesOrder.id.in_(sales_order_ids))
    rows = db.execute(stmt).all()
    if not rows:
        return {}

    order_ids = {order.id for _, order in rows}
    shipped_stmt = (
        select(OutboundItem.product_id, func.sum(OutboundItem.quantity))
        .join(OutboundOrder, OutboundOrder.id == OutboundItem.outbound_id)
        .where(OutboundOrder.sales_order_id.in_(order_ids))
        .where(OutboundOrder.status.in_(("shipped", "signed")))
        .group_by(OutboundItem.product_id)
    )
    shipped = {int(pid): int(qty or 0) for pid, qty in db.execute(shipped_stmt).all()}

    demand: Dict[int, dict] = {}
    for item, order in rows:
        remaining = max(int(item.quantity or 0) - shipped.get(item.product_id, 0), 0)
        if remaining <= 0:
            continue
        entry = demand.setdefault(
            item.product_id,
            {
                "product_id": item.product_id,
                "product_name": item.product.name if item.product else "",
                "product_sku": item.product.sku if item.product else "",
                "unit": item.product.unit if item.product else "",
                "required_qty": 0,
                "sources": [],
            },
        )
        entry["required_qty"] += remaining
        entry["sources"].append(
            {
                "type": "sales_order",
                "order_no": order.order_no,
                "sales_order_id": order.id,
                "quantity": remaining,
                "due_date": order.order_date,
            }
        )
    return demand


def plan(
    db: Session,
    *,
    sales_order_ids: Optional[List[int]] = None,
    include_safety_stock: bool = True,
    product_ids: Optional[List[int]] = None,
) -> dict:
    """统一 MRP 计划：销售订单需求 + MTS 安全库存需求 → BOM 展开 → 净需求与建议。

    所有数量都基于 inventory_center 的统一口径，逐项给出需求来源、库存构成与建议日期。
    """
    demand = _sales_demand(db, sales_order_ids)
    if product_ids:
        allowed = set(int(pid) for pid in product_ids)
        demand = {pid: row for pid, row in demand.items() if pid in allowed}

    if include_safety_stock:
        # MTS：安全库存不足本身也是需求；只取已设置安全库存且未停用的商品
        products = db.scalars(
            select(Product)
            .where(Product.safety_stock > 0)
            .where(Product.is_active.is_(True))
        ).all()
        context = stock_context(db, [p.id for p in products])
        for product in products:
            available = int(context.get(product.id, {}).get("available_qty", 0))
            gap = int(product.safety_stock or 0) - available
            if gap <= 0:
                continue
            entry = demand.setdefault(
                product.id,
                {
                    "product_id": product.id,
                    "product_name": product.name,
                    "product_sku": product.sku,
                    "unit": product.unit,
                    "required_qty": 0,
                    "sources": [],
                },
            )
            entry["required_qty"] += gap
            entry["sources"].append(
                {
                    "type": "safety_stock",
                    "order_no": "",
                    "quantity": gap,
                    "due_date": None,
                    "note": f"安全库存 {product.safety_stock}，可用 {available}",
                }
            )

    if not demand:
        return {"items": [], "summary": {"demand_count": 0, "shortage_count": 0}, "note": "没有需要计划的独立需求"}

    # 成品需求先扣成品可用库存，剩余才按 BOM 展开（MTS 先发货存，再排产）
    demand_context = stock_context(db, list(demand))
    leaf_demand: Dict[int, dict] = {}
    warnings: List[str] = []
    for product_id, row in demand.items():
        gross = float(row["required_qty"])
        sales_only = bool(row["sources"]) and all(
            src["type"] == "sales_order" for src in row["sources"]
        )
        finished_available = float(demand_context.get(product_id, {}).get("available_qty", 0))
        to_produce = gross
        if sales_only:
            to_produce = round_qty(max(gross - max(finished_available, 0), 0))
            row["finished_available_qty"] = finished_available
            row["net_to_produce"] = to_produce
        if to_produce <= 0:
            continue
        exploded = explode(db, product_id, to_produce)
        if exploded["items"]:
            warnings.extend(
                msg for msg in exploded["warnings"] if "没有启用的 BOM" not in msg
            )
            for item in exploded["items"]:
                leaf = leaf_demand.setdefault(
                    item["product_id"],
                    {
                        "product_id": item["product_id"],
                        "product_name": item["product_name"],
                        "product_sku": item["product_sku"],
                        "unit": item["unit"],
                        "required_qty": 0.0,
                        "sources": [],
                        "substitutes": [],
                    },
                )
                leaf["required_qty"] = round_qty(leaf["required_qty"] + float(item["required_qty"]))
                for substitute in item.get("substitutes") or []:
                    if substitute["product_id"] not in {
                        s["product_id"] for s in leaf["substitutes"]
                    }:
                        leaf["substitutes"].append(substitute)
                leaf["sources"].append(
                    {
                        "type": "bom_explosion",
                        "parent_product_id": product_id,
                        "parent_product_name": row["product_name"],
                        "parent_required_qty": gross,
                        "quantity": round_qty(float(item["required_qty"])),
                        "bom_no": item.get("bom_no", ""),
                    }
                )
        else:
            warnings.extend(
                msg for msg in exploded["warnings"] if "没有启用的 BOM" not in msg
            )
            leaf = leaf_demand.setdefault(
                product_id,
                {
                    "product_id": product_id,
                    "product_name": row["product_name"],
                    "product_sku": row["product_sku"],
                    "unit": row["unit"],
                    "required_qty": 0.0,
                    "sources": [],
                    "substitutes": [],
                },
            )
            leaf["required_qty"] = round_qty(leaf["required_qty"] + to_produce)
            leaf["sources"].extend(row["sources"])

    context = stock_context(db, list(leaf_demand))
    items: List[dict] = []
    for product_id, leaf in leaf_demand.items():
        ctx = context.get(product_id, {})
        product = db.get(Product, product_id)
        available = float(ctx.get("available_qty", 0))
        required = round_qty(leaf["required_qty"])
        net = round_qty(max(required - available, 0))
        lead_days = _historical_lead_days(db, product_id)
        needed_by = min(
            (src["due_date"] for src in leaf["sources"] if src.get("due_date")),
            default=None,
        )
        items.append(
            {
                "product_id": product_id,
                "product_name": leaf["product_name"],
                "product_sku": leaf["product_sku"],
                "unit": leaf["unit"],
                "required_qty": required,
                "actual_qty": ctx.get("actual_qty", 0),
                "reserved_qty": ctx.get("reserved_qty", 0),
                "frozen_qty": ctx.get("frozen_qty", 0),
                "available_qty": available,
                "pending_in_qty": ctx.get("pending_in_qty", 0),
                "in_transit_qty": ctx.get("in_transit_qty", 0),
                "net_required": net,
                "substitutes": leaf.get("substitutes", []),
                "suggested_purchase_qty": net,
                "safety_stock": int(product.safety_stock or 0) if product else 0,
                "lead_days": lead_days,
                "needed_by": needed_by,
                "suggested_order_date": _suggest_order_date(needed_by, lead_days),
                "sources": leaf["sources"],
                "explain": (
                    f"总需求 {required} − 可用 {available} = 净需求 {net}；"
                    f"可用 = 实际 {ctx.get('actual_qty', 0)} − 预留 {ctx.get('reserved_qty', 0)}"
                    f" − 冻结 {ctx.get('frozen_qty', 0)}；待入库 {ctx.get('pending_in_qty', 0)} 未计入可用"
                ),
                "status": "shortage" if net > 0 else "covered",
            }
        )
    # 替代料覆盖：净需求先由替代料可用量顶替，剩余缺口才是真正建议采购量
    substitute_coverage(db, items, shortage_key="net_required")
    for row in items:
        row["suggested_purchase_qty"] = row["substitute_remaining_shortage_qty"]
        if row["substitute_covered_qty"] > 0:
            row["status"] = "substitute_covered" if row["substitute_remaining_shortage_qty"] <= 0 else "shortage"
            row["explain"] = (
                f"{row['explain']}；替代料可覆盖 {row['substitute_covered_qty']}，"
                f"剩余缺口 {row['substitute_remaining_shortage_qty']}"
            )
    items.sort(key=lambda row: (-row["net_required"], row["product_name"]))
    return {
        "items": items,
        "warnings": sorted(set(warnings)),
        "summary": {
            "demand_count": len(demand),
            "material_count": len(items),
            "shortage_count": len(
                [row for row in items if row["substitute_remaining_shortage_qty"] > 0]
            ),
            "substitute_covered_count": len(
                [row for row in items if row["substitute_covered_qty"] > 0]
            ),
            "include_safety_stock": include_safety_stock,
        },
        "note": (
            "净需求只扣减可用库存；待入库/在途作为未来供应参考，需人工确认到货日期后参与计划；"
            "替代料覆盖只做测算，实际用料仍需按 BOM 或经审批的替代方案执行"
        ),
    }
