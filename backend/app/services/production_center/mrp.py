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
    InboundItem,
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


def active_bom(
    db: Session, product_id: int, as_of: Optional[datetime] = None
) -> Optional[BillOfMaterials]:
    """有效 BOM：启用且未处于待审/驳回/停用，并在生效日期 ~ 失效日期内。

    as_of 缺省为当前时间；工单固化快照场景由调用方显式传入 override_bom，不经过本函数。
    历史数据直接以 status=active 建立且未维护审核状态时保持兼容（不因 draft 被误排除）。
    """
    moment = as_of or datetime.now()
    rows = db.scalars(
        select(BillOfMaterials)
        .options(
            selectinload(BillOfMaterials.items).selectinload(BomItem.product),
            selectinload(BillOfMaterials.items)
            .selectinload(BomItem.substitutes)
            .selectinload(BomItemSubstitute.product),
        )
        .where(BillOfMaterials.product_id == product_id)
        .where(BillOfMaterials.status == "active")
        .where(BillOfMaterials.audit_status.notin_(("pending", "rejected", "obsolete")))
        .order_by(BillOfMaterials.id.desc())
    ).all()
    for bom in rows:
        if bom.effective_date and bom.effective_date > moment:
            continue
        if bom.expiry_date and bom.expiry_date < moment:
            continue
        return bom
    return None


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
        allocatable = max(real - hold - freeze, 0)
        context[pid] = {
            "actual_qty": real,
            "reserved_qty": hold,
            "frozen_qty": freeze,
            "available_qty": real - hold - freeze,
            # 待出库 = 已有有效出库分配但尚未完成出库的预留占用（与统一库存服务同口径）
            "pending_out_qty": hold,
            # 可分配 = 实际 − 预留 − 冻结（未再扣其他生产占用与安全库存）
            "allocatable_qty": allocatable,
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
    as_of: Optional[datetime] = None,
    bom_chain: Optional[List[dict]] = None,
    _bom_cache: Optional[Dict[tuple, Optional[BillOfMaterials]]] = None,
    _product_cache: Optional[Dict[int, Optional[Product]]] = None,
) -> dict:
    """按有效 BOM 递归展开，返回叶级原料需求与缺 BOM 提示。

    半成品（本身有启用 BOM 的成品）继续向下展开，原材料作为叶节点汇总。
    成环时直接以 400 拒绝本次计算并给出完整环路，绝不返回部分结果参与生产；
    超过层级上限时停止并给出警告。`override_bom` 用于工单固化的 BOM 版本，
    保证下达/展开使用工单自己的 BOM 行而不是当前最新启用版本。
    `as_of` 用于按指定业务日期校验 BOM 生效/失效日期；`bom_chain` 记录展开路径，
    叶子节点保留完整 BOM 版本来源，便于跨订单汇总时仍可追溯。
    """
    path = path or []
    result = result if result is not None else {}
    warnings = warnings if warnings is not None else []
    chain = bom_chain or []
    # 单次展开内的查询缓存：避免多级 BOM 每个子件重复查商品与有效 BOM（N+1）
    bom_cache = _bom_cache if _bom_cache is not None else {}
    product_cache = _product_cache if _product_cache is not None else {}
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

    bom_key = (product_id, as_of)
    if level == 1 and override_bom is not None:
        bom = override_bom
    elif bom_key in bom_cache:
        bom = bom_cache[bom_key]
    else:
        bom = active_bom(db, product_id, as_of=as_of)
        bom_cache[bom_key] = bom
    if product_id in product_cache:
        product = product_cache[product_id]
    else:
        product = db.get(Product, product_id)
        product_cache[product_id] = product
    if not bom or not bom.items:
        warnings.append(
            f"{product.name if product else product_id} 没有启用的 BOM，无法计算其下属用料"
        )
        return {"items": list(result.values()), "warnings": warnings}
    if product is not None and not product.is_active:
        warnings.append(f"{product.name} 已停用，已跳过其 BOM 展开")
        return {"items": list(result.values()), "warnings": warnings}

    base = float(bom.base_qty or 1) or 1.0
    chain_node = {
        "product_id": product_id,
        "product_name": product.name if product else "",
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
        "bom_version": bom.version or "",
        "level": level,
    }
    next_chain = chain + [chain_node]
    for item in bom.items:
        if item.product_id in product_cache:
            child = product_cache[item.product_id]
        else:
            child = db.get(Product, item.product_id)
            product_cache[item.product_id] = child
        if child is not None and not child.is_active:
            warnings.append(
                f"子件 {child.sku} {child.name} 已停用，已跳过该子件需求计算"
            )
            continue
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
        # 物料供应属性：原料（采购件）即使维护了 BOM 也按采购件作为叶节点，不再向下展开
        supply_type = "purchase" if (child and child.product_type == "raw_material") else "manufacture"
        child_key = (item.product_id, as_of)
        if supply_type == "purchase":
            child_bom = None
        elif child_key in bom_cache:
            child_bom = bom_cache[child_key]
        else:
            child_bom = active_bom(db, item.product_id, as_of=as_of)
            bom_cache[child_key] = child_bom
        if child_bom and child_bom.items and level < MAX_BOM_DEPTH:
            explode(
                db,
                item.product_id,
                need,
                level=level + 1,
                path=path + [product_id],
                result=result,
                warnings=warnings,
                as_of=as_of,
                bom_chain=next_chain,
                _bom_cache=bom_cache,
                _product_cache=product_cache,
            )
            continue
        row = result.setdefault(
            item.product_id,
            {
                "product_id": item.product_id,
                "product_name": child.name if child else "",
                "product_sku": child.sku if child else "",
                "spec": child.spec if child else "",
                "unit": child.unit if child else "",
                "supply_type": supply_type,
                "required_qty": 0.0,
                "level": level,
                "bom_no": bom.bom_no,
                "bom_version": bom.version,
                "bom_chain": next_chain,
                "substitutes": [],
            },
        )
        row["required_qty"] = round_qty(row["required_qty"] + need)
        row["level"] = min(row["level"], level)
        row["supply_type"] = supply_type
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
        pending_out = round_qty(ctx.get("pending_out_qty", 0))
        transit = round_qty(ctx.get("in_transit_qty", 0))
        others = _allocated_for_others(db, product.id, order.id)
        safety = round_qty(product.safety_stock if product else 0)
        allocatable = max(round_qty(available - others), 0.0)
        free = max(round_qty(allocatable - safety), 0.0)
        remaining = round_qty(required - issued - overissued)
        net = max(round_qty(remaining + safety - free), 0.0)
        # 本工单的预留占用已包含在可用库存中，不重复扣减；缺料 = 剩余需求 − 可自由使用的库存
        shortage = max(round_qty(remaining - free), 0.0)
        rows.append(
            {
                "material_id": material.id,
                "product_id": product.id,
                "product_name": product.name,
                "product_sku": product.sku,
                "spec": product.spec or "",
                "unit": product.unit,
                "supply_type": "purchase" if product.product_type == "raw_material" else "manufacture",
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
                "pending_out_qty": pending_out,
                "other_allocated": others,
                "allocatable_qty": allocatable,
                "safety_stock": safety,
                "free_stock": free,
                "pending_in_qty": pending_in,
                "in_transit": transit,
                "in_transit_qty": transit,
                "net_required": net,
                "shortage": shortage,
                "demand_date": order.plan_start or order.plan_end,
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


def shortage_materials(db: Session, production_id: Optional[int] = None) -> List[dict]:
    """缺料分析（按物料汇总）：跨工单汇总需求并统一分配可用库存，保留规格与影响工单。

    多张工单同时争用同一物料时，按计划开工时间（无计划则按工单顺序）依次占用可用库存，
    实际缺料 = 全部工单剩余需求 − 可用库存（已扣销售预留/冻结与安全库存），
    避免逐单独立判断导致“每单都够、合起来缺料”的漏报。
    """
    if production_id:
        order = db.get(ProductionOrder, production_id)
        orders = [order] if order else []
    else:
        orders = active_orders(db)
    aggregated: Dict[int, dict] = {}
    for order in orders:
        readiness = order_readiness(db, order)
        for item in readiness["items"]:
            if item["remaining_qty"] <= 0:
                continue
            entry = aggregated.setdefault(
                item["product_id"],
                {
                    "product_id": item["product_id"],
                    "product_sku": item["product_sku"],
                    "product_name": item["product_name"],
                    "spec": item.get("spec", ""),
                    "unit": item["unit"],
                    "total_required_qty": 0.0,
                    "total_remaining_qty": 0.0,
                    "allocated_qty": 0.0,
                    "items": [],
                },
            )
            entry["total_required_qty"] = round_qty(
                entry["total_required_qty"] + item["required_qty"]
            )
            entry["total_remaining_qty"] = round_qty(
                entry["total_remaining_qty"] + item["remaining_qty"]
            )
            entry["allocated_qty"] = round_qty(
                entry["allocated_qty"] + float(item.get("allocated_qty") or 0)
            )
            entry["items"].append((order, item))

    context = stock_context(db, list(aggregated))
    rows: List[dict] = []
    for product_id, entry in aggregated.items():
        product = db.get(Product, product_id)
        ctx = context.get(product_id, {})
        actual = round_qty(ctx.get("actual_qty", 0))
        reserved = round_qty(ctx.get("reserved_qty", 0))
        frozen = round_qty(ctx.get("frozen_qty", 0))
        available = round_qty(ctx.get("available_qty", 0))
        safety = round_qty(product.safety_stock if product else 0)
        # 实际缺料 = 全部工单剩余需求 − 可用库存（安全库存只在采购建议中作为补货缓冲单独考虑）
        allocatable = max(available, 0.0)
        shortage_total = max(round_qty(entry["total_remaining_qty"] - allocatable), 0.0)
        if shortage_total <= 0:
            continue
        ordered_items = sorted(
            entry["items"],
            key=lambda pair: (
                pair[0].plan_start is None,
                pair[0].plan_start or datetime.max,
                pair[0].id,
            ),
        )
        covered = allocatable
        affected: List[dict] = []
        for order, item in ordered_items:
            remaining = round_qty(item["remaining_qty"])
            take = min(remaining, covered)
            covered = round_qty(max(covered - take, 0))
            order_shortage = round_qty(max(remaining - take, 0))
            affected.append(
                {
                    "production_id": order.id,
                    "order_no": order.order_no,
                    "product_id": order.product_id,
                    "product_name": order.product.name if order.product else "",
                    "quantity": float(order.quantity or 0),
                    "required_qty": item["required_qty"],
                    "remaining_qty": remaining,
                    "allocated_qty": item.get("allocated_qty", 0),
                    "shortage_qty": order_shortage,
                    "plan_start": order.plan_start,
                    "plan_end": order.plan_end,
                    "source_type": order.source_type,
                    "source_no": order.source_no,
                }
            )
        demand_dates = [o["plan_start"] for o in affected if o["plan_start"]]
        rows.append(
            {
                "product_id": product_id,
                "product_sku": entry["product_sku"],
                "product_name": entry["product_name"],
                "spec": entry["spec"],
                "unit": entry["unit"],
                "total_required_qty": entry["total_required_qty"],
                "total_remaining_qty": entry["total_remaining_qty"],
                "shortage_qty": shortage_total,
                "actual_qty": actual,
                "available_qty": available,
                "reserved_qty": reserved,
                "frozen_qty": frozen,
                "pending_out_qty": round_qty(ctx.get("pending_out_qty", 0)),
                "pending_in_qty": round_qty(ctx.get("pending_in_qty", 0)),
                "other_allocated": entry["allocated_qty"],
                "allocated_qty": entry["allocated_qty"],
                "safety_stock": safety,
                "allocatable_qty": allocatable,
                "demand_date": min(demand_dates) if demand_dates else None,
                "affected_orders": affected,
            }
        )
    rows.sort(key=lambda row: (-row["shortage_qty"], row["product_name"]))
    return rows


def _open_purchase_orders(db: Session, product_id: int) -> List[dict]:
    """未完成采购订单明细：草稿/待审/已下单，按剩余未入库数量统计。"""
    rows = db.execute(
        select(PurchaseOrder, PurchaseOrderItem)
        .join(PurchaseOrderItem, PurchaseOrderItem.order_id == PurchaseOrder.id)
        .where(PurchaseOrderItem.product_id == product_id)
        .where(PurchaseOrder.status.in_(("draft", "pending", "ordered")))
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc())
    ).all()
    result: List[dict] = []
    for order, item in rows:
        supplier = db.get(Supplier, order.supplier_id)
        confirmed = db.scalar(
            select(func.coalesce(func.sum(InboundItem.quantity), 0))
            .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
            .where(InboundOrder.purchase_order_id == order.id)
            .where(InboundOrder.status == "confirmed")
            .where(InboundItem.product_id == product_id)
        ) or 0
        result.append(
            {
                "purchase_order_id": order.id,
                "order_no": order.order_no,
                "status": order.status,
                "order_date": order.order_date,
                "supplier_id": order.supplier_id,
                "supplier_name": supplier.name if supplier else "",
                "quantity": round_qty(item.quantity),
                "unit_price": money(item.unit_price),
                "confirmed_qty": round_qty(confirmed),
                "remaining_qty": round_qty(max(float(item.quantity or 0) - float(confirmed or 0), 0)),
            }
        )
    return result


def _purchase_history(db: Session, product_id: int, limit: int = 5) -> List[dict]:
    rows = db.execute(
        select(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrderItem.product_id == product_id)
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrderItem.id.desc())
        .limit(limit)
    ).all()
    result: List[dict] = []
    for item, order in rows:
        supplier = db.get(Supplier, order.supplier_id)
        result.append(
            {
                "purchase_order_id": order.id,
                "order_no": order.order_no,
                "order_date": order.order_date,
                "status": order.status,
                "supplier_id": order.supplier_id,
                "supplier_name": supplier.name if supplier else "",
                "quantity": round_qty(item.quantity),
                "unit_price": money(item.unit_price),
                "amount": money(item.amount),
            }
        )
    return result


def shortage_drilldown(db: Session, product_id: int) -> dict:
    """缺料下钻：对应 BOM、生产需求、当前库存、历史采购与未完成采购订单。"""
    from .. import inventory_center

    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    materials = shortage_materials(db)
    current = next((row for row in materials if row["product_id"] == product_id), None)
    bom_rows = []
    for bom in db.scalars(
        select(BillOfMaterials)
        .options(selectinload(BillOfMaterials.items))
        .where(BillOfMaterials.status == "active")
    ).all():
        for item in bom.items:
            if item.product_id == product_id:
                bom_rows.append(
                    {
                        "bom_id": bom.id,
                        "bom_no": bom.bom_no,
                        "product_id": bom.product_id,
                        "product_name": bom.product.name if bom.product else "",
                        "version": bom.version,
                        "quantity": round_qty(item.quantity),
                        "loss_rate": float(item.loss_rate or 0),
                        "unit": item.unit,
                    }
                )
    orders = current["affected_orders"] if current else []
    suggestions = [row for row in purchase_suggestions(db) if row["product_id"] == product_id]
    return {
        "product": {
            "id": product.id,
            "sku": product.sku,
            "name": product.name,
            "spec": product.spec,
            "unit": product.unit,
            "safety_stock": product.safety_stock,
            "min_purchase_qty": product.min_purchase_qty,
            "purchase_unit": product.purchase_unit or product.unit,
        },
        "shortage": current,
        "bom_usage": bom_rows,
        "production_demands": orders,
        "stock": inventory_center.product_snapshot(db, product_id),
        "purchase_history": _purchase_history(db, product_id),
        "open_purchase_orders": _open_purchase_orders(db, product_id),
        "purchase_suggestion": suggestions[0] if suggestions else None,
    }


def _supplier_lead_days(db: Session, product: Product, supplier: Optional[Supplier]) -> Optional[float]:
    """供货周期：优先真实历史到货平均；没有历史时用商品档案维护的采购提前期。"""
    history = _historical_lead_days(db, product.id)
    if history is not None:
        return history
    if int(product.lead_time_days or 0) > 0:
        return float(product.lead_time_days)
    return None


def purchase_suggestions(db: Session) -> List[dict]:
    """缺料 → 采购建议：数量、来源、建议到货与下单日期全部可解释。"""
    raw = shortage_materials(db)
    aggregated: Dict[int, dict] = {}
    for row in raw:
        entry = aggregated.setdefault(
            row["product_id"],
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "shortage": 0.0,
                "affect_orders": [],
                "needed_by": None,
                "reserved_qty": row.get("reserved_qty", 0),
                "frozen_qty": row.get("frozen_qty", 0),
                "available_qty": row.get("available_qty", 0),
                "pending_in_qty": row.get("pending_in_qty", 0),
            },
        )
        entry["shortage"] = round_qty(entry["shortage"] + row["shortage_qty"])
        for order in row["affected_orders"]:
            if order["order_no"] not in entry["affect_orders"]:
                entry["affect_orders"].append(order["order_no"])
            if order["plan_start"] and (
                entry["needed_by"] is None or order["plan_start"] < entry["needed_by"]
            ):
                entry["needed_by"] = order["plan_start"]

    context = stock_context(db, list(aggregated))
    suggestions: List[dict] = []
    for entry in aggregated.values():
        product = db.get(Product, entry["product_id"])
        last = _last_purchase(db, entry["product_id"])
        supplier = (
            db.get(Supplier, last.order.supplier_id) if last and last.order else None
        ) or (
            db.get(Supplier, product.default_supplier_id)
            if product and product.default_supplier_id
            else None
        )
        unit_price = float(last.unit_price or 0) if last else float(
            product.cost_price if product else 0
        )
        ctx = context.get(entry["product_id"], {})
        lead_days = _supplier_lead_days(db, product, supplier) if product else None
        suggest_date = _suggest_order_date(entry["needed_by"], lead_days)
        expected_arrival = (
            suggest_date + timedelta(days=lead_days)
            if suggest_date is not None and lead_days is not None
            else None
        )
        # 采购单位与基本单位换算：建议数量按最小采购量/包装单位向上取整
        purchase_unit = (product.purchase_unit or product.unit or "") if product else ""
        factor = 1.0
        if product and purchase_unit and purchase_unit != (product.unit or ""):
            from .. import units as unit_service

            try:
                factor, _ = unit_service.factor_to_base(db, product, purchase_unit)
            except HTTPException:
                factor = 1.0
        shortage_in_purchase_unit = (
            round_qty(entry["shortage"] / factor) if factor else entry["shortage"]
        )
        min_purchase = float(product.min_purchase_qty or 0) if product else 0.0
        safety_stock = float(product.safety_stock or 0) if product else 0.0
        projected_available = float(ctx.get("available_qty", 0)) - entry["shortage"]
        safety_gap = max(safety_stock - projected_available, 0.0) if safety_stock > 0 else 0.0
        recommended_base = round_qty(entry["shortage"] + safety_gap)
        recommended_purchase_unit = round_qty(recommended_base / factor) if factor else recommended_base
        if min_purchase > 0 and recommended_purchase_unit > 0:
            steps = int((recommended_purchase_unit + min_purchase - 1e-9) // min_purchase)
            recommended_purchase_unit = round_qty(steps * min_purchase)
        suggested_purchase_qty = round_qty(recommended_purchase_unit * factor)
        suggestions.append(
            {
                **entry,
                "product_sku": product.sku if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "purchase_unit": purchase_unit,
                "packaging_unit": purchase_unit,
                "min_purchase_qty": round_qty(min_purchase),
                "safety_stock": round_qty(safety_stock),
                "safety_stock_gap": round_qty(safety_gap),
                "recommended_qty": round_qty(recommended_purchase_unit),
                "suggested_purchase_qty": suggested_purchase_qty,
                "actual_qty": ctx.get("actual_qty", 0),
                "reserved_qty": ctx.get("reserved_qty", 0),
                "frozen_qty": ctx.get("frozen_qty", 0),
                "available_qty": ctx.get("available_qty", 0),
                "pending_in_qty": ctx.get("pending_in_qty", 0),
                "in_transit_qty": ctx.get("in_transit_qty", 0),
                "supplier_id": supplier.id if supplier else None,
                "supplier_name": supplier.name if supplier else "",
                "last_price": money(unit_price),
                "estimated_cost": money(unit_price * suggested_purchase_qty),
                "lead_days": lead_days,
                "lead_time": (
                    f"历史实际平均 {lead_days} 天"
                    if _historical_lead_days(db, entry["product_id"]) is not None
                    else (
                        f"商品档案采购提前期 {lead_days:g} 天"
                        if lead_days is not None
                        else "数据不足（无已确认到货记录，未虚构提前期）"
                    )
                ),
                "suggested_order_date": suggest_date,
                "expected_arrival_date": expected_arrival,
                "latest_arrival_date": entry["needed_by"],
                "demand_sources": entry["affect_orders"],
                "shortage_reason": (
                    f"可用库存 {ctx.get('available_qty', 0)}（实际 {ctx.get('actual_qty', 0)}"
                    f" − 预留 {ctx.get('reserved_qty', 0)} − 冻结 {ctx.get('frozen_qty', 0)}）"
                    f"不足，缺料 {entry['shortage']}"
                ),
                "open_purchase_orders": _open_purchase_orders(db, entry["product_id"]),
                "purchase_history": _purchase_history(db, entry["product_id"], limit=3),
                "on_time_rate": None,
                "quality_rate": None,
                "basis": (
                    "历史最近一次采购价与供应商；提前期取自真实下单到入库记录"
                    if last
                    else "无采购历史，采用商品参考成本/默认供应商，提前期来自商品档案或为空"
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


def create_purchase_drafts(db: Session, payload: dict, user) -> dict:
    """批量确认采购建议 → 生成采购订单草稿（只建草稿，不提交、不审批、不绕过原流程）。"""
    from ...utils import gen_order_no
    from ...models import PurchaseOrder as PO, PurchaseOrderItem as POItem

    raw_items = payload.get("items") or []
    if not isinstance(raw_items, list) or not raw_items:
        raise HTTPException(status_code=400, detail="请选择要生成采购草稿的建议")
    suggestions = {row["product_id"]: row for row in purchase_suggestions(db)}
    grouped: Dict[int, List[dict]] = {}
    skipped: List[dict] = []
    for raw in raw_items:
        product_id = int(raw.get("product_id") or 0)
        product = db.get(Product, product_id)
        if not product:
            skipped.append({"product_id": product_id, "reason": "商品不存在"})
            continue
        suggestion = suggestions.get(product_id, {})
        qty = round_qty(raw.get("quantity") or suggestion.get("suggested_purchase_qty") or 0)
        if qty <= 0:
            skipped.append({"product_id": product_id, "product_name": product.name, "reason": "采购数量必须大于 0"})
            continue
        supplier_id = raw.get("supplier_id") or suggestion.get("supplier_id") or product.default_supplier_id
        supplier = db.get(Supplier, int(supplier_id)) if supplier_id else None
        if not supplier:
            skipped.append(
                {
                    "product_id": product_id,
                    "product_name": product.name,
                    "reason": "缺少推荐供应商，请先维护默认供应商或历史采购记录",
                }
            )
            continue
        unit_price = float(
            raw.get("unit_price")
            if raw.get("unit_price") is not None
            else suggestion.get("last_price", product.cost_price or 0)
        )
        grouped.setdefault(supplier.id, []).append(
            {
                "product_id": product_id,
                "product_name": product.name,
                "quantity": qty,
                "unit_price": unit_price,
                "reason": suggestion.get("shortage_reason", ""),
            }
        )
    if not grouped:
        return {"created": [], "skipped": skipped}
    created: List[dict] = []
    for supplier_id, rows in grouped.items():
        supplier = db.get(Supplier, supplier_id)
        order = PO(
            order_no=gen_order_no(db, PO, "PO"),
            supplier_id=supplier_id,
            order_date=datetime.now(),
            status="draft",
            remark=(
                f"由生产采购建议生成（{user.username} 确认，需走采购审批）；"
                + "；".join(f"{row['product_name']}×{row['quantity']:g}" for row in rows)
            )[:2000],
            created_by=user.username,
        )
        total = 0.0
        for row in rows:
            # 采购明细按整数数量管理：向上取整确保覆盖缺口，并在备注说明
            qty_int = int(row["quantity"]) if abs(row["quantity"] - round(row["quantity"])) < 1e-4 else int(row["quantity"]) + 1
            amount = round(qty_int * row["unit_price"], 2)
            total += amount
            order.items.append(
                POItem(
                    product_id=row["product_id"],
                    quantity=qty_int,
                    unit_price=round(row["unit_price"], 2),
                    amount=amount,
                )
            )
        order.total_amount = round(total, 2)
        db.add(order)
        db.flush()
        created.append(
            {
                "id": order.id,
                "order_no": order.order_no,
                "supplier_id": supplier_id,
                "supplier_name": supplier.name if supplier else "",
                "status": order.status,
                "total_amount": order.total_amount,
                "items": [
                    {
                        "product_id": item.product_id,
                        "quantity": item.quantity,
                        "unit_price": item.unit_price,
                        "amount": item.amount,
                    }
                    for item in order.items
                ],
            }
        )
    db.commit()
    return {
        "created": created,
        "skipped": skipped,
        "note": "采购草稿已生成，仍需在采购订单中提交并完成原有审批后才正式下单",
    }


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
