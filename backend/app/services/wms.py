"""高级 WMS 服务：库存状态分类、波次拣货、拣货复核、指定批次出库。

设计约束（对应任务书 §8）：

1. 只读分类不新增余额表：待检、冻结、不合格、已分配、在途、报废都从真实单据
   与库存行派生，避免再维护一份「状态库存」而与实际库存漂移；
2. 待检与冻结分开报：IQC hold 模式的待检冻结仍写在 StockBalance.frozen_qty 上
   （这是可用量的强制口径），但状态报表把它归到「待检库存」，
   剩余部分才是「冻结库存」，两者不再混为同一个业务状态；
3. 所有库存变动只走 services.stock.apply_stock_change，波次出库、指定批次出库
   都不允许直接改 StockBalance.quantity；
4. 波次出库以状态机保证幂等：只有 verified → posted 一次，重复提交直接拒绝。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..db_tx import advisory_xact_lock
from ..models import (
    NcrDisposition,
    NonConformanceReport,
    OutboundItem,
    OutboundOrder,
    Product,
    QualityInspection,
    StockBalance,
    WavePickLine,
    WavePickTask,
    Warehouse,
)
from . import inventory_center, reservation, stock as stock_service, transfer

WAVE_STATUS_TEXT = {
    "picking": "拣货中",
    "picked": "拣货完成",
    "verified": "复核完成",
    "posted": "已出库",
    "cancelled": "已取消",
}

OPEN_NCR_STATUS = ("open", "processing")


def _group_sum(db: Session, stmt) -> Dict[int, int]:
    return {int(pid): int(qty or 0) for pid, qty in db.execute(stmt).all() if pid}


def pending_inspection_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """待检数量：hold 模式下 IQC 未出结果而冻结在该批次上的数量。"""
    stmt = (
        select(QualityInspection.product_id, func.sum(QualityInspection.hold_qty))
        .where(QualityInspection.hold_qty > 0)
        .group_by(QualityInspection.product_id)
    )
    if product_ids:
        stmt = stmt.where(QualityInspection.product_id.in_(set(product_ids)))
    return _group_sum(db, stmt)


def unqualified_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """不合格库存：未关闭 NCR 的剩余隔离数量。"""
    stmt = (
        select(NonConformanceReport.product_id, func.sum(NonConformanceReport.remaining_qty))
        .where(NonConformanceReport.status.in_(OPEN_NCR_STATUS))
        .where(NonConformanceReport.remaining_qty > 0)
        .group_by(NonConformanceReport.product_id)
    )
    if product_ids:
        stmt = stmt.where(NonConformanceReport.product_id.in_(set(product_ids)))
    return _group_sum(db, stmt)


def scrapped_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """报废数量：NCR 处置方式为报废的累计数量。"""
    stmt = (
        select(NonConformanceReport.product_id, func.sum(NcrDisposition.qty))
        .join(NcrDisposition, NcrDisposition.ncr_id == NonConformanceReport.id)
        .where(NcrDisposition.method == "scrap")
        .group_by(NonConformanceReport.product_id)
    )
    if product_ids:
        stmt = stmt.where(NonConformanceReport.product_id.in_(set(product_ids)))
    return _group_sum(db, stmt)


def allocated_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """已分配数量：待发货出库单上已开单未出库的数量。"""
    stmt = (
        select(OutboundItem.product_id, func.sum(OutboundItem.quantity))
        .join(OutboundOrder, OutboundOrder.id == OutboundItem.outbound_id)
        .where(OutboundOrder.status == "draft")
        .group_by(OutboundItem.product_id)
    )
    if product_ids:
        stmt = stmt.where(OutboundItem.product_id.in_(set(product_ids)))
    return _group_sum(db, stmt)


def stock_status(
    db: Session,
    *,
    keyword: str = "",
    warehouse_id: Optional[int] = None,
    product_id: Optional[int] = None,
    product_type: str = "",
    include_empty: bool = False,
    limit: int = 500,
) -> dict:
    """按商品输出九类库存状态口径，并给出合计行。"""
    stmt = select(Product)
    if product_id:
        stmt = stmt.where(Product.id == product_id)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(Product.sku.like(like), Product.name.like(like), Product.barcode.like(like))
        )
    if product_type:
        stmt = stmt.where(Product.product_type == product_type)
    products = db.scalars(stmt.order_by(Product.id).limit(limit)).all()
    if not products:
        return {"items": [], "totals": _empty_totals(), "warehouse_id": warehouse_id}

    ids = [p.id for p in products]
    actual = inventory_center.actual_map(db, ids)
    frozen_total = inventory_center.frozen_map(db, ids)
    reserved = reservation.reserved_map(db, ids)
    pending_in = inventory_center.pending_in_map(db, ids)
    in_transit = transfer.in_transit_map(db)
    pending_qc = pending_inspection_map(db, ids)
    unqualified = unqualified_map(db, ids)
    scrapped = scrapped_map(db, ids)
    allocated = allocated_map(db, ids)

    if warehouse_id:
        # 指定仓库时现存量/冻结按仓库重算，其余单据口径保持商品级
        rows = db.execute(
            select(
                StockBalance.product_id,
                func.sum(StockBalance.quantity),
                func.sum(StockBalance.frozen_qty),
            )
            .where(StockBalance.product_id.in_(ids))
            .where(StockBalance.warehouse_id == warehouse_id)
            .group_by(StockBalance.product_id)
        ).all()
        actual = {int(pid): int(qty or 0) for pid, qty, _frozen in rows}
        frozen_total = {int(pid): int(frozen or 0) for pid, _qty, frozen in rows}

    items: List[dict] = []
    for product in products:
        on_hand = int(actual.get(product.id, 0))
        frozen_all = int(frozen_total.get(product.id, 0))
        pending = min(int(pending_qc.get(product.id, 0)), frozen_all)
        business_frozen = max(frozen_all - pending, 0)
        reserved_qty = int(reserved.get(product.id, 0))
        allocated_qty = int(allocated.get(product.id, 0))
        available = on_hand - frozen_all - reserved_qty
        if not include_empty and not any(
            [on_hand, frozen_all, reserved_qty, pending, allocated_qty]
        ):
            continue
        items.append(
            {
                "product_id": product.id,
                "sku": product.sku,
                "name": product.name,
                "category": product.category,
                "product_type": product.product_type,
                "unit": product.unit,
                "batch_managed": bool(product.batch_managed),
                "serial_managed": bool(product.serial_managed),
                "on_hand_qty": on_hand,
                "available_qty": available,
                "reserved_qty": reserved_qty,
                "pending_inspection_qty": pending,
                "frozen_qty": business_frozen,
                "unqualified_qty": int(unqualified.get(product.id, 0)),
                "allocated_qty": allocated_qty,
                "in_transit_qty": int(in_transit.get(product.id, 0)),
                "pending_inbound_qty": int(pending_in.get(product.id, 0)),
                "scrapped_qty": int(scrapped.get(product.id, 0)),
            }
        )

    totals = _empty_totals()
    for row in items:
        for key in totals:
            totals[key] += int(row.get(key, 0))
    return {"items": items, "totals": totals, "warehouse_id": warehouse_id}


def _empty_totals() -> dict:
    return {
        "on_hand_qty": 0,
        "available_qty": 0,
        "reserved_qty": 0,
        "pending_inspection_qty": 0,
        "frozen_qty": 0,
        "unqualified_qty": 0,
        "allocated_qty": 0,
        "in_transit_qty": 0,
        "pending_inbound_qty": 0,
        "scrapped_qty": 0,
    }


def _available_of(balance: StockBalance) -> int:
    return int(balance.quantity or 0) - int(balance.frozen_qty or 0)


def _candidate_balances(
    db: Session, product_id: int, warehouse_id: int, strategy: str
) -> List[StockBalance]:
    order = (
        [StockBalance.id]
        if strategy == "fifo"
        else [
            StockBalance.batch_no == "",
            StockBalance.expiry_date.is_(None),
            StockBalance.expiry_date,
            StockBalance.id,
        ]
    )
    return db.scalars(
        select(StockBalance)
        .where(StockBalance.product_id == product_id)
        .where(StockBalance.warehouse_id == warehouse_id)
        .where(StockBalance.quantity > StockBalance.frozen_qty)
        .order_by(*order)
    ).all()


def _allocate(
    db: Session,
    product_id: int,
    warehouse_id: int,
    quantity: int,
    strategy: str,
    taken: Optional[Dict[int, int]] = None,
) -> List[tuple]:
    """按 FIFO/FEFO 在指定仓库内分配批次，返回 [(balance, 数量)]。

    taken 记录同一波次内已被前面明细占用的数量，避免多行重复分配同一笔库存。
    """
    taken = taken if taken is not None else {}
    rows = _candidate_balances(db, product_id, warehouse_id, strategy)
    total = sum(max(_available_of(row) - int(taken.get(row.id, 0)), 0) for row in rows)
    if total < quantity:
        product = db.get(Product, product_id)
        name = product.name if product else str(product_id)
        raise HTTPException(
            status_code=400,
            detail=f"「{name}」可用库存 {total} 不足，无法分配 {quantity}",
        )
    result: List[tuple] = []
    remaining = quantity
    for row in rows:
        if remaining <= 0:
            break
        take = min(max(_available_of(row) - int(taken.get(row.id, 0)), 0), remaining)
        if take <= 0:
            continue
        result.append((row, take))
        taken[row.id] = int(taken.get(row.id, 0)) + take
        remaining -= take
    return result


def _resolve_line_balance(
    db: Session,
    product_id: int,
    warehouse_id: int,
    quantity: int,
    *,
    batch_no: str = "",
    location_id: Optional[int] = None,
) -> StockBalance:
    """指定批次（可选库位）定位库存行：必须精确命中且未被冻结。"""
    stmt = select(StockBalance).where(StockBalance.product_id == product_id)
    stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    stmt = stmt.where(StockBalance.batch_no == (batch_no or ""))
    if location_id:
        stmt = stmt.where(StockBalance.location_id == location_id)
    rows = db.scalars(stmt.order_by(StockBalance.expiry_date, StockBalance.id)).all()
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"仓库 {warehouse_id} 下没有批次「{batch_no or '无批次'}」的库存行",
        )
    available = sum(_available_of(row) for row in rows)
    if available < quantity:
        raise HTTPException(
            status_code=400,
            detail=f"批次「{batch_no or '无批次'}」可用库存 {available} 不足，需要 {quantity}",
        )
    return rows[0]


def _next_wave_no(db: Session) -> str:
    prefix = "WV"
    stamp = datetime.now().strftime("%Y%m%d")
    advisory_xact_lock(db, f"docno:wave_pick_tasks:wave_no:{stamp}")
    count = db.scalar(
        select(func.count(WavePickTask.id)).where(WavePickTask.wave_no.like(f"{prefix}{stamp}%"))
    ) or 0
    return f"{prefix}{stamp}{count + 1:04d}"


def create_wave(
    db: Session,
    *,
    warehouse_id: int,
    outbound_ids: Optional[Iterable[int]] = None,
    lines: Optional[List[dict]] = None,
    strategy: str = "fefo",
    username: str = "",
    remark: str = "",
) -> WavePickTask:
    """创建波次：可由待发货出库单合并，也可手工指定批次（指定批次出库）。"""
    strategy = (strategy or "fefo").strip().lower()
    if strategy not in ("fefo", "fifo", "manual"):
        raise HTTPException(status_code=400, detail="不支持的拣货策略")
    warehouse = db.get(Warehouse, warehouse_id)
    if not warehouse:
        raise HTTPException(status_code=404, detail="仓库不存在")
    if not warehouse.is_active:
        raise HTTPException(status_code=400, detail=f"仓库「{warehouse.name}」已停用")

    wave = WavePickTask(
        wave_no=_next_wave_no(db),
        warehouse_id=warehouse_id,
        strategy=strategy,
        source="outbound" if outbound_ids else "manual",
        remark=remark,
        created_by=username,
    )
    db.add(wave)
    db.flush()

    plan: List[dict] = []
    manual_batches = {int(row.get("product_id") or 0): row for row in (lines or []) if row.get("product_id")}

    if outbound_ids:
        orders = db.scalars(
            select(OutboundOrder)
            .options(selectinload(OutboundOrder.items))
            .where(OutboundOrder.id.in_(list(outbound_ids)))
        ).all()
        if len(orders) != len(set(outbound_ids)):
            missing = set(outbound_ids) - {order.id for order in orders}
            raise HTTPException(status_code=404, detail=f"出库单不存在：{sorted(missing)}")
        for order in orders:
            if order.status != "draft":
                raise HTTPException(
                    status_code=400,
                    detail=f"出库单 {order.outbound_no} 不是待发货状态，不能加入波次",
                )
            for item in order.items:
                override = manual_batches.get(item.product_id)
                plan.append(
                    {
                        "product_id": item.product_id,
                        "quantity": int(item.quantity or 0),
                        "outbound_id": order.id,
                        "outbound_item_id": item.id,
                        "batch_no": (override or {}).get("batch_no", ""),
                    }
                )
    else:
        for row in lines or []:
            product_id = int(row.get("product_id") or 0)
            quantity = int(row.get("quantity") or 0)
            if product_id <= 0 or quantity <= 0:
                raise HTTPException(status_code=400, detail="拣货明细必须包含商品与正数量")
            if not db.get(Product, product_id):
                raise HTTPException(status_code=404, detail=f"商品不存在：{product_id}")
            plan.append(
                {
                    "product_id": product_id,
                    "quantity": quantity,
                    "outbound_id": row.get("outbound_id"),
                    "outbound_item_id": row.get("outbound_item_id"),
                    "batch_no": row.get("batch_no", ""),
                    "location_id": row.get("location_id"),
                }
            )

    if not plan:
        raise HTTPException(status_code=400, detail="波次没有可拣货明细")

    taken: Dict[int, int] = {}
    for row in plan:
        product_id = int(row["product_id"])
        need = int(row["quantity"])
        if row.get("batch_no") or row.get("location_id"):
            balance = _resolve_line_balance(
                db,
                product_id,
                warehouse_id,
                need,
                batch_no=row.get("batch_no", ""),
                location_id=row.get("location_id"),
            )
            picked = [(balance, need)]
        else:
            picked = _allocate(
                db,
                product_id,
                warehouse_id,
                need,
                "fifo" if strategy == "fifo" else "fefo",
                taken,
            )
        for balance, take in picked:
            wave.lines.append(
                WavePickLine(
                    product_id=product_id,
                    warehouse_id=balance.warehouse_id,
                    location_id=balance.location_id,
                    batch_no=balance.batch_no or "",
                    expiry_date=balance.expiry_date,
                    quantity=take,
                    outbound_id=row.get("outbound_id"),
                    outbound_item_id=row.get("outbound_item_id"),
                )
            )

    wave.total_lines = len(wave.lines)
    wave.total_qty = sum(int(line.quantity) for line in wave.lines)
    db.flush()
    return wave


def _load_wave(db: Session, wave_id: int) -> WavePickTask:
    wave = db.scalar(
        select(WavePickTask).options(selectinload(WavePickTask.lines)).where(WavePickTask.id == wave_id)
    )
    if not wave:
        raise HTTPException(status_code=404, detail="波次不存在")
    return wave


def pick_scan(
    db: Session,
    wave_id: int,
    *,
    code: str,
    quantity: int = 1,
    batch_no: str = "",
) -> WavePickTask:
    """PDA/扫码拣货：按条码或 SKU 累加已拣数量，不能超过计划量。"""
    wave = _load_wave(db, wave_id)
    if wave.status != "picking":
        raise HTTPException(status_code=400, detail="只有拣货中的波次可以扫码拣货")
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="拣货数量必须大于 0")
    text = (code or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="请扫描商品条码或输入 SKU")
    product = db.scalar(select(Product).where(Product.barcode == text, Product.barcode != ""))
    if product is None:
        product = db.scalar(select(Product).where(Product.sku == text))
    if product is None:
        raise HTTPException(status_code=404, detail=f"未找到条码或 SKU 为「{text}」的商品")

    candidates = [
        line
        for line in wave.lines
        if line.product_id == product.id
        and line.status != "posted"
        and int(line.picked_qty or 0) < int(line.quantity or 0)
        and (not batch_no or line.batch_no == batch_no)
    ]
    if not candidates:
        raise HTTPException(
            status_code=400,
            detail=f"「{product.name}」不在本波次待拣明细中（或已拣满）",
        )
    line = candidates[0]
    remaining = int(line.quantity) - int(line.picked_qty or 0)
    if quantity > remaining:
        raise HTTPException(
            status_code=400,
            detail=f"「{product.name}」本行剩余可拣 {remaining}，本次扫码 {quantity}",
        )
    line.picked_qty = int(line.picked_qty or 0) + quantity
    if line.picked_qty >= int(line.quantity):
        line.status = "picked"
    wave.picked_qty = sum(int(row.picked_qty or 0) for row in wave.lines)
    if all(row.status != "pending" for row in wave.lines):
        wave.status = "picked"
    db.flush()
    return wave


def verify_wave(db: Session, wave_id: int, *, username: str = "") -> WavePickTask:
    """拣货复核：所有明细必须拣满，复核后才允许出库。"""
    wave = _load_wave(db, wave_id)
    if wave.status == "verified":
        return wave
    if wave.status != "picked":
        raise HTTPException(status_code=400, detail="只有拣货完成的波次可以复核")
    short = [
        f"{line.product.name if line.product else line.product_id} 批次「{line.batch_no or '无'}」"
        f" 计划 {line.quantity} 已拣 {line.picked_qty}"
        for line in wave.lines
        if int(line.picked_qty or 0) < int(line.quantity or 0)
    ]
    if short:
        raise HTTPException(status_code=400, detail="存在未拣满明细：" + "；".join(short))
    wave.status = "verified"
    wave.verified_by = username
    db.flush()
    return wave


def post_wave(db: Session, wave_id: int, *, username: str = "") -> WavePickTask:
    """复核后出库：逐行调用统一库存服务扣减，重复提交与库存不足都会失败。"""
    wave = _load_wave(db, wave_id)
    if wave.status == "posted":
        raise HTTPException(status_code=400, detail="该波次已出库，不能重复提交")
    if wave.status != "verified":
        raise HTTPException(status_code=400, detail="波次必须先拣货并复核完成才能出库")

    for line in wave.lines:
        product = db.get(Product, line.product_id)
        if product is None:
            raise HTTPException(status_code=404, detail=f"商品不存在：{line.product_id}")
        stock_service.apply_stock_change(
            db,
            product,
            "out",
            int(line.picked_qty or 0),
            warehouse_id=line.warehouse_id,
            location_id=line.location_id,
            batch_no=line.batch_no,
            reason=f"波次拣货出库 {wave.wave_no}",
            biz_type="波次拣货出库",
            ref_no=wave.wave_no,
            username=username,
        )
        line.posted_qty = int(line.picked_qty or 0)
        line.status = "posted"
    wave.status = "posted"
    wave.posted_at = datetime.now()
    db.flush()
    return wave


def cancel_wave(db: Session, wave_id: int, *, reason: str = "") -> WavePickTask:
    wave = _load_wave(db, wave_id)
    if wave.status == "posted":
        raise HTTPException(status_code=400, detail="已出库的波次不能取消，请走退货流程")
    if wave.status == "cancelled":
        raise HTTPException(status_code=400, detail="波次已取消")
    wave.status = "cancelled"
    if reason:
        wave.remark = f"{wave.remark + '；' if wave.remark else ''}取消原因：{reason}"
    db.flush()
    return wave


def issue_by_batch(
    db: Session,
    *,
    product_id: int,
    quantity: int,
    warehouse_id: int,
    location_id: Optional[int] = None,
    batch_no: str = "",
    reason: str = "",
    username: str = "",
) -> dict:
    """指定批次出库：必须命中指定批次，不允许退化成任意批次扣减。"""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="出库数量必须大于 0")
    if not batch_no:
        raise HTTPException(status_code=400, detail="指定批次出库必须填写批次号")
    if not reason.strip():
        raise HTTPException(status_code=400, detail="指定批次出库必须填写原因")
    _resolve_line_balance(
        db, product_id, warehouse_id, quantity, batch_no=batch_no, location_id=location_id
    )
    return stock_service.apply_stock_change(
        db,
        product,
        "out",
        quantity,
        warehouse_id=warehouse_id,
        location_id=location_id,
        batch_no=batch_no,
        reason=reason,
        biz_type="指定批次出库",
        username=username,
    )


def serialize_wave(wave: WavePickTask, *, with_lines: bool = True) -> dict:
    data = {
        "id": wave.id,
        "wave_no": wave.wave_no,
        "warehouse_id": wave.warehouse_id,
        "warehouse_name": wave.warehouse.name if getattr(wave, "warehouse", None) else "",
        "status": wave.status,
        "status_text": WAVE_STATUS_TEXT.get(wave.status, wave.status),
        "strategy": wave.strategy,
        "source": wave.source,
        "total_lines": wave.total_lines,
        "total_qty": wave.total_qty,
        "picked_qty": wave.picked_qty,
        "verified_by": wave.verified_by,
        "posted_at": wave.posted_at,
        "remark": wave.remark,
        "created_by": wave.created_by,
        "created_at": wave.created_at,
    }
    if with_lines:
        data["lines"] = [
            {
                "id": line.id,
                "product_id": line.product_id,
                "sku": line.product.sku if getattr(line, "product", None) else "",
                "name": line.product.name if getattr(line, "product", None) else "",
                "unit": line.product.unit if getattr(line, "product", None) else "",
                "warehouse_id": line.warehouse_id,
                "location_id": line.location_id,
                "location_code": line.location.code if getattr(line, "location", None) else "",
                "batch_no": line.batch_no,
                "expiry_date": line.expiry_date,
                "quantity": line.quantity,
                "picked_qty": line.picked_qty,
                "posted_qty": line.posted_qty,
                "status": line.status,
                "outbound_id": line.outbound_id,
            }
            for line in wave.lines
        ]
    return data
