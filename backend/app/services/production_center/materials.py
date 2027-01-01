"""生产材料统一账本：正常领料、实际消耗、超领、损坏、报废与退料。

所有数量都要有对应业务流水；汇总字段只是台账的派生值，不能直接当成事实来源。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionDamageRecord,
    ProductionMaterial,
    ProductionMaterialAllocation,
    ProductionMaterialLedger,
    ProductionOrder,
    ProductionOverissue,
    ProductionReturnRecord,
    Product,
    StockBalance,
)
from .. import stock as stock_service
from .common import (
    REASON_LABELS,
    get_settings,
    money,
    round_qty,
)
from .mrp import available_stock
from . import traceability

LINE_EVENTS = ("issue", "overissue_issue", "return")
CONSUME_EVENTS = ("consumption", "damage", "scrap")


def append_ledger(
    db: Session,
    order: ProductionOrder,
    material: Optional[ProductionMaterial],
    event_type: str,
    quantity: float,
    *,
    unit_cost: float = 0.0,
    source: str = "normal",
    ref_type: str = "",
    ref_id: Optional[int] = None,
    ref_no: str = "",
    batch_no: str = "",
    warehouse_id: Optional[int] = None,
    location_id: Optional[int] = None,
    remark: str = "",
    username: str = "",
    idempotency_key: Optional[str] = None,
    product_id: Optional[int] = None,
    substitute_for_product_id: Optional[int] = None,
) -> ProductionMaterialLedger:
    key = (idempotency_key or "").strip()[:100] or None
    if key:
        existing = db.scalar(
            select(ProductionMaterialLedger).where(ProductionMaterialLedger.idempotency_key == key)
        )
        if existing:
            raise HTTPException(status_code=409, detail="该业务流水已登记，请勿重复提交")
    qty = round_qty(quantity)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="材料数量必须大于 0")
    row = ProductionMaterialLedger(
        production_id=order.id,
        material_id=material.id if material else None,
        product_id=product_id if product_id is not None else (material.product_id if material else 0),
        substitute_for_product_id=substitute_for_product_id,
        batch_no=(batch_no or "")[:60],
        warehouse_id=warehouse_id,
        location_id=location_id,
        event_type=event_type,
        quantity=qty,
        unit_cost=round(float(unit_cost or 0), 4),
        amount=money(qty * float(unit_cost or 0)),
        source=source,
        ref_type=ref_type,
        ref_id=ref_id,
        ref_no=(ref_no or "")[:40],
        idempotency_key=key,
        remark=(remark or "")[:200],
        created_by=username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    traceability.hook_ledger(db, row)
    return row


def ledger_rows(db: Session, production_id: int) -> List[dict]:
    rows = db.scalars(
        select(ProductionMaterialLedger)
        .where(ProductionMaterialLedger.production_id == production_id)
        .order_by(ProductionMaterialLedger.id)
    ).all()
    product_ids = {row.product_id for row in rows} | {
        row.substitute_for_product_id for row in rows if row.substitute_for_product_id
    }
    products = {
        product.id: product
        for product in db.scalars(
            select(Product).where(Product.id.in_(list(product_ids) or [0]))
        ).all()
    }
    return [
        {
            "id": row.id,
            "event_type": row.event_type,
            "product_id": row.product_id,
            "product_name": products[row.product_id].name if row.product_id in products else "",
            "product_sku": products[row.product_id].sku if row.product_id in products else "",
            "unit": products[row.product_id].unit if row.product_id in products else "",
            "substitute_for_product_id": row.substitute_for_product_id,
            "substitute_for_product_name": (
                products[row.substitute_for_product_id].name
                if row.substitute_for_product_id in products
                else ""
            ),
            "batch_no": row.batch_no,
            "warehouse_id": row.warehouse_id,
            "location_id": row.location_id,
            "quantity": round_qty(row.quantity),
            "unit_cost": round(float(row.unit_cost or 0), 4),
            "amount": money(row.amount),
            "source": row.source,
            "ref_type": row.ref_type,
            "ref_id": row.ref_id,
            "ref_no": row.ref_no,
            "remark": row.remark,
            "created_by": row.created_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def material_summary(db: Session, order: ProductionOrder) -> List[dict]:
    """工单材料账本汇总：每个原料一行，数量平衡可核对。"""
    rows: List[dict] = []
    for material in order.materials:
        product = material.product
        required = round_qty(material.required_qty)
        issued = round_qty(material.issued_qty)
        overissue_issued = round_qty(material.overissue_issued_qty)
        consumed = round_qty(material.consumed_qty)
        damaged = round_qty(material.damaged_qty)
        returned = round_qty(material.returned_qty)
        scrapped = round_qty(material.scrapped_qty)
        line_balance = round_qty(issued + overissue_issued - consumed - damaged - returned - scrapped)
        overissue_rows = db.scalars(
            select(ProductionOverissue)
            .where(ProductionOverissue.production_id == order.id)
            .where(ProductionOverissue.product_id == product.id)
            .where(ProductionOverissue.status.notin_(["rejected", "cancelled"]))
        ).all()
        apply_total = sum(float(row.apply_qty or 0) for row in overissue_rows)
        approved_total = sum(float(row.approved_qty or 0) for row in overissue_rows)
        unit_cost = float(
            material.product.avg_cost or material.product.cost_price or 0
        ) if product else 0.0
        rows.append(
            {
                "material_id": material.id,
                "product_id": material.product_id,
                "product_name": product.name if product else "",
                "product_sku": product.sku if product else "",
                "unit": product.unit if product else "",
                "required_qty": required,
                "issued_qty": issued,
                "overissue_apply_qty": round_qty(apply_total),
                "overissue_approved_qty": round_qty(approved_total),
                "overissue_issued_qty": overissue_issued,
                "consumed_qty": consumed,
                "damaged_qty": damaged,
                "scrapped_qty": scrapped,
                "returned_qty": returned,
                "line_balance": line_balance,
                "diff_qty": round_qty(issued + overissue_issued - required),
                "unit_cost": round(unit_cost, 4),
                "material_cost": money(consumed * unit_cost + damaged * unit_cost),
                "balance_ok": round(
                    issued + overissue_issued - consumed - damaged - returned - scrapped, 4
                )
                >= 0,
            }
        )
    return rows


def _material_of(order: ProductionOrder, product_id: int) -> ProductionMaterial:
    for material in order.materials:
        if material.product_id == product_id:
            return material
    raise HTTPException(status_code=400, detail="该原料不在本工单的 BOM 用料清单中")


def _ensure_integer(qty: float) -> int:
    value = round_qty(qty)
    if abs(value - round(value)) > 0.0001:
        raise HTTPException(
            status_code=400,
            detail="当前库存按整数计量，材料数量必须为整数；小数计量请先在商品档案确认单位口径",
        )
    return int(round(value))


def _available_for_others(db: Session, product_id: int, production_id: int) -> float:
    total = db.scalar(
        select(func.coalesce(func.sum(ProductionMaterialAllocation.quantity), 0))
        .where(ProductionMaterialAllocation.product_id == product_id)
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
        .where(ProductionMaterialAllocation.production_id != production_id)
    )
    return round_qty(total or 0)


def _bom_substitutes(db: Session, order: ProductionOrder, main_product_id: int) -> List[dict]:
    """取工单 BOM 或版本快照中某主料启用的替代料规则。"""
    from ...models import BillOfMaterials, ProductionOrderVersionLock

    rows: List[dict] = []
    bom = order.bom or (db.get(BillOfMaterials, order.bom_id) if order.bom_id else None)
    if bom:
        for item in bom.items:
            if item.product_id != main_product_id:
                continue
            for sub in item.substitutes or []:
                if sub.is_active:
                    rows.append(
                        {
                            "product_id": sub.product_id,
                            "usage_ratio": float(sub.usage_ratio or 1) or 1.0,
                            "priority": int(sub.priority or 100),
                        }
                    )
    lock = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    if lock and (lock.snapshot or {}).get("items"):
        for item in lock.snapshot.get("items") or []:
            if int(item.get("product_id") or 0) != main_product_id:
                continue
            for sub in item.get("substitutes") or []:
                if sub.get("is_active", True):
                    rows.append(
                        {
                            "product_id": int(sub.get("product_id") or 0),
                            "usage_ratio": float(sub.get("usage_ratio") or 1) or 1.0,
                            "priority": int(sub.get("priority") or 100),
                        }
                    )
    return rows


def _resolve_issue_target(
    db: Session, order: ProductionOrder, entry: dict, user
) -> tuple:
    """解析领料目标：主料直领，或按 BOM 替代料规则领用替代料（需审批权限）。

    返回 (主料用料行, 实际出库商品, 替代换算比例, 是否替代料)。
    """
    requested_pid = int(entry.get("product_id") or 0)
    main_pid = int(entry.get("substitute_for") or 0)
    if not main_pid:
        for material in order.materials:
            if material.product_id == requested_pid:
                return material, material.product, 1.0, False
    candidates = [main_pid] if main_pid else [m.product_id for m in order.materials]
    for candidate in candidates:
        if not candidate:
            continue
        rules = _bom_substitutes(db, order, candidate)
        rule = next((row for row in rules if row["product_id"] == requested_pid), None)
        if not rule:
            continue
        from ...permissions import user_has_permission

        if not user_has_permission(user, "production:approve"):
            raise HTTPException(
                status_code=403,
                detail="替代料领用必须符合 BOM 并经生产审批授权，请由具备生产审批权限的人员操作",
            )
        material = _material_of(order, candidate)
        substitute_product = db.get(Product, requested_pid)
        if not substitute_product or not substitute_product.is_active:
            raise HTTPException(status_code=400, detail="替代料不存在或已停用，不能领用")
        return material, substitute_product, float(rule["usage_ratio"] or 1) or 1.0, True
    raise HTTPException(status_code=400, detail="该原料不在本工单的 BOM 用料或替代料清单中")


def _weighted_issue_cost(db: Session, order_id: int, material: ProductionMaterial) -> float:
    """主料领用加权成本：替代料领用后，消耗成本按实际领料成本口径归集。"""
    rows = db.scalars(
        select(ProductionMaterialLedger)
        .where(ProductionMaterialLedger.production_id == order_id)
        .where(ProductionMaterialLedger.material_id == material.id)
        .where(ProductionMaterialLedger.event_type.in_(["issue", "overissue_issue"]))
    ).all()
    if not rows:
        return float(material.product.avg_cost or material.product.cost_price or 0)
    total_amount = sum(float(row.amount or 0) for row in rows)
    total_qty = 0.0
    for row in rows:
        if row.substitute_for_product_id:
            ratio = 1.0
            for rule in _bom_substitutes(db, material.production, material.product_id):
                if rule["product_id"] == row.product_id:
                    ratio = rule["usage_ratio"] or 1.0
                    break
            total_qty += float(row.quantity or 0) / ratio
        else:
            total_qty += float(row.quantity or 0)
    if total_qty <= 0:
        return float(material.product.avg_cost or material.product.cost_price or 0)
    return total_amount / total_qty


def issue(
    db: Session,
    order: ProductionOrder,
    *,
    items: List[dict],
    warehouse_id: Optional[int],
    user,
    idempotency_key: str = "",
    remark: str = "",
) -> dict:
    """正常领料：校验库存与预留，正式扣减仓库库存并写入领料流水。

    支持按 BOM 替代料规则领用替代料：替代数量按 usage_ratio 折算为主料用量，
    必须由具备生产审批权限的人员操作，且库存扣减只针对实际领用的替代料。
    """
    if order.status not in ("released", "in_progress", "planned"):
        raise HTTPException(status_code=400, detail="只有已排程/已下达/生产中的工单可以领料")
    key = (idempotency_key or "").strip()
    if key and db.scalar(
        select(ProductionMaterialLedger.id)
        .where(ProductionMaterialLedger.production_id == order.id)
        .where(ProductionMaterialLedger.idempotency_key.like(f"{key}:%"))
        .limit(1)
    ):
        raise HTTPException(status_code=409, detail="该领料请求已处理，请勿重复提交")
    warehouse = (
        db.get(stock_service.Warehouse, warehouse_id) if warehouse_id else stock_service.default_warehouse(db)
    )
    if not warehouse:
        raise HTTPException(status_code=400, detail="领料仓库不存在")

    targets = items or [
        {
            "product_id": material.product_id,
            "quantity": round_qty(material.required_qty - material.issued_qty),
        }
        for material in order.materials
        if round_qty(material.required_qty - material.issued_qty) > 0
    ]
    if not targets:
        raise HTTPException(status_code=400, detail="本单用料已全部领齐，无需重复领料")

    done: List[dict] = []
    for entry in targets:
        material, issue_product, usage_ratio, is_substitute = _resolve_issue_target(
            db, order, entry, user
        )
        qty = _ensure_integer(float(entry.get("quantity") or 0))
        covered = round_qty(qty / usage_ratio) if is_substitute else qty
        remaining = round_qty(material.required_qty - material.issued_qty)
        if covered > remaining + 1e-6:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{material.product.name} 剩余待领 {remaining:g}，本次"
                    + (f"替代料 {issue_product.name} 折算主料 {covered:g}" if is_substitute else f"领料 {qty}")
                    + " 超出"
                ),
            )
        others = _available_for_others(db, issue_product.id, order.id)
        free = round_qty(available_stock(db, issue_product.id, warehouse.id) - others)
        if qty > free:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{issue_product.name} 在 {warehouse.name} 可用库存 {max(free, 0):g}，"
                    f"其中部分已被其他工单预留，本次领料 {qty}"
                ),
            )
        batch_no = str(entry.get("batch_no") or "")[:60]
        location_id = entry.get("location_id")
        if not batch_no:
            batch_no = traceability.pick_batch_no(db, issue_product.id, warehouse.id, qty)
        if not batch_no:
            # 半成品/成品完工入库的批次不在原材料批次表，按真实库存余额选择有可用量的批次与库位
            balance = db.scalar(
                select(StockBalance)
                .where(StockBalance.product_id == issue_product.id)
                .where(StockBalance.warehouse_id == warehouse.id)
                .where(StockBalance.quantity - StockBalance.frozen_qty >= qty)
                .order_by(StockBalance.id)
                .limit(1)
            )
            if balance:
                batch_no = str(balance.batch_no or "")[:60]
                location_id = location_id or balance.location_id
        elif not location_id:
            balance = db.scalar(
                select(StockBalance)
                .where(StockBalance.product_id == issue_product.id)
                .where(StockBalance.warehouse_id == warehouse.id)
                .where(StockBalance.batch_no == batch_no)
                .where(StockBalance.quantity - StockBalance.frozen_qty >= qty)
                .order_by(StockBalance.id)
                .limit(1)
            )
            if balance:
                location_id = balance.location_id
        result = stock_service.apply_stock_change(
            db,
            issue_product,
            "out",
            qty,
            warehouse_id=warehouse.id,
            location_id=location_id,
            batch_no=batch_no,
            reason=(
                f"生产订单 {order.order_no} 替代料领料（替代 {material.product.name}）"
                if is_substitute
                else f"生产订单 {order.order_no} 领料"
            ),
            biz_type="生产替代料领料" if is_substitute else "生产领料",
            ref_no=order.order_no,
            username=user.username,
        )
        append_ledger(
            db,
            order,
            material,
            "issue",
            qty,
            unit_cost=float(issue_product.avg_cost or issue_product.cost_price or 0),
            source="substitute" if is_substitute else "normal",
            ref_type="substitute" if is_substitute else "work_order",
            ref_id=order.id,
            ref_no=order.order_no,
            batch_no=batch_no,
            warehouse_id=warehouse.id,
            location_id=result.get("location_id"),
            remark=(
                f"替代料领用：{issue_product.name} 替代 {material.product.name}，折算主料用量 {covered:g}"
                if is_substitute
                else (remark or "正常领料")
            ),
            username=user.username,
            idempotency_key=f"{idempotency_key}:{issue_product.id}" if idempotency_key else None,
            product_id=issue_product.id if is_substitute else None,
            substitute_for_product_id=material.product_id if is_substitute else None,
        )
        material.issued_qty = round_qty(material.issued_qty + covered)
        material.warehouse_id = warehouse.id
        # 该工单的预留转为已领用，避免继续占用可用量
        allocations = db.scalars(
            select(ProductionMaterialAllocation)
            .where(ProductionMaterialAllocation.production_id == order.id)
            .where(ProductionMaterialAllocation.product_id == material.product_id)
            .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
        ).all()
        remaining_consume = covered
        for allocation in allocations:
            if remaining_consume <= 0:
                break
            take = min(float(allocation.quantity or 0), remaining_consume)
            allocation.quantity = round_qty(float(allocation.quantity or 0) - take)
            allocation.status = "consumed" if allocation.quantity <= 0 else "reserved"
            remaining_consume -= take
        done.append(
            {
                "product_id": issue_product.id,
                "product_name": issue_product.name,
                "quantity": qty,
                "substitute_for_product_id": material.product_id if is_substitute else None,
                "substitute_for_product_name": material.product.name if is_substitute else "",
                "covered_main_qty": covered,
                "warehouse_name": result.get("warehouse_name"),
                "batch_no": batch_no,
            }
        )

    if order.status in ("released", "planned"):
        order.status = "in_progress"
    if not order.started_at:
        order.started_at = datetime.now()
    db.commit()
    db.refresh(order)
    return {"items": done, "order_no": order.order_no, "summary": material_summary(db, order)}


def consume(
    db: Session,
    order: ProductionOrder,
    *,
    input_qty: float,
    items: Optional[List[dict]],
    user,
    idempotency_key: str = "",
    remark: str = "",
    commit: bool = True,
) -> dict:
    """按实际投产数量 × BOM 用量计算理论消耗，并登记实际确认消耗。

    不允许直接把领料数量当作消耗数量；超领部分也不会自动全部算作消耗。
    """
    if order.status not in ("in_progress", "released"):
        raise HTTPException(status_code=400, detail="只有生产中或已下达的工单可以登记材料消耗")
    qty = round_qty(input_qty or order.reported_qty or 0)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="请先录入实际投产数量或报工数量")

    bom = order.bom
    base = float(bom.base_qty or 1) if bom else 1.0
    bom_qty = {}
    if bom:
        for item in bom.items:
            bom_qty[item.product_id] = float(item.quantity or 0)

    settings = get_settings(db)
    loss = float(settings.loss_rate_default or 0)
    warnings: List[str] = []
    applied: List[dict] = []
    for material in order.materials:
        available = round_qty(
            material.issued_qty
            + material.overissue_issued_qty
            - material.consumed_qty
            - material.damaged_qty
            - material.returned_qty
            - material.scrapped_qty
        )
        if available <= 0:
            continue
        if items:
            match = next(
                (row for row in items if int(row.get("product_id") or 0) == material.product_id),
                None,
            )
            if not match:
                continue
            target = round_qty(match.get("quantity") or 0)
        else:
            per_unit = bom_qty.get(material.product_id)
            if per_unit is None:
                per_unit = (
                    float(material.required_qty) / float(order.quantity)
                    if order.quantity
                    else 0
                )
            # 按累计投产计算理论总消耗，再扣除已登记消耗，避免多次报工/分批完工重复扣料
            target_total = round_qty(qty * per_unit / base * (1 + loss))
            target = round_qty(max(target_total - float(material.consumed_qty or 0), 0))
        take = min(target, available)
        if target > available:
            warnings.append(
                f"{material.product.name} 理论应耗 {target:g}，线边可用仅 {available:g}，"
                "请核实是否少领或已发生损坏"
            )
        # 库存按整单位管理时，含损耗的理论消耗向上取整，避免线边留下无法退料的小数
        if take > 0 and abs(available - round(available)) < 1e-4:
            from math import ceil

            take = min(round_qty(ceil(take - 1e-9)), available)
        if take <= 0:
            continue
        unit_cost = _weighted_issue_cost(db, order.id, material)
        last_issue = db.scalar(
            select(ProductionMaterialLedger)
            .where(ProductionMaterialLedger.production_id == order.id)
            .where(ProductionMaterialLedger.material_id == material.id)
            .where(ProductionMaterialLedger.event_type.in_(["issue", "overissue_issue"]))
            .where(ProductionMaterialLedger.batch_no != "")
            .order_by(ProductionMaterialLedger.id.desc())
            .limit(1)
        )
        append_ledger(
            db,
            order,
            material,
            "consumption",
            take,
            unit_cost=unit_cost,
            ref_type="consumption",
            ref_no=order.order_no,
            batch_no=last_issue.batch_no if last_issue else traceability.last_issue_batch_no(db, order.id, material.product_id),
            remark=remark or f"按投产 {qty:g} 计算消耗",
            username=user.username,
            idempotency_key=f"{idempotency_key}:{material.product_id}" if idempotency_key else None,
        )
        material.consumed_qty = round_qty(material.consumed_qty + take)
        applied.append(
            {
                "product_id": material.product_id,
                "product_name": material.product.name,
                "theoretical_qty": target,
                "consumed_qty": take,
                "available_before": available,
                "amount": money(take * unit_cost),
            }
        )
    if not applied:
        raise HTTPException(status_code=400, detail="没有可登记消耗的材料，请先领料或确认投产数量")
    if commit:
        db.commit()
        db.refresh(order)
    else:
        db.flush()
    return {"items": applied, "warnings": warnings, "summary": material_summary(db, order)}


def _evaluate_risk(
    db: Session, order: ProductionOrder, material: ProductionMaterial, apply_qty: float
) -> dict:
    """超领风险分级：只依据数量比例、金额和历史频次，低风险也不自动降低标准。"""
    settings = get_settings(db)
    product = material.product
    unit_cost = float(product.avg_cost or product.cost_price or 0)
    amount = apply_qty * unit_cost
    required = max(float(material.required_qty or 0), 1e-6)
    ratio = apply_qty / required * 100
    recent = db.scalar(
        select(func.count())
        .select_from(ProductionOverissue)
        .where(ProductionOverissue.production_id == order.id)
        .where(ProductionOverissue.product_id == material.product_id)
        .where(ProductionOverissue.created_at >= datetime.now() - timedelta(days=7))
    ) or 0
    reasons: List[str] = []
    level = "low"
    if amount > float(settings.high_risk_amount or 0) and amount > 0:
        level = "high"
        reasons.append(f"超领金额 {amount:.2f} 超过阈值 {settings.high_risk_amount:.2f}")
    if ratio > float(settings.medium_risk_ratio or 0) * 3:
        level = "high"
        reasons.append(f"超领数量占 BOM 需求 {ratio:.1f}%，超出中风险上限 3 倍")
    if level != "high":
        if ratio > float(settings.medium_risk_ratio or 0):
            level = "medium"
            reasons.append(f"超领数量占 BOM 需求 {ratio:.1f}%，超过 {settings.medium_risk_ratio:g}%")
        if int(recent) >= 2:
            level = "medium"
            reasons.append(f"同一工单 7 天内已超领 {recent} 次")
        if apply_qty > float(settings.low_risk_qty or 0):
            level = "medium"
            reasons.append(f"超领数量 {apply_qty:g} 超过低风险上限 {settings.low_risk_qty:g}")
    if not reasons:
        reasons.append(f"数量 {apply_qty:g}、金额 {amount:.2f} 均在授权范围内")
    return {"level": level, "reason": "；".join(reasons), "amount": money(amount), "ratio": round(ratio, 1)}


def create_overissue(db: Session, order: ProductionOrder, payload: dict, user) -> ProductionOverissue:
    if order.status not in ("planned", "released", "in_progress"):
        raise HTTPException(status_code=400, detail="只有未完工工单可以创建超领申请")
    material = _material_of(order, int(payload.get("product_id") or 0))
    apply_qty = round_qty(payload.get("apply_qty") or 0)
    if apply_qty <= 0:
        raise HTTPException(status_code=400, detail="申请超领数量必须大于 0")
    reason_code = str(payload.get("reason_code") or "other")
    if reason_code not in REASON_LABELS:
        raise HTTPException(status_code=400, detail="超领原因不在允许的分类中")
    from ...utils import gen_order_no

    key = (str(payload.get("idempotency_key") or "")).strip()[:100] or None
    if key and db.scalar(
        select(ProductionOverissue).where(ProductionOverissue.idempotency_key == key)
    ):
        raise HTTPException(status_code=409, detail="该超领申请已提交，请勿重复创建")
    risk = _evaluate_risk(db, order, material, apply_qty)
    line_balance = round_qty(
        material.issued_qty
        + material.overissue_issued_qty
        - material.consumed_qty
        - material.damaged_qty
        - material.returned_qty
        - material.scrapped_qty
    )
    row = ProductionOverissue(
        overissue_no=gen_order_no(db, ProductionOverissue, "MOI", field="overissue_no"),
        production_id=order.id,
        product_id=material.product_id,
        material_id=material.id,
        batch_no=str(payload.get("batch_no") or "")[:60],
        warehouse_id=payload.get("warehouse_id") or material.warehouse_id,
        location_id=payload.get("location_id"),
        source_issue_no=str(payload.get("source_issue_no") or order.order_no)[:40],
        original_issue_qty=round_qty(material.issued_qty),
        used_qty=round_qty(material.consumed_qty),
        remaining_qty=max(line_balance, 0),
        damage_qty=round_qty(payload.get("damage_qty") or 0),
        apply_qty=apply_qty,
        reason_code=reason_code,
        reason_text=str(payload.get("reason_text") or "")[:2000],
        urgency="urgent" if payload.get("urgency") == "urgent" else "normal",
        affect_production=bool(payload.get("affect_production", True)),
        attachment_path=str(payload.get("attachment_path") or "")[:300],
        risk_level=risk["level"],
        risk_reason=(risk["reason"] + f"；预计增加成本 {risk['amount']:.2f}")[:300],
        status="draft",
        idempotency_key=key,
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def submit_overissue(db: Session, row: ProductionOverissue, user) -> ProductionOverissue:
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="只有待提交的超领单可以提交")
    settings = get_settings(db)
    row.status = "submitted"
    row.submitted_by = user.username
    row.submitted_at = datetime.now()
    auto = bool(settings.auto_approve_overissue) and row.risk_level == "low"
    if auto:
        row.status = "approved"
        row.approved_qty = round_qty(row.apply_qty)
        row.approved_by = "系统自动"
        row.approved_at = datetime.now()
        row.auto_approved = True
    elif row.risk_level == "high":
        row.status = "warehouse_review"
    db.commit()
    db.refresh(row)
    return row


def approve_overissue(
    db: Session, row: ProductionOverissue, user, approved_qty: float, comment: str = ""
) -> ProductionOverissue:
    if row.status not in ("submitted", "warehouse_review"):
        raise HTTPException(status_code=400, detail="当前状态不能审批")
    qty = round_qty(approved_qty or row.apply_qty)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="批准数量必须大于 0")
    if qty > round_qty(row.apply_qty):
        raise HTTPException(status_code=400, detail="批准数量不能超过申请数量")
    row.status = "approved"
    row.approved_qty = qty
    row.approved_by = user.username
    row.approved_at = datetime.now()
    if comment:
        row.risk_reason = (row.risk_reason + f"；审批意见：{comment}")[:300]
    db.commit()
    db.refresh(row)
    return row


def reject_overissue(
    db: Session, row: ProductionOverissue, user, reason: str = ""
) -> ProductionOverissue:
    if row.status in ("issued", "partial_issued", "completed"):
        raise HTTPException(status_code=400, detail="已发料的超领单不能拒绝")
    row.status = "rejected"
    row.reject_reason = (reason or "不符合超领条件")[:300]
    row.approved_by = user.username
    row.approved_at = datetime.now()
    db.commit()
    db.refresh(row)
    return row


def issue_overissue(
    db: Session,
    row: ProductionOverissue,
    *,
    quantity: float,
    warehouse_id: Optional[int],
    location_id: Optional[int],
    batch_no: str,
    user,
    idempotency_key: str = "",
    remark: str = "",
) -> ProductionOverissue:
    """仓库正式发料：只有这一步才扣减仓库库存，申请与批准都不动库存。"""
    if row.status not in ("approved", "partial_issued"):
        raise HTTPException(status_code=400, detail="只有已批准或部分发料的超领单可以发料")
    qty = _ensure_integer(quantity)
    remaining = round_qty(row.approved_qty - row.issued_qty)
    if qty > remaining:
        raise HTTPException(status_code=400, detail=f"待发料 {remaining:g}，本次发料 {qty} 超出批准数量")
    order = db.get(ProductionOrder, row.production_id)
    material = (
        db.get(ProductionMaterial, row.material_id) if row.material_id else None
    ) or _material_of(order, row.product_id)
    warehouse = (
        db.get(stock_service.Warehouse, warehouse_id) if warehouse_id else None
    ) or (db.get(stock_service.Warehouse, row.warehouse_id) if row.warehouse_id else None) or stock_service.default_warehouse(db)
    batch = (batch_no or row.batch_no or "").strip()[:60]
    if not batch:
        batch = traceability.pick_batch_no(db, material.product_id, warehouse.id, qty)
    result = stock_service.apply_stock_change(
        db,
        material.product,
        "out",
        qty,
        warehouse_id=warehouse.id,
        location_id=location_id or row.location_id,
        batch_no=batch,
        reason=f"生产超领 {row.overissue_no}（工单 {order.order_no}）",
        biz_type="生产超领",
        ref_no=row.overissue_no,
        username=user.username,
    )
    append_ledger(
        db,
        order,
        material,
        "overissue_issue",
        qty,
        unit_cost=float(material.product.avg_cost or material.product.cost_price or 0),
        source="overissue",
        ref_type="overissue",
        ref_id=row.id,
        ref_no=row.overissue_no,
        batch_no=batch,
        warehouse_id=warehouse.id,
        location_id=result.get("location_id"),
        remark=remark or row.reason_text[:200],
        username=user.username,
        idempotency_key=f"{idempotency_key}:{row.id}" if idempotency_key else None,
    )
    material.overissue_issued_qty = round_qty(material.overissue_issued_qty + qty)
    material.warehouse_id = warehouse.id
    row.issued_qty = round_qty(row.issued_qty + qty)
    if row.status == "approved":
        row.status = "partial_issued"
    if round_qty(row.issued_qty - row.approved_qty) <= 0:
        row.status = "issued"
    db.commit()
    db.refresh(row)
    return row


def damage(
    db: Session, order: ProductionOrder, payload: dict, user
) -> ProductionDamageRecord:
    """登记原料损坏：产线损坏不再扣仓库；仓库损坏才走正式库存扣减。"""
    material = _material_of(order, int(payload.get("product_id") or 0))
    qty = round_qty(payload.get("quantity") or 0)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="损坏数量必须大于 0")
    location = "warehouse" if payload.get("location") == "warehouse" else "line"
    reason_code = str(payload.get("reason_code") or "other")
    if reason_code not in REASON_LABELS:
        raise HTTPException(status_code=400, detail="损坏原因不在允许的分类中")
    batch = str(payload.get("batch_no") or "")[:60]
    warehouse_id = payload.get("warehouse_id") or material.warehouse_id

    if location == "line":
        available = round_qty(
            material.issued_qty
            + material.overissue_issued_qty
            - material.consumed_qty
            - material.damaged_qty
            - material.returned_qty
            - material.scrapped_qty
        )
        if qty > available:
            raise HTTPException(
                status_code=400,
                detail=f"{material.product.name} 线边可用 {available:g}，登记损坏 {qty} 超出可追溯数量",
            )
    else:
        if not warehouse_id:
            raise HTTPException(status_code=400, detail="仓库损坏必须指定仓库")
        _ensure_integer(qty)
        stock_service.apply_stock_change(
            db,
            material.product,
            "out",
            int(qty),
            warehouse_id=warehouse_id,
            batch_no=batch,
            reason=f"生产订单 {order.order_no} 仓库原料损坏",
            biz_type="原料报废",
            ref_no=order.order_no,
            username=user.username,
        )

    record = ProductionDamageRecord(
        production_id=order.id,
        overissue_id=payload.get("overissue_id"),
        product_id=material.product_id,
        batch_no=batch,
        quantity=qty,
        location=location,
        warehouse_id=warehouse_id,
        found_by=str(payload.get("found_by") or user.username)[:50],
        reason_code=reason_code,
        reason_text=str(payload.get("reason_text") or "")[:2000],
        photo_path=str(payload.get("photo_path") or "")[:300],
        responsibility=str(payload.get("responsibility") or "")[:50],
        reworkable=bool(payload.get("reworkable")),
        status="pending",
        created_by=user.username,
    )
    db.add(record)
    db.flush()
    append_ledger(
        db,
        order,
        material,
        "damage",
        qty,
        unit_cost=float(material.product.avg_cost or material.product.cost_price or 0),
        ref_type="damage",
        ref_id=record.id,
        ref_no=order.order_no,
        batch_no=batch,
        warehouse_id=warehouse_id,
        remark=f"{REASON_LABELS.get(reason_code, reason_code)}",
        username=user.username,
    )
    material.damaged_qty = round_qty(material.damaged_qty + qty)
    db.commit()
    db.refresh(record)
    return record


def confirm_damage(
    db: Session, record: ProductionDamageRecord, payload: dict, user
) -> ProductionDamageRecord:
    if record.status in ("confirmed_scrap", "handled"):
        raise HTTPException(status_code=400, detail="该损坏记录已处理完成")
    scrap = round_qty(payload.get("scrap_qty") if payload.get("scrap_qty") is not None else record.quantity)
    if scrap > round_qty(record.quantity):
        raise HTTPException(status_code=400, detail="报废数量不能超过损坏数量")
    previous_scrap = round_qty(record.scrap_qty)
    quality_result = str(payload.get("quality_result") or "")[:200]
    record.scrap_qty = scrap
    record.quality_result = quality_result
    record.reworkable = bool(payload.get("reworkable", record.reworkable))
    if payload.get("status"):
        status = str(payload["status"])
        if status not in ("quality_check", "reworkable", "isolated", "confirmed_scrap", "handled"):
            raise HTTPException(status_code=400, detail="损坏处理状态不合法")
        record.status = status
    elif scrap >= round_qty(record.quantity):
        record.status = "confirmed_scrap"
    elif record.reworkable:
        record.status = "reworkable"
    else:
        record.status = "isolated"
    order = db.get(ProductionOrder, record.production_id)
    material = _material_of(order, record.product_id)
    material.scrapped_qty = round_qty(material.scrapped_qty + (scrap - previous_scrap))
    # scrap_qty 是损坏数量的处理结果，不再重复写流水，避免同一批材料被扣两次
    db.commit()
    db.refresh(record)
    return record


def return_material(
    db: Session,
    order: ProductionOrder,
    payload: dict,
    user,
    idempotency_key: str = "",
    commit: bool = True,
) -> ProductionReturnRecord:
    """退料：合格退回可用库存；待检/不合格只登记不恢复可用库存，防止不良品回流。"""
    material = _material_of(order, int(payload.get("product_id") or 0))
    qty = round_qty(payload.get("quantity") or 0)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="退料数量必须大于 0")
    quality = str(payload.get("quality") or "qualified")
    if quality not in ("qualified", "pending", "rejected"):
        raise HTTPException(status_code=400, detail="退料质量状态不合法")
    overissue = None
    source = "normal"
    if payload.get("overissue_id"):
        overissue = db.get(ProductionOverissue, int(payload["overissue_id"]))
        if not overissue or overissue.production_id != order.id:
            raise HTTPException(status_code=404, detail="关联的超领单不存在")
        source = "overissue"
        available = round_qty(overissue.issued_qty - overissue.returned_qty)
        if qty > available:
            raise HTTPException(
                status_code=400,
                detail=f"该超领单可退数量 {available:g}，本次退料 {qty} 超出",
            )
    else:
        available = round_qty(
            material.issued_qty
            + material.overissue_issued_qty
            - material.consumed_qty
            - material.damaged_qty
            - material.returned_qty
            - material.scrapped_qty
        )
        if qty > available:
            raise HTTPException(
                status_code=400,
                detail=f"{material.product.name} 可退数量 {available:g}（已消耗/损坏/已退部分不可再退）",
            )
    from ...utils import gen_order_no

    key = (idempotency_key or "").strip()[:100] or None
    if key and db.scalar(
        select(ProductionReturnRecord).where(ProductionReturnRecord.idempotency_key == key)
    ):
        raise HTTPException(status_code=409, detail="该退料单已登记，请勿重复提交")
    warehouse = db.get(stock_service.Warehouse, payload.get("warehouse_id") or material.warehouse_id or order.warehouse_id)
    batch = str(payload.get("batch_no") or (overissue.batch_no if overissue else "") or "")[:60]
    if not batch:
        batch = traceability.last_issue_batch_no(db, order.id, material.product_id)
    entered = False
    if quality == "qualified":
        _ensure_integer(qty)
        result = stock_service.apply_stock_change(
            db,
            material.product,
            "in",
            int(qty),
            warehouse_id=warehouse.id if warehouse else None,
            location_id=payload.get("location_id"),
            batch_no=batch,
            reason=f"生产订单 {order.order_no} 退料",
            biz_type="生产退料",
            ref_no=order.order_no,
            username=user.username,
        )
        entered = True
    record = ProductionReturnRecord(
        return_no=gen_order_no(db, ProductionReturnRecord, "MRT", field="return_no"),
        production_id=order.id,
        overissue_id=overissue.id if overissue else None,
        product_id=material.product_id,
        batch_no=batch,
        warehouse_id=warehouse.id if warehouse else None,
        location_id=payload.get("location_id"),
        quantity=qty,
        quality=quality,
        reason=str(payload.get("reason") or "")[:300],
        source=source,
        stock_entered=entered,
        returned_by=str(payload.get("returned_by") or user.username)[:50],
        idempotency_key=key,
        created_by=user.username,
    )
    db.add(record)
    db.flush()
    append_ledger(
        db,
        order,
        material,
        "return",
        qty,
        unit_cost=float(material.product.avg_cost or material.product.cost_price or 0),
        source=source,
        ref_type="return",
        ref_id=record.id,
        ref_no=record.return_no,
        batch_no=batch,
        warehouse_id=warehouse.id if warehouse else None,
        location_id=payload.get("location_id"),
        remark=f"{quality} {record.reason}"[:200],
        username=user.username,
    )
    material.returned_qty = round_qty(material.returned_qty + qty)
    if overissue:
        overissue.returned_qty = round_qty(overissue.returned_qty + qty)
        if round_qty(overissue.issued_qty - overissue.returned_qty) <= 0:
            overissue.status = "completed"
        else:
            overissue.status = "partial_returned"
    if commit:
        db.commit()
        db.refresh(record)
    else:
        db.flush()
    return record


def release_return(db: Session, record: ProductionReturnRecord, user) -> ProductionReturnRecord:
    """待检材料检验合格后放行：此刻才恢复可用库存。"""
    if record.stock_entered:
        raise HTTPException(status_code=400, detail="该退料已恢复库存，请勿重复放行")
    if record.quality != "pending":
        raise HTTPException(status_code=400, detail="只有待检状态的退料需要放行")
    order = db.get(ProductionOrder, record.production_id)
    material = _material_of(order, record.product_id)
    _ensure_integer(record.quantity)
    stock_service.apply_stock_change(
        db,
        material.product,
        "in",
        int(record.quantity),
        warehouse_id=record.warehouse_id,
        location_id=record.location_id,
        batch_no=record.batch_no,
        reason=f"退料检验放行 {record.return_no}",
        biz_type="生产退料",
        ref_no=record.return_no,
        username=user.username,
    )
    record.quality = "qualified"
    record.stock_entered = True
    db.commit()
    db.refresh(record)
    return record


def cancel_order_materials(db: Session, order: ProductionOrder, user) -> dict:
    """取消工单：线边未消耗材料按合格退回，释放预留，避免材料被锁死。"""
    returned = 0.0
    for material in order.materials:
        available = round_qty(
            material.issued_qty
            + material.overissue_issued_qty
            - material.consumed_qty
            - material.damaged_qty
            - material.returned_qty
            - material.scrapped_qty
        )
        if available > 0:
            try:
                _ensure_integer(available)
                stock_service.apply_stock_change(
                    db,
                    material.product,
                    "in",
                    int(available),
                    warehouse_id=material.warehouse_id or order.warehouse_id,
                    reason=f"生产订单 {order.order_no} 取消退料",
                    biz_type="生产退料",
                    ref_no=order.order_no,
                    username=user.username,
                )
                append_ledger(
                    db,
                    order,
                    material,
                    "return",
                    available,
                    unit_cost=float(material.product.avg_cost or material.product.cost_price or 0),
                    ref_type="cancel",
                    ref_id=order.id,
                    ref_no=order.order_no,
                    warehouse_id=material.warehouse_id or order.warehouse_id,
                    remark="工单取消自动退料",
                    username=user.username,
                )
                material.returned_qty = round_qty(material.returned_qty + available)
                returned += available
            except HTTPException:
                # 数量不是整数时保留线边余额并提示，不做四舍五入的假退料
                continue
    allocations = db.scalars(
        select(ProductionMaterialAllocation)
        .where(ProductionMaterialAllocation.production_id == order.id)
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
    ).all()
    for allocation in allocations:
        allocation.status = "released"
    return {"returned_qty": round_qty(returned), "released_allocations": len(allocations)}
