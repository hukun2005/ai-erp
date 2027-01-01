"""库存服务：按仓库/库位维护现存量，并统一写入库存流水台账。

所有会改变库存的动作（手工出入库、采购入库、销售出库、单据撤销）都应走这里，
保证 StockBalance（库位余额）、Product.stock_qty（商品总库存）与 StockLog（流水）三者一致。
"""
from __future__ import annotations
from typing import List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from ..models import Product, StockBalance, StockLog, StorageLocation, Warehouse

CHANGE_TYPE_NAMES = {"in": "入库", "out": "出库", "check": "盘点"}


def lock_product_rows(db: Session, product_ids) -> None:
    """按商品 ID 固定顺序取得库存写锁，防止同商品余额的并发读改写丢更新。

    PostgreSQL 使用 SELECT ... FOR UPDATE 取得真实行级排他锁，按 id 升序加锁；
    SQLite 没有 SELECT FOR UPDATE，用不改变业务字段的 UPDATE 取得数据库写锁。
    锁随调用方事务提交或回滚释放。
    """
    ids = sorted({int(value) for value in product_ids})
    if not ids:
        return
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            select(Product.id)
            .where(Product.id.in_(ids))
            .order_by(Product.id)
            .with_for_update()
        ).all()
        return
    for product_id in ids:
        db.execute(
            text("UPDATE products SET stock_qty = stock_qty WHERE id = :product_id"),
            {"product_id": product_id},
        )


def physical_available_map(db: Session, product_ids) -> dict[int, int]:
    """返回各商品未被冻结的实物库存合计。

    有库存余额行时以 StockBalance（quantity - frozen_qty）为准；仅在没有余额行的
    旧测试/历史数据中回退到 Product.stock_qty，避免把总库存当作可用库存。
    """
    ids = sorted({int(value) for value in product_ids})
    if not ids:
        return {}
    rows = db.execute(
        select(
            StockBalance.product_id,
            func.coalesce(func.sum(StockBalance.quantity), 0),
            func.coalesce(func.sum(StockBalance.frozen_qty), 0),
        )
        .where(StockBalance.product_id.in_(ids))
        .group_by(StockBalance.product_id)
    ).all()
    totals = {int(row[0]): max(int(row[1] or 0) - int(row[2] or 0), 0) for row in rows}
    result: dict[int, int] = {}
    for product_id in ids:
        if product_id in totals:
            result[product_id] = totals[product_id]
            continue
        product = db.get(Product, product_id)
        result[product_id] = int(product.stock_qty or 0) if product is not None else 0
    return result


def default_warehouse(db: Session) -> Warehouse:
    """取默认仓库；没有显式默认时退回第一个启用仓库。"""
    warehouse = db.scalar(
        select(Warehouse).where(Warehouse.is_active == True).order_by(  # noqa: E712
            Warehouse.is_default.desc(), Warehouse.id
        )
    )
    if not warehouse:
        raise HTTPException(status_code=400, detail="系统尚未配置可用仓库，请先在仓库管理中新增仓库")
    return warehouse


def default_location(db: Session, warehouse: Warehouse) -> StorageLocation:
    location = db.scalar(
        select(StorageLocation)
        .where(StorageLocation.warehouse_id == warehouse.id)
        .where(StorageLocation.is_active == True)  # noqa: E712
        .order_by(StorageLocation.id)
    )
    if not location:
        raise HTTPException(
            status_code=400, detail=f"仓库「{warehouse.name}」尚未配置库位，请先新增库位"
        )
    return location


def resolve_target(
    db: Session, warehouse_id: Optional[int], location_id: Optional[int]
) -> Tuple[Warehouse, StorageLocation]:
    """校验并解析目标仓库/库位；未指定时落到默认仓库的第一个库位。"""
    if warehouse_id:
        warehouse = db.get(Warehouse, warehouse_id)
        if not warehouse:
            raise HTTPException(status_code=404, detail="仓库不存在")
        if not warehouse.is_active:
            raise HTTPException(status_code=400, detail=f"仓库「{warehouse.name}」已停用")
    else:
        warehouse = default_warehouse(db)

    if location_id:
        location = db.get(StorageLocation, location_id)
        if not location:
            raise HTTPException(status_code=404, detail="库位不存在")
        if location.warehouse_id != warehouse.id:
            raise HTTPException(status_code=400, detail="库位不属于所选仓库")
        if not location.is_active:
            raise HTTPException(status_code=400, detail=f"库位「{location.code}」已停用")
    else:
        location = default_location(db, warehouse)
    return warehouse, location


def _balance(
    db: Session, product_id: int, warehouse_id: int, location_id: int, batch_no: str = ""
) -> Optional[StockBalance]:
    return db.scalar(
        select(StockBalance)
        .where(StockBalance.product_id == product_id)
        .where(StockBalance.warehouse_id == warehouse_id)
        .where(StockBalance.location_id == location_id)
        .where(StockBalance.batch_no == (batch_no or ""))
    )


def batch_available(
    db: Session, product_id: int, warehouse_id: Optional[int] = None, location_id: Optional[int] = None
) -> int:
    """某库位（或全仓）的现存量合计，跨批次汇总。"""
    stmt = select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
        StockBalance.product_id == product_id
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    if location_id:
        stmt = stmt.where(StockBalance.location_id == location_id)
    return int(db.scalar(stmt) or 0)


def sync_product_stock(db: Session, product: Product) -> int:
    """把商品的库位余额汇总回写到商品总库存，返回汇总值。"""
    db.flush()  # 先落库，保证汇总包含本次余额变更
    total = db.scalar(
        select(func.sum(StockBalance.quantity)).where(StockBalance.product_id == product.id)
    ) or 0
    product.stock_qty = int(total)
    return product.stock_qty


def apply_stock_change(
    db: Session,
    product: Product,
    change_type: str,
    quantity: int,
    *,
    warehouse_id: Optional[int] = None,
    location_id: Optional[int] = None,
    batch_no: str = "",
    expiry_date=None,
    reason: str = "",
    biz_type: str = "手工出入库",
    ref_no: str = "",
    username: str = "",
    unit_cost: Optional[float] = None,
) -> dict:
    """在指定库位/批次上入/出库或盘点，写入流水并同步商品总库存。

    change_type: in=增加 quantity；out=减少 quantity；check=把该库位库存盘点为 quantity。
    盘点不带批次时按库位合计口径比较，差异落在默认批次（空批次）上。
    返回 change_qty / stock_before / stock_after。
    """
    if change_type not in CHANGE_TYPE_NAMES:
        raise HTTPException(status_code=400, detail="不支持的调整类型")
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="数量必须大于 0")

    # 先取得商品级库存写锁，再读取余额。否则两个入库事务都读到同一旧值后各自
    # 写入绝对值，后提交者会覆盖前者的增量（100+50+50 最终只到 150）。
    lock_product_rows(db, [product.id])
    warehouse, location = resolve_target(db, warehouse_id, location_id)
    batch = (batch_no or "").strip()[:60]

    if change_type == "check" and not batch:
        return _check_location_total(
            db,
            product,
            warehouse,
            location,
            quantity,
            reason=reason,
            biz_type=biz_type,
            ref_no=ref_no,
            username=username,
        )

    balance = _balance(db, product.id, warehouse.id, location.id, batch)

    if change_type == "check":
        before_total = batch_available(db, product.id, warehouse.id, location.id)
        delta = quantity - before_total
        before = before_total
        if delta == 0:
            raise HTTPException(status_code=400, detail="盘点数量与该库位当前库存一致，无需调整")
    else:
        before = balance.quantity if balance else 0
        frozen = int(balance.frozen_qty or 0) if balance else 0
        delta = quantity if change_type == "in" else -quantity
        if delta < 0 and before - frozen + delta < 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"库存不足：{warehouse.name} / {location.code}"
                    f"{' 批次 ' + batch if batch else ''} 现存 {before}，"
                    f"冻结 {frozen}，可用 {before - frozen}，需出库 {quantity}"
                ),
            )

    after = before + delta
    if balance is None:
        balance = StockBalance(
            product_id=product.id,
            warehouse_id=warehouse.id,
            location_id=location.id,
            batch_no=batch,
            expiry_date=expiry_date,
            quantity=0,
        )
        db.add(balance)
    # 已有批次补效期：批次号相同视为同一批，效期以最新入库为准
    if expiry_date is not None:
        balance.expiry_date = expiry_date
    if change_type == "out":
        # 出库用原子条件更新，防止并发超卖：行数不符说明库存已被其他单据占用
        updated = db.execute(
            update(StockBalance)
            .where(StockBalance.id == balance.id)
            .where(StockBalance.quantity - StockBalance.frozen_qty >= quantity)
            .values(quantity=StockBalance.quantity - quantity)
        )
        if updated.rowcount == 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"库存不足：{warehouse.name} / {location.code}"
                    f"{' 批次 ' + batch if batch else ''} 库存已被其他单据占用，请重试"
                ),
            )
    else:
        balance.quantity = after

    if change_type == "in":
        # 记录批次成本层单价：入库给出成本价用成本价，否则退回当前均价/参考成本
        cost = unit_cost if (unit_cost is not None and unit_cost > 0) else (
            float(product.avg_cost or 0.0) or float(product.cost_price or 0.0)
        )
        balance.unit_cost = round(cost, 4)

    db.add(
        StockLog(
            product_id=product.id,
            warehouse_id=warehouse.id,
            location_id=location.id,
            batch_no=batch,
            change_type=change_type,
            biz_type=biz_type,
            ref_no=ref_no or "",
            change_qty=delta,
            stock_before=before,
            stock_after=after,
            reason=reason,
            created_by=username,
        )
    )
    # 移动加权平均成本：仅入库且给出成本价时重算，出库沿用当前均价（加权口径）
    if change_type == "in" and unit_cost is not None and unit_cost > 0:
        total_before = int(product.stock_qty or 0)
        old_avg = float(product.avg_cost or 0.0)
        new_total = total_before + quantity
        if new_total > 0:
            product.avg_cost = round((total_before * old_avg + quantity * unit_cost) / new_total, 4)

    sync_product_stock(db, product)
    return {
        "product_id": product.id,
        "warehouse_id": warehouse.id,
        "warehouse_name": warehouse.name,
        "location_id": location.id,
        "location_code": location.code,
        "batch_no": batch,
        "stock_before": before,
        "stock_after": after,
        "change_qty": delta,
    }


def _check_location_total(
    db: Session,
    product: Product,
    warehouse: Warehouse,
    location: StorageLocation,
    quantity: int,
    *,
    reason: str = "",
    biz_type: str = "盘点调整",
    ref_no: str = "",
    username: str = "",
) -> dict:
    """盘点按「库位合计」口径调整：盘亏跨批次按先到期先出扣，盘盈记到空批次。"""
    before_total = batch_available(db, product.id, warehouse.id, location.id)
    delta = quantity - before_total
    if delta == 0:
        raise HTTPException(status_code=400, detail="盘点数量与该库位当前库存一致，无需调整")

    if delta > 0:
        balance = _balance(db, product.id, warehouse.id, location.id, "")
        if balance is None:
            db.add(
                StockBalance(
                    product_id=product.id,
                    warehouse_id=warehouse.id,
                    location_id=location.id,
                    batch_no="",
                    quantity=delta,
                )
            )
        else:
            balance.quantity = int(balance.quantity) + delta
        db.add(
            StockLog(
                product_id=product.id,
                warehouse_id=warehouse.id,
                location_id=location.id,
                batch_no="",
                change_type="check",
                biz_type=biz_type,
                ref_no=ref_no or "",
                change_qty=delta,
                stock_before=before_total,
                stock_after=quantity,
                reason=reason,
                created_by=username,
            )
        )
    else:
        need = -delta
        rows = db.scalars(
            select(StockBalance)
            .where(StockBalance.product_id == product.id)
            .where(StockBalance.warehouse_id == warehouse.id)
            .where(StockBalance.location_id == location.id)
            .where(StockBalance.quantity > StockBalance.frozen_qty)
            .order_by(
                StockBalance.batch_no == "",
                StockBalance.expiry_date.is_(None),
                StockBalance.expiry_date,
                StockBalance.id,
            )
        ).all()
        if sum(int(row.quantity) - int(row.frozen_qty or 0) for row in rows) < need:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"盘点调整失败：{warehouse.name} / {location.code} 可动用库存不足，"
                    "冻结数量不参与盘亏调整"
                ),
            )
        for row in rows:
            if need <= 0:
                break
            available = int(row.quantity) - int(row.frozen_qty or 0)
            take = min(available, need)
            row_before = int(row.quantity)
            row.quantity = row_before - take
            need -= take
            db.add(
                StockLog(
                    product_id=product.id,
                    warehouse_id=warehouse.id,
                    location_id=location.id,
                    batch_no=row.batch_no,
                    change_type="check",
                    biz_type=biz_type,
                    ref_no=ref_no or "",
                    change_qty=-take,
                    stock_before=row_before,
                    stock_after=row.quantity,
                    reason=reason,
                    created_by=username,
                )
            )

    sync_product_stock(db, product)
    return {
        "product_id": product.id,
        "warehouse_id": warehouse.id,
        "warehouse_name": warehouse.name,
        "location_id": location.id,
        "location_code": location.code,
        "batch_no": "",
        "stock_before": before_total,
        "stock_after": quantity,
        "change_qty": delta,
    }


def deduct_stock(
    db: Session,
    product: Product,
    quantity: int,
    *,
    reason: str = "",
    biz_type: str = "手工出库",
    ref_no: str = "",
    username: str = "",
) -> List[dict]:
    """跨库位扣减：默认仓库优先，批次按先到期先出（FEFO），逐库位写流水。"""
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="出库数量必须大于 0")

    lock_product_rows(db, [product.id])
    rows = db.execute(
        select(StockBalance, Warehouse.code, Warehouse.name, StorageLocation.code, StorageLocation.name)
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
        .where(StockBalance.product_id == product.id)
        .where(StockBalance.quantity > StockBalance.frozen_qty)
        .where(Warehouse.is_active == True)  # noqa: E712
        .where(StorageLocation.is_active == True)  # noqa: E712
        .order_by(
            Warehouse.is_default.desc(),
            Warehouse.id,
            # 有批次的先出、效期近的先出；无批次且无效期的排最后
            StockBalance.batch_no == "",
            StockBalance.expiry_date.is_(None),
            StockBalance.expiry_date,
            StockBalance.quantity.desc(),
            StockBalance.id,
        )
    ).all()

    available = sum(int(row[0].quantity) - int(row[0].frozen_qty or 0) for row in rows)
    if available < quantity:
        raise HTTPException(
            status_code=400,
            detail=f"库存不足：{product.name} 可用库存 {available}，需要 {quantity}",
        )

    results: List[dict] = []
    remaining = quantity
    for balance, wh_code, wh_name, loc_code, loc_name in rows:
        if remaining <= 0:
            break
        take = min(int(balance.quantity) - int(balance.frozen_qty or 0), remaining)
        before = balance.quantity
        # 原子条件扣减：并发下保证不超卖，行数不符说明已被其他单据占用
        updated = db.execute(
            update(StockBalance)
            .where(StockBalance.id == balance.id)
            .where(StockBalance.quantity - StockBalance.frozen_qty >= take)
            .values(quantity=StockBalance.quantity - take)
        )
        if updated.rowcount == 0:
            raise HTTPException(
                status_code=400,
                detail=f"库存不足：{product.name} 库存已被其他单据占用，请重试",
            )
        remaining -= take
        db.add(
            StockLog(
                product_id=product.id,
                warehouse_id=balance.warehouse_id,
                location_id=balance.location_id,
                batch_no=balance.batch_no,
                change_type="out",
                biz_type=biz_type,
                ref_no=ref_no or "",
                change_qty=-take,
                stock_before=before,
                stock_after=before - take,
                reason=reason,
                created_by=username,
            )
        )
        results.append(
            {
                "warehouse_id": balance.warehouse_id,
                "warehouse_name": wh_name,
                "location_id": balance.location_id,
                "location_code": loc_code,
                "location_name": loc_name,
                "batch_no": balance.batch_no,
                "change_qty": -take,
                "stock_before": before,
                "stock_after": before - take,
            }
        )
    sync_product_stock(db, product)
    return results


def compute_cogs(
    db: Session,
    product: Product,
    quantity: int,
    method: Optional[str] = None,
) -> Tuple[float, float]:
    """计算一次出库的结转成本，返回 (total_cost, unit_cost)。

    moving_average（默认）：数量 × 当前移动均价；
    fifo：按批次成本层先进先出（StockBalance.id 升序）逐层结转。
    """
    if quantity <= 0:
        return 0.0, 0.0
    if method is None:
        from .settings_service import effective_cost_method

        method = effective_cost_method(db)

    if method == "fifo":
        rows = db.scalars(
            select(StockBalance)
            .where(StockBalance.product_id == product.id)
            .where(StockBalance.quantity > 0)
            .order_by(StockBalance.id)
        ).all()
        total = 0.0
        remaining = quantity
        for row in rows:
            if remaining <= 0:
                break
            take = min(int(row.quantity), remaining)
            unit = float(row.unit_cost or 0.0)
            if unit <= 0:
                unit = float(product.avg_cost or product.cost_price or 0.0)
            total += take * unit
            remaining -= take
        return round(total, 2), round(total / quantity, 4)

    unit = float(product.avg_cost or product.cost_price or 0.0)
    return round(quantity * unit, 2), round(unit, 4)
