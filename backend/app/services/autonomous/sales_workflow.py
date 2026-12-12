"""销售订单确认后的跨模块自动推进。

确定性规则（不使用 LLM 做执行决策）：
1. 现有可用库存足够 → 建出库草稿（拣货/备货任务），等待仓库确认发货；
2. 在途采购足够 → 记录跟催，不重复下采购；
3. 成品且有 BOM → 调生产协同中心建生产工单（同一订单同一商品不重复建）；
4. 其他仓库有货 → 生成调拨建议任务，转人工确认；
5. 否则 → 按最近供应商/供应分类生成采购草稿，供应商缺失则转异常中心。

所有动作都调用既有业务服务，任务本身幂等：重复执行不会重复建单。
"""
from __future__ import annotations
from typing import Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    OrderIntake,
    OutboundOrder,
    Product,
    ProductionOrder,
    SalesOrder,
    StockBalance,
    StockReservation,
    Warehouse,
)
from .. import outbound as outbound_service
from .. import purchasing, reservation
from . import engine

OPEN_PRODUCTION_STATUS = ("draft", "released", "in_progress")
OPEN_PURCHASE_STATUS = purchasing.PURCHASE_OPEN_STATUS


def _actor(task: engine.AutonomousTask):
    """构造一个只带用户名的轻量用户，供既有服务写 created_by。"""
    from types import SimpleNamespace

    return SimpleNamespace(username=task.created_by or "系统自动", role="admin")


def _reserved_for_order(db: Session, order: SalesOrder) -> Dict[int, int]:
    rows = db.execute(
        select(StockReservation.product_id, func.sum(StockReservation.quantity))
        .where(StockReservation.order_type == "sales")
        .where(StockReservation.order_id == order.id)
        .where(StockReservation.status == "active")
        .group_by(StockReservation.product_id)
    ).all()
    return {int(product_id): int(quantity or 0) for product_id, quantity in rows}


def _wip_quantities(db: Session, product_ids: List[int]) -> Dict[int, int]:
    rows = db.execute(
        select(ProductionOrder.product_id, func.sum(ProductionOrder.quantity))
        .where(ProductionOrder.status.in_(OPEN_PRODUCTION_STATUS))
        .where(ProductionOrder.product_id.in_(product_ids))
        .group_by(ProductionOrder.product_id)
    ).all()
    return {int(product_id): int(quantity or 0) for product_id, quantity in rows}


def _has_bom(db: Session, product_id: int) -> bool:
    return bool(
        db.scalar(
            select(func.count())
            .select_from(BillOfMaterials)
            .where(BillOfMaterials.product_id == product_id)
            .where(BillOfMaterials.status == "active")
        )
    )


def _other_warehouse_stock(db: Session, product_id: int) -> Dict[int, int]:
    rows = db.execute(
        select(StockBalance.warehouse_id, func.sum(StockBalance.quantity))
        .where(StockBalance.product_id == product_id)
        .where(StockBalance.quantity > 0)
        .group_by(StockBalance.warehouse_id)
    ).all()
    default_ids = set(
        db.scalars(select(Warehouse.id).where(Warehouse.is_default == True)).all()  # noqa: E712
    )
    return {
        int(warehouse_id): int(quantity or 0)
        for warehouse_id, quantity in rows
        if int(warehouse_id) not in default_ids
    }


def build_plan(db: Session, order: SalesOrder) -> List[dict]:
    """按商品计算供需缺口与建议动作，不写任何数据。"""
    demand: Dict[int, int] = {}
    for item in order.items:
        demand[int(item.product_id)] = demand.get(int(item.product_id), 0) + int(item.quantity or 0)
    if not demand:
        return []
    product_ids = list(demand.keys())
    products = {row.id: row for row in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()}
    reserved_this = _reserved_for_order(db, order)
    reserved_all = reservation.reserved_map(db, product_ids)
    incoming = purchasing.open_quantities(db, product_ids)
    wip = _wip_quantities(db, product_ids)

    plan: List[dict] = []
    for product_id, need in demand.items():
        product = products.get(product_id)
        if product is None:
            continue
        reserved_by_others = max(int(reserved_all.get(product_id, 0)) - int(reserved_this.get(product_id, 0)), 0)
        allocatable = max(int(product.stock_qty or 0) - reserved_by_others, 0)
        deficit = max(need - allocatable, 0)
        incoming_qty = int(incoming.get(product_id, 0))
        wip_qty = int(wip.get(product_id, 0))
        row = {
            "product_id": product_id,
            "sku": product.sku,
            "name": product.name,
            "unit": product.unit,
            "product_type": product.product_type,
            "demand": need,
            "on_hand": int(product.stock_qty or 0),
            "reserved_by_others": reserved_by_others,
            "allocatable": allocatable,
            "incoming": incoming_qty,
            "wip": wip_qty,
            "deficit": deficit,
            "action": "ready",
            "reason": "现有可用库存可覆盖",
        }
        if deficit > 0:
            if incoming_qty >= deficit:
                row.update({"action": "incoming", "reason": "在途采购可覆盖缺口，等待到货即可"})
            elif wip_qty >= deficit:
                row.update({"action": "production_wip", "reason": "在制工单可覆盖缺口，跟踪完工入库"})
            elif product.product_type == "finished_good" and _has_bom(db, product_id):
                row.update({"action": "production", "reason": "成品且有 BOM，安排生产补足缺口"})
            else:
                others = _other_warehouse_stock(db, product_id)
                if others and max(others.values()) >= deficit:
                    row.update(
                        {
                            "action": "transfer",
                            "reason": "其他仓库有货，建议调拨 %d %s" % (deficit, product.unit),
                            "warehouses": others,
                        }
                    )
                else:
                    row.update({"action": "purchase", "reason": "需要采购补货"})
        plan.append(row)
    return plan


def _ensure_outbound(db: Session, order: SalesOrder, task: engine.AutonomousTask) -> Optional[dict]:
    existing = db.scalar(
        select(OutboundOrder)
        .where(OutboundOrder.sales_order_id == order.id)
        .where(OutboundOrder.status.in_(("draft", "pending")))
    )
    if existing is not None:
        return {"outbound_no": existing.outbound_no, "status": existing.status, "reused": True}
    outbound = outbound_service.create_outbound(db, order, user=_actor(task))
    return {"outbound_no": outbound.outbound_no, "status": outbound.status, "reused": False}


def _ensure_production(db: Session, order: SalesOrder, product_ids: List[int], task: engine.AutonomousTask) -> List[dict]:
    from ..production_center import orders as production_orders

    result = production_orders.create_from_sales(
        db,
        order,
        _actor(task),
        product_ids=product_ids,
        priority=8,
        dry_run=False,
    )
    return result.get("created") or []


def _purchase_plan(db: Session, rows: List[dict], products: Dict[int, Product]) -> Dict[int, List[dict]]:
    known = [row for row in rows if row["product_id"] in products]
    suppliers = purchasing.supplier_for_products(db, [products[row["product_id"]] for row in known])
    grouped: Dict[int, List[dict]] = {}
    for row in known:
        product = products[row["product_id"]]
        supplier_id = suppliers.get(product.id)
        if not supplier_id:
            continue
        quantity = max(int(row["deficit"]), 1)
        unit_price = round(float(product.cost_price or 0), 2)
        grouped.setdefault(int(supplier_id), []).append(
            {
                "product_id": product.id,
                "name": product.name,
                "sku": product.sku,
                "quantity": quantity,
                "unit_price": unit_price,
                "amount": round(quantity * unit_price, 2),
            }
        )
    return grouped


def execute_plan(db: Session, order: SalesOrder, plan: List[dict], task: engine.AutonomousTask) -> dict:
    """按计划执行建出库/生产/采购/调拨建议；返回执行结果。"""
    products = {
        row.id: row
        for row in db.scalars(
            select(Product).where(Product.id.in_([item["product_id"] for item in plan]))
        ).all()
    }
    result = {
        "order_no": order.order_no,
        "actions": [],
        "outbound": None,
        "production": [],
        "purchase": [],
        "transfer_tasks": [],
        "missing_supplier": [],
    }

    ready = [row for row in plan if row["action"] == "ready"]
    if ready and len(ready) == len(plan):
        result["outbound"] = _ensure_outbound(db, order, task)

    produce_rows = [row for row in plan if row["action"] == "production"]
    if produce_rows:
        result["production"] = _ensure_production(
            db, order, [row["product_id"] for row in produce_rows], task
        )

    purchase_rows = [row for row in plan if row["action"] == "purchase"]
    if purchase_rows:
        grouped = _purchase_plan(db, purchase_rows, products)
        result["purchase"] = purchasing.create_drafts(
            db,
            grouped,
            remark="销售订单 %s 缺货自动补货，请核对后提交" % order.order_no,
            operator=task.created_by or "系统自动",
        )
        missing = [
            row
            for row in purchase_rows
            if not any(row["product_id"] == item["product_id"] for items in grouped.values() for item in items)
        ]
        for row in missing:
            child, created = engine.create_task(
                db,
                task_type="purchase.supplier.missing",
                title="商品 %s 缺少供应商，无法自动补货" % row["name"],
                payload={"sales_order_id": order.id, "product_id": row["product_id"]},
                biz_type="sales_order",
                biz_id=order.id,
                biz_no=order.order_no,
                idempotency_key="purchase:supplier:%d:%d" % (order.id, row["product_id"]),
                actor=task.created_by,
                level="L2",
                requires_confirmation=True,
                status=engine.WAITING_CONFIRMATION,
            )
            if created:
                engine.block(db, child, "商品 %s 未关联供应商，请先维护供应关系" % row["name"])
            result["missing_supplier"].append({"product_id": row["product_id"], "name": row["name"]})

    for row in plan:
        if row["action"] != "transfer":
            continue
        child, created = engine.create_task(
            db,
            task_type="stock.transfer.suggest",
            title="调拨建议：%s → 主仓 %d %s" % (row["name"], row["deficit"], row["unit"]),
            payload={
                "sales_order_id": order.id,
                "product_id": row["product_id"],
                "quantity": row["deficit"],
                "warehouses": row.get("warehouses") or {},
            },
            biz_type="sales_order",
            biz_id=order.id,
            biz_no=order.order_no,
            idempotency_key="transfer:%d:%d" % (order.id, row["product_id"]),
            actor=task.created_by,
            level="L3",
            requires_confirmation=True,
            status=engine.WAITING_CONFIRMATION,
        )
        if created:
            result["transfer_tasks"].append({"product_id": row["product_id"], "name": row["name"]})

    result["actions"] = [
        {"product_id": row["product_id"], "name": row["name"], "action": row["action"], "reason": row["reason"]}
        for row in plan
    ]
    return result


@engine.register_handler("sales.order.followup")
def handle_followup(db: Session, task: engine.AutonomousTask) -> dict:
    """销售订单确认后的跨模块推进任务。"""
    payload = engine._loads(task.payload_json, {})
    order = db.get(SalesOrder, int(payload.get("sales_order_id") or 0))
    if order is None:
        raise engine.BlockedError("销售订单不存在或已删除")

    engine.start_step(db, task, "load", title="加载订单与供需")
    if order.status == "cancelled":
        engine.finish_step(db, task, "load", {"skipped": "订单已取消"}, status="SKIPPED")
        return {"skipped": True, "reason": "订单已取消"}
    plan = build_plan(db, order)
    engine.finish_step(
        db,
        task,
        "load",
        {
            "order_no": order.order_no,
            "status": order.status,
            "items": len(plan),
            "demand": [{"product_id": row["product_id"], "qty": row["demand"]} for row in plan],
        },
    )

    engine.start_step(db, task, "decide", title="判定库存/采购/生产/调拨方案")
    engine.finish_step(db, task, "decide", {"plan": plan})

    engine.start_step(db, task, "execute", title="执行补货与备货动作")
    result = execute_plan(db, order, plan, task)
    engine.finish_step(db, task, "execute", result)

    engine.start_step(db, task, "notify", title="通知销售与相关角色")
    engine.emit(
        db,
        "sales.order.followup.done",
        {
            "sales_order_id": order.id,
            "order_no": order.order_no,
            "plan": result["actions"],
            "outbound": result["outbound"],
            "purchase": result["purchase"],
            "production": result["production"],
            "transfer_tasks": result["transfer_tasks"],
        },
        event_key="sales.followup:%d" % order.id,
    )
    engine.finish_step(db, task, "notify", {"queued": True})

    if any(row["action"] == "purchase" for row in plan):
        # 采购草稿已生成：任务完成，但保留了后续人工核对入口
        result["note"] = "采购草稿已生成，需采购员核对后提交审批"
    return result


@engine.register_handler("stock.transfer.suggest")
def handle_transfer_suggest(db: Session, task: engine.AutonomousTask) -> dict:
    """调拨建议任务：本身不改库存，由人工确认后走正式调拨单。"""
    payload = engine._loads(task.payload_json, {})
    return {
        "needs_manual": True,
        "product_id": payload.get("product_id"),
        "quantity": payload.get("quantity"),
        "warehouses": payload.get("warehouses") or {},
    }
