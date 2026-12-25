"""实际生产成本与销售订单利润分析。

成本只从真实台账与人工登记的费用归集：已领料成本、实际消耗成本、
损坏/报废损失、退料冲减必须分列，不能把领料金额直接当生产成本。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    Product,
    ProductionBomVersion,
    ProductionCostItem,
    ProductionCostSettlement,
    ProductionMaterialLedger,
    ProductionOrder,
    ProductionOrderVersionLock,
    ProductionSalesProfit,
    SalesOrder,
)
from .common import money, round_qty

COST_CATEGORIES = ("labor", "equipment", "repair", "energy", "rework", "other")
CATEGORY_LABELS = {
    "material": "实际材料消耗",
    "overissue": "超领材料",
    "damage": "损坏报废",
    "return": "退料冲减",
    "labor": "人工成本",
    "equipment": "设备运行",
    "repair": "设备维修",
    "energy": "能源成本",
    "rework": "返工成本",
    "other": "其他成本",
}


def serialize_cost_item(row: ProductionCostItem) -> dict:
    return {
        "id": row.id,
        "production_id": row.production_id,
        "category": row.category,
        "category_label": CATEGORY_LABELS.get(row.category, row.category),
        "quantity": round_qty(row.quantity),
        "unit_cost": round(float(row.unit_cost or 0), 4),
        "amount": money(row.amount),
        "source": row.source,
        "ref_no": row.ref_no,
        "remark": row.remark,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def material_breakdown(db: Session, order: ProductionOrder) -> dict:
    """材料成本分列：领料、超领、消耗、损坏、退料，全部来自材料台账。"""
    rows = db.scalars(
        select(ProductionMaterialLedger).where(
            ProductionMaterialLedger.production_id == order.id
        )
    ).all()
    totals = {
        "issued_cost": 0.0,
        "overissue_cost": 0.0,
        "consumed_cost": 0.0,
        "damage_cost": 0.0,
        "returned_value": 0.0,
    }
    for row in rows:
        amount = float(row.amount or 0)
        if row.event_type == "issue":
            totals["issued_cost"] += amount
        elif row.event_type == "overissue_issue":
            totals["overissue_cost"] += amount
        elif row.event_type == "consumption":
            totals["consumed_cost"] += amount
        elif row.event_type in ("damage", "scrap"):
            totals["damage_cost"] += amount
        elif row.event_type == "return":
            totals["returned_value"] += amount
    line_side_value = 0.0
    for material in order.materials:
        balance = round_qty(
            float(material.issued_qty or 0)
            + float(material.overissue_issued_qty or 0)
            - float(material.consumed_qty or 0)
            - float(material.damaged_qty or 0)
            - float(material.returned_qty or 0)
            - float(material.scrapped_qty or 0)
        )
        unit = (
            float(material.product.avg_cost or material.product.cost_price or 0)
            if material.product
            else 0
        )
        line_side_value += max(balance, 0) * unit
    return {
        "issued_cost": money(totals["issued_cost"]),
        "overissue_cost": money(totals["overissue_cost"]),
        "consumed_cost": money(totals["consumed_cost"]),
        "damage_cost": money(totals["damage_cost"]),
        "returned_value": money(totals["returned_value"]),
        "line_side_value": money(line_side_value),
    }


def list_cost_items(db: Session, production_id: int) -> List[dict]:
    rows = db.scalars(
        select(ProductionCostItem)
        .where(ProductionCostItem.production_id == production_id)
        .order_by(ProductionCostItem.id)
    ).all()
    return [serialize_cost_item(row) for row in rows]


def add_cost_item(db: Session, order: ProductionOrder, payload: dict, user) -> ProductionCostItem:
    category = str(payload.get("category") or "").strip()
    if category not in COST_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail="成本类别只能是 labor / equipment / repair / energy / rework / other",
        )
    amount = float(payload.get("amount") or 0)
    qty = float(payload.get("quantity") or 0)
    unit_cost = float(payload.get("unit_cost") or 0)
    if amount <= 0 and qty > 0 and unit_cost > 0:
        amount = qty * unit_cost
    if amount <= 0:
        raise HTTPException(status_code=400, detail="成本金额必须大于 0")
    row = ProductionCostItem(
        production_id=order.id,
        category=category,
        quantity=qty,
        unit_cost=unit_cost,
        amount=round(amount, 2),
        source=str(payload.get("source") or "manual")[:30],
        ref_no=str(payload.get("ref_no") or "")[:60],
        remark=str(payload.get("remark") or "")[:200],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _items_total(db: Session, production_id: int) -> dict:
    rows = db.scalars(
        select(ProductionCostItem).where(ProductionCostItem.production_id == production_id)
    ).all()
    totals = {category: 0.0 for category in COST_CATEGORIES}
    for row in rows:
        if row.category in totals:
            totals[row.category] += float(row.amount or 0)
    return totals


def serialize_settlement(row: Optional[ProductionCostSettlement]) -> Optional[dict]:
    if not row:
        return None
    return {
        "id": row.id,
        "production_id": row.production_id,
        "material_cost": money(row.material_cost),
        "overissue_cost": money(row.overissue_cost),
        "damage_cost": money(row.damage_cost),
        "returned_value": money(row.returned_value),
        "labor_cost": money(row.labor_cost),
        "equipment_cost": money(row.equipment_cost),
        "repair_cost": money(row.repair_cost),
        "energy_cost": money(row.energy_cost),
        "rework_cost": money(row.rework_cost),
        "other_cost": money(row.other_cost),
        "total_cost": money(row.total_cost),
        "output_qty": round_qty(row.output_qty),
        "unit_cost": round(float(row.unit_cost or 0), 4),
        "status": row.status,
        "status_label": "最终核算" if row.status == "final" else "暂估",
        "detail": row.detail,
        "settled_by": row.settled_by,
        "settled_at": row.settled_at,
    }


def settle(db: Session, order: ProductionOrder, payload: dict, user) -> dict:
    """归集实际成本；未完工或存在未确认事项时只能暂估。"""
    breakdown = material_breakdown(db, order)
    manual = _items_total(db, order.id)
    material_cost = float(breakdown["consumed_cost"] or 0)
    damage_cost = float(breakdown["damage_cost"] or 0)
    total = (
        material_cost
        + damage_cost
        + manual["labor"]
        + manual["equipment"]
        + manual["repair"]
        + manual["energy"]
        + manual["rework"]
        + manual["other"]
    )
    output_qty = round_qty(order.good_qty)
    final_requested = bool(payload.get("final"))
    rows = db.scalars(
        select(ProductionCostSettlement).where(
            ProductionCostSettlement.production_id == order.id
        )
    ).all()
    row = rows[0] if rows else ProductionCostSettlement(production_id=order.id)
    row.material_cost = money(material_cost)
    row.overissue_cost = money(breakdown["overissue_cost"])
    row.damage_cost = money(damage_cost)
    row.returned_value = money(breakdown["returned_value"])
    row.labor_cost = money(manual["labor"])
    row.equipment_cost = money(manual["equipment"])
    row.repair_cost = money(manual["repair"])
    row.energy_cost = money(manual["energy"])
    row.rework_cost = money(manual["rework"])
    row.other_cost = money(manual["other"])
    row.total_cost = money(total)
    row.output_qty = output_qty
    row.unit_cost = round(total / output_qty, 4) if output_qty else 0
    row.status = "final" if final_requested and order.status == "completed" else "estimated"
    row.detail = {
        "material": breakdown,
        "manual": manual,
        "note": (
            "订单未完工，成本为暂估"
            if order.status != "completed"
            else ("最终核算" if row.status == "final" else "暂估（未确认最终）")
        ),
        "line_side_materials_excluded": breakdown["line_side_value"],
    }
    row.settled_by = user.username
    row.settled_at = datetime.now()
    if not rows:
        db.add(row)
    if order.status == "completed":
        order.material_cost = money(material_cost)
        order.total_cost = money(total)
    db.commit()
    db.refresh(row)
    return serialize_settlement(row)


def get_settlement(db: Session, order: ProductionOrder) -> Optional[dict]:
    row = db.scalar(
        select(ProductionCostSettlement).where(
            ProductionCostSettlement.production_id == order.id
        )
    )
    return serialize_settlement(row)


def theoretical_cost(db: Session, order: ProductionOrder) -> dict:
    """理论成本：优先使用工单锁定的 BOM 版本快照，没有版本时用当前 BOM。"""
    lock = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    items = []
    base = 1.0
    source = "bom_snapshot"
    if lock and (lock.snapshot or {}).get("items"):
        items = (lock.snapshot or {}).get("items") or []
        base = float((lock.snapshot or {}).get("base_qty") or 1)
        source = "version_lock"
    elif order.bom:
        for item in order.bom.items:
            items.append(
                {
                    "product_id": item.product_id,
                    "quantity": float(item.quantity or 0),
                    "loss_rate": float(getattr(item, "loss_rate", 0) or 0),
                }
            )
        base = float(order.bom.base_qty or 1)
        source = "current_bom"
    total = 0.0
    detail = []
    for item in items:
        product = db.get(Product, int(item.get("product_id") or 0))
        unit = float(product.avg_cost or product.cost_price or 0) if product else 0
        qty = float(item.get("quantity") or 0) * float(order.quantity or 0) / (base or 1)
        loss = float(item.get("loss_rate") or 0)
        amount = qty * (1 + loss) * unit
        total += amount
        detail.append(
            {
                "product_id": item.get("product_id"),
                "product_name": product.name if product else "",
                "quantity": round_qty(qty),
                "loss_rate": loss,
                "unit_cost": round(unit, 4),
                "amount": money(amount),
            }
        )
    return {"source": source, "total": money(total), "items": detail}


def variance(db: Session, order: ProductionOrder) -> dict:
    theoretical = theoretical_cost(db, order)
    settlement = get_settlement(db, order)
    actual_total = (
        float(settlement["total_cost"] or 0) if settlement else float(order.total_cost or 0)
    )
    breakdown = material_breakdown(db, order)
    theoretical_total = float(theoretical["total"] or 0)
    diff = actual_total - theoretical_total
    return {
        "production_id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "theoretical": theoretical,
        "actual": settlement or {
            "total_cost": money(order.total_cost),
            "status": "estimated",
            "status_label": "暂估（尚未结算）",
            "material_cost": breakdown["consumed_cost"],
            "damage_cost": breakdown["damage_cost"],
        },
        "theoretical_total": money(theoretical_total),
        "actual_total": money(actual_total),
        "diff": money(diff),
        "diff_rate": round(diff / theoretical_total * 100, 2) if theoretical_total else None,
        "material": breakdown,
        "missing_data": [] if theoretical["source"] != "current_bom" else ["工单未锁定 BOM 版本，理论成本按当前 BOM 估算"],
    }


def _sales_orders_of_production(db: Session, sales_order: SalesOrder) -> List[ProductionOrder]:
    return list(
        db.scalars(
            select(ProductionOrder).where(
                (ProductionOrder.source_order_id == sales_order.id)
                | (ProductionOrder.source_no == sales_order.order_no)
            )
        ).all()
    )


def sales_profit(db: Session, sales_order: SalesOrder, persist: bool = True) -> dict:
    """订单利润 = 销售收入 − 关联工单实际成本；未结算的明确标记暂估。"""
    orders = _sales_orders_of_production(db, sales_order)
    cost = 0.0
    order_rows = []
    all_final = bool(orders)
    for order in orders:
        settlement = db.scalar(
            select(ProductionCostSettlement).where(
                ProductionCostSettlement.production_id == order.id
            )
        )
        order_cost = float(settlement.total_cost or 0) if settlement else float(order.total_cost or 0)
        cost += order_cost
        if not settlement or settlement.status != "final":
            all_final = False
        order_rows.append(
            {
                "production_id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "status": order.status,
                "cost": money(order_cost),
                "settlement_status": settlement.status if settlement else "not_settled",
            }
        )
    revenue = float(sales_order.total_amount or 0)
    if revenue <= 0 and sales_order.items:
        revenue = sum(float(item.amount or 0) for item in sales_order.items)
    profit = revenue - cost
    status = "final" if all_final and sales_order.status in ("completed", "confirmed") else "estimated"
    result = {
        "sales_order_id": sales_order.id,
        "order_no": sales_order.order_no,
        "customer_id": sales_order.customer_id,
        "customer_name": sales_order.customer.name if sales_order.customer else "",
        "revenue": money(revenue),
        "cost": money(cost),
        "expense": money(0),
        "profit": money(profit),
        "margin": round(profit / revenue * 100, 2) if revenue else None,
        "status": status,
        "status_label": "最终利润" if status == "final" else "暂估利润",
        "orders": order_rows,
        "note": (
            "关联工单已全部完成并最终结算"
            if status == "final"
            else "存在未完工或未最终结算的工单，利润为暂估"
        ),
        "calculated_at": datetime.now(),
    }
    if persist:
        row = db.scalar(
            select(ProductionSalesProfit).where(
                ProductionSalesProfit.sales_order_id == sales_order.id
            )
        )
        if not row:
            row = ProductionSalesProfit(sales_order_id=sales_order.id)
            db.add(row)
        row.revenue = result["revenue"]
        row.cost = result["cost"]
        row.expense = result["expense"]
        row.profit = result["profit"]
        row.margin = result["margin"] or 0
        row.status = status
        row.detail = {**result, "calculated_at": result["calculated_at"].isoformat()}
        row.calculated_at = result["calculated_at"]
        db.commit()
    return result


def detailed_variance(db: Session, order: ProductionOrder) -> dict:
    """成本差异明细：标准/实际用量、损耗差异、替代料差异与领料记录下钻。

    数据不完整（未锁定版本、缺少单价、未结算等）时在 missing_data 明确列出，
    不用估算值冒充实际成本。
    """
    from ...models import BillOfMaterials, BomItem
    from .materials import _bom_substitutes

    theoretical = theoretical_cost(db, order)
    settlement = get_settlement(db, order)
    actual_total = (
        float(settlement["total_cost"] or 0) if settlement else float(order.total_cost or 0)
    )
    missing: List[str] = []
    if theoretical["source"] == "current_bom":
        missing.append("工单未锁定 BOM 版本，理论成本按当前 BOM 计算")
    if not settlement:
        missing.append("工单尚未进行成本结算，实际成本取工单完工汇总口径")
    if order.status != "completed":
        missing.append("工单尚未最终完工，实际成本为进行中口径")

    # 标准用量与损耗率：优先工单锁定快照，其次当前 BOM
    lock = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    standard_items: List[dict] = []
    base = 1.0
    if lock and (lock.snapshot or {}).get("items"):
        standard_items = (lock.snapshot or {}).get("items") or []
        base = float((lock.snapshot or {}).get("base_qty") or 1)
    elif order.bom:
        for item in order.bom.items:
            standard_items.append(
                {
                    "product_id": item.product_id,
                    "quantity": float(item.quantity or 0),
                    "loss_rate": float(getattr(item, "loss_rate", 0) or 0),
                }
            )
        base = float(order.bom.base_qty or 1)
    std_map = {int(item.get("product_id") or 0): item for item in standard_items}
    qty_order = float(order.quantity or 0)

    ledger_all = db.scalars(
        select(ProductionMaterialLedger)
        .where(ProductionMaterialLedger.production_id == order.id)
        .order_by(ProductionMaterialLedger.id)
    ).all()

    material_rows: List[dict] = []
    for material in order.materials:
        product = material.product
        unit_cost = float(product.avg_cost or product.cost_price or 0) if product else 0
        if product and unit_cost <= 0:
            missing.append(f"物料 {product.name} 缺少可靠单位成本")
        std = std_map.get(material.product_id, {})
        std_qty = round_qty(qty_order * float(std.get("quantity") or 0) / (base or 1))
        loss_rate = float(std.get("loss_rate") or 0)
        allowed_loss = round_qty(std_qty * loss_rate)
        consumed = round_qty(material.consumed_qty)
        issued = round_qty(float(material.issued_qty or 0) + float(material.overissue_issued_qty or 0))
        rows = [row for row in ledger_all if row.material_id == material.id]
        actual_cost = money(
            sum(
                float(row.amount or 0)
                for row in rows
                if row.event_type in ("consumption", "damage", "scrap")
            )
        )
        if not rows:
            missing.append(f"物料 {product.name if product else material.product_id} 没有领料/消耗流水记录")
        material_rows.append(
            {
                "material_id": material.id,
                "product_id": material.product_id,
                "product_sku": product.sku if product else "",
                "product_name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "standard_qty": std_qty,
                "loss_rate": round(loss_rate, 4),
                "allowed_loss_qty": allowed_loss,
                "standard_total_qty": round_qty(std_qty + allowed_loss),
                "issued_qty": issued,
                "consumed_qty": consumed,
                "qty_diff": round_qty(consumed - std_qty),
                "loss_variance_qty": round_qty(consumed - std_qty - allowed_loss),
                "unit_cost": round(unit_cost, 4),
                "standard_cost": money((std_qty + allowed_loss) * unit_cost),
                "actual_cost": actual_cost,
                "cost_diff": money(actual_cost - (std_qty + allowed_loss) * unit_cost),
                "ledger": [
                    {
                        "id": row.id,
                        "event_type": row.event_type,
                        "source": row.source,
                        "quantity": round_qty(row.quantity),
                        "unit_cost": round(float(row.unit_cost or 0), 4),
                        "amount": money(row.amount),
                        "batch_no": row.batch_no,
                        "ref_no": row.ref_no,
                        "product_id": row.product_id,
                        "substitute_for_product_id": row.substitute_for_product_id,
                        "created_at": row.created_at,
                    }
                    for row in rows
                ],
            }
        )

    # 替代料成本差异：实际替代料金额 − 被替代主料标准成本
    substitute_rows: List[dict] = []
    for row in ledger_all:
        if not row.substitute_for_product_id:
            continue
        main_product = db.get(Product, row.substitute_for_product_id)
        sub_product = db.get(Product, row.product_id)
        ratio = 1.0
        for rule in _bom_substitutes(db, order, row.substitute_for_product_id):
            if rule["product_id"] == row.product_id:
                ratio = float(rule["usage_ratio"] or 1) or 1.0
                break
        covered_main_qty = round_qty(float(row.quantity or 0) / ratio)
        main_unit_cost = float(main_product.avg_cost or main_product.cost_price or 0) if main_product else 0
        standard_cost = money(covered_main_qty * main_unit_cost)
        actual_cost = money(row.amount)
        substitute_rows.append(
            {
                "ledger_id": row.id,
                "substitute_product_id": row.product_id,
                "substitute_product_name": sub_product.name if sub_product else "",
                "substitute_qty": round_qty(row.quantity),
                "main_product_id": row.substitute_for_product_id,
                "main_product_name": main_product.name if main_product else "",
                "covered_main_qty": covered_main_qty,
                "usage_ratio": ratio,
                "main_standard_cost": standard_cost,
                "substitute_actual_cost": actual_cost,
                "cost_diff": money(actual_cost - standard_cost),
                "batch_no": row.batch_no,
                "ref_no": row.ref_no,
                "created_at": row.created_at,
            }
        )

    theoretical_total = float(theoretical["total"] or 0)
    good_qty = float(order.good_qty or 0)
    return {
        "production_id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "bom_version": order.bom_version,
        "theoretical_total": money(theoretical_total),
        "actual_total": money(actual_total),
        "diff": money(actual_total - theoretical_total),
        "theoretical_unit_cost": round(theoretical_total / qty_order, 4) if qty_order else 0,
        "actual_unit_cost": round(actual_total / good_qty, 4) if good_qty else 0,
        "materials": material_rows,
        "substitute_variances": substitute_rows,
        "substitute_cost_diff_total": money(sum(float(row["cost_diff"] or 0) for row in substitute_rows)),
        "loss_variance_total_qty": round_qty(sum(float(row["loss_variance_qty"] or 0) for row in material_rows)),
        "material": material_breakdown(db, order),
        "missing_data": missing,
        "data_complete": not missing,
        "note": (
            "标准用量按工单锁定 BOM 版本与订单数量计算；实际用量/成本来自材料台账与成本结算，"
            "差异可下钻到每条领料/消耗流水"
        ),
    }


def profit_overview(db: Session, limit: int = 20) -> dict:
    rows = db.scalars(select(SalesOrder).order_by(SalesOrder.id.desc()).limit(limit)).all()
    items = []
    for order in rows:
        if not _sales_orders_of_production(db, order):
            continue
        items.append(sales_profit(db, order, persist=False))
    revenue = sum(float(item["revenue"] or 0) for item in items)
    cost = sum(float(item["cost"] or 0) for item in items)
    profit = revenue - cost
    return {
        "items": items,
        "total_revenue": money(revenue),
        "total_cost": money(cost),
        "total_profit": money(profit),
        "margin": round(profit / revenue * 100, 2) if revenue else None,
        "estimated_count": sum(1 for item in items if item["status"] != "final"),
    }
