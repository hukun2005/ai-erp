"""BOM 实时库存联动：成品与子件库存、按仓库分布、多级逐层展开与需求/缺料测算。

口径约定（与既有库存服务保持一致，禁止另建一套算法）：
- 实际库存：StockBalance.quantity 汇总；
- 冻结：StockBalance.frozen_qty；
- 预留：StockReservation 活跃占用（销售确认订单）；
- 可用 = 实际 − 预留 − 冻结；
- 待入库 / 在途来自 inventory_center 与 transfer，只作未来供应参考，不计入可用；
- 指定仓库时，实际与冻结按仓库过滤，预留仍按商品整体保守扣减（预留不区分仓库）。

本模块只读库存，不修改任何余额；BOM 查看、草稿保存都不会扣减库存，
正式领料/出库仍走 services/stock.py 的流水与事务。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    BillOfMaterials,
    BomItem,
    Product,
    StockBalance,
    StorageLocation,
    Warehouse,
)
from . import inventory_center, reservation, transfer
from .production_center import mrp
from .production_center.common import round_qty

MAX_TREE_NODES = 2000


def _ids(product_ids: List[int]) -> List[int]:
    return sorted({int(pid) for pid in product_ids if pid})


def _empty_snapshot() -> dict:
    return {
        "actual_qty": 0,
        "reserved_qty": 0,
        "frozen_qty": 0,
        "available_qty": 0,
        "pending_in_qty": 0,
        "in_transit_qty": 0,
        "updated_at": None,
        "warehouses": [],
    }


def stock_snapshot(
    db: Session, product_ids: List[int], warehouse_id: Optional[int] = None
) -> Dict[int, dict]:
    """批量取统一库存口径，一次查询完成，禁止逐子件 N+1 查询。"""
    ids = _ids(product_ids)
    if not ids:
        return {}

    stmt = (
        select(
            StockBalance.product_id,
            func.coalesce(func.sum(StockBalance.quantity), 0),
            func.coalesce(func.sum(StockBalance.frozen_qty), 0),
            func.max(StockBalance.updated_at),
        )
        .where(StockBalance.product_id.in_(ids))
        .group_by(StockBalance.product_id)
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    actual: Dict[int, int] = {}
    frozen: Dict[int, int] = {}
    updated: Dict[int, Optional[datetime]] = {}
    for pid, qty, hold, moment in db.execute(stmt).all():
        actual[int(pid)] = int(qty or 0)
        frozen[int(pid)] = int(hold or 0)
        updated[int(pid)] = moment

    reserved = reservation.reserved_map(db, ids)
    pending_in = inventory_center.pending_in_map(db, ids)
    transit = transfer.in_transit_map(db)
    distribution = warehouse_distribution(db, ids)

    result: Dict[int, dict] = {}
    for pid in ids:
        real = actual.get(pid, 0)
        hold = int(reserved.get(pid, 0))
        freeze = frozen.get(pid, 0)
        result[pid] = {
            "actual_qty": real,
            "reserved_qty": hold,
            "frozen_qty": freeze,
            "available_qty": real - hold - freeze,
            "pending_in_qty": int(pending_in.get(pid, 0)),
            "in_transit_qty": int(transit.get(pid, 0)),
            "updated_at": updated.get(pid),
            "warehouses": distribution.get(pid, []),
        }
    return result


def warehouse_distribution(db: Session, product_ids: List[int]) -> Dict[int, List[dict]]:
    """按仓库汇总库存分布：一次分组查询返回全部商品的仓库维度。"""
    ids = _ids(product_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(
            StockBalance.product_id,
            StockBalance.warehouse_id,
            Warehouse.name,
            func.coalesce(func.sum(StockBalance.quantity), 0),
            func.coalesce(func.sum(StockBalance.frozen_qty), 0),
        )
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .where(StockBalance.product_id.in_(ids))
        .group_by(StockBalance.product_id, StockBalance.warehouse_id, Warehouse.name)
        .order_by(StockBalance.product_id, Warehouse.id)
    ).all()
    result: Dict[int, List[dict]] = {}
    for pid, wid, name, qty, hold in rows:
        actual = int(qty or 0)
        frozen = int(hold or 0)
        result.setdefault(int(pid), []).append(
            {
                "warehouse_id": int(wid),
                "warehouse_name": name or "",
                "actual_qty": actual,
                "frozen_qty": frozen,
                "available_qty": actual - frozen,
            }
        )
    return result


def batch_rows(
    db: Session,
    product_ids: List[int],
    warehouse_id: Optional[int] = None,
    limit_per_product: int = 30,
) -> Dict[int, List[dict]]:
    """批量取批次/库位库存，供领料页展示批次、库位与效期；先到期先出排序。"""
    ids = _ids(product_ids)
    if not ids:
        return {}
    stmt = (
        select(
            StockBalance.product_id,
            StockBalance.id,
            StockBalance.warehouse_id,
            Warehouse.name,
            Warehouse.code,
            StockBalance.location_id,
            StorageLocation.code,
            StorageLocation.name,
            StockBalance.batch_no,
            StockBalance.expiry_date,
            StockBalance.quantity,
            StockBalance.frozen_qty,
        )
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
        .where(StockBalance.product_id.in_(ids))
        .where(StockBalance.quantity > 0)
        .order_by(
            StockBalance.product_id,
            Warehouse.is_default.desc(),
            Warehouse.id,
            StockBalance.batch_no == "",
            StockBalance.expiry_date.is_(None),
            StockBalance.expiry_date,
            StockBalance.id,
        )
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    result: Dict[int, List[dict]] = {}
    for row in db.execute(stmt).all():
        pid = int(row[0])
        bucket = result.setdefault(pid, [])
        if len(bucket) >= limit_per_product:
            continue
        quantity = int(row[10] or 0)
        frozen = int(row[11] or 0)
        bucket.append(
            {
                "balance_id": int(row[1]),
                "warehouse_id": int(row[2]),
                "warehouse_name": row[3] or "",
                "warehouse_code": row[4] or "",
                "location_id": int(row[5]),
                "location_code": row[6] or "",
                "location_name": row[7] or "",
                "batch_no": row[8] or "",
                "expiry_date": row[9],
                "quantity": quantity,
                "frozen_qty": frozen,
                "available_qty": quantity - frozen,
            }
        )
    return result


def _warehouse_label(db: Session, warehouse_id: Optional[int]) -> dict:
    if not warehouse_id:
        return {"warehouse_id": None, "warehouse_name": "全部仓库"}
    warehouse = db.get(Warehouse, warehouse_id)
    return {
        "warehouse_id": warehouse_id,
        "warehouse_name": warehouse.name if warehouse else "",
    }


def _item_need(item: BomItem, base_qty: float, planned_qty: float, unit_factor: float = 1.0) -> float:
    """理论需求量 = 计划数量 × 单位用量 ÷ 标准产出 × (1 + 损耗率) × 单位换算。"""
    base = float(base_qty or 1) or 1.0
    return round_qty(
        float(planned_qty)
        * float(item.quantity or 0)
        * float(unit_factor or 1.0)
        / base
        * (1 + float(item.loss_rate or 0))
    )


def _unit_factor(db: Session, product: Optional[Product], unit: str) -> float:
    if product is None or not (unit or "").strip():
        return 1.0
    from . import units as unit_service

    factor, _ = unit_service.factor_to_base(db, product, unit)
    return float(factor or 1.0)


def _status(shortage: float, actual: int) -> str:
    if shortage > 0:
        return "shortage"
    return "ok" if actual > 0 else "no_stock"


def bom_stock_payload(
    db: Session,
    bom: BillOfMaterials,
    planned_qty: float = 1.0,
    warehouse_id: Optional[int] = None,
    *,
    include_batches: bool = False,
) -> dict:
    """BOM 主表成品库存 + 子件明细库存（支持按仓库筛选）。"""
    items = list(bom.items)
    product_ids = [item.product_id for item in items]
    if bom.product_id:
        product_ids.append(bom.product_id)
    substitute_ids = [
        substitute.product_id
        for item in items
        for substitute in item.substitutes or []
        if substitute.is_active
    ]
    snapshot = stock_snapshot(db, product_ids + substitute_ids, warehouse_id)
    batches = batch_rows(db, [item.product_id for item in items], warehouse_id) if include_batches else {}
    base = float(bom.base_qty or 1) or 1.0
    warehouse_ids = [item.default_warehouse_id for item in items if item.default_warehouse_id]
    warehouse_names: Dict[int, str] = {}
    if warehouse_ids:
        warehouse_names = {
            row.id: row.name
            for row in db.scalars(select(Warehouse).where(Warehouse.id.in_(set(warehouse_ids)))).all()
        }

    rows: List[dict] = []
    for item in items:
        product = item.product
        stock = snapshot.get(item.product_id, _empty_snapshot())
        factor = _unit_factor(db, product, item.unit)
        theoretical = _item_need(item, base, planned_qty, factor)
        shortage = round_qty(max(theoretical - max(stock["available_qty"], 0), 0))
        rows.append(
            {
                "id": item.id,
                "seq": item.seq or 0,
                "product_id": item.product_id,
                "product_sku": product.sku if product else "",
                "product_name": product.name if product else "",
                "product_spec": product.spec if product else "",
                "unit": item.unit or (product.unit if product else ""),
                "quantity": round_qty(item.quantity),
                "loss_rate": float(item.loss_rate or 0),
                "theoretical_qty": theoretical,
                "stock": stock,
                "actual_qty": stock["actual_qty"],
                "available_qty": stock["available_qty"],
                "reserved_qty": stock["reserved_qty"],
                "frozen_qty": stock["frozen_qty"],
                "shortage_qty": shortage,
                "stock_status": _status(shortage, stock["actual_qty"]),
                "warehouses": stock["warehouses"],
                "batches": batches.get(item.product_id, []),
                "substitutes": [
                    {
                        "product_id": substitute.product_id,
                        "product_sku": substitute.product.sku if substitute.product else "",
                        "product_name": substitute.product.name if substitute.product else "",
                        "usage_ratio": float(substitute.usage_ratio or 1.0),
                        "priority": int(substitute.priority or 100),
                        "stock": snapshot.get(substitute.product_id, _empty_snapshot()),
                    }
                    for substitute in item.substitutes or []
                    if substitute.is_active
                ],
                "default_warehouse_id": item.default_warehouse_id,
                "default_warehouse_name": warehouse_names.get(item.default_warehouse_id or 0, ""),
            }
        )

    product = bom.product
    product_stock = snapshot.get(bom.product_id, _empty_snapshot())
    item_shortage = sum(row["shortage_qty"] for row in rows)
    return {
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
        "version": bom.version,
        "base_qty": base,
        "planned_qty": round_qty(planned_qty),
        **_warehouse_label(db, warehouse_id),
        "product": {
            "product_id": bom.product_id,
            "product_sku": product.sku if product else "",
            "product_name": product.name if product else "",
            "product_spec": product.spec if product else "",
            "unit": product.unit if product else "",
            "stock": product_stock,
        },
        "items": rows,
        "summary": {
            "item_count": len(rows),
            "shortage_count": sum(1 for row in rows if row["shortage_qty"] > 0),
            "total_theoretical_qty": round_qty(sum(row["theoretical_qty"] for row in rows)),
            "total_shortage_qty": round_qty(item_shortage),
            "stock_updated_at": product_stock.get("updated_at"),
        },
        "generated_at": datetime.now(),
    }


def bom_stock_tree_payload(
    db: Session,
    bom: BillOfMaterials,
    planned_qty: float = 1.0,
    warehouse_id: Optional[int] = None,
) -> dict:
    """多级 BOM 逐层库存展开：每层单独一行，禁止把不同层级需求合并。"""
    warnings: List[str] = []
    rows: List[dict] = []
    product_cache: Dict[int, Optional[Product]] = {}
    bom_cache: Dict[int, Optional[BillOfMaterials]] = {}

    def _product(pid: int) -> Optional[Product]:
        if pid not in product_cache:
            product_cache[pid] = db.get(Product, pid)
        return product_cache[pid]

    def _bom(pid: int) -> Optional[BillOfMaterials]:
        if pid not in bom_cache:
            bom_cache[pid] = mrp.active_bom(db, pid)
        return bom_cache[pid]

    def walk(product_id: int, need: float, level: int, parent_id: Optional[int], path: List[int]) -> None:
        if len(rows) >= MAX_TREE_NODES:
            warnings.append(f"展开行数超过 {MAX_TREE_NODES} 行，已停止继续展开")
            return
        if product_id in path:
            warnings.append(f"BOM 存在循环引用（商品 {product_id}），已停止展开该分支")
            return
        if level > mrp.MAX_BOM_DEPTH:
            warnings.append(f"BOM 层级超过 {mrp.MAX_BOM_DEPTH} 层，已停止继续展开")
            return
        product = _product(product_id)
        child_bom = bom if level == 0 else _bom(product_id)
        has_bom = bool(child_bom and child_bom.items)
        rows.append(
            {
                "level": level,
                "parent_product_id": parent_id,
                "product_id": product_id,
                "product_sku": product.sku if product else "",
                "product_name": product.name if product else "",
                "product_spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "required_qty": round_qty(need),
                "has_bom": has_bom,
                "bom_no": child_bom.bom_no if child_bom else "",
                "bom_version": child_bom.version if child_bom else "",
            }
        )
        if not has_bom:
            return
        base = float(child_bom.base_qty or 1) or 1.0
        for item in child_bom.items:
            child = item.product or _product(item.product_id)
            factor = _unit_factor(db, child, item.unit)
            child_need = round_qty(
                float(need)
                * float(item.quantity or 0)
                * factor
                / base
                * (1 + float(item.loss_rate or 0))
            )
            if child_need <= 0:
                continue
            walk(item.product_id, child_need, level + 1, product_id, path + [product_id])

    walk(bom.product_id, planned_qty, 0, None, [])

    snapshot = stock_snapshot(db, [row["product_id"] for row in rows], warehouse_id)
    levels: Dict[int, dict] = {}
    for row in rows:
        stock = snapshot.get(row["product_id"], _empty_snapshot())
        required = row["required_qty"]
        available = max(stock["available_qty"], 0)
        shortage = round_qty(max(required - available, 0))
        row.update(
            {
                "stock": stock,
                "actual_qty": stock["actual_qty"],
                "available_qty": stock["available_qty"],
                "reserved_qty": stock["reserved_qty"],
                "frozen_qty": stock["frozen_qty"],
                "shortage_qty": shortage,
                "stock_status": _status(shortage, stock["actual_qty"]),
                "warehouses": stock["warehouses"],
            }
        )
        bucket = levels.setdefault(
            row["level"],
            {
                "level": row["level"],
                "item_count": 0,
                "required_qty": 0.0,
                "available_qty": 0.0,
                "shortage_qty": 0.0,
                "shortage_count": 0,
            },
        )
        bucket["item_count"] += 1
        bucket["required_qty"] = round_qty(bucket["required_qty"] + required)
        bucket["available_qty"] = round_qty(bucket["available_qty"] + available)
        bucket["shortage_qty"] = round_qty(bucket["shortage_qty"] + shortage)
        if shortage > 0:
            bucket["shortage_count"] += 1

    return {
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
        "version": bom.version,
        "planned_qty": round_qty(planned_qty),
        **_warehouse_label(db, warehouse_id),
        "rows": rows,
        "level_summary": [levels[key] for key in sorted(levels)],
        "warnings": warnings,
        "generated_at": datetime.now(),
    }


def bom_requirement_payload(
    db: Session,
    bom: BillOfMaterials,
    planned_qty: float = 1.0,
    warehouse_id: Optional[int] = None,
) -> dict:
    """生产需求测算：复用 MRP 展开引擎，给出理论需求、可用、缺口与建议采购。"""
    if planned_qty <= 0:
        raise ValueError("计划生产数量必须大于 0")
    exploded = mrp.explode(db, bom.product_id, float(planned_qty))
    items = exploded.get("items", [])
    ids = [row["product_id"] for row in items]
    context = mrp.stock_context(db, ids) if ids else {}
    snapshot = stock_snapshot(db, ids, warehouse_id) if warehouse_id and ids else {}
    products = (
        {row.id: row for row in db.scalars(select(Product).where(Product.id.in_(ids))).all()}
        if ids
        else {}
    )

    rows: List[dict] = []
    for item in items:
        pid = item["product_id"]
        ctx = context.get(pid, {})
        stock = snapshot.get(pid, _empty_snapshot()) if warehouse_id else _empty_snapshot()
        actual = stock["actual_qty"] if warehouse_id else int(ctx.get("actual_qty", 0))
        available = stock["available_qty"] if warehouse_id else int(ctx.get("available_qty", 0))
        reserved = stock["reserved_qty"] if warehouse_id else int(ctx.get("reserved_qty", 0))
        frozen = stock["frozen_qty"] if warehouse_id else int(ctx.get("frozen_qty", 0))
        pending_in = int(ctx.get("pending_in_qty", 0))
        in_transit = int(ctx.get("in_transit_qty", 0))
        product = products.get(pid)
        required = round_qty(item["required_qty"])
        shortage = round_qty(max(required - max(available, 0), 0))
        rows.append(
            {
                "product_id": pid,
                "product_sku": item.get("product_sku", ""),
                "product_name": item.get("product_name", ""),
                "product_spec": product.spec if product else "",
                "unit": item.get("unit", ""),
                "level": item.get("level", 1),
                "bom_no": item.get("bom_no", ""),
                "required_qty": required,
                "issued_qty": 0,
                "remaining_qty": required,
                "actual_qty": actual,
                "available_qty": available,
                "reserved_qty": reserved,
                "frozen_qty": frozen,
                "pending_in_qty": pending_in,
                "in_transit_qty": in_transit,
                "shortage_qty": shortage,
                "substitutes": item.get("substitutes", []),
                "suggested_purchase_qty": 0.0,
                "stock_status": _status(shortage, actual),
                "explain": (
                    f"理论需求 {required}（计划 {round_qty(planned_qty)} × BOM 用量，含损耗）；"
                    f"可用 {available} = 实际 {actual} − 预留 {reserved} − 冻结 {frozen}；"
                    f"缺口 {shortage}"
                ),
            }
        )

    # 替代料覆盖：缺口先由替代料可用量顶替，剩余缺口再扣待入/在途得到建议采购量
    mrp.substitute_coverage(db, rows, shortage_key="shortage_qty")
    for row in rows:
        remaining = row["substitute_remaining_shortage_qty"]
        row["suggested_purchase_qty"] = round_qty(
            max(remaining - row["pending_in_qty"] - row["in_transit_qty"], 0)
        )
        if row["substitute_covered_qty"] > 0:
            row["explain"] = (
                f"{row['explain']}；替代料可覆盖 {row['substitute_covered_qty']}，"
                f"剩余缺口 {remaining}"
            )
        row["explain"] = (
            f"{row['explain']}；扣除待入 {row['pending_in_qty']} 与在途 "
            f"{row['in_transit_qty']} 后建议采购 {row['suggested_purchase_qty']}"
        )

    rows.sort(key=lambda row: (row["level"], row["product_id"]))
    shortage_list = [row for row in rows if row["substitute_remaining_shortage_qty"] > 0]
    return {
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
        "version": bom.version,
        "planned_qty": round_qty(planned_qty),
        **_warehouse_label(db, warehouse_id),
        "items": rows,
        "shortage_list": shortage_list,
        "summary": {
            "item_count": len(rows),
            "shortage_count": len(shortage_list),
            "total_required_qty": round_qty(sum(row["required_qty"] for row in rows)),
            "total_shortage_qty": round_qty(sum(row["shortage_qty"] for row in rows)),
            "total_substitute_covered_qty": round_qty(
                sum(row["substitute_covered_qty"] for row in rows)
            ),
            "total_remaining_shortage_qty": round_qty(
                sum(row["substitute_remaining_shortage_qty"] for row in rows)
            ),
            "total_suggested_purchase_qty": round_qty(
                sum(row["suggested_purchase_qty"] for row in rows)
            ),
        },
        "warnings": exploded.get("warnings", []),
        "generated_at": datetime.now(),
    }
